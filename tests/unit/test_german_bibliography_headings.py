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
    "Anhang", "Anhang A: Messwerte", "Anhang A Messwerte", "Anhang 1", "Anhänge", "A Anhang", "Abbildungsverzeichnis", "Tabellenverzeichnis", "Abkürzungsverzeichnis", "Eidesstattliche Erklärung",
    "Selbstständigkeitserklärung", "Selbständigkeitserklärung", "Danksagung", "Glossar", "Lebenslauf",
])
def test_german_sections_end_the_bibliography(checker, after):
    found = section(checker, "Literaturverzeichnis", after=f"{after}\nHiermit steht hier Text aus dem Jahr 2021, der keine Quelle ist.\n")
    assert "[Tes20]" in found and "Hiermit" not in found


def test_german_end_words_do_not_cut_an_english_bibliography(checker):
    entries = "[1] A. Example. Synthetic gears. Journal of Examples, 2021.\n[2] B. Sample. Reliable levers at rest. 2019. doi:10.5555/lever\nAnhang\n[3] C. Tester. Seals under pressure. 2020.\n"
    assert "[3]" in checker.find_bibliography_section(f"{BODY}\nReferences\n{entries}")


ENGLISH = "This study examines the gears and levers of the past and is based on what was found in the archives.\n" * 30


@pytest.mark.parametrize("body", [BODY, ENGLISH])
def test_an_english_heading_is_read_as_before(checker, body):
    chapter = "Literatur\n[1] is discussed here, see also https://example.org from 2020 in this journal.\n"
    entries = "[1] A. Example. Synthetic gears. Journal of Examples, 2021.\n[2] B. Sample. Reliable levers. 2019. doi:10.5555/lever\n"
    found = checker.find_bibliography_section(f"{body}\n{chapter}{body}\nReferences\n{entries}")
    assert found.strip() == entries.strip()


@pytest.mark.parametrize("heading", ["Literatur", "Literaturverzeichnis", "Quellen", "Bibliographie"])
def test_an_english_text_is_never_searched(heading):
    assert german_bibliography(f"{ENGLISH}\n{heading}\n[1] is a journal exhibit discussed in 2020; see https://example.org.\n{ENTRIES}{ENGLISH}") is None


def test_english_words_do_not_hide_a_german_bibliography(checker):
    before = f"Abstract\n{ENGLISH[:600]}\n{BODY}\nDer Text nennt die\nreferences\nund weitere Angaben.\n{BODY}"
    after = "Anhang\nReferences\n[1] A. Example. Synthetic gears. Journal of Examples, 2021. https://example.org\n"
    found = section(checker, "Literaturverzeichnis", before=before, after=after)
    assert found.strip() == ENTRIES.strip()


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


@pytest.mark.parametrize("one, two", [("Literatur", "Internetquellen"), ("Quellen", "Literatur"), ("8.1 Literatur", "8.2 Quellen"), ("Literaturverzeichnis", "Rechtsprechungsverzeichnis")])
def test_two_lists_in_a_row_are_both_kept(checker, one, two):
    first, second, third = ENTRIES.strip().split("\n")
    chapter = "2 Literatur\n[1] wird hier besprochen, siehe auch https://example.org von 2020.\n"
    found = checker.find_bibliography_section(f"{BODY}\n{chapter}{BODY}\n{one}\n{first}\n{second}\n{two}\n{third}\n")
    assert all(entry in found for entry in (first, second, third)) and "Diese Arbeit" not in found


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
    "Müller (2019): Zahnräder. München: Beck.\nMuster (2020): Hebel. Bonn: Musterverlag.",
    "Müller, Anna: Zahnräder. München: Beck, 2019.\nMuster, Bernd: Hebel. Bonn: Musterverlag, 2020.",
    "BGH, Urteil vom 12.03.2019 – I ZR 13/18\nOLG Köln, Beschluss vom 04.05.2020 – 6 U 1/20",
    "Müller 2019 = Müller, Anna: Zahnräder. München 2019.\nMuster 2020 = Muster, Bernd: Hebel. Bonn 2020.",
    "1 Müller, Anna: Zahnräder, München 2019, S. 12.\n2 Muster, Bernd: Hebel, Bonn 2020, S. 4.",
    "Beispiel AG (o. J.): Unternehmensseite. https://example.org\nMuster, Bernd (o. J.): Hebel. https://example.com",
    "Bundesministerium für Bildung und Forschung (2020): Bericht. Berlin.\nMuster, Bernd (2019): Hebel. Bonn.",
    "https://example.org/zahnrad, Zugriff am 04.05.2020\nhttps://example.com/hebel, Zugriff am 05.05.2020",
    "Müller\tZahnräder\t2019\nMuster\tHebel\t2020",
    "Refactoring.Guru (2014): Factory Method. https://refactoring.guru, Zugriff am 19.03.2022\nvon der Heide, Anna (2019): Hebel. Musterverlag.",
])
def test_common_ways_to_begin_an_entry(checker, entries):
    for heading in ("Literaturverzeichnis", "Literatur"):
        for ending in ("\n", "\r\n"):
            assert checker.find_bibliography_section(f"{BODY}\n{heading}\n{entries}".replace("\n", ending)).strip() == entries


def test_kinds_of_sources_can_come_first(checker):
    found = section(checker, "Literaturverzeichnis\nMonografien")
    assert "[Bei21]" in found and "[Tes20]" in found


def test_a_wrapped_title_does_not_end_the_list(checker):
    entries = "[1] A. Beispiel (2021). Rad. Verlag.\n[2] Mueller, Anna (2020).\nGlossar\nMusterverlag.\n[3] C. Probe (2019). Hebel. Verlag.\n2024\n[4] D. Muster (2018). Seil."
    assert checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{entries}").strip() == entries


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
