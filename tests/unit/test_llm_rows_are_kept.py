"""Rows that the LLM reads correctly are neither merged, dropped nor rearranged (QA B101)."""
import pytest

from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.llm.providers import OpenAIProvider


@pytest.fixture(scope="module")
def checker():
    return ArxivReferenceChecker()


def _rows(content):
    return OpenAIProvider._parse_llm_response(object.__new__(OpenAIProvider), content)


@pytest.mark.parametrize("title", [
    "Individuelle Förderung und Lernen in der Gemeinschaft", "Playing Pacman with Agents", "Springer im Schach",
    "Ein Verlag im Wandel"])
def test_people_stay_the_authors_of_a_title_that_contains_a_publisher_word(checker, title):
    [row] = checker._process_llm_extracted_references(
        [f"Berta Beispiel-Kopp*Sabine Muster*Meike Muster-Kiefer (Hg.)#{title}#Reihe#2014#https://example.org/a"])
    assert (row["authors"], row["title"]) == (["Berta Beispiel-Kopp", "Sabine Muster", "Meike Muster-Kiefer (Hg.)"], title)


@pytest.mark.parametrize("title", ["Förderung von Kindern", "Individuelle Förderung", "The Future of Scholarly Books", "The Printing Press", "Open Access Publishing"])
@pytest.mark.parametrize("author", ["Maximiliane Musterfrau-Beispiel", "Berta Beispiel and Sabine Muster"])
def test_a_single_author_field_stays_the_author(checker, author, title):
    [row] = checker._process_llm_extracted_references([f"{author}#{title}#Reihe#2014#"])
    assert row["title"] == title and "Beispiel" in " ".join(row["authors"])


@pytest.mark.parametrize("publisher", ["Beuth Verlag", "SAE International", "Springer", "Verlag C.H. Beck", "Springer, Cham", "The MIT Press",
                                       "Verlag an der Ruhr", "The Institute of Electrical and Electronics Engineers (IEEE)",
                                       "Springer Fachmedien Wiesbaden", "IEEE Standards Association", "Nomos Verlagsgesellschaft",
                                       "BSI Standards Limited", "Gesellschaft zur Förderung der Normung"])
def test_a_title_in_the_place_of_the_author_is_still_moved(checker, publisher):
    [row] = checker._process_llm_extracted_references([f"Road vehicles: functional safety in practice#{publisher}##2018#"])
    assert (row["authors"], row["title"]) == ([], "Road vehicles: functional safety in practice")


FIRST = "Gregor Muster#Tool.NET.#Standorte: Tool.pdf#n.d.#https://example.org/tool"


@pytest.mark.parametrize("second", [
    "Gregor Muster#Releases Tool.NET.#Standorte: Releases.pdf#n.d.#https://example.org/tool/releases?page=2",
    "Gregor Muster#Tool.NET. Second Volume#Standorte: Tool.pdf#n.d.#https://example.org/other",
])
def test_another_page_of_the_same_author_is_no_duplicate(checker, second):
    assert checker._deduplicate_references_with_segment_matching([FIRST, second]) == [FIRST, second]
    assert checker._deduplicate_references_with_segment_matching([second, FIRST]) == [second, FIRST]


@pytest.mark.parametrize("rows", [
    ["Ada Adler#Database Systems#Verlag#2010#", "Ada Adler#Database Systems: Advanced Topics#Verlag#2014#"],
    ["Amt#Jahresbericht#Amt#2019#https://example.org/2019", "Amt#Jahresbericht#Amt#2020#https://example.org/2020"],
    ["Otto Muster#Analysis I#Verlag#2016#", "Otto Muster#Analysis II#Verlag#2016#"],
    ["Amt#Data Report#Amt#2019a#", "Amt#Data Report on Water#Amt#2019b#"],
])
def test_another_work_of_the_same_author_is_no_duplicate(checker, rows):
    assert checker._deduplicate_references_with_segment_matching(rows) == rows


@pytest.mark.parametrize("copy", [
    "Gregor Muster#Tool", "Gregor Muster#Tool.NET. A Guide#Standorte: Tool.pdf#n.d.#https://example.org/tool/",
    "Gregor Muster#Tool.NET. A Guide#Standorte: Tool.pdf#n.d.#"])
def test_a_cut_or_extended_copy_is_still_merged(checker, copy):
    assert checker._deduplicate_references_with_segment_matching([FIRST, copy]) == [FIRST]


@pytest.mark.parametrize("first, second", [
    ("https://doi.org/10.1000/x.1", "http://dx.doi.org/10.1000/X.1."), ("https://arxiv.org/abs/2401.00001", "https://arxiv.org/pdf/2401.00001v2.pdf"),
    ("https://arxiv.org/abs/solv-int/9901001", "https://arxiv.org/pdf/solv-int/9901001.pdf")])
def test_another_spelling_of_the_link_is_still_merged(checker, first, second):
    rows = [f"Ada Adler#Widgets#Journal#2019#{first}", f"Ada Adler#Widgets: A Study#Journal#2019#{second}"]
    assert checker._deduplicate_references_with_segment_matching(rows) == rows[:1]


@pytest.mark.parametrize("date", ["n.d.", "o. J.", "o.J.", "2020"])
def test_two_rows_in_one_line_are_separated_after_the_date(date):
    first, second = f"David Muster*Peter Muster#MongoDB Basics#{date}#", f"DB-Engines#DB-Engines Ranking#{date}#https://example.org/ranking"
    assert _rows(f"{first} {second}") == [first, second]


def test_short_rows_and_names_with_an_umlaut_are_separated():
    rows = ["Org#Seite Eins#n.d.#", "Österreichische Post#Seite Zwei#n.d.#https://example.org/b"]
    assert _rows(" ".join(rows)) == rows


@pytest.mark.parametrize("date", ["n.d.", "2020"])
def test_two_rows_in_one_line_are_separated_before_several_authors(date):
    first, second = f"Ada Muster#Titel Eins#Verlag#{date}#", "Berta Beispiel*Carl Doe#Titel Zwei#Verlag#2020#"
    assert _rows(f"{first} {second}") == [first, second]


@pytest.mark.parametrize("row", [
    "Ada Muster#Titel Eins#n.d.# Example Site#https://example.org/a",
    "David Muster#MongoDB Basics#Apress#n.d.#https://example.org/Basics", "DB-Engines#Ranking#n.d.# https://example.org/ranking",
    "David Muster#MongoDB Basics n.d. Edition#Apress Verlag#2014#"])
def test_a_single_row_stays_whole(row):
    assert _rows(row) == [row]


@pytest.mark.parametrize("content", [
    "#Road safety report for the region##2019#\nB. Beispiel#Second title about languages#Journal of Tests#2020#",
    "A. Muster#First title about roads#Journal#2019# B. Beispiel#Second title about languages###"])
def test_a_row_with_empty_fields_does_not_swallow_the_next_one(content):
    assert len(_rows(content)) == 2


def test_a_short_row_without_author_is_kept():
    rows = ["#Wiley II#Springer, Cham#n.d.#", "Example Org#Second title#Nature#2020#"]
    assert _rows("\n".join(rows)) == rows


def test_a_website_named_after_its_owner_stays_one_row():
    row = "Example Org#First page of the site#n.d.# Example Org Website#n.d.#https://example.org/a"
    assert _rows(row) == [row]
