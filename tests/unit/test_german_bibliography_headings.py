"""German theses call their bibliography Literaturverzeichnis, Quellenverzeichnis or simply Literatur."""

import pytest

from refchecker.core.refchecker import ArxivReferenceChecker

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


def test_words_in_a_sentence_are_no_heading(checker):
    text = BODY + "\nDie Literatur\nist umfangreich. Quellen: siehe unten.\n"
    assert not checker.find_bibliography_section(text)


def test_numbered_entries_are_read_without_a_language_model(checker):
    entries = ("[1] A. Beispiel, B. Muster, \"Synthetische Zahnräder im Alltag\", Zeitschrift für Beispiele, 2021.\n"
               "[2] C. Tester, \"Zuverlässige Hebel in Ruhe\", Zeitschrift für Beispiele, 2019.\n[3] D. Probe, \"Dichtungen unter hohem Druck\", Zeitschrift für Beispiele, 2020.\n")
    found = checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{entries}")
    assert [reference["year"] for reference in checker.parse_references(found)] == [2021, 2019, 2020]
