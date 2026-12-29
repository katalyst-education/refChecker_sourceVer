"""PDFium runs in a helper process: shared by all threads, limited in time and memory."""

import io
import os
import signal
import threading
import time

import pytest
from pypdf import PdfWriter
from tests.unit.pdf_page_samples import filled_form, in_form, nested_forms, pdf, text_at, with_object_stream, without_page

from refchecker.utils import pdfium, pdfium_worker


def test_threads_share_one_worker(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(pdf(*(text_at(72, 700, f"Page number {n}") for n in range(6))))
    results, errors = {}, []

    def read(n):
        try:
            results[n] = (pdfium.page_count(path), pdfium.extract_text(path, start=n, stop=n + 1),
                          pdfium.render_page(path, n, 200).size)
        except Exception as error:  # noqa: BLE001 - reported by the assertion
            errors.append(error)

    threads = [threading.Thread(target=read, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors
    assert results == {n: (6, f"Page number {n}", (200, 259)) for n in range(6)}


def test_endless_page_is_stopped_and_the_next_file_works(tmp_path, monkeypatch):
    monkeypatch.setattr(pdfium, "TIMEOUT_SECONDS", 2)
    bomb, good = tmp_path / "bomb.pdf", pdf(text_at(72, 700, "Still alive"))
    bomb.write_bytes(nested_forms())
    assert bomb.stat().st_size < 10_000

    start = time.monotonic()
    with pytest.raises(pdfium.PdfiumError):
        pdfium.render_page(bomb, 0, 200)

    assert time.monotonic() - start < 8
    assert pdfium.extract_text(good) == "Still alive"


@pytest.fixture
def slow_worker(monkeypatch):
    """Every page image takes too long; returns the calls that reached the worker."""
    calls = []

    def ask(name, arguments):
        calls.append((name, *arguments[1:2]))
        if name == "render_page":
            raise pdfium.PdfiumStopped("stopped")
        return 1

    monkeypatch.setattr(pdfium, "_ask_worker", ask)
    monkeypatch.setattr(pdfium, "_stopped", {})
    return calls


def _render(path, index):
    with pytest.raises(pdfium.PdfiumError):
        pdfium.render_page(path, index, 200)


def test_page_stopped_twice_is_not_tried_again(tmp_path, slow_worker, monkeypatch):
    path = tmp_path / "a.pdf"
    path.write_bytes(b"first")
    for _ in range(4):
        _render(path, 0)
    assert slow_worker == [("render_page", 0)] * 2
    assert pdfium.page_count(path) == 1, "one heavy page does not hide the others"

    path.write_bytes(b"another file")
    _render(path, 0)
    assert slow_worker.count(("render_page", 0)) == 3

    monkeypatch.setattr(pdfium, "REFUSE_SECONDS", 0)
    for _ in range(3):
        _render(path, 0)
    assert slow_worker.count(("render_page", 0)) == 6


@pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="needs POSIX signals")
def test_one_slow_moment_does_not_block_a_healthy_file(tmp_path, monkeypatch):
    path = tmp_path / "a.pdf"
    path.write_bytes(pdf(text_at(72, 700, "Still alive")))
    assert pdfium.page_count(path) == 1
    monkeypatch.setattr(pdfium, "TIMEOUT_SECONDS", 0.5)
    os.kill(pdfium._worker.pid, signal.SIGSTOP)  # As on a computer that sleeps or is overloaded.
    with pytest.raises(pdfium.PdfiumUnavailable):
        pdfium.page_count(path)

    monkeypatch.undo()
    assert pdfium.page_count(path) == 1
    assert pdfium.extract_text(path) == "Still alive"


def test_file_with_several_stopped_pages_is_refused(tmp_path, slow_worker):
    path = tmp_path / "a.pdf"
    path.write_bytes(b"bomb")
    for index in range(8):
        _render(path, index)

    assert len(slow_worker) == pdfium.STOPS_PER_FILE


def test_worker_ends_when_a_page_needs_too_much_memory(tmp_path):
    data = pdf("BT /F1 9 Tf 50 50 Td " + "(aaaaaaaaaaaaaaaaaaaa) Tj " * 300_000 + " ET")

    with pytest.raises(pdfium.PdfiumError):
        pdfium.extract_text(data)

    assert pdfium.extract_text(pdf(text_at(72, 700, "Still alive"))) == "Still alive"


@pytest.mark.parametrize("data", [b"", b"%PDF-1.4 broken", b"not a pdf"])
def test_damaged_file_is_an_error(data):
    with pytest.raises(pdfium.PdfiumError):
        pdfium.page_count(data)


@pytest.mark.parametrize("missing", [20, 40, 120])
def test_file_with_a_missing_end_is_still_read(tmp_path, missing):
    data = pdf(text_at(72, 700, "First"), text_at(72, 700, "Second"))[:-missing]
    path = tmp_path / "a.pdf"
    path.write_bytes(data)

    for source in (data, path):
        assert pdfium.extract_text(source) == "First\nSecond"
        assert pdfium.render_page(source, 1, 612).size == (612, 792)


def test_page_that_pdfium_cannot_load_is_taken_from_a_repaired_copy():
    data = with_object_stream(text_at(72, 700, "First"), text_at(72, 700, "Second"), hybrid=True)

    assert pdfium.extract_text(data) == "First\nSecond"
    assert pdfium.render_page(data, 0, 612).size == (612, 792)
    assert pdfium.page_view(data, 0) == ((0, 0, 612, 792), 0)


def test_page_that_cannot_be_read_is_not_an_empty_page(monkeypatch):
    data = without_page(pdf("", text_at(72, 700, "Second"), text_at(72, 700, "Third")), 1)

    assert [text for text, _boxes in pdfium.read_pages(data)[0]] == ["", None, "Third"]
    assert pdfium.extract_text(data) == "Third"


@pytest.mark.parametrize("line", [
    "the /Encrypt entry", "/Encrypt 5 0 R", "/Filter /Standard", "The object /Encrypt 5 0 R", "The trailer /Encrypt << >>",
    "9 0 obj << /Filter /Standard >> endobj", "The catalog object /Root 90 0 R", "after endstream, trailer << /Root 90 0 R >>",
    "90 0 obj << /Type /Catalog",
])
def test_text_about_encryption_does_not_make_a_file_protected(line):
    page = text_at(72, 700, line)

    whole = pdf(page, page)
    for data in (with_object_stream(page, page, hybrid=True), whole[:-40], whole[:whole.rfind(b"trailer")]):
        assert pdfium.extract_text(data) == f"{line}\n{line}"


def test_comments_after_a_stream_do_not_matter():
    page = text_at(72, 700, "about /Encrypt 5 0 R")
    comments = b"endstream % a comment\n% another one\nendobj"
    data = with_object_stream(page, page, hybrid=True, edit=lambda part: part.replace(b"endstream\nendobj", comments))

    assert pdfium.extract_text(data) == "about /Encrypt 5 0 R\nabout /Encrypt 5 0 R"


@pytest.mark.parametrize("mention, first", [
    (b"% before: /Root 9 0 R\n", "First"),
    (b"<</Size 11/Root 1 0 R>> % before: /Root 9 0 R\n", "First"),
    (b"11 0 obj\n(before: /Root 9 0 R)\nendobj\n", "First"),
    (b"/Root 9 0 R\n", "First"),
], ids=["comment", "comment behind a trailer", "text", "no object"])
@pytest.mark.parametrize("second", ["Second", ""])  # The page that PDFium can load may be a scan without text.
def test_missing_page_is_never_taken_from_an_older_catalog(mention, first, second):
    data = with_object_stream(text_at(72, 700, "First"), text_at(72, 700, second), hybrid=True)
    older = b"9 0 obj\n<</Type/Catalog/Pages 10 0 R>>\nendobj\n10 0 obj\n<</Type/Pages/Count 2/Kids[4 0 R 3 0 R]>>\nendobj\n"
    table = data.rfind(b"\nxref\n") + 1
    data = data[:table] + older + data[table:data.rfind(b"startxref")] + mention + b"startxref\n%d\n%%%%EOF\n" % (table + len(older))

    assert [text for text, _boxes in pdfium.read_pages(data)[0]] == [first, second]


@pytest.mark.parametrize("cut", [7, 40, 150, 0.02, 0.05, 0.1, 0.3, 0.5])
def test_cut_off_file_never_shows_the_pages_of_an_attached_pdf(cut):
    writer, out = PdfWriter(io.BytesIO(pdf(*(text_at(72, 700, f"Outer {n}") for n in range(3))))), io.BytesIO()
    writer.add_attachment("supplement.pdf", pdf(*(text_at(72, 700, f"Attached {n} " + "x" * 80) for n in range(9))))
    writer.write(out)
    data = out.getvalue()
    assert pdfium.extract_text(data) == "Outer 0\nOuter 1\nOuter 2"
    data = data[:-cut] if cut >= 1 else data[:int(len(data) * (1 - cut))]

    try:
        text = pdfium.extract_text(data)
    except pdfium.PdfiumError:
        text = ""

    assert "Attached" not in text


@pytest.mark.parametrize("part", [b">>%a%b\n%c ", b"endstream %a\n", b">> \n", b"%\n"])
def test_structure_of_a_strange_file_is_found_quickly(part):
    data = b"1 0 obj\n<</Type/Catalog>>\nstream\n" + part * 20_000
    start = time.process_time()

    pdfium_worker.with_new_end(data)

    assert time.process_time() - start < 1


@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-256"])
def test_protected_file_is_not_repaired(tmp_path, algorithm):
    writer, out = PdfWriter(io.BytesIO(pdf(text_at(72, 700, "First"), text_at(72, 700, "Second")))), io.BytesIO()
    writer.encrypt("", "owner", algorithm=algorithm)
    writer._objects[writer.pages[0].indirect_reference.idnum - 1] = None
    writer.write(out)

    assert [text for text, _boxes in pdfium.read_pages(out.getvalue())[0]] == [None, "Second"]


def test_protected_file_with_a_missing_end_is_an_error():
    writer, out = PdfWriter(io.BytesIO(pdf(text_at(72, 700, "First")))), io.BytesIO()
    writer.encrypt("", "owner", algorithm="RC4-128")
    writer.write(out)
    assert pdfium.extract_text(out.getvalue()) == "First"

    with pytest.raises(pdfium.PdfiumError):
        pdfium.page_count(out.getvalue()[:-40])


def test_text_keeps_line_breaks_and_hyphens_and_skips_hidden_margins():
    page = text_at(72, 700, "First bench-", "mark line", "last") + text_at(72, 20, "Printer mark")

    assert pdfium.extract_text(pdf(page, cropbox=(0, 100, 612, 792))) == "First bench-\nmark line\nlast"


_TWO_LINES = text_at(72, 700, "Shown") + text_at(72, 300, "Cut off")


@pytest.mark.parametrize("data", [
    pdf(f"q 0 600 612 192 re W n {_TWO_LINES} Q"),
    pdf(f"q 2 0 0 2 0 0 cm 0 300 306 96 re W n 0.5 0 0 0.5 0 0 cm {_TWO_LINES} Q"),
    in_form(_TWO_LINES, (0, 600, 612, 792)),
    in_form(text_at(144, 1400, "Shown", size=22) + text_at(144, 600, "Cut off", size=22), (0, 1200, 1224, 1584),
            matrix=(0.5, 0, 0, 0.5, 0, 0)),
    in_form(_TWO_LINES, (0, 0, 612, 792), before="0 600 612 192 re W n"),
    in_form(text_at(72, 100, "Shown") + text_at(72, -300, "Cut off"), (0, -400, 612, 192),
            before="0 600 612 192 re W n 1 0 0 1 0 600 cm"),
])
def test_text_that_is_cut_off_from_the_page_is_skipped(data):
    assert pdfium.extract_text(data) == "Shown"


@pytest.mark.parametrize("data", [
    pdf(f"q 0 600 612 192 re W n {text_at(72, 700, 'Shown')} Q {text_at(72, 300, 'Not cut off')}"),
    pdf(f"q 0 295 612 497 re W n {text_at(72, 700, 'Shown')} {text_at(72, 300, 'Not cut off')} Q"),
    pdf(f"3 Tr {text_at(72, 700, 'Shown')} {text_at(72, 300, 'Not cut off')}"),  # The text layer of a scan.
    in_form(text_at(72, 100, "Shown") + text_at(72, 0, "Not cut off"), (0, -5, 612, 192),
            before="1 0 0 1 0 600 cm"),
])
def test_text_within_the_visible_area_is_kept(data):
    assert pdfium.extract_text(data).split("\n") == ["Shown", "Not cut off"]


def test_text_of_the_first_pages_and_up_to_a_length():
    data = pdf(*(text_at(72, 700, f"Page {n}") for n in range(5)))

    assert pdfium.extract_text(data, stop=2) == "Page 0\nPage 1"
    assert pdfium.extract_text(data, max_chars=7) == "Page 0\nPage 1"


def test_text_that_ends_early_for_lack_of_time_is_reported(monkeypatch):
    data = pdf(*(text_at(72, 700, f"Page {n}") for n in range(3)))
    call = pdfium._call
    monkeypatch.setattr(pdfium, "_call", lambda *arguments: call(*arguments[:-1], 0))  # No seconds to read.

    with pytest.raises(pdfium.PdfiumUnavailable) as stopped:
        pdfium.extract_text(data)

    assert stopped.value.text == "Page 0"
    assert pdfium.extract_text(data, stop=1) == "Page 0", "the last page was read"
    assert pdfium.extract_text(data, max_chars=5) == "Page 0", "enough text was read"


@pytest.mark.parametrize("size, rotate, cropbox, expected", [
    ((612, 792), 0, None, (1600, 2071)),
    ((595.276, 841.89), 0, None, (1600, 2263)),
    ((612, 792), 90, None, (1600, 1237)),
    ((612, 792), 0, (100, 100, 500, 300), (1600, 800)),
])
def test_image_has_the_requested_width(size, rotate, cropbox, expected):
    data = pdf(text_at(120, 200, "x"), size=size, rotate=rotate, cropbox=cropbox)

    assert pdfium.render_page(data, 0, 1600).size == expected


def test_extremely_tall_page_is_scaled_down():
    image = pdfium.render_page(pdf("", size=(1, 14400)), 0, 1600)

    assert image.width * image.height <= pdfium.MAX_PIXELS * 1.01


def test_filled_form_fields_are_visible():
    image = pdfium.render_page(filled_form(), 0, 612)

    assert image.getpixel((150, 792 - 425)) == (255, 0, 0)
    assert image.getpixel((300, 300)) == (255, 255, 255)


def test_cropbox_outside_the_page_is_ignored():
    writer = PdfWriter()
    for number, cropbox in enumerate([None, (700, 900, 800, 1000), None]):
        writer.append(io.BytesIO(pdf(text_at(72, 700, f"Page {number}"), cropbox=cropbox)))
    out = io.BytesIO()
    writer.write(out)

    assert pdfium.extract_text(out.getvalue()) == "Page 0\nPage 1\nPage 2"
    assert pdfium.render_page(out.getvalue(), 1, 612).size == (612, 792)


def test_missing_page_has_no_image():
    assert pdfium.render_page(pdf(""), 1, 200) is None
