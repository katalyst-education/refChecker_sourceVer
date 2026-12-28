"""PDFium runs in a helper process: shared by all threads, limited in time and memory."""

import threading
import time

import pytest
from tests.unit.pdf_page_samples import nested_forms, pdf, text_at

from refchecker.utils import pdfium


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


def test_worker_ends_when_a_page_needs_too_much_memory(tmp_path):
    data = pdf("BT /F1 9 Tf 50 50 Td " + "(aaaaaaaaaaaaaaaaaaaa) Tj " * 300_000 + " ET")

    with pytest.raises(pdfium.PdfiumError):
        pdfium.extract_text(data)

    assert pdfium.extract_text(pdf(text_at(72, 700, "Still alive"))) == "Still alive"


@pytest.mark.parametrize("data", [b"", b"%PDF-1.4 broken", b"not a pdf"])
def test_damaged_file_is_an_error(data):
    with pytest.raises(pdfium.PdfiumError):
        pdfium.page_count(data)


def test_text_keeps_line_breaks_and_hyphens_and_skips_hidden_margins():
    page = text_at(72, 700, "First bench-", "mark line", "last") + text_at(72, 20, "Printer mark")

    assert pdfium.extract_text(pdf(page, cropbox=(0, 100, 612, 792))) == "First bench-\nmark line\nlast"


def test_text_of_the_first_pages_and_up_to_a_length():
    data = pdf(*(text_at(72, 700, f"Page {n}") for n in range(5)))

    assert pdfium.extract_text(data, stop=2) == "Page 0\nPage 1"
    assert pdfium.extract_text(data, max_chars=7) == "Page 0\nPage 1"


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


def test_missing_page_has_no_image():
    assert pdfium.render_page(pdf(""), 1, 200) is None
