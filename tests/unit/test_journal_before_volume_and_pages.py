"""'Nature 521, 436–444 (2015)' names its journal without a provider (B46).

Only a journal name written out in full is read. An abbreviation can differ from
the deposited name, and a correct citation must not earn a venue warning by that.
"""

from unittest.mock import Mock

import pytest

from backend.refchecker_wrapper import _make_cli_checker
from refchecker.core.bulk_pipeline import parse_references_bulk
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.text_utils import are_venues_substantially_different
from refchecker.utils.venue_abbreviations import matches_cited_venue

BYLINE = "Ahrens, J., Keller, M. & Ortiz, P. "


def _read(citation):
    reference, = _make_cli_checker(None).parse_references(f"[1] {citation}")
    return reference


@pytest.mark.parametrize("path", ["cli", "web", "bulk"])
def test_every_path_reads_the_journal_in_a_list_of_mixed_styles(path):
    bibliography = "\n".join((
        "[1] " + BYLINE + "Packing small boxes. Nature 521, 436–444 (2015). doi:10.5555/boxes.1",
        "[2] Roy, B. C. et al. Spring migration. BMJ 2021;372:n71. doi:10.5555/birds.2",
        "[3] J. Ng, “Boxes at rest,” Journal of Tests, vol. 4, no. 2, pp. 10–19, 2022.",
    ))
    checker = _make_cli_checker(None) if path == "web" else ArxivReferenceChecker(llm_config={"disabled": True})
    references = (parse_references_bulk(checker, bibliography, Mock()) if path == "bulk"
                  else checker.parse_references(bibliography))
    assert [reference["journal"] for reference in references] == ["Nature", "BMJ 2021", "Journal of Tests"]
    assert (references[0]["title"], references[0]["year"]) == ("Packing small boxes", 2015)


@pytest.mark.parametrize(("tail", "journal", "deposited"), [
    ("Nature 521, 436–444 (2015).", "Nature", "Nature"),
    ("Science 12, 3-9 (2015).", "Science", "Science"),
    ("eLife 9, e54321 (2020).", "eLife", "eLife"),
    ("Nature Communications 12, 345 (2021). https://doi.org/10.5555/boxes.1", "Nature Communications", "Nature Communications"),
    ("The Lancet 385(9975), 1206–1214 (2015).", "The Lancet", "The Lancet"),
    ("PLoS ONE 10(3), e0120000 (2015).", "PLoS ONE", "PLOS ONE"),
    ("Journal of Neuroscience 12, 1–9 (2015).", "Journal of Neuroscience", "The Journal of Neuroscience"),
    ("Communications of the ACM 60, 84–90 (2017).", "Communications of the ACM", "Communications of the ACM"),
    ("Physical Review Letters 116, 061102 (2016).", "Physical Review Letters", "Physical Review Letters"),
])
def test_reads_a_written_out_journal_that_every_check_accepts(tail, journal, deposited):
    assert _read(BYLINE + "Packing small boxes. " + tail)["journal"] == journal
    assert matches_cited_venue(journal, [deposited])
    assert not are_venues_substantially_different(journal, deposited)


@pytest.mark.parametrize(("cited", "deposited"), [
    ("Journal of Banking and Finance", "Journal of Banking & Finance"),
    ("Journal of Banking & Finance", "Journal of Banking and Finance"),
    ("Journal of Economic Behavior and Organization", "Journal of Economic Behavior &amp; Organization"),
    ("Zeitschrift für Boden und Wasser", "Zeitschrift für Boden & Wasser"),
])
def test_a_written_out_and_names_the_same_journal(cited, deposited):
    assert matches_cited_venue(cited, [deposited])


@pytest.mark.parametrize(("cited", "deposited"), [
    ("Science and Engineering", "Science and Engineering Ethics"),
    ("Journal of Banking and Finance", "Journal of Banking"),
    ("Journal of Banking and Finance", "Journal of Finance"),
    ("Journal of Business and Economics", "Journal of Business Economics"),
    ("Journal of Marketing Management", "Journal of Marketing and Management"),
])
def test_a_written_out_and_does_not_join_other_journals(cited, deposited):
    assert not matches_cited_venue(cited, [deposited])


@pytest.mark.parametrize("citation", [
    "Ahrens, J. Is spring early? Nature 521, 436–444 (2015).",
    "Ahrens, J.: Packing small boxes. Nature 521(7), 436–444 (2015).",
    "J. Ahrens, “Packing small boxes,” Nature 521, 436–444 (2015).",
    "Ahrens, J. A conference on boxes revisited. Nature 521, 436–444 (2015).",
])
def test_reads_the_journal_after_other_title_endings(citation):
    assert _read(citation)["journal"] == "Nature"


@pytest.mark.parametrize("tail", [
    # Abbreviations and acronyms can differ from the deposited name.
    "Phys. Rev. Lett. 116, 061102 (2016).", "Proc. Natl Acad. Sci. USA 117, 123–130 (2020).",
    "Proc Natl Acad Sci USA 117, 123–130 (2020).", "Dtsch Arztebl Int 117, 123–130 (2020).",
    "PNAS 117, 123–130 (2020).", "Zeitschrift für Physik 12, 3–9 (1922).",
    # The end of the title or of an abbreviated name is not a journal.
    "A Review. Nature 521, 436–444 (2015).", "Revisited. Nature 521, 436–444 (2015).",
    # Book series, proceedings, reports and publishers.
    "Lecture Notes in Computer Science 1234, 56–78 (2010).", "Proceedings of Machine Learning Research 97, 1–10 (2019).",
    "Advances in Neural Information Processing Systems 30, 5998–6008 (2017).", "In Nature 521, 436–444 (2015).",
    "Technical Report 12, 3–9 (2015).", "Research Report 12, 3–9 (2015).", "US Patent 5,123,456 (1999).", "Science Press 12, 3–9 (2015).",
    "Part 12, 3–9 (2015).", "Preprint 12, 3–9 (2004).", "A review of Science 12, 3–9 (2015).",
    *(f"{word} 12, 34–56 (2015)." for word in (
        "Kapitel", "Teil", "Band", "Heft", "Vol", "Abstract", "Paper", "Session", "Springer", "Annals of Mathematics Studies",
        "Book", "Lecture", "Figure", "Table", "Tagungsband", "Science China",
        "Volume", "Issue", "Article", "Pages", "Seite", "Erratum", "Bulletin", "Elsevier")),
    # No complete, unambiguous volume, pages and year.
    "Nature 521 (2015).", "Nature (2015).", "Nature 521, 436–444 (in press).",
    "Nature 521, 436–444 (2015); correction 522, 12 (2015).",
])
def test_leaves_every_other_ending_without_a_journal(tail):
    assert not _read(BYLINE + "Packing small boxes. " + tail)["journal"]


@pytest.mark.parametrize(("title", "journal"), [
    ("Features of boxes packed in Wuhan, China", "The Lancet"),
    ("Boxes in the UK", "Nature"), ("Boxes in Leeds, UK", "The Lancet"),
    ("Packing small boxes, revisited", "Nature"), ("Packing small boxes, revisited", "Science"),
    ("Kisten packen, überarbeitet", "Journal of Neuroscience"), ("Box statistics, 2018", "Science"),
])
def test_a_title_can_end_with_a_word_after_a_comma(title, journal):
    reference = _read(f"{BYLINE}{title}. {journal} 26, 41–49 (2006).")
    assert (reference["title"], reference["journal"]) == (title, journal)


@pytest.mark.parametrize("citation", [
    BYLINE + "Packing small boxes, Hum. Nature 26, 41 (2006).",
    BYLINE + "Packing small boxes, Capital. Nature Socialism 26, 41 (2006).",
    BYLINE + "Packing small boxes, j. food science 26, 41 (2006).",
    BYLINE + "Packing small boxes, Mater. Science 26, 41 (2006).",
    BYLINE + "Packing small boxes, J. Food Science 26, 41 (2006).",
    BYLINE + "Packing small boxes, J. Nature Conservation 26, 41 (2006).",
    BYLINE + "Packing small boxes, Am. Economic Review 26, 41 (2006).",
    BYLINE + "Packing small boxes, Biochem. Journal 26, 41 (2006).",
    "J. Ahrens, Packing small boxes, J. Synth. Tests 26, 41 (2006).",
    "Ahrens, J. Packing small boxes, J. Tests 26, 41 (2006).",
    "Ahrens, J. Packing small boxes, Phys. Letters 26, 41 (2006).",
])
def test_the_last_word_of_an_abbreviated_name_after_a_comma_is_no_journal(citation):
    assert not _read(citation)["journal"]
