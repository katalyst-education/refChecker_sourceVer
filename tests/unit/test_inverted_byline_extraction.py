"""'Surname, I.' bylines keep every author and the printed title without a provider."""

import asyncio
import socket
from unittest.mock import Mock
from xml.sax.saxutils import escape
from zipfile import ZipFile

import pytest

from backend.docx_text import extract_docx_text
from backend.refchecker_wrapper import ProgressRefChecker, _make_cli_checker
from refchecker.core.bulk_pipeline import parse_references_bulk
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.citation_boundaries import CitationParts
from refchecker.utils.inverted_bylines import parse_inverted_byline_citation

FIRST = (
    "[1] LeCun, Y., Bengio, Y., and Hinton, G. Deep learning. "
    "Nature 521, 436–444 (2015). doi:10.1038/nature14539."
)
SECOND = (
    "[2] Page, M. J. et al. The PRISMA 2020 statement: an updated guideline "
    "for reporting systematic reviews. BMJ 2021;372:n71. doi:10.1136/bmj.n71."
)
FIRST_FIELDS = (["LeCun, Y.", "Bengio, Y.", "Hinton, G."], "Deep learning", 2015, "10.1038/nature14539")
SECOND_FIELDS = (
    ["Page, M. J.", "et al"],
    "The PRISMA 2020 statement: an updated guideline for reporting systematic reviews",
    2021, "10.1136/bmj.n71",
)


def _fields(reference):
    return reference["authors"], reference["title"], reference["year"], reference["doi"]


def _assert_source(reference, source):
    provenance = reference["extraction_provenance"]
    assert provenance["parser"] == "regex"
    assert provenance["entry_number"] == reference["entry_number"]
    assert provenance["source_text"] == reference["raw_text"] == source


def test_offline_docx_extracts_the_full_byline_and_title(tmp_path, monkeypatch):
    def refuse_connection(*args, **kwargs):
        raise AssertionError("extraction must not open a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse_connection)
    paragraphs = [
        "Synthetic citation smoke", "The first [1] and second [2] sources.",
        "References", FIRST, SECOND,
    ]
    path = tmp_path / "synthetic.docx"
    with ZipFile(path, "w") as archive:
        body = "".join(f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs)
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>",
        )

    checker = ProgressRefChecker(use_llm=False, cache_dir=str(tmp_path))
    references = asyncio.run(checker._extract_references(extract_docx_text(path)))

    assert [reference["entry_number"] for reference in references] == [1, 2]
    assert [_fields(reference) for reference in references] == [FIRST_FIELDS, SECOND_FIELDS]
    for reference, source in zip(references, (FIRST, SECOND)):
        _assert_source(reference, source)


@pytest.mark.parametrize("path", ["cli", "web", "bulk"])
def test_every_execution_path_reads_the_same_byline(path):
    checker = _make_cli_checker(None) if path == "web" else ArxivReferenceChecker(llm_config={"disabled": True})
    bibliography = "\n".join((FIRST, SECOND))

    if path == "bulk":
        references = parse_references_bulk(checker, bibliography, Mock())
    else:
        references = checker.parse_references(bibliography)

    assert [_fields(reference) for reference in references] == [FIRST_FIELDS, SECOND_FIELDS]


@pytest.mark.parametrize(("citation", "authors", "title", "year"), [
    # One to four authors, joined by ',', ';', 'and', 'und' or '&'.
    ("Ahrens, J. Packing small boxes. Journal of Tests 4, 10–19 (2022).",
     ["Ahrens, J."], "Packing small boxes", 2022),
    ("Ahrens, J. and Keller, M. Packing small boxes. Journal of Tests 4, 10–19 (2022).",
     ["Ahrens, J.", "Keller, M."], "Packing small boxes", 2022),
    ("Ahrens, J., Keller, M. und Ortiz, P. Kleine Kisten packen. Zeitschrift für Tests 4, 10–19 (2022).",
     ["Ahrens, J.", "Keller, M.", "Ortiz, P."], "Kleine Kisten packen", 2022),
    ("Ahrens, J., Keller, M., Ortiz, P., & Ng, A. Packing small boxes. Journal of Tests 4, 10–19 (2022).",
     ["Ahrens, J.", "Keller, M.", "Ortiz, P.", "Ng, A."], "Packing small boxes", 2022),
    ("Ng, A.; Roy, B. C.; Ortiz, J. Spring migration. Test Press. 2020.",
     ["Ng, A.", "Roy, B. C.", "Ortiz, J."], "Spring migration", 2020),
    # Initials: spaced, compact, hyphenated, or printed without full stops.
    ("Ahrens, J. Q., and Keller, M.-L. Packing small boxes. Test Press. (2022).",
     ["Ahrens, J. Q.", "Keller, M.-L."], "Packing small boxes", 2022),
    ("Santos, A.B. Mapping riverbeds. River Studies 21 (2019).",
     ["Santos, A. B."], "Mapping riverbeds", 2019),
    ("Ahrens, J, Keller, M, and Ortiz, P. Packing small boxes. Journal of Tests 4, 10–19 (2022).",
     ["Ahrens, J", "Keller, M", "Ortiz, P"], "Packing small boxes", 2022),
    ("Ahrens, JQ, Keller, ML and Ortiz, PM (2022) Packing small boxes. Journal of Tests 4, 10–19.",
     ["Ahrens, JQ", "Keller, ML", "Ortiz, PM"], "Packing small boxes", 2022),
    # Surname particles, apostrophes and non-ASCII letters.
    ("de la Cruz, A., O’Neill, C.-M., & Ünal, D. Surveying island soils. Test Press. 2022.",
     ["de la Cruz, A.", "O’Neill, C.-M.", "Ünal, D."], "Surveying island soils", 2022),
    # '?' belongs to the title; an abbreviation does not end it.
    ("Ng, A., and Roy, B. C. Is spring early? Test Press. 2020.",
     ["Ng, A.", "Roy, B. C."], "Is spring early?", 2020),
    ("Ng, A., and Roy, B. C. Geese vs. cranes in St. Ives. Test Press. 2020.",
     ["Ng, A.", "Roy, B. C."], "Geese vs. cranes in St. Ives", 2020),
    # A date (APA, author-date) or a colon (Springer) between byline and title.
    ("Ahrens, J. Q., & Keller, M.-L. (2022). Packing small boxes. Journal of Tests, 4(2), 10–19.",
     ["Ahrens, J. Q.", "Keller, M.-L."], "Packing small boxes", 2022),
    ("Ahrens, J. Q. (2022, March 5). Packing small boxes. Test Gazette.",
     ["Ahrens, J. Q."], "Packing small boxes", 2022),
    ("Ahrens, J. Q., and Keller, M.-L. 2022. Packing small boxes. Journal of Tests 4: 10–19.",
     ["Ahrens, J. Q.", "Keller, M.-L."], "Packing small boxes", 2022),
    ("Ahrens, J.Q., Keller, M.-L.: Packing small boxes. Test Press. (2022).",
     ["Ahrens, J. Q.", "Keller, M.-L."], "Packing small boxes", 2022),
])
def test_extracts_inverted_bylines_of_established_styles(citation, authors, title, year):
    source = f"[8] {citation}"

    reference, = _make_cli_checker(None).parse_references(source)

    assert (reference["authors"], reference["title"], reference["year"]) == (authors, title, year)
    _assert_source(reference, source)


@pytest.mark.parametrize(("citation", "authors", "title"), [
    ("Y. LeCun, Y. Bengio, and G. Hinton, “Deep learning,” Nature, vol. 521, no. 7553, pp. 436–444, 2015.",
     ["Y. LeCun", "Y. Bengio", "G. Hinton"], "Deep learning"),
    ("Yann LeCun, Yoshua Bengio, and Geoffrey Hinton. Deep learning. Nature, 521(7553):436–444, 2015.",
     ["Yann LeCun", "Yoshua Bengio", "Geoffrey Hinton"], "Deep learning"),
    ("S. M. Sze and K. K. Ng,Physics of Suhejipjoncov Dokajed. Wiley, 2007.",
     ["S. M. Sze", "K. K. Ng"], "Physics of Suhejipjoncov Dokajed"),
    ("A. Author, Methods for observations, 2024. https://example.org/stable",
     ["A. Author"], "Methods for observations"),
    ("Research and Development Council. Synthetic measurements specification. 2022.",
     ["Research and Development Council"], "Synthetic measurements specification"),
    ("Li (2021), Ice.", ["Li"], "Ice"),
    ("Author A, B. C. Smith, D.E.F.Gong.Title With Complex Formatting. 2024.",
     ["Author A", "B. C. Smith", "D. E. F. Gong"], "Title With Complex Formatting"),
])
def test_other_byline_styles_keep_their_parser(citation, authors, title):
    source = f"[8] {citation}"

    assert parse_inverted_byline_citation(source) == CitationParts()
    reference, = _make_cli_checker(None).parse_references(source)

    assert (reference["authors"], reference["title"]) == (authors, title)
    _assert_source(reference, source)


@pytest.mark.parametrize("citation", [
    # Only the first name is inverted.
    "LeCun, Y., Y. Bengio, and G. Hinton. Deep learning. Nature 521 (2015).",
    # Given names, a suffix or a title after the separator are not 'Surname, I.' units.
    "Ahrens, Jo, and Keller, Mia. Packing small boxes. Test Press. (2022).",
    "Ahrens, J. Q., Jr. Packing small boxes. Test Press. (2022).",
    "Ahrens, J. Q., Packing small boxes. Test Press. (2022).",
    "Ahrens, J. Q. and others. Packing small boxes. Test Press. (2022).",
    # Prose, a single letter as surname, or a byline that never ends.
    "ahrens, j. q. packing small boxes. Test Press. (2022).",
    "Author A, B. C. Packing small boxes. Test Press. (2022).",
    "Ahrens, J Packing small boxes. Test Press. (2022).",
    # A place after an organisation is not a pair of undotted initials.
    "Example Research, UK. Packing small boxes. Test Press. (2022).",
    # No title, or a quoted one that belongs to the quotation parser.
    "Ahrens, J. Q. 2022.",
    "Ahrens, J. Q. “Packing small boxes.” Test Press. (2022).",
])
def test_bylines_outside_the_grammar_stay_unresolved(citation):
    assert parse_inverted_byline_citation(f"[8] {citation}") == CitationParts()


@pytest.mark.parametrize(("source", "authors", "title"), [
    (FIRST, "LeCun, Y., Bengio, Y., and Hinton, G.", "Deep learning"),
    (SECOND, "Page, M. J. et al.", SECOND_FIELDS[1]),
    ("[8] Ahrens, J. Q., & Keller, M.-L. (2022). Packing\nsmall boxes. Journal of Tests, 4(2), 10–19.",
     "Ahrens, J. Q., & Keller, M.-L.", "Packing\nsmall boxes"),
    ("Ahrens, J, Keller, M, and Ortiz, P. Is spring early? Test Press. 2020.",
     "Ahrens, J, Keller, M, and Ortiz, P.", "Is spring early?"),
])
def test_field_boundaries_are_slices_of_the_printed_entry(source, authors, title):
    parts = parse_inverted_byline_citation(source)

    assert (parts.authors.text, parts.title.text) == (authors, title)
    for part in (parts.authors, parts.title, parts.publication_tail):
        assert source[part.start:part.end] == part.text
    assert source[parts.title.end:] == parts.publication_tail.text


def test_a_historical_date_before_the_title_is_the_year():
    parts = parse_inverted_byline_citation(
        "van der Berg, J. D. (1873). On the density of small boxes. Leiden Test Press."
    )

    assert (parts.author_names, parts.title.text, parts.year) == (
        ("van der Berg, J. D.",), "On the density of small boxes", 1873,
    )


def test_numbered_entries_keep_a_dotted_doi_suffix_and_the_year_before_a_volume():
    source = "[8] M. J. Page et al., “The PRISMA 2020 statement,” BMJ 2021;372:n71. doi:10.1136/bmj.n71."

    reference, = _make_cli_checker(None).parse_references(source)

    assert (reference["year"], reference["doi"]) == (2021, "10.1136/bmj.n71")
