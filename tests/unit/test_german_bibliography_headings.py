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
    for filler in ("\n" * 200_000, "Literatur\n" * 20_000, "Anhang:\n" * 20_000, ("wort " * 20 + "\n") * 6_000, "a" + " " * 200_000 + "x\n", "a" * 200_000 + "\n", "-" * 200_000 + "\n", "Literaturverzeichnis" + " " * 200_000 + "x\n", "Literatur" + "\t" * 200_000 + "x\n"):
        started = time.perf_counter()
        german_bibliography(filler + "Literaturverzeichnis\n" + ENTRIES + filler + "Literaturverzeichnis\n" + ENTRIES)
        assert time.perf_counter() - started < 3


def test_words_in_a_sentence_are_no_heading(checker):
    text = BODY + "\nDie Literatur\nist umfangreich. Quellen: siehe unten.\n"
    assert not checker.find_bibliography_section(text)


def test_numbered_entries_are_read_without_a_language_model(checker):
    entries = ("[1] A. Beispiel, B. Muster, \"Synthetische Zahnräder im Alltag\", Zeitschrift für Beispiele, 2021.\n"
               "[2] C. Tester, \"Zuverlässige Hebel in Ruhe\", Zeitschrift für Beispiele, 2019.\n[3] D. Probe, \"Dichtungen unter hohem Druck\", Zeitschrift für Beispiele, 2020.\n")
    found = checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{entries}")
    assert [reference["year"] for reference in checker.parse_references(found)] == [2021, 2019, 2020]

GERMAN_TITLES = """[1] M. Autor, Die Verwaltung und das Recht der Städte in der Zeit der Reformation. Berlin, 2019.
[2] M. Autor, Auf der Suche nach dem Ursprung und der Bedeutung der Ordnung. Berlin, 2018.
[3] M. Autor, Die Geschichte der Stadt und die Rolle der Verwaltung für das Leben. Berlin, 2017.
"""


@pytest.mark.parametrize("english", ["References\n", "Sources\n", "Literature cited\n", "References ", "9 References.\n", "References287\n", "Reference List\n", "R E F E R E N C E S\n"])
@pytest.mark.parametrize("line", ["Literaturverzeichnis", "Quellen"])
def test_an_english_bibliography_with_german_titles_is_read_as_before(checker, monkeypatch, english, line):
    wrapped = f"{ENGLISH[:300]}\n{english}{GERMAN_TITLES * 3}[9] A. Autor (2020).\n{line}\nMünchen: Beck, 2020.\n[10] D. Autor, Letztes Werk. Berlin, 2019.\n"
    pasted = f"{english}{GERMAN_TITLES}{line}\n{GERMAN_TITLES}"
    found = [checker.find_bibliography_section(text) for text in (wrapped, pasted)]
    monkeypatch.setattr("refchecker.core.refchecker.german_bibliography", lambda *_: None)
    assert found == [checker.find_bibliography_section(text) for text in (wrapped, pasted)]


def test_a_german_summary_does_not_make_an_english_text_german(checker):
    entries = "[1] A. Smith, The problem of runoff. Journal of Hydrology, 2019.\n[2] T. Jones, An overview of methods. Water Research, 2020."
    text = f"Zusammenfassung\n{BODY}\n1 Introduction\n{ENGLISH[:600]}\nReferences\n{entries}\nAppendix A\nLiteraturverzeichnis\n{ENTRIES}"
    assert checker.find_bibliography_section(text).strip() == entries


@pytest.mark.parametrize("one, two", [("Literatur", "Quellenverzeichnis"), ("8.1 Literatur", "8.2 Quellenverzeichnis"), ("Primärliteratur", "Sekundärliteratur"), ("Literatur\nPrimärliteratur", "Sekundärliteratur")])
def test_a_list_right_above_another_one_is_kept(checker, one, two):
    more = "[3] Q. Autor, Drittes Werk. Bonn, 2020.\n[4] R. Autor, Viertes Werk. Köln, 2021.\n"
    found = checker.find_bibliography_section(f"{BODY}\n{one}\n{ENTRIES}{two}\n{more}")
    assert all(entry in found for entry in (ENTRIES + more).strip().split("\n")) and "Diese Arbeit" not in found


@pytest.mark.parametrize("appendix", ["References", "Quellen", "Literaturverzeichnis"])
def test_the_bibliography_of_an_appendix_does_not_replace_the_main_one(checker, appendix):
    after = f"Anhang\n{appendix}\n[1] A. Smith, The problem of runoff. Journal of Hydrology, 2019.\n[2] T. Jones, An overview of methods. Water Research, 2020.\n"
    assert section(checker, "Literatur", after=after).strip() == ENTRIES.strip()


@pytest.mark.parametrize("after", ["", "Anhang\nHiermit folgt Text.\n"])
def test_a_single_entry_is_enough(checker, after):
    entry = "[1] M. Autor, Erstes Werk. Leipzig, 2021."
    assert checker.find_bibliography_section(f"{BODY}\nLiteratur\n{entry}\n{after}").strip() == entry


def test_a_chapter_that_begins_with_one_source_is_not_the_bibliography(checker):
    assert not checker.find_bibliography_section(f"{BODY}\nLiteratur\nMüller (2019) beschreibt Zahnräder.\n{BODY}")


def test_old_works_are_sources(checker):
    entries = "Goethe, Johann Wolfgang: Faust. Tübingen: Cotta,\n1808\nSchiller, Friedrich: Wilhelm Tell. Tübingen: Cotta, 1804."
    for heading in ("Literaturverzeichnis", "Literatur"):
        assert checker.find_bibliography_section(f"{BODY}\n{heading}\n{entries}").strip() == entries


def test_a_pasted_german_list_can_have_english_titles():
    entries = "[1] A. Smith, The problem of runoff. Journal of Hydrology, 2019.\n[2] T. Jones, An overview of the methods. Water Research, 2020."
    assert german_bibliography(f"Literaturverzeichnis\n{entries}").strip() == entries


def test_a_running_heading_on_every_page_does_not_take_long():
    page = "Literatur\n" + ENTRIES + "wort " * 20 + "\n"
    started = time.perf_counter()
    german_bibliography(page * 3000 + BODY * 3 + "Quellen\n" + ENTRIES)
    assert time.perf_counter() - started < 3


PROSE = "Das Rad ist rund und wird im Alltag benutzt (Muster 2019, S. 5). Es hat sich bewährt und kann auch schwere Lasten tragen (Beispiel 2020).\n" * 30


@pytest.mark.parametrize("rest", ["6. Anhangsverzeichnis\nAnhang\nEidesstattliche Erklärung\n28\n29\n", "Eidesstattliche Erklärung\n\n28\n29\n", ""])
def test_a_table_of_contents_without_page_numbers_is_not_the_bibliography(checker, rest):
    contents = f"Inhaltsverzeichnis\n1. Einleitung\n5. Literaturverzeichnis\n{rest}1. Einleitung\n"
    assert section(checker, "5. Literaturverzeichnis", before=contents + PROSE).strip() == ENTRIES.strip()


def test_a_list_can_begin_with_many_entries_without_a_year(checker):
    entries = "".join(f"Beispiel, Ada/Muster, Bernd:\nLerneinheit Nummer {i} zur Bedienung von Zahnrädern.\nStandorte:\nLerneinheit_{i}.pdf\n" for i in range(12))
    web = "Muster, Bernd:\nHebel.\nhttps://example.org/hebel\nMuster, Bernd:\nRad.\nhttps://example.org/rad\n"
    found = checker.find_bibliography_section(f"{PROSE}\nLiteraturverzeichnis\n{entries}Internetquellen\n{web}")
    assert "Nummer 0 " in found and "example.org/rad" in found


@pytest.mark.parametrize("bullet", ["-", "–", "•"])
def test_entries_can_have_bullets(checker, bullet):
    entries = f"{bullet} Beispielton. Glocke. Tonarchiv. Abgerufen am 29.06.2021, von\nhttps://example.org/glocke\n{bullet} Muster. Hebel. Abgerufen am 29.06.2021, von https://example.org/hebel"
    assert checker.find_bibliography_section(f"{PROSE}\n7 Quellen\n{entries}").strip() == entries


def test_a_chapter_with_many_citations_is_not_the_bibliography(checker):
    assert not checker.find_bibliography_section(f"{PROSE}\n2 Literatur\nMuster (2019) hat das Rad untersucht.\n{PROSE}")


@pytest.mark.parametrize("after", ["7. Anhangsverzeichnis", "12 ERKLÄRUNGEN", "Selbstständigkeitserklärung & Ermächtigung  67", "Anhang 67", "Eidesstattliche Erklärung 67"])
def test_more_sections_end_the_bibliography(checker, after):
    assert section(checker, "Literaturverzeichnis", after=f"{after}\nHiermit steht hier Text.\n").strip() == ENTRIES.strip()


def test_the_letterhead_of_a_declaration_is_no_entry(checker):
    after = "17\nUniversität Musterstadt\nFakultät für Beispiele\n\nEidesstattliche Erklärung\nHiermit erkläre ich.\n"
    assert section(checker, "Literaturverzeichnis", after=after).strip() == ENTRIES.strip()


def test_a_long_appendix_with_its_own_sources_does_not_replace_the_list(checker):
    after = f"Anhang\n{PROSE[:2000]}\nQuellen\n[1] A. Zusatz, Anderes Werk. Bonn, 2020.\n[2] B. Zusatz, Noch ein Werk. Bonn, 2021.\n"
    assert section(checker, "Literatur", after=after).strip() == ENTRIES.strip()


def test_an_appendix_can_begin_with_an_address(checker):
    assert section(checker, "Literatur", after="Anhang\nhttps://example.org/daten\nMesswerte\n").strip() == ENTRIES.strip()


@pytest.mark.parametrize("kind", ["Monografien", "Bücher:", "Zeitschriftenartikel", "Primärquellen"])
def test_a_kind_of_source_can_come_below_a_weak_heading(checker, kind):
    assert "[Bei21]" in section(checker, f"Literatur\n{kind}")


def test_a_title_and_a_page_on_their_own_lines_are_kept(checker):
    entries = "[1] A. Beispiel (2021). Rad. Verlag.\n[2] Muster, Anna (2020).\nGlossar\nDe Gruyter.\n[3] C. Probe (2019). Hebel. In: Zeitschrift 11, S.\n453\n[4] D. Muster (2018). Seil."
    assert checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{entries}").strip() == entries


def test_a_short_chapter_is_not_the_bibliography(checker):
    assert not checker.find_bibliography_section(f"{BODY}\nLiteratur\nMüller (2019) beschreibt Zahnräder und Hebel.\nDaran knüpft die Arbeit an.\n")


def test_a_chapter_with_a_strong_heading_does_not_hide_the_references(checker):
    entries = "[1] A. Smith, The problem of runoff. Journal of Hydrology, 2019.\n[2] T. Jones, An overview of methods. Water Research, 2020."
    found = checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\nDie Angaben folgen dem Stand von 2020.\n{BODY}\nReferences\n{entries}")
    assert found.strip() == entries


@pytest.mark.parametrize("titles", [
    ["Handbuch IT-Management", "IT-Sicherheit im Betrieb", "Grundlagen der IT", "IT-Recht", "IT-Projekte leiten", "IT-Kosten senken"],
    ["Was ist ein Rad?", "Was ist ein Hebel?", "What is it like to be a wheel?", "Wie rund ist das Rad?", "Ist das Rad rund?"],
])
@pytest.mark.parametrize("heading", ["Literaturverzeichnis", "Literatur"])
def test_titles_with_short_words_are_no_prose(checker, heading, titles):
    entries = "\n".join(f"Muster, Bernd ({2000 + number}): {title}. Bonn: Musterverlag." for number, title in enumerate(titles))
    assert checker.find_bibliography_section(f"{PROSE}\n{heading}\n{entries}").strip() == entries


@pytest.mark.parametrize("gap", ["", "\n", " \n\n"])
def test_a_letterhead_can_have_and_follow_an_empty_line(checker, gap):
    after = f"17\n \nUniversität Musterstadt\n{gap}Fakultät für Beispiele\n\nEidesstattliche Erklärung\nHiermit erkläre ich.\n"
    assert section(checker, "Literaturverzeichnis", after=after).strip() == ENTRIES.strip()


@pytest.mark.parametrize("after", ["Anlagen", "Anlage A", "Anlage 1: Fragebogen"])
def test_enclosures_end_the_bibliography(checker, after):
    assert section(checker, "Literaturverzeichnis", after=f"{after}\nHiermit folgt Text.\n").strip() == ENTRIES.strip()


CITING = "Die Zahl der Räder hat zugenommen (Maier, 2017; Koch, 2018; Wolf, 2020; Bauer, 2022). Sie wird auch in Städten erfasst, ist aber nicht vollständig (Kuhn, 2016; Beck, 2023).\n"


@pytest.mark.parametrize("heading", ["Literaturverzeichnis", "References"])
def test_an_introduction_with_many_citations_is_not_the_bibliography(checker, heading):
    contents = f"Inhaltsverzeichnis\n1 Einleitung\n2 Methode\n3 Literaturverzeichnis\n1 Einleitung\n{CITING * 2}{PROSE}"
    assert checker.find_bibliography_section(f"{contents}\n{heading}\n{ENTRIES}").strip() == ENTRIES.strip()


def test_a_chapter_that_cites_in_every_sentence_is_not_the_bibliography(checker):
    assert not checker.find_bibliography_section(f"{BODY}\nLiteratur\nForschungsstand: Vier Arbeiten liegen vor.\n{CITING * 8}")


@pytest.mark.parametrize("last", [
    "Dresden:\n87\n\nUniversitätsverlag Dresden.", "Unveröffentlichte Dissertation.\n87\n\nTechnische Universität Dresden.", "Unveröffentlichte Dissertation.\n87\n\nUniversität Dresden",
    "Unveröffentlichte Dissertation.\n87\n\nUniversität Dresden\n\nMuster, Clara: Hebel des Barock.", "Unveröffentlichte Dissertation.\n87\n\nUniversität Dresden.\n\nFakultät Bauwesen: Leitfaden.",
    "Unveröffentlichte Dissertation.\n87\n\nUniversität Dresden\n\nFakultät Bauwesen (2019): Leitfaden."])
def test_a_university_on_the_next_page_belongs_to_the_entry(checker, last):
    entry = f"Muster, Bernd (2023): Räder des Barock. {last}"
    found = section(checker, "Literaturverzeichnis", after=f"{entry}\nEidesstattliche Erklärung\nHiermit erkläre ich.\n")
    assert found.strip().endswith(last.splitlines()[-1]) and "Hiermit" not in found


def test_a_title_below_its_author_and_year_does_not_end_the_list(checker):
    entries = "Ministerium für Beispiele. (2022).\nAnlage 1: Vorgaben zum Rad\nauf Straßen. Amtsblatt 7, S. 18.\nMuster, Bernd (2021). Bericht zu Hebeln. Bonn: Musterverlag."
    assert checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{entries}").strip() == entries


@pytest.mark.parametrize("heading", ["Literaturverzeichnis", "Literatur"])
def test_the_year_can_stand_in_the_second_line_of_an_entry(checker, heading):
    entries = "\n".join(f"Muster, {name}. Was ist ein Rad, und wie wird es benutzt? Räder\nin der Stadt und auf dem Land. Berlin: Campus, {year}." for name, year in (("Ada", 2019), ("Bernd", 2020), ("Carla", 2021)))
    assert checker.find_bibliography_section(f"{BODY}\n{heading}\n{entries}").strip() == entries


def test_a_running_heading_below_an_author_and_a_year_is_removed(checker):
    entries = "Ministerium für Beispiele. (2022).\n87 Literaturverzeichnis\nBericht zur Lage. Bonn: Musterverlag.\nMuster, Bernd (2021). Hebel. Bonn: Musterverlag."
    assert "Literaturverzeichnis" not in checker.find_bibliography_section(f"{BODY}\nLiteraturverzeichnis\n{entries}")
