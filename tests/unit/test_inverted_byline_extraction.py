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
from refchecker.utils.biblatex_parser import parse_biblatex_entry_content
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


@pytest.mark.parametrize(("printed", "doi"), [
    # Text glued to the full stop behind the DOI.
    ("doi:10.1000/abc.In: Proc. Tests.", "10.1000/abc"),
    ("doi:10.1000/abc.Available at https://example.org/a", "10.1000/abc"),
    ("doi:10.1000/abc.PMID: 123", "10.1000/abc"),
    ("doi:10.1000/abc.https://example.org/a", "10.1000/abc"),
    # Punctuation of the citation around it.
    ("(doi:10.1101/2021.10.04.463034).", "10.1101/2021.10.04.463034"),
    ("doi:10.1101/2021.10.04.463034, 2021.", "10.1101/2021.10.04.463034"),
    # Full stops, capitals and brackets that belong to the suffix.
    ("doi:10.1016/j.cell.2020.01.001.", "10.1016/j.cell.2020.01.001"),
    ("doi:10.1136/bmj.n71.", "10.1136/bmj.n71"),
    ("doi:10.1002/(SICI)1097-0258(19980815)17:15.CO;2-X.", "10.1002/(SICI)1097-0258(19980815)17:15.CO;2-X"),
    ("doi:10.1016/0370-2693(91)90001(a).", "10.1016/0370-2693(91)90001(a)"),
    ("doi:10.1145/3292500.\n3330701.", "10.1145/3292500.3330701"),
    # A capitalised segment, unless prose goes on behind it.
    ("doi:10.4230/OASIcs.Tokenomics.2019.1.", "10.4230/OASIcs.Tokenomics.2019.1"),
    ("doi:10.1594/PANGAEA.Supplement.Data.", "10.1594/PANGAEA.Supplement.Data"),
    ("(doi:10.1234/Data.Set).", "10.1234/Data.Set"),
    ("doi:10.1234/Data.Set. PMID: 123.", "10.1234/Data.Set"),
    ("doi:10.1234/Data.Set, 2021.", "10.1234/Data.Set"),
    ("doi:10.1000/abc.Springer, Berlin.", "10.1000/abc"),
    ("doi:10.1000/abc.Proceedings of the Box Conference.", "10.1000/abc"),
    ("doi:10.1000/abc.arXiv:2001.01234.", "10.1000/abc"),
    ("doi:10.1000/abc.URL https://example.org/a", "10.1000/abc"),
    ("doi:10.1016/S0140-6736(20)30183-5.", "10.1016/S0140-6736(20)30183-5"),
    ("doi:10.1002/(SICI)1097-4636(199823)43:4<402::AID-JBM6>3.0.CO;2-S.",
     "10.1002/(SICI)1097-4636(199823)43:4<402::AID-JBM6>3.0.CO;2-S"),
])
def test_a_doi_ends_before_the_text_and_punctuation_of_the_citation(printed, doi):
    entry = parse_biblatex_entry_content("8", f"A. Author and B. Writer, “Packing small boxes,” J. Tests, 2021, {printed}")

    assert entry["doi"] == doi


INNER_PUNCTUATION_TITLES = [
    "What is AI? A survey",
    "Attention! A new model",
    "The U.S. economy in crisis",
    "U.S. policy on climate",
    "Effects of E. coli on cells",
    "The work of J. S. Bach in Leipzig",
    "Part 1. Foundations of logic",
    "Python 3. A tutorial",
    "Trust in AI. A meta-analysis",
    "Boxes, etc. in storage",
    "Approx. inference for all",
    "Smith et al. revisited",
    "No. 5 in context",
    "What next? Lessons from 2020",
    "The work of J. S. Bach",
]


@pytest.mark.parametrize("title", INNER_PUNCTUATION_TITLES)
@pytest.mark.parametrize(("citation", "authors"), [
    ("Ahrens, J. {}. Journal of Tests 4, 10–19 (2022).", ["Ahrens, J."]),
    ("Ahrens, J., Keller, M., and Ortiz, P. {}. arXiv preprint arXiv:2001.01234, 2022.",
     ["Ahrens, J.", "Keller, M.", "Ortiz, P."]),
    ("Ahrens, J., & Keller, M. (2022). {}. Journal of Tests, 4(2), 10–19.", ["Ahrens, J.", "Keller, M."]),
    ("Ahrens, J. and Keller, M. {}. J. Test. Res. 4, 10–19 (2022).", ["Ahrens, J.", "Keller, M."]),
])
def test_punctuation_inside_a_title_does_not_end_it(citation, authors, title):
    source = f"[8] {citation.format(title)}"

    reference, = _make_cli_checker(None).parse_references(source)

    assert (reference["authors"], reference["title"], reference["year"]) == (authors, title, 2022)
    _assert_source(reference, source)


@pytest.mark.parametrize("publication", [
    "Nature 521, 436–444 (2022).",
    "Nat. Commun. 4, 10–19 (2022).",
    "J. Phys. A: Math. Theor. 4, 10–19 (2022).",
    "IEEE Trans. Pattern Anal. Mach. Intell. 42, 10–19 (2022).",
    "npj Digit. Med. 3, 1 (2022).",
    "eLife 9, e123 (2022).",
    "Cell. 2022 Jan 5;180(1):1-9.",
    "In: Doe, K. (ed.) Tests, pp. 1–9. Springer, Berlin (2022).",
    "New York, NY: Springer, 2022.",
    "Springer. New York. 2022.",
    "U.S. Geological Survey, 2022.",
    "Journal of Tests. Advance online publication. https://doi.org/10.1000/abc.2022",
    "bioRxiv (2022). doi:10.1101/2022.01.01.123456.",
    "https://example.org/report (2022).",
    "Proceedings of the Joint Conference on small boxes, I, 593-606. San Diego: Test Press.",
    "Proceedings of the 22nd Symposium on Boxes. New York: Test Press.",
    "Box Letters, 593–606. San Diego: Test Press.",
])
@pytest.mark.parametrize("title", ["Packing small boxes", "What is AI? A survey", "The U.S. economy in crisis"])
def test_the_title_ends_where_the_publication_details_begin(title, publication):
    parts = parse_inverted_byline_citation(f"[8] Ahrens, J., and Keller, M. {title}. {publication}")

    assert (parts.title.text, parts.publication_tail.text) == (title, f". {publication}")


@pytest.mark.parametrize(("citation", "title"), [
    ("Ahrens, J. J. S. Bach and his time. Journal of Tests 4, 10–19 (2022).", "J. S. Bach and his time"),
    ("Ahrens, J., Keller, M., and Ortiz, P. J. S. Bach and his time. Journal of Tests 4, 10–19 (2022).",
     "J. S. Bach and his time"),
    ("Ahrens, J., & Keller, M. (2022). J. S. Bach and his time. Journal of Tests, 4(2), 10–19.",
     "J. S. Bach and his time"),
    # The same shape with the third initial of an author.
    ("Ortiz, P. J. S. Deep learning. arXiv preprint arXiv:2001.01234, 2022.", "Deep learning"),
    ("Ortiz, P. J. S. Learning in networks. arXiv preprint arXiv:2001.01234, 2022.", "Learning in networks"),
])
def test_initials_between_byline_and_title_cost_no_title(citation, title):
    reference, = _make_cli_checker(None).parse_references(f"[8] {citation}")

    assert reference["title"] == title


@pytest.mark.parametrize("citation", [
    "Ahrens, J. {}. Journal of Tests 4, 10–19 (2022).",
    "Ahrens, J., Keller, M., and Ortiz, P. {}. Journal of Tests 4, 10–19 (2022).",
])
@pytest.mark.parametrize("parse", ["parse_references", "_parse_references_regex"])
def test_unclear_initials_read_the_same_alone_and_in_a_list(citation, parse):
    titles = [f"Packing small boxes, part {number}" for number in range(1, 9)] + ["J. S. Bach and his time"]
    entries = [f"[{number}] {citation.format(title)}" for number, title in enumerate(titles, 1)]
    read = getattr(_make_cli_checker(None), parse)

    listed = read("\n".join(entries))
    alone, = read(entries[-1])

    assert [reference["title"] for reference in listed] == titles
    assert (listed[-1]["authors"], listed[-1]["title"]) == (alone["authors"], alone["title"])


def test_a_third_initial_stays_unresolved_only_where_it_may_name_a_person_in_the_title():
    person = "[8] Ahrens, J. J. S. Bach and his time. Nature 521, 436–444 (2022)."
    author = "[8] Ortiz, P. J. S. Deep learning. Nature 521, 436–444 (2022)."
    coauthors = "[8] Ahrens, J. Q., and Ortiz, P. J. S. Learning in networks. Nature 521, 436–444 (2022)."

    assert parse_inverted_byline_citation(person) == CitationParts()
    assert parse_inverted_byline_citation(author).author_names == ("Ortiz, P. J. S.",)
    assert parse_inverted_byline_citation(coauthors).author_names == ("Ahrens, J. Q.", "Ortiz, P. J. S.")


@pytest.mark.parametrize("citation", [
    "Ahrens, J. No. 5 in context. Journal of Tests 4, 10–19 (2022).",
    "Smith, J. Jr. Packing small boxes. Test Press, 2020.",
    "Ahrens, J., & Keller, M. (2022). J. S. Bach and his time. Journal of Tests, 4(2), 10–19.",
    # A title of two letters fails the row check however it is bounded.
    "Ahrens, J. It. Test Press, 2020.",
])
def test_a_short_title_fragment_does_not_drop_the_entry(citation):
    others = [
        f"[{number}] A. Author and B. Writer, “Packing small boxes, part {number},” J. Tests, vol. 4, pp. 1–9, 2022."
        for number in range(1, 5)
    ]
    checker = _make_cli_checker(None)

    alone = checker.parse_references(f"[5] {citation}")
    listed = checker.parse_references("\n".join([*others, f"[5] {citation}"]))

    assert [reference["entry_number"] for reference in alone] == [5]
    assert [reference["entry_number"] for reference in listed] == [1, 2, 3, 4, 5]


NEIGHBOURS = [
    "LeCun, Y., Bengio, Y., and Hinton, G. Deep learning. Nature, 521(7553):436–444, 2015.",
    "Breiman, L. Random forests. Machine learning, 45(1):5–32, 2001.",
    "Hochreiter, S. and Schmidhuber, J. Long short-term memory. Neural computation, 9(8):1735–1780, 1997.",
    "Rumelhart, D. E., Hinton, G. E., and Williams, R. J. Learning representations by back-propagating errors. "
    "Nature, 323:533–536, 1986.",
]


def _parse_behind_neighbours(citation, parse="parse_references"):
    entries = [f"[{number}] {entry}" for number, entry in enumerate([*NEIGHBOURS, citation], 1)]
    references = getattr(_make_cli_checker(None), parse)("\n".join(entries))
    assert [reference["entry_number"] for reference in references] == [1, 2, 3, 4, 5]
    for reference, source in zip(references, entries):
        _assert_source(reference, source)
    return references


@pytest.mark.parametrize("parse", ["parse_references", "_parse_references_regex"])
@pytest.mark.parametrize(("citation", "title"), [
    ("OpenAI. GPT-4 technical report. arXiv preprint arXiv:2303.08774, 2023.", "GPT-4 technical report"),
    ("Ashish Vaswani and Noam Shazeer. Attention is all you need. "
     "In Advances in Neural Information Processing Systems, 2017.", "Attention is all you need"),
    ("Smith, J., Jr. Packing small boxes. Nature, 529:484, 2016.", "Packing small boxes"),
    # The generic parser bounds these titles badly, but it keeps the entries.
    ("Russell, S. and Norvig, P. Artificial Intelligence: A Modern Approach, 3rd ed. Prentice Hall, 2010.", None),
    ("Page MJ, McKenzie JE. The PRISMA statement. BMJ. 2021;372:n71.", None),
    ("Sutton, Richard S. and Barto, Andrew G. Reinforcement learning: An introduction. MIT press, 2018.", None),
])
def test_inverted_neighbours_leave_other_styles_to_the_generic_parser(citation, title, parse):
    *neighbours, reference = _parse_behind_neighbours(citation, parse)

    assert [neighbour["title"] for neighbour in neighbours] == [
        "Deep learning", "Random forests", "Long short-term memory",
        "Learning representations by back-propagating errors",
    ]
    assert neighbours[0]["volume"] == "521"
    if title:
        assert reference["title"] == title


def test_a_short_springer_entry_is_kept_alone_and_beside_other_styles():
    source = "Haddad, A.: Tidal power. Ecological Applications 16(11), 639–645 (2000)"

    alone, = _make_cli_checker(None).parse_references(f"[1] {source}")
    listed = _make_cli_checker(None).parse_references(
        f"[1] {source}\n[2] OpenAI. GPT-4 technical report. arXiv preprint arXiv:2303.08774, 2023.")

    assert [(reference["authors"], reference["title"], reference["year"]) for reference in (alone, *listed)] == [
        (["Haddad, A."], "Tidal power", 2000), (["Haddad, A."], "Tidal power", 2000),
        (["OpenAI"], "GPT-4 technical report", 2023),
    ]


def test_a_list_the_numbered_parser_could_read_before_keeps_that_reading():
    entries = [
        f"[{number}] K. Meyer and R. T. Silva, “Mapping rivers, part {number},” J. Boxes, vol. 4, pp. 1–9, 2016."
        for number in range(1, 6)
    ]
    entries.append(f"[6] {NEIGHBOURS[0]}")

    references = _make_cli_checker(None).parse_references("\n".join(entries))

    assert [reference["title"] for reference in references] == [
        *(f"Mapping rivers, part {number}" for number in range(1, 6)), "Deep learning",
    ]
    assert {reference["volume"] for reference in references} == {"4", "521"}


@pytest.mark.parametrize(("citation", "title"), [
    ("Novak, P. Llama 2: Open foundation and fine-tuned chat models. "
     "In International conference on machine learning, pp. 1050–1059. PMLR, 2016.",
     "Llama 2: Open foundation and fine-tuned chat models"),
    ("Novak, P. The 2008 crisis. Cambridge University Press, Cambridge, 2016.", "The 2008 crisis"),
])
def test_an_organisation_word_behind_the_byline_does_not_extend_it(citation, title):
    entry = parse_biblatex_entry_content("1", citation)
    alone, = _make_cli_checker(None).parse_references(f"[1] {citation}")
    listed = _parse_behind_neighbours(citation)[-1]

    assert entry["title"] == title
    for reference in (entry, alone, listed):
        assert (reference["authors"], reference["year"]) == (["Novak, P."], 2016)


@pytest.mark.parametrize("citation", [
    "A. K. Björk and S. O'Brien, “Do bees count? (Probably),” Ecological Applications, vol. 89, no. 9, pp. 662–671, 2004.",
    "Iyer, Ana. “Ice cores. New dates from Greenland.” Cities 49, no. 10 (2004): 883–896.",
])
def test_a_quoted_title_keeps_its_bounds_behind_inverted_neighbours(citation):
    reference = _parse_behind_neighbours(citation)[-1]

    assert (reference["title"].rstrip("."), reference["year"]) == (citation.split("“")[1].split("”")[0].rstrip(",."), 2004)


@pytest.mark.parametrize(("book_year", "article"), [
    ("1971.", "Searle, J. R. 1980. “Minds, brains, and programs.” Behavioral and Brain Sciences 3(3): 417–424. "
              "https://doi.org/10.1017/S0140525X00005756."),
    ("(1971)", "Searle, J.R. (1980) “Minds, brains, and programs”, Behavioral and Brain Sciences, 3(3), pp. 417–424. "
               "doi: 10.1017/S0140525X00005756."),
])
def test_a_year_before_a_quoted_title_does_not_drop_the_entry(book_year, article):
    book = f"Rawls, J. {book_year} A theory of justice. Cambridge, MA: Harvard University Press."

    references = _make_cli_checker(None).parse_references(f"[1] {book}\n[2] {article}")

    assert [(reference["entry_number"], reference["year"]) for reference in references] == [(1, 1971), (2, 1980)]


def test_an_unquoted_book_reading_does_not_replace_the_generic_one():
    citation = ("Pieter Fitzgerald and Diego R. de Souza. The university press and its readers. "
                "In International Conference on Water Systems, pages 608–630, 1988.")
    generic, = _make_cli_checker(None)._parse_generic_references(f"[5] {citation}")

    reference = _parse_behind_neighbours(citation)[-1]

    assert (reference["authors"], reference["title"]) == (generic["authors"], generic["title"])


@pytest.mark.parametrize("publication", [
    "In ICWS 2019, pages 4–28.",
    "In Proceedings of the 2019 Conference on Tides, pages 4–28.",
    "Journal of Tides 64, no. 7 (2019): 4–28.",
    "Tides. 2019 Mar 3;64(7):4-28.",
    "Tides 2019;64:4-28. doi:10.1101/2021.10.04.463034.",
    "Tides, vol. 2016, pp. 1–9, 2019.",
    "Tides 64, 1998-2010 (2019).",
])
def test_the_year_is_found_beside_volume_and_pages(publication):
    reference, = _make_cli_checker(None).parse_references(f"[1] Moreau, H. Tidal power in small bays. {publication}")

    assert (reference["title"], reference["year"]) == ("Tidal power in small bays", 2019)


@pytest.mark.parametrize("publication", [
    "Tides, 2016(3):4–28.", "Tides, vol. 2016, pp. 1–9.", "Tides 64, pp. 1998–2010.",
    "Tides, 64:4–28. doi:10.1101/2021.10.04.463034.",
])
def test_a_volume_page_or_identifier_is_not_the_year(publication):
    assert parse_biblatex_entry_content("1", f"Moreau, H. Tidal power in small bays. {publication}")["year"] is None


@pytest.mark.parametrize(("citation", "year"), [
    ("Meyer, K. Packing small boxes. Journal of Boxes. doi:10.1038/nature14539.", None),
    ("Meyer, K. Packing small boxes. Journal of Boxes. https://doi.org/10.1038/nature14539.", None),
    ("Meyer, K. Packing small boxes. Journal of Boxes. doi:10.1101/2021.10.04.463034.", None),
    ("Meyer, K. Packing small boxes. Journal of Boxes. https://example.org/2019/boxes", None),
    ("Meyer, K. Packing small boxes. Journal of Boxes. www.example.org/2019/boxes", None),
    ("Meyer, K. Packing small boxes. Journal of Boxes. arXiv:2001.01234.", None),
    # A date printed apart from the identifier counts, wherever it stands.
    ("Meyer, K. Packing small boxes. Journal of Boxes. doi:10.1038/nature14539. 2016.", 2016),
    ("Meyer, K. Packing small boxes. Journal of Boxes, 2016. https://example.org/2019/boxes", 2016),
    ("Meyer, K. Packing small boxes. Journal of Boxes. https://example.org/boxes (2016).", 2016),
    ("Meyer, K. Packing small boxes. Journal of Boxes. https://example.org/boxes(2016).", 2016),
    ("Klaus Meyer*Rita Silva#Packing small boxes#https://example.org/boxes#2016#", 2016),
])
def test_the_digits_of_an_identifier_are_not_the_year(citation, year):
    assert parse_biblatex_entry_content("1", citation)["year"] == year


@pytest.mark.parametrize(("citation", "title", "year"), [
    ("Tanaka, H. Do LLMs reason? (Not yet). Journal of Boxes, 12(3):100–110, 2016.", "Do LLMs reason? (Not yet)", 2016),
    ("Tanaka, H. Do LLMs reason? (Not yet). 2016.", "Do LLMs reason? (Not yet)", 2016),
    ("Orwell, G. 1984. In Penguin Classics, 2003.", "1984", 2003),
    ("Novak, P. Attention is not explanation. Or is it? 2016.", "Attention is not explanation. Or is it?", 2016),
    ("Novak, P. Attention is not explanation. Or is it? Journal of Boxes, 12(3):100–110, 2016.",
     "Attention is not explanation. Or is it?", 2016),
    # A date behind the byline stays the date, also where the venue prints another one.
    ("Novak, P. 2016. Packing small boxes. In Proceedings of the Box Conference, 2017.", "Packing small boxes", 2016),
    ("Novak, P. 2016. Packing small boxes. Test Press.", "Packing small boxes", 2016),
    ("Novak, P. 2016. Small boxes in 2008.", "Small boxes in 2008", 2016),
])
def test_a_title_keeps_its_last_sentence_and_its_digits(citation, title, year):
    reference, = _make_cli_checker(None).parse_references(f"[1] {citation}")

    assert (reference["title"], reference["year"]) == (title, year)
