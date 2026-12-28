"""German theses call their bibliography Literaturverzeichnis, Quellenverzeichnis or simply Literatur."""

import time

import pytest

from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.german_bibliography import german_bibliography

ENTRIES = """[Bei21] Beispiel, Ada: Synthetische Zahnräder im Alltag. Musterstadt : Musterverlag, 2021. https://doi.org/10.5555/zahnrad.21
[Mus19] Muster, Bernd: Zuverlässige Hebel in Ruhe. In: Zeitschrift für Beispiele 4 (2019), S. 12–19
[Tes20] Tester, Carla: Dichtungen unter Druck. https://example.org/dichtung. Version:2020. – Zugriff: 04.11.2021
"""
BODY = "Diese Arbeit untersucht Zahnräder und Hebel. Die Literatur nennt viele Quellen dazu.\n" * 30


@pytest.fixture(scope="module")
def checker():
    return ArxivReferenceChecker(llm_config={"disabled": True})


def section(checker, heading, before=BODY, after=""):
    return checker.find_bibliography_section(f"{before}\n{heading}\n{ENTRIES}{after}")


@pytest.mark.parametrize("heading", [
    "Literaturverzeichnis", "LITERATURVERZEICHNIS", "7 Literaturverzeichnis", "7. Literaturverzeichnis", "VII. Literaturverzeichnis", "A Literaturverzeichnis",
    "Literatur", "Literatur:", "8 Literatur", "Quellenverzeichnis", "Quellen- und Literaturverzeichnis", "Literatur- und Quellenverzeichnis",
    "Literatur und Quellen", "Quellenangaben", "Literaturangaben", "Verwendete Literatur", "Verzeichnis der verwendeten Literatur", "Bibliografie", "Bibliographie", "Referenzen",
])
def test_german_headings_begin_the_bibliography(checker, heading):
    found = section(checker, heading)
    assert found.strip().startswith("[Bei21]") and "[Tes20]" in found


def test_the_table_of_contents_is_not_the_bibliography(checker):
    contents = "Inhaltsverzeichnis\n1 Einleitung 1\nAbbildungsverzeichnis 63\nLiteraturverzeichnis 65\n"
    assert section(checker, "Literaturverzeichnis", before=contents + BODY).strip().startswith("[Bei21]")
    split = "Inhaltsverzeichnis\nEinleitung\n1\nLiteraturverzeichnis\n65\nAnhang\n70\n"
    assert section(checker, "Literaturverzeichnis", before=split + BODY).strip().startswith("[Bei21]")


def test_a_chapter_about_the_literature_is_not_the_bibliography(checker):
    chapter = "2 Stand der Forschung\nLiteratur\nIn diesem Abschnitt wird die Literatur besprochen, ohne Angaben zu machen.\n"
    assert section(checker, "Literaturverzeichnis", before=chapter + BODY).strip().startswith("[Bei21]")


def test_running_headings_are_removed(checker):
    first, second, third = ENTRIES.strip().split("\n")
    text = f"{BODY}\nLiteraturverzeichnis\n{first}\n{second}\nLiteraturverzeichnis 66\n{third}\n66 Literaturverzeichnis\n"
    found = checker.find_bibliography_section(text)
    assert "Literaturverzeichnis" not in found and "[Tes20]" in found


@pytest.mark.parametrize("after", [
    "Anhang", "Anhang A: Messwerte", "A Anhang", "Abbildungsverzeichnis", "Tabellenverzeichnis", "Abkürzungsverzeichnis", "Eidesstattliche Erklärung",
    "Selbstständigkeitserklärung", "Selbständigkeitserklärung", "Danksagung", "Glossar", "Lebenslauf",
])
def test_german_sections_end_the_bibliography(checker, after):
    found = section(checker, "Literaturverzeichnis", after=f"{after}\nHiermit steht hier Text aus dem Jahr 2021, der keine Quelle ist.\n")
    assert "[Tes20]" in found and "Hiermit" not in found


def test_german_end_words_do_not_cut_an_english_bibliography(checker):
    entries = "[1] A. Example. Synthetic gears. Journal of Examples, 2021.\n[2] B. Sample. Reliable levers at rest. 2019. doi:10.5555/lever\nAnhang\n[3] C. Tester. Seals under pressure. 2020.\n"
    assert "[3]" in checker.find_bibliography_section(f"{BODY}\nReferences\n{entries}")


def test_an_english_document_is_read_as_before(checker):
    """German words on a line of their own do not matter if there is an English heading."""
    chapter = "Literatur\n[1] is discussed here, see also https://example.org from 2020 in this journal.\n"
    entries = "[1] A. Example. Synthetic gears. Journal of Examples, 2021.\n[2] B. Sample. Reliable levers. 2019. doi:10.5555/lever\n"
    found = checker.find_bibliography_section(f"{BODY}\n{chapter}{BODY}\nReferences\n{entries}")
    assert found.strip() == entries.strip()


def test_numbers_in_the_text_after_a_chapter_are_no_entries(checker):
    chapter = "2 Literatur\nDer Stand der Forschung [1] wird 2020 im Journal beschrieben, siehe https://example.org.\n"
    assert section(checker, "Literaturverzeichnis", before=chapter + BODY).strip().startswith("[Bei21]")


@pytest.mark.parametrize("title", ["Glossar", "Erklärung", "Anhang zum Bürgerlichen Gesetzbuch", "Literatur", "Quellen"])
def test_an_entry_can_have_such_a_title(checker, title):
    entries = f"[1] A. Beispiel: Zahnräder. Musterverlag, 2021.\n[2] B. Test:\n{title}\nMusterverlag, 2020. ISBN 978-3-16-148410-0\n[3] C. Probe: Hebel. Musterverlag,\n2024"
    assert checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{entries}").strip() == entries


def test_an_appendix_ends_even_a_short_list_and_at_the_end_of_the_file(checker):
    entry = "[1] A. Beispiel: Rad. Verlag, 2021."
    for after in ("Anhang\nHiermit folgt Text.", "Anhang"):
        assert checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{entry}\n{after}").strip() == entry


def test_literature_and_web_sources_are_both_kept(checker):
    first, second, third = ENTRIES.strip().split("\n")
    found = checker.find_bibliography_section(f"{BODY}\n8 Literaturverzeichnis\n8.1 Literatur\n{first}\n{second}\n8.2 Internetquellen\n{third}\nAnhang\nHiermit")
    assert found.strip().split("\n") == [first, second, third]


@pytest.mark.parametrize("running", ["Literaturverzeichnis 66", "Literaturverzeichnis: 66", "xv Literaturverzeichnis", "66 Literatur", "Literaturverzeichnis", "66"])
def test_page_lines_are_removed(checker, running):
    first, second, third = ENTRIES.strip().split("\n")
    found = checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{first}\n{second}\n{running}\n{third}")
    assert found.strip().split("\n") == [first, second, third]


@pytest.mark.parametrize("after", ["Abku\u0308rzungsverzeichnis", "Abku \u00a8rzungsverzeichnis", "Eidesstattliche Erkla\u0308rung"])
def test_umlauts_can_be_split(checker, after):
    assert "Hiermit" not in section(checker, "Literaturverzeichnis", after=f"{after}\nHiermit folgt Text.\n")


@pytest.mark.parametrize("entries", [
    "Kurzweil, Peter: Chemie. Wiesbaden : Springer Vieweg, 2015. ISBN 978-3-658-08660-2\nZülicke, Lutz: Theoretische Chemie. Wiesbaden : Springer, 2015.",
    "1. Guan WJ et al. Clinical characteristics. N Engl J Med 2020; 382: 1708\n2. Beispiel A. Zahnräder. Zeitschrift 2019; 3: 4",
    "Refactoring.Guru (2014): Factory Method. https://refactoring.guru, Zugriff am 19.03.2022\nvon der Heide, Anna (2019): Hebel. Musterverlag.",
])
def test_common_ways_to_begin_an_entry(checker, entries):
    assert checker.find_bibliography_section(f"{BODY}\nLiteratur\n{entries}").strip() == entries


def test_long_texts_do_not_take_long():
    for filler in ("\n" * 200_000, "Literatur\n" * 20_000, "Anhang:\n" * 20_000, ("wort " * 20 + "\n") * 6_000):
        started = time.perf_counter()
        german_bibliography(filler + "Literaturverzeichnis\n" + ENTRIES + filler)
        assert time.perf_counter() - started < 3


def test_words_in_a_sentence_are_no_heading(checker):
    text = BODY + "\nDie Literatur\nist umfangreich. Quellen: siehe unten.\n"
    assert not checker.find_bibliography_section(text)


def test_numbered_entries_are_read_without_a_language_model(checker):
    entries = ("[1] A. Beispiel, B. Muster, \"Synthetische Zahnräder im Alltag\", Zeitschrift für Beispiele, 2021.\n"
               "[2] C. Tester, \"Zuverlässige Hebel in Ruhe\", Zeitschrift für Beispiele, 2019.\n[3] D. Probe, \"Dichtungen unter hohem Druck\", Zeitschrift für Beispiele, 2020.\n")
    found = checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{entries}")
    assert [reference["year"] for reference in checker.parse_references(found)] == [2021, 2019, 2020]
