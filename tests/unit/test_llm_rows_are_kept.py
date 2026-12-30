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


@pytest.mark.parametrize("publisher", ["Beuth Verlag", "SAE International", "Springer", "Gesellschaft zur Förderung der Normung"])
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


def test_another_year_of_a_longer_title_is_no_duplicate(checker):
    rows = ["Ada Adler#Database Systems#Verlag#2010#", "Ada Adler#Database Systems: Advanced Topics#Verlag#2014#"]
    assert checker._deduplicate_references_with_segment_matching(rows) == rows


@pytest.mark.parametrize("copy", [
    "Gregor Muster#Tool", "Gregor Muster#Tool.NET. A Guide#Standorte: Tool.pdf#n.d.#https://example.org/tool/",
    "Gregor Muster#Tool.NET. A Guide#Standorte: Tool.pdf#n.d.#"])
def test_a_cut_or_extended_copy_is_still_merged(checker, copy):
    assert checker._deduplicate_references_with_segment_matching([FIRST, copy]) == [FIRST]


@pytest.mark.parametrize("date", ["n.d.", "o. J.", "o.J.", "2020"])
def test_two_rows_in_one_line_are_separated_after_the_date(date):
    first, second = f"David Muster*Peter Muster#MongoDB Basics#{date}#", f"DB-Engines#DB-Engines Ranking#{date}#https://example.org/ranking"
    assert _rows(f"{first} {second}") == [first, second]


@pytest.mark.parametrize("row", [
    "David Muster#MongoDB Basics#Apress#n.d.#https://example.org/Basics", "DB-Engines#Ranking#n.d.# https://example.org/ranking",
    "David Muster#MongoDB Basics n.d. Edition#Apress Verlag#2014#"])
def test_a_single_row_stays_whole(row):
    assert _rows(row) == [row]
