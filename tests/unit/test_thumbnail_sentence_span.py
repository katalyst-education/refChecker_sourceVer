"""R13 (S7) — token-anchored WHOLE-sentence span in locate_text_spans_in_pdf.

When the exact cited sentence can't be found as one contiguous string in the
PDF text layer (a soft line break / hyphenation the extracted needle lacks),
the backend must still highlight the WHOLE sentence by anchoring on its first
and last words and unioning the word rects between them — NOT degrade to a
5-word prefix fragment. The 5-word fallback fires only when token-anchoring
also fails. Rects stay normalized 0..1 and a position is never fabricated.
"""

import textwrap

import pytest

from backend import thumbnail
from backend.pdf_text import PdfPages
from backend.thumbnail import (
    locate_text_spans_in_pdf,
    _search_pages_for_text,
    _token_anchored_span_on_page,
)
from tests.unit.pdf_page_samples import pdf as make_pdf, text_at, with_object_stream, without_page

# A sentence laid into the PDF with a HARD line break + hyphenation ("bench-\nmark").
# The needle below is the clean extracted form (no break).
PDF_BODY = (
    "The proposed transformer architecture achieves state-of-the-art results "
    "on the bench-\nmark across every evaluated configuration and random seed."
)
NEEDLE = (
    "The proposed transformer architecture achieves state-of-the-art results "
    "on the benchmark across every evaluated configuration and random seed."
)


def _build_pdf(path, body):
    lines = [line for part in body.split("\n") for line in textwrap.wrap(part, 80, break_on_hyphens=False)]
    path.write_bytes(make_pdf(text_at(72, 700, *lines)))


def _first_page(path):
    return next(iter(PdfPages(path)))


def test_broken_needle_yields_full_sentence_union_span(tmp_path):
    pdf = tmp_path / "paper.pdf"
    _build_pdf(pdf, PDF_BODY)

    page = _first_page(pdf)
    # The search joins hyphenated words and finds the sentence; the anchored
    # path is called directly, so it is exercised either way.

    anchored = _token_anchored_span_on_page(page, NEEDLE)
    # The sentence wrapped onto two lines → at least two unioned line rects.
    assert len(anchored) >= 2, "expected a multi-line union span, not a fragment"

    # The union must span vertically across BOTH lines (a 5-word prefix would
    # sit on a single line only).
    ys = [r[1] for r in anchored] + [r[3] for r in anchored]
    y_extent = max(ys) - min(ys)

    prefix = " ".join(NEEDLE.split()[:5])
    prefix_hits = page.search(prefix)
    assert prefix_hits, "the 5-word prefix should still be findable"
    prefix_extent = prefix_hits[0][3] - prefix_hits[0][1]

    # The whole-sentence span covers noticeably more vertical space than the
    # single-line 5-word prefix would — i.e. it is NOT a prefix fragment.
    assert y_extent > prefix_extent * 1.5

    # Normalized 0..1 rects, none fabricated/degenerate.
    for x0, y0, x1, y1 in anchored:
        assert 0.0 <= x0 < x1 <= 1.0
        assert 0.0 <= y0 < y1 <= 1.0


def test_search_pages_prefers_anchored_span_over_prefix(tmp_path):
    """_search_pages_for_text returns the token-anchored span (>=2 line rects)
    rather than the single 5-word-prefix rect when the contiguous needle fails."""
    pdf = tmp_path / "paper.pdf"
    _build_pdf(pdf, PDF_BODY)

    page = _first_page(pdf)
    pno, rects = _search_pages_for_text([page], NEEDLE)
    assert pno == 0
    assert len(rects) >= 2, "should be the whole-sentence union, not a 5-word prefix"


def test_end_to_end_locate_returns_full_span(tmp_path):
    """Through the public entry point: a broken needle still highlights the whole
    sentence and never fabricates a position."""
    pdf = tmp_path / "paper.pdf"
    _build_pdf(pdf, PDF_BODY)

    targets = [{"text": NEEDLE, "span_index": 0, "span_type": "citation", "ref_id": "7"}]
    found = locate_text_spans_in_pdf(str(pdf), targets)[0]

    assert found["ref_id"] == "7"
    assert found["found"] is True
    assert found["page"] == 0
    assert len(found["rects"]) >= 2  # multi-line union, not a prefix fragment


def test_end_anchor_stops_at_real_sentence_when_tail_word_repeats(tmp_path):
    """R13 over-span regression: when the tail's first word (here the stopword
    "the") repeats LATER on the same page, the end anchor must stop at the real
    sentence end's NEAREST confirmed tail run — not run past it into unrelated
    text by anchoring on the LAST occurrence of that word.

    The needle ends "...trained on the data here." (tail = ["the","data","here"]).
    The page lays "the data here" on the real end line (after a "success-\nmark"
    soft break so the contiguous needle fails → anchored path), and "the data
    again" reappears on a much later, unrelated line ("Later we rely on the data
    again ... below."). The OLD code anchored the end to the LAST "the", walking
    "the data again" and over-spanning a full line down into the trap line; the
    fix anchors to the nearest CONFIRMED tail run and stops at the true end.
    """
    pdf = tmp_path / "paper.pdf"
    body = (
        "Our method was carefully evaluated and the final model was success-\nfully "
        "trained on the data here. Additional filler text occupies an entirely "
        "separate middle line that is unrelated to this particular citation entirely. "
        "Later we rely on the data again within a clearly different trailing line below."
    )
    _build_pdf(pdf, body)

    needle = (
        "Our method was carefully evaluated and the final model was successfully "
        "trained on the data here."
    )

    page = _first_page(pdf)
    anchored = _token_anchored_span_on_page(page, needle)
    assert anchored, "expected an anchored span"

    # The true sentence ends at "here" — find its y-band on the page.
    end_hits = page.search("here")
    assert end_hits, "the real sentence-ending word should be on the page"
    true_end_y = max(hit[3] for hit in end_hits)

    # The over-span trap line starts at "Later" and repeats "the data" — the
    # union must NOT reach into it.
    trap_hits = page.search("Later")
    assert trap_hits, "the trap line should be on the page"
    trap_y = min(hit[1] for hit in trap_hits)
    assert trap_y > true_end_y, "fixture sanity: trap line is below the real end"

    span_bottom = max(r[3] for r in anchored)

    # The span stops at the real sentence end and never reaches the later
    # unrelated line that repeats "the data". (Against the old LAST-occurrence
    # code this asserted ~0.142 >= trap_y ~0.124 and FAILED.)
    assert span_bottom < trap_y, (
        f"span over-ran into the trap line: bottom={span_bottom:.4f} "
        f"trap_y={trap_y:.4f}"
    )
    # And it does reach the real end (small tolerance for line-rect rounding).
    assert span_bottom <= true_end_y + 0.01, (
        f"span bottom {span_bottom:.4f} should be at the real end {true_end_y:.4f}"
    )


def test_full_title_on_a_later_page_beats_its_beginning_on_an_earlier_one(tmp_path):
    pdf = tmp_path / "paper.pdf"
    title = "Deep learning for the analysis of old maps"
    pdf.write_bytes(make_pdf(text_at(72, 700, "Deep learning for the analysis of cells, and later of old maps"),
                             text_at(72, 700, title)))

    assert locate_text_spans_in_pdf(str(pdf), [{"text": title}])[0]["page"] == 1


_LONG = "Papineni, K.: Bleu, a method for the automatic evaluation of translations"


@pytest.mark.parametrize("text, pages, expected", [
    ("Short title", ["Short title", None, "Short title"], 0),
    ("Short title", ["", None, "Short title"], None),
    (_LONG, ["", None, _LONG], None),  # The same reference can be on the page that cannot be read.
    (_LONG, ["", None, _LONG, _LONG], None),
    (_LONG, ["", None, f"{_LONG} {_LONG}"], None),
    (_LONG, ["", None, "", _LONG[:-2]], None),
    (_LONG, [_LONG[:-2], None, _LONG, _LONG], None),
    (_LONG, [_LONG[:-2], None], 0),
], ids=["before", "short", "long", "long on two pages", "long twice on a page", "only its beginning",
        "its beginning before", "its beginning before, nowhere complete"])
def test_page_that_cannot_be_read_may_have_the_first_occurrence(tmp_path, text, pages, expected):
    pdf = tmp_path / "paper.pdf"
    data = make_pdf(*(text_at(20, 700, page or "", size=6) for page in pages))
    pdf.write_bytes(without_page(data, pages.index(None)))

    found = locate_text_spans_in_pdf(str(pdf), [{"text": text, "ref_text": text}])[0]

    assert (found["page"], found["ref_page"]) == (expected, expected)
    assert found["found"] is found["ref_found"] is (expected is not None)


def test_text_is_found_on_a_page_that_only_a_repaired_copy_shows(tmp_path):
    pdf = tmp_path / "paper.pdf"
    page = text_at(72, 700, "Short title")
    pdf.write_bytes(with_object_stream(page, page, hybrid=True))

    assert locate_text_spans_in_pdf(str(pdf), [{"text": "Short title"}])[0]["page"] == 0


def test_texts_count_as_not_found_when_time_is_up(tmp_path, monkeypatch):
    pdf = tmp_path / "paper.pdf"
    _build_pdf(pdf, "Some words on a page")
    monkeypatch.setattr(thumbnail, "LOCATE_SECONDS", 0)

    found = locate_text_spans_in_pdf(str(pdf), [{"text": "Some words on a page", "ref_id": n} for n in range(3)])

    assert [(entry["ref_id"], entry["found"]) for entry in found] == [(0, False), (1, False), (2, False)]


def test_prefix_fallback_only_when_anchoring_fails(tmp_path):
    """When the sentence is fully contiguous (no break), the normal contiguous
    match still wins; and an unmatchable sentence with absent endpoints yields
    no fabricated span."""
    pdf = tmp_path / "paper.pdf"
    # Fully contiguous body — the search matches directly, no anchoring needed.
    _build_pdf(pdf, "A short complete sentence rendered on exactly one line here.")

    page = _first_page(pdf)
    pno, rects = _search_pages_for_text(
        [page], "A short complete sentence rendered on exactly one line here."
    )
    assert pno == 0 and rects, "contiguous sentence should match directly"

    # A sentence whose words are simply absent: nothing fabricated.
    absent = _token_anchored_span_on_page(
        page, "Completely different words that never appear anywhere here at all."
    )
    assert absent == []
