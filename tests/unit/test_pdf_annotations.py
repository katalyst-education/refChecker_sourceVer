"""Correction marks lie on the text, also on cropped and turned pages."""

import io
import os
import re
import signal
import subprocess
import sys
import tracemalloc
from pathlib import Path

import pytest
from PIL import ImageChops, ImageOps
from pypdfium2 import PdfiumError
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, NameObject, NullObject, NumberObject

from backend import pdf_annotations
from backend.pdf_annotations import CorrectionMarks, _write_corrections
from backend.pdf_text import PdfPages
from refchecker.utils import pdfium, pdfium_worker
from tests.unit.pdf_page_samples import annotations, pdf, text_at, with_object_stream


def _marked(tmp_path, data):
    source, target = tmp_path / "a.pdf", tmp_path / "marked.pdf"
    source.write_bytes(data)
    rect, = next(iter(PdfPages(source))).search("Needle")
    marks = CorrectionMarks(source)
    marks.strike_out(0, rect)
    marks.note(0, rect, "Title", "Should be: Nadel → ü")
    marks.save(target)
    return rect, target


def _bounds(mask):
    """Box around the white part of a mask, as shares of the image."""
    left, top, right, bottom = mask.point(lambda value: 255 * (value > 100)).getbbox()
    return left / mask.width, top / mask.height, right / mask.width, bottom / mask.height


@pytest.mark.parametrize("cropbox", [None, (100, 500, 300, 700)])
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_marks_are_drawn_on_the_text(tmp_path, rotate, cropbox):
    rect, target = _marked(tmp_path, pdf(text_at(150, 600, "Needle"), rotate=rotate, cropbox=cropbox))

    text = _bounds(ImageOps.invert(pdfium.render_page(tmp_path / "a.pdf", 0, 1200).convert("L")))
    red, green, _ = pdfium.render_page(target, 0, 1200).split()
    line = _bounds(ImageChops.subtract(red, green))

    along = 1 if rotate % 180 else 0  # On a page turned by 90 degrees the word runs up or down.
    assert line[along] == pytest.approx(rect[along], abs=0.01) and line[along + 2] == pytest.approx(rect[along + 2], abs=0.01)
    for start, end in ((0, 2), (1, 3)):
        assert text[start] - 0.01 <= line[start] and line[end] <= text[end] + 0.01


def test_note_keeps_title_and_text(tmp_path):
    _rect, target = _marked(tmp_path, pdf(text_at(150, 600, "Needle")))

    strike, note = [entry for _, entry in annotations(target)]

    assert strike["/Subtype"] == "/StrikeOut" and len(strike["/QuadPoints"]) == 8
    assert (note["/Subtype"], note["/T"], note["/Contents"]) == ("/Text", "Title", "Should be: Nadel → ü")


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_note_stands_at_the_end_of_the_text_on_a_turned_page(tmp_path, rotate):
    rect, target = _marked(tmp_path, pdf(text_at(150, 600, "Needle in a haystack"), rotate=rotate))
    view = pdfium.page_view(target, 0)
    top_right = [max(values) for values in zip(view.to_page(rect[0], rect[1]), view.to_page(rect[2], rect[3]))]

    if rotate == 270:  # The note is drawn upright, down from its corner. It must not cover the end of the text.
        top_right[0] += 16

    note = annotations(target)[1][1]

    assert (note["/Rect"][0], note["/Rect"][3]) == pytest.approx(top_right, abs=0.1)


@pytest.mark.parametrize("cropbox", [(148, 590, 192, 640), (120, 590, 192, 612), (148, 560, 230, 612)])
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_note_is_visible_at_the_edge_of_the_page(tmp_path, rotate, cropbox):
    def yellow(box):
        _rect, target = _marked(tmp_path, pdf(text_at(150, 600, "Needle"), rotate=rotate, cropbox=box))
        image = pdfium.render_page(target, 0, 4 * (box[3] - box[1] if rotate % 180 else box[2] - box[0]))
        return sum(red > 200 and green > 200 and blue < 100 for red, green, blue in image.getdata())

    assert yellow(cropbox) > 0.9 * yellow((100, 550, 250, 650)) > 0


def test_note_stands_at_the_end_of_text_that_is_turned_with_the_page(tmp_path):
    upright = "q 0 1 -1 0 300 200 cm " + text_at(0, 0, "Needle in a haystack") + "Q"
    rect, target = _marked(tmp_path, pdf(upright, rotate=90))
    assert rect[2] - rect[0] > rect[3] - rect[1]

    note = annotations(target)[1][1]

    assert (note["/Rect"][0], note["/Rect"][3]) == pytest.approx(pdfium.page_view(target, 0).to_page(rect[2], rect[1]), abs=0.1)


def test_result_has_the_permissions_of_other_new_files(tmp_path):
    _rect, target = _marked(tmp_path, pdf(text_at(150, 600, "Needle")))

    assert target.stat().st_mode == (tmp_path / "a.pdf").stat().st_mode


def test_stopped_annotation_never_publishes_partial_pdf(tmp_path, monkeypatch):
    source, target = tmp_path / 'a.pdf', tmp_path / 'marked.pdf'
    data = pdf(text_at(150, 600, 'Needle'))
    source.write_bytes(data)
    target.write_bytes(b'previous result')
    marks = CorrectionMarks(source)
    marks.strike_out(0, (0.25, 0.25, 0.32, 0.28))
    marks.note(0, (0.25, 0.25, 0.32, 0.28), 'Title', 'Nadel')
    calls = []

    def stop(name, arguments):
        calls.append(name)
        worker_source, output, commands = arguments
        assert worker_source == source
        assert output != target
        assert len(commands) == 2
        output.write_bytes(b'partial result')
        raise pdfium.PdfiumStopped('simulated time limit')

    monkeypatch.setattr(pdfium, '_ask_worker', stop)
    with pytest.raises(pdfium.PdfiumStopped, match='simulated time limit'):
        marks.save(target)

    assert calls == ['write_corrections']
    assert source.read_bytes() == data
    assert target.read_bytes() == b'previous result'
    assert set(tmp_path.iterdir()) == {source, target}


@pytest.mark.skipif(not hasattr(signal, 'SIGSTOP'), reason='needs POSIX signals')
def test_annotation_can_retry_after_the_worker_times_out(tmp_path, monkeypatch):
    source, target = tmp_path / 'a.pdf', tmp_path / 'marked.pdf'
    source.write_bytes(pdf(text_at(150, 600, 'Needle')))
    target.write_bytes(b'previous result')
    marks = CorrectionMarks(source)
    marks.strike_out(0, (0.25, 0.25, 0.32, 0.28))
    assert pdfium.page_count(source) == 1
    worker = pdfium._worker
    with monkeypatch.context() as settings:
        settings.setattr(pdfium, 'TIMEOUT_SECONDS', 0.5)
        os.kill(worker.pid, signal.SIGSTOP)
        with pytest.raises(pdfium.PdfiumStopped):
            marks.save(target)

    assert worker.poll() is not None
    assert target.read_bytes() == b'previous result'
    assert set(tmp_path.iterdir()) == {source, target}
    marks.save(target)
    assert [entry['/Subtype'] for _, entry in annotations(target)] == ['/StrikeOut']


@pytest.mark.parametrize("current", [[], ["", os.curdir]], ids=["no current folder", "current folder"])
def test_marks_are_written_from_a_source_tree_without_pythonpath(tmp_path, current):
    """The start scripts add the source folders to sys.path; the PDF worker must find the same packages.

    A module in the current folder must not replace one of them.
    """
    (tmp_path / "pypdfium2.py").write_text("raise ImportError('another module')")
    root = Path(__file__).resolve().parents[2]
    (tmp_path / "a.pdf").write_bytes(pdf(text_at(150, 600, "Needle")))
    libraries = [os.path.abspath(path) for path in sys.path if Path(path).resolve() not in (root, root / "src")]
    server = ("import sys; sys.path[:] = sys.argv[1:]\n"
              "from backend.pdf_annotations import CorrectionMarks\n"
              "marks = CorrectionMarks('a.pdf'); marks.strike_out(0, (0.25, 0.2, 0.3, 0.25)); marks.save('marked.pdf')")

    done = subprocess.run([sys.executable, "-c", server, *current, str(root), *libraries], cwd=tmp_path, capture_output=True,
                          env={**os.environ, "PYTHONPATH": os.pathsep.join(libraries)}, text=True, timeout=60)

    assert done.returncode == 0, done.stderr
    assert len(annotations(tmp_path / "marked.pdf")) == 1


def _with_other_objects(data):
    """A document with a large structure that has nothing to do with its pages."""
    writer, out = PdfWriter(io.BytesIO(data)), io.BytesIO()
    writer._root_object[NameObject("/Other")] = ArrayObject(
        writer._add_object(ArrayObject([NullObject() for _ in range(50_000)])) for _ in range(6))
    writer.write(out)
    return out.getvalue()


@pytest.mark.parametrize("data", [
    pdf(text_at(150, 600, "Needle") + "%" + "x" * 20_000_000),
    _with_other_objects(pdf(text_at(150, 600, "Needle"))),
], ids=["large file", "many objects"])
def test_marks_need_little_more_memory_than_the_file(tmp_path, data):
    source = tmp_path / "a.pdf"
    source.write_bytes(data)
    marks = [("strike_out", 0, (0.25, 0.2, 0.3, 0.25))]

    tracemalloc.start()
    try:
        _write_corrections(source, tmp_path / "marked.pdf", marks, page_view=lambda *_: ((0, 0, 612, 792), 0), repair=None,
                           check=lambda: None)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < 1.5 * len(data) + 1_000_000
    assert len(annotations(tmp_path / "marked.pdf")) == 1


_TWO_PAGES = text_at(150, 600, "Needle"), text_at(72, 700, "Second")


def _with_shared_annotations():
    writer, out = PdfWriter(io.BytesIO(pdf(*_TWO_PAGES))), io.BytesIO()
    shared = writer._add_object(ArrayObject())
    for page in writer.pages:
        page[NameObject("/Annots")] = shared
    writer.write(out)
    return out.getvalue()


def _changed_twice(data):
    """pypdf gives both new XRef streams the same number."""
    for value in range(2):
        writer, out = PdfWriter(io.BytesIO(data), incremental=True), io.BytesIO()
        writer.pages[1][NameObject("/Other")] = NumberObject(value)
        writer.write(out)
        data = out.getvalue()
    return data


_PLAIN = {"table": pdf(*_TWO_PAGES), "stream": with_object_stream(*_TWO_PAGES), "shared list": _with_shared_annotations(),
          "changed twice": _changed_twice(with_object_stream(*_TWO_PAGES))}
_OTHER = {
    "words behind the end": _PLAIN["table"] + b"trailing words\n",
    "another startxref": _PLAIN["table"] + b"startxref\n1\n",
    "another end": _PLAIN["stream"] + b"startxref\n999999\n%%EOF\n",
    "bytes before the header": b"%PREFACE\n" + _PLAIN["table"],
    "shared list and bytes before the header": b"%PREFACE\n" + _PLAIN["shared list"],
    "wrong previous table": _PLAIN["table"].replace(b"trailer\n<<", b"trailer\n<<\n/Prev 1"),
    "circular tables": re.sub(rb"trailer\n<<(.*startxref\s(\d+))", rb"trailer\n<<\n/Prev \2\1", _PLAIN["table"], flags=re.S),
    "wrong place of an object": re.sub(rb"0000000015 (?=00000 n)", b"0000000016 ", _PLAIN["table"]),
    "hybrid": with_object_stream(*_TWO_PAGES, hybrid=True),
    "end is missing": _PLAIN["stream"][:-60],
}


@pytest.mark.parametrize("data", [*_PLAIN.values(), *_OTHER.values()], ids=[*_PLAIN, *_OTHER])
def test_result_needs_no_repair(tmp_path, caplog, data):
    target = _marked(tmp_path, data)[1]
    if data in _PLAIN.values():
        assert target.read_bytes().startswith(data)
        target = _marked(tmp_path, target.read_bytes())[1]

    caplog.clear()
    pages = PdfReader(target).pages
    marks = [[entry.get_object()["/Subtype"] for entry in page.annotations or ()] for page in pages]

    assert marks == [["/StrikeOut", "/Text"] * (2 if data in _PLAIN.values() else 1), []]
    assert target.read_bytes().startswith(b"%PDF-")
    repairs = [message for message in caplog.messages if "Overwriting cache" not in message]  # See _changed_twice.
    assert not repairs
    assert pdfium.extract_text(target) == "Needle\nSecond"


@pytest.mark.parametrize("kind", ["table", "stream"])
def test_objects_are_appended_in_the_way_of_the_file(tmp_path, kind):
    added = _marked(tmp_path, _PLAIN[kind])[1].read_bytes()[len(_PLAIN[kind]):]

    if kind == "table":
        assert b"/XRef" not in added, "unknown before PDF 1.5"
        numbers = [int(number) for number in re.findall(rb"^(\d+) 1$", added, re.M)]
    else:
        index = re.search(rb"/Index \[([\d\s]+)\]", added)[1].split()
        numbers = [int(number) for number in index[::2]]
    assert len(numbers) >= 5 and numbers == sorted(numbers)


def test_result_has_its_own_id(tmp_path):
    data = _PLAIN["table"].replace(b"trailer\n<<", b"trailer\n<<\n/ID [<aa11><bb22>]")

    ids = [[part.original_bytes for part in PdfReader(_marked(tmp_path, data)[1]).trailer["/ID"]] for _ in range(2)]

    assert ids[0][0] == ids[1][0] == b"\xaa\x11"
    assert len({ids[0][1], ids[1][1], b"\xbb\x22"}) == 3


@pytest.mark.parametrize("written", [_PLAIN["table"], pdf(_TWO_PAGES[0]), b"%PDF-1.7 broken"],
                         ids=["no marks", "a page is missing", "not readable"])
def test_wrong_result_is_an_error(tmp_path, monkeypatch, written):
    source, target = tmp_path / "a.pdf", tmp_path / "marked.pdf"
    source.write_bytes(_PLAIN["table"])
    monkeypatch.setattr(pdf_annotations._CorrectionWriter, "save", lambda _self, output: output.write_bytes(written))

    with pytest.raises((ValueError, PdfiumError)):
        pdfium_worker.write_corrections(source, target, [("strike_out", 0, (0.25, 0.2, 0.3, 0.25))])


@pytest.mark.parametrize("damage", [
    lambda data: data[:-40],
    lambda data: data[:data.rfind(b"xref\n0 ")] + data[data.rfind(b"trailer"):],
    lambda data: data[:data.rfind(b"xref\n0 ")],
    lambda data: data.replace(b"startxref\n", b"startxref\n9"),
])
def test_file_without_a_usable_table_of_objects(tmp_path, damage):
    target = _marked(tmp_path, damage(pdf(text_at(150, 600, "Needle"), text_at(72, 700, "Second"))))[1]

    assert len(annotations(target)) == 2
    assert pdfium.extract_text(target) == "Needle\nSecond"


def test_file_without_password_but_with_restrictions(tmp_path):
    writer, out = PdfWriter(io.BytesIO(pdf(text_at(150, 600, "Needle")))), io.BytesIO()
    writer.encrypt("", "owner", algorithm="RC4-128")
    writer.write(out)

    target = _marked(tmp_path, out.getvalue())[1]

    assert not PdfReader(target).is_encrypted
    assert len(annotations(target)) == 2
