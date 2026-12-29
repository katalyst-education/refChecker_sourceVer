"""Search on the text of a PDF page: what counts as the same text, and where it is."""

import time

import pytest
from tests.unit.pdf_page_samples import pdf, text_at

from backend.pdf_text import PdfPages
from refchecker.utils import pdfium


def _pages(tmp_path, *contents, **options):
    path = tmp_path / "a.pdf"
    path.write_bytes(pdf(*contents, **options))
    return list(PdfPages(path))


@pytest.mark.parametrize("line, needle", [
    ("Attention Is All You Need", "attention is  all you need"),
    ("The “new” author’s model", 'The "new" author\'s model'),
    ("Deep state-of-the-art models", "Deep state–of–the–art models"),
    ("Schr¨odinger equation", "Schrödinger equation"),
    ("Straße und Maß", "STRASSE UND MASS"),
    ("As shown in [1, 2] before", "[1,2]"),
    ("Deep models for effective search", "Deep models for e\0ective search"),  # A letter without a known character.
])
def test_same_text_in_another_spelling_is_found(tmp_path, line, needle):
    assert len(_pages(tmp_path, text_at(72, 700, line))[0].search(needle)) == 1


@pytest.mark.parametrize("line, needle", [
    ("see [911] and [9 11]", "[9-11]"),
    ("see [9-11] and [9 11]", "[911]"),
    ("in 2012", "¹²"),
    ("some text", " - "),
    ("some text", "\0some\0text"),
    ("some text", "\0"),
])
def test_other_numbers_are_not_found(tmp_path, line, needle):
    assert _pages(tmp_path, text_at(72, 700, line))[0].search(needle) == []


def test_hyphenated_title_has_one_rectangle_per_line(tmp_path):
    page = _pages(tmp_path, text_at(72, 700, "A new bench-", "mark for state-of-the-", "art models"))[0]

    first, second, third = page.search("new benchmark for state-of-the-art models")

    assert first[3] <= second[1] + 0.01 and second[3] <= third[1] + 0.01
    assert first[0] > second[0] == pytest.approx(72 / 612, abs=0.01)


# The word stands at x=100..., baseline y=600 on a page of 600 x 800.
@pytest.mark.parametrize("rotate, expected", [
    (0, (100 / 600, 200 / 800)), (90, (600 / 800, 100 / 600)),
    (180, (500 / 600, 600 / 800)), (270, (200 / 800, 500 / 600)),
])
def test_rectangle_lies_on_the_word_of_a_rotated_page(tmp_path, rotate, expected):
    page = _pages(tmp_path, text_at(100, 600, "Needle", size=10), size=(600, 800), rotate=rotate)[0]

    (x0, y0, x1, y1), = page.search("Needle")

    assert x0 - 0.02 <= expected[0] <= x1 + 0.02 and y0 - 0.02 <= expected[1] <= y1 + 0.02


def test_rectangle_is_relative_to_the_cropbox(tmp_path):
    page = _pages(tmp_path, text_at(150, 600, "Needle"), cropbox=(100, 500, 300, 700))[0]

    (x0, y0, x1, y1), = page.search("Needle")

    assert x0 == pytest.approx(50 / 200, abs=0.02)
    assert y0 < 100 / 200 < y1


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_position_on_the_page_reverses_the_view(tmp_path, rotate):
    path = tmp_path / "a.pdf"
    path.write_bytes(pdf(text_at(150, 600, "Needle"), cropbox=(100, 500, 300, 700), rotate=rotate))
    (x0, y0, x1, y1), = next(iter(PdfPages(path))).search("Needle")

    view = pdfium.page_view(path, 0)
    corners = [view.to_page(x0, y0), view.to_page(x1, y1)]

    assert min(x for x, _ in corners) == pytest.approx(150, abs=2)
    assert min(y for _, y in corners) < 600 < max(y for _, y in corners)


def test_page_with_a_million_characters_is_searched_quickly(tmp_path):
    sheet = " ".join(f"1 0 0 1 {x} {y} Tm (a b) Tj" for y in range(750, 50, -10) for x in range(50, 550, 20))
    page = _pages(tmp_path, "BT /F1 9 Tf " + f"{sheet} " * 150 + "ET")[0]

    start = time.process_time()
    words = page.words
    page.search("not in there at all")

    assert 20_000 < len(words) < 60_000
    assert time.process_time() - start < 2


def test_only_the_pages_up_to_the_text_are_read(tmp_path, monkeypatch):
    path = tmp_path / "a.pdf"
    path.write_bytes(pdf(*(text_at(72, 700, f"Page number {n}") for n in range(40))))
    read, calls = pdfium.read_pages, []

    def count(source, start, stop):
        batch, out_of_time = read(source, start, stop)
        calls.append(len(batch))
        return batch, out_of_time

    monkeypatch.setattr(pdfium, "read_pages", count)

    assert next(iter(PdfPages(path))).search("Page number 0")
    assert calls == [1]
    assert len(list(PdfPages(path))) == 40
    assert sum(calls) == 41 and len(calls) < 9  # Every call opens the file again.


def test_unreadable_page_ends_the_pages_quietly(tmp_path, monkeypatch):
    path = tmp_path / "a.pdf"
    path.write_bytes(pdf(text_at(72, 700, "One")))
    pages = PdfPages(path)

    def fail(*_args, **_kwargs):
        raise pdfium.PdfiumError("stopped")

    monkeypatch.setattr(pdfium, "read_pages", fail)

    assert list(pages) == []
