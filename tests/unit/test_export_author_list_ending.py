"""The author list of an exported citation ends with one period (B45)."""

import pytest

from backend.export import CITATION_STYLES, _citation_line, serialize_reference_as_style
from refchecker.utils.text_utils import format_corrected_reference

WORK = {"title": "Synthetic widgets", "year": 2015, "venue": "Widget Letters"}
LISTS = [
    ["Example, A.", "Sample, B.", "Tester, C."], ["Example, A."], ["Bo Sample Jr."], ["Acme Widgets Inc."],
    ["Page, M. J.", "et al."], ["Page, M. J.", "et al"], ["Ada Example"],
]


@pytest.mark.parametrize("style", CITATION_STYLES)
@pytest.mark.parametrize("authors", LISTS, ids=lambda authors: authors[-1])
def test_every_style_prints_one_period(style, authors):
    assert ".." not in serialize_reference_as_style({**WORK, "authors": authors}, style)


@pytest.mark.parametrize(("style", "expected"), [
    ("plaintext", "Example, A. Synthetic widgets."),
    ("mla", 'Example, A. "Synthetic widgets."'),
    ("chicago", "Example, A. 2015."),
    ("vancouver", "Example, A. Synthetic widgets."),
])
def test_the_text_after_the_authors_stays(style, expected):
    assert serialize_reference_as_style({**WORK, "authors": ["Example, A."]}, style).startswith(expected)


@pytest.mark.parametrize(("authors", "start"), [
    (["Example, A."], "Example, A. (2015). "), (["Ada Example"], "Ada Example. (2015). "),
    (["Page, M. J.", "et al"], "Page, M. J., et al. (2015). "), ([], "(2015). "),
])
def test_the_report_line_prints_one_period(authors, start):
    line = _citation_line(authors, 2015, "Synthetic widgets", "Widget Letters", None, None)
    assert line == start + "Synthetic widgets. Widget Letters"


@pytest.mark.parametrize("key", ["bibitem_key", None])
@pytest.mark.parametrize(("authors", "start"), [
    (["Example, A.", "Sample, B."], "Example, A., Sample, B. (2015). "), (["Ada Example"], "Ada Example. (2015). "),
])
def test_the_corrected_citation_of_the_command_line_prints_one_period(key, authors, start):
    reference = {**WORK, "authors": authors, **({key: "synthetic"} if key else {})}
    citation = format_corrected_reference(reference, {"title": WORK["title"]}, {})
    assert start in citation
    assert ".." not in citation


def test_the_report_line_of_authors_alone_is_unchanged():
    assert _citation_line(["Example, A."], None, None, None, None, None) == "Example, A."
    assert _citation_line(None, None, None, None, None, None) is None
