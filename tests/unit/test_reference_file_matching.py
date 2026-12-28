"""Assigning an attached file to its reference from identifiers, title, authors and year (AC6)."""

import random
import time

import pytest

from backend.reference_file_matching import _versions, comparable, file_evidence, match_reference, same_reference
from tests.unit.reference_file_samples import docx, html, pdf

FILLER = ["This synthetic paragraph fills the page with neutral words.", "It names nothing that a reference could match."]
WIDGETS = {"ref_uid": "widgets", "title": "Synthetic widgets in everyday practice", "authors": ["Ada Example", "Bo Sample"],
           "year": 2021, "doi": "10.5555/widgets.21"}
GADGETS = {"ref_uid": "gadgets", "title": "Reliable gadgets at rest: a field report", "authors": ["Tester, C."], "year": 2019}
PREPRINT = {"ref_uid": "preprint", "title": "Counting sprockets with limited memory", "authors": ["D. Müller"], "year": 2020,
            "cited_url": "https://arxiv.org/abs/2005.01234"}
REFERENCES = [WIDGETS, GADGETS, PREPRINT]
WIDGETS_PAGE = ["Synthetic widgets in everyday practice", "Ada Example and Bo Sample", "Published 2021", *FILLER]


def match(tmp_path, content, kind="pdf", references=REFERENCES, name="file"):
    path = tmp_path / "stored"
    path.write_bytes(content)
    return match_reference(file_evidence(path, kind, f"{name}.{kind}"), comparable(references))


def state(result):
    return result["state"], result["candidates"]


@pytest.mark.parametrize("content, kind", [
    (pdf(["Synthetic widgets in everyday practice", *FILLER, "https://doi.org/10.5555/WIDGETS.21"]), "pdf"),
    (pdf(["Synthetic widgets in everyday practice"], subject="doi:10.5555/widgets.21"), "pdf"),
    (docx("Synthetic widgets in everyday practice", "DOI 10.5555/widgets.21"), "docx"),
    (html("<p>Text</p>", '<meta name="citation_doi" content="10.5555/widgets.21">'
                         '<meta name="citation_title" content="Synthetic widgets in everyday practice">'), "html"),
])
def test_identifier_and_title_assign_the_file(tmp_path, content, kind):
    result = match(tmp_path, content, kind)
    assert state(result) == ("assigned", ["widgets"])
    assert "DOI" in result["reason"]


@pytest.mark.parametrize("content, kind", [
    (pdf(WIDGETS_PAGE), "pdf"),
    (docx(*WIDGETS_PAGE), "docx"),
    (html("<h1>Synthetic widgets in everyday practice</h1><p>Ada Example</p><p>2021</p>"), "html"),
    (pdf(["Vol. 4 Synthetic widgets in everyday practice Ada Example 2021", *FILLER], title="Synthetic Widgets in Everyday Practice"), "pdf"),
    (pdf([], title="Synthetic Widgets in Everyday Practice", author="Ada Example"), "pdf"),
])
def test_title_author_and_year_assign_the_file(tmp_path, content, kind):
    assert state(match(tmp_path, content, kind)) == ("assigned", ["widgets"])


def test_arxiv_stamp_and_file_name_identify_a_preprint(tmp_path):
    page = ["Counting sprockets with", "limited memory", "D. Muller"]
    assert state(match(tmp_path, pdf(["arXiv:2005.01234v2 [cs.CL] 4 May 2020", *page]))) == ("assigned", ["preprint"])
    assert state(match(tmp_path, pdf(page), name="2005.01234v2")) == ("assigned", ["preprint"])


@pytest.mark.parametrize("page", [
    ["Synthetic wid-", "gets in everyday prac-", "tice", "ADA EXAMPLE", "2021"],
    ["Proceedings of the Widget Days", "Synthetic   Widgets in", "Everyday Practice", "A. Example", "2022"],
])
def test_line_breaks_case_and_a_neighbouring_year_do_not_matter(tmp_path, page):
    assert state(match(tmp_path, pdf(page))) == ("assigned", ["widgets"])


@pytest.mark.parametrize("page, reason", [
    (["A completely different heading", "Someone Else", *FILLER, "doi:10.5555/widgets.21"], "title was not found"),
    (["Synthetic widgets in everyday practice", "Someone Else", "2021"], "no author"),
    (["Synthetic widgets in everyday practice", "Ada Example", "1998"], "year"),
    (["Synthetic widgets in everyday life", "Ada Example", "2021"], "similar"),
    (["Some notes: Synthetic widgets in everyday practice", "Ada Example", "2021"], "similar"),
    (["Comment on: Synthetic widgets in everyday practice", "Ada Example", "2021"], "about this reference"),
    (["Synthetic widgets in everyday practice", "Ada Example", "2021", "https://doi.org/10.5555/another.work"], "different DOI"),
])
def test_weak_evidence_is_only_suggested(tmp_path, page, reason):
    result = match(tmp_path, pdf(page))
    assert state(result) == ("uncertain", ["widgets"])
    assert reason in result["reason"]


DOI_LINE = "https://doi.org/10.5555/widgets.21"


@pytest.mark.parametrize("page", [
    ["Correction to: Synthetic widgets in everyday practice", "Ada Example", DOI_LINE, "2021"],
    ["Comment on 'Synthetic widgets in everyday practice'", "Someone Else", DOI_LINE],
    ["Erratum", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Erratum", "Synthetic widgets in everyday practice", "Ada Example", "2021", DOI_LINE],
    ["Book Reviews", "Synthetic widgets in everyday practice", "By Ada Example. 2021.", "Reviewed by Someone Else"],
    ["Synthetic widgets in everyday practice: a replication", "Ada Example", "2022"],
    ["Synthetic widgets in everyday practice:", "a replication", "Ada Example", "2022"],
    ["Synthetic widgets in everyday practice II", "Ada Example", "2022"],
    ["Synthetic widgets in everyday practice revisited", "Ada Example", "2022", DOI_LINE],
    ["Supplementary Materials for", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Expression of Concern", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Editorial expression of concern", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Discussion of", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Letter to the Editor", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Review of:", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Review of", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Compte rendu", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Synthetic widgets in everyday practice", "By Ada Example. 2021. Example Press.", "Reviewed by Someone Else"],
    ["Synthetic widgets in everyday practice", "Edited by Ada Example", "Chapter 3", "Hinges between widgets", "Someone Else", "2021"],
    ["Repository Press", "Hinges in theory", "Someone Else", "You may also like", "Synthetic widgets in everyday practice", "Ada Example 2021"],
    ["References", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
])
def test_a_text_about_a_work_is_not_the_work(tmp_path, page):
    result = match(tmp_path, pdf([*page, *FILLER]))
    assert state(result) == ("uncertain", ["widgets"]), result


def test_an_arxiv_number_in_the_text_can_belong_to_another_work(tmp_path):
    page = ["Sprockets beyond memory limits", "Someone Else", "Abstract. We extend",
            "Counting sprockets with limited memory (arXiv:2005.01234) by D. Muller to larger settings."]
    assert state(match(tmp_path, pdf(page))) == ("uncertain", ["preprint"])


@pytest.mark.parametrize("content", [
    pdf(["Hinges in theory and practice", "Ada Example", "2021", *FILLER], title="Synthetic widgets in everyday practice", author="Ada Example"),
    docx("Hinges in theory and practice", "Ada Example", "2021", *FILLER, title="Synthetic widgets in everyday practice", creator="Ada Example"),
])
def test_an_outdated_title_in_the_metadata_does_not_count(tmp_path, content):
    kind = "pdf" if content.startswith(b"%PDF") else "docx"
    assert match(tmp_path, content, kind)["state"] != "assigned"


@pytest.mark.parametrize("other", [
    {"title": "Synthetic widgets in everyday practice (2022)"}, {"title": "Synthetic widgets in everyday practice, 4"},
    {"doi": "10.5555/conference.20"}, {"year": 1999}, {"year": 1999, "authors": []}, {"title": "Synthetic widgts in everyday practice"},
    {"title": "A. Example (2020). Synthetic widgets in everyday practice. Proceedings", "authors": []},
])
def test_two_versions_of_a_work_are_left_to_the_user(tmp_path, other):
    """One version fits, but the other has the same title and authors."""
    versions = [{**WIDGETS, "ref_uid": "journal", "doi": None}, {**WIDGETS, "ref_uid": "conference", "doi": None, **other}]
    page = [*WIDGETS_PAGE, "https://doi.org/10.5555/unknown.1"] if "doi" in other else WIDGETS_PAGE
    assert state(match(tmp_path, pdf(page), references=versions)) == ("several", ["journal", "conference"])


@pytest.mark.parametrize("one, two", [("2020", "2021"), ("Part I", "Part II"), ("Volume 3", "Volume 4")])
def test_numbered_works_of_a_series_are_not_versions(tmp_path, one, two):
    series = [{**WIDGETS, "ref_uid": number, "doi": None, "title": f"Annual report on synthetic widgets {number}"} for number in (one, two)]
    page = [series[1]["title"], "Ada Example", "2021", *FILLER]
    assert state(match(tmp_path, pdf(page), references=series)) == ("assigned", [two])


def test_very_long_titles_are_compared_quickly():
    long = [{**WIDGETS, "ref_uid": f"long{n}", "title": "".join(random.Random(1).choices("abcdefgh ", k=5000)) + "x" * n} for n in range(60)]
    started = time.perf_counter()
    assert len(_versions("long0", comparable(long))) == 60
    assert time.perf_counter() - started < 2


def test_a_news_page_about_a_work_is_not_the_work(tmp_path):
    page = html("<h1>New study on widgets</h1><p>Ada Example and colleagues published Synthetic widgets in everyday practice in 2021. "
                f"{DOI_LINE}</p>", "<title>New study on widgets | News</title>")
    assert match(tmp_path, page, "html")["state"] == "uncertain"


@pytest.mark.parametrize("head", ["", "<title>An own article on hinges | Journal</title>"])
def test_related_articles_of_a_web_page_are_not_its_title(tmp_path, head):
    page = html("<div><h3>Related articles</h3><p>Synthetic widgets in everyday practice</p><p>Ada Example, 2021</p></div>"
                "<h1>An own article on hinges</h1><p>Someone Else</p>", head)
    assert match(tmp_path, page, "html")["state"] != "assigned"


def test_a_keyword_and_a_citation_do_not_make_a_match(tmp_path):
    forests = {"ref_uid": "forests", "title": "Random forests", "authors": ["Leo Breiman"], "year": 2001}
    yields = {"ref_uid": "yields", "title": "Predicting synthetic crop yield with limited data", "authors": ["Eva Other"], "year": 2002}
    page = ["Predicting synthetic crop yield with limited data", "Eva Other1, Max Second2", "1 Department of Examples", "Abstract. A short text.",
            "Keywords:", "Random forests", "1 Introduction", "Breiman (2001) introduced this method, and Breiman et al. (2003) used it."]
    assert state(match(tmp_path, pdf(page), references=[forests, yields])) == ("assigned", ["yields"])
    assert match(tmp_path, pdf(page), references=[forests])["state"] != "assigned"


@pytest.mark.parametrize("cited, printed", [
    ("Smith JA", "John A. Smith1,2"), ("张三", "张三1 李四2"), ("Müller, K.", "Karin Mueller"), ("K. Mueller", "Karin Müller*"),
    ("van der Berg, P.", "PIET VAN DER BERG"), ("J. Weiß", "Jan Weiss"),
])
def test_authors_are_found_however_they_are_printed(tmp_path, cited, printed):
    page = html(f"<h1>Synthetic widgets in everyday practice</h1><p>{printed}</p><p>2021</p>")
    references = [{**WIDGETS, "doi": None, "authors": [cited]}]
    assert state(match(tmp_path, page, "html", references)) == ("assigned", ["widgets"])


def test_a_preprint_with_its_arxiv_doi_belongs_to_the_journal_version(tmp_path):
    page = [*WIDGETS_PAGE, "https://doi.org/10.48550/arXiv.2105.01234"]
    assert state(match(tmp_path, pdf(page))) == ("assigned", ["widgets"])


@pytest.mark.parametrize("page", [
    ["International Review of Examples 4", "Synthetic widgets in everyday practice", "Ada Example", "Edited by: Some One", "Reviewed by: Some Two"],
    ["Synthetic widgets in everyday practice", "Ada Example", "Abstract. A text.", "Else et al. (1998) and Other (2003) asked before.",
     "Since 1995 this has been known."],
    ["Error correction letters", "Synthetic widgets in everyday practice", "Ada Example", "Comments are welcome."],
    ["Review of Synthetic Instruments 92, 2021", "Synthetic widgets in everyday practice", "Ada Example"],
    ["Synthetic widgets in everyday practice", "Ada Example", "2021", "Contents", "Chapter 1 Basics", "Chapter 2 More"],
])
def test_ordinary_lines_around_the_title_raise_no_doubt(tmp_path, page):
    assert state(match(tmp_path, pdf(page))) == ("assigned", ["widgets"])


def test_journal_lines_above_the_title_and_footnote_marks_do_not_matter(tmp_path):
    page = ["Journal of Examples 4 (2021) 1-20", "Contents lists available online", "Research article",
            "Synthetic widgets in", "everyday practice*", "Ada Example1, Bo Sample2", "Abstract. A short text."]
    assert state(match(tmp_path, pdf(page))) == ("assigned", ["widgets"])


@pytest.mark.parametrize("words", [["a"] * 400, ["ab", "cd"] * 300])
def test_repeated_words_do_not_take_long(tmp_path, words):
    odd = [{"ref_uid": f"odd{n}", "title": " ".join(words[:200 - n]), "authors": ["Ada Example"], "year": 2021} for n in range(50)]
    started = time.perf_counter()
    match(tmp_path, html("<p>" + " ".join([*words, "x"]) + "</p>"), "html", odd)
    assert time.perf_counter() - started < 2


SNAPSHOT = {"title": "Gear handbook", "authors": ["Ada Example"], "year": 2021, "doi": None, "cited_url": "https://example.org/view.php?id=17"}


@pytest.mark.parametrize("again, expected", [
    ([{"title": "Gear safety handbook", "cited_url": "https://example.org/view.php?id=99"}, {"title": "Gear handbook."}], 1),
    ([{"title": "Gear safety handbook", "cited_url": "https://example.org/view.php?id=99"}], None),
    ([{"title": "Gear handbook", "authors": ["Someone Else"]}], None),
    ([{"title": "Gear handbook", "authors": []}], 0),
    ([{"title": "Gear handbook", "year": 2022}], None),
    ([{"title": "Gear handbook", "year": None}], 0),
    ([{"title": "Gear handbook"}, {"title": "Gear handbook"}], None),
    ([{"title": "Gear handbook", "year": 1999}, {"title": "Gear handbook", "year": 2021}], 1),
    ([], None),
])
def test_a_reference_is_found_again_only_by_its_title(again, expected):
    rows = [{"ref_uid": f"r{index}", **row} for index, row in enumerate(again)]
    assert same_reference(SNAPSHOT, comparable(rows)) == (None if expected is None else f"r{expected}")


def test_a_reference_with_a_changed_title_needs_its_doi_as_well():
    snapshot = {**SNAPSHOT, "doi": "10.5555/gear"}
    moved = [{"ref_uid": "moved", "title": "A completely different work", "doi": "10.5555/gear"}]
    repaired = [{"ref_uid": "repaired", "title": "Gear handbook, second edition", "doi": "10.5555/gear"}]
    assert same_reference(snapshot, comparable(moved)) is None
    filler = {**snapshot, "title": "The use of the gear in the city"}
    assert same_reference(filler, comparable([{**moved[0], "title": "The use of the lever in the city"}])) is None
    assert same_reference(snapshot, comparable([{"ref_uid": "x", "title": "Gear handbook", "doi": "10.5555/gear", "year": 1999}])) == "x"
    assert same_reference(snapshot, comparable(repaired)) == "repaired"


def test_a_title_on_the_second_page_is_only_suggested(tmp_path):
    second = ["Synthetic widgets in everyday practice", "Ada Example", "2021"]
    assert state(match(tmp_path, pdf(["Cover sheet of a repository", *FILLER], second))) == ("uncertain", ["widgets"])


@pytest.mark.parametrize("content, reason", [
    (pdf(["Something else entirely", "Nobody Known", "2021", *FILLER]), "No reference"),
    (pdf([]), "no readable text"),
    (b"%PDF-1.4 broken", "could not be read"),
])
def test_a_file_without_a_reference_says_why(tmp_path, content, reason):
    result = match(tmp_path, content)
    assert state(result) == ("none", [])
    assert reason in result["reason"]


def test_works_that_the_file_cites_are_not_its_reference(tmp_path):
    page = ["Something else entirely", "Nobody Known", "2021", "https://doi.org/10.5555/own.work", *FILLER * 20,
            "[1] Ada Example. Synthetic widgets in everyday practice. 2021. https://doi.org/10.5555/widgets.21"]
    assert match(tmp_path, pdf(page))["state"] != "assigned"
    bibliography = ["Something else entirely", "Nobody Known", *FILLER * 20,
                    "C. Tester. Reliable gadgets at rest: a field report. 2019."]
    assert state(match(tmp_path, pdf(bibliography))) == ("none", [])


def test_the_same_work_twice_in_the_list_is_never_chosen_silently(tmp_path):
    twice = [*REFERENCES, {**WIDGETS, "ref_uid": "again"}]
    result = match(tmp_path, pdf(WIDGETS_PAGE), references=twice)
    assert state(result) == ("several", ["widgets", "again"])
    assert "Several references" in result["reason"]


def test_the_identifier_decides_between_equal_titles(tmp_path):
    journal = {**WIDGETS, "ref_uid": "journal", "doi": "10.5555/journal.22", "year": 2022}
    result = match(tmp_path, pdf([*WIDGETS_PAGE, "https://doi.org/10.5555/journal.22"]), references=[WIDGETS, journal])
    assert state(result) == ("assigned", ["journal"])


def test_the_longer_of_two_nested_titles_wins(tmp_path):
    survey = {**GADGETS, "ref_uid": "survey", "title": "Synthetic widgets in everyday practice: a survey",
              "authors": ["Ada Example"], "year": 2021}
    page = ["Synthetic widgets in everyday practice: a survey", "Ada Example", "2021"]
    assert state(match(tmp_path, pdf(page), references=[WIDGETS, survey])) == ("assigned", ["survey"])


def test_a_short_title_must_fill_its_line(tmp_path):
    short = [{"ref_uid": "short", "title": "Deep widgets", "authors": ["Ada Example"], "year": 2021}]
    assert state(match(tmp_path, pdf(["Deep widgets", "Ada Example", "2021"]), references=short)) == ("assigned", ["short"])
    assert state(match(tmp_path, pdf(["Deep widgets and their many uses", "Ada Example", "2021"]), references=short)) == ("none", [])


def test_a_reference_without_authors_needs_title_and_year(tmp_path):
    guide = [{"ref_uid": "guide", "title": "Guide to synthetic referencing", "authors": [], "year": 2023}]
    assert state(match(tmp_path, html("<h1>Guide to synthetic referencing</h1><p>2023</p>"), "html", guide)) == ("assigned", ["guide"])
    assert state(match(tmp_path, html("<h1>Guide to synthetic referencing</h1>"), "html", guide)) == ("uncertain", ["guide"])


@pytest.mark.parametrize("broken", [
    {"title": None}, {"title": 5, "authors": "Ada Example", "year": "n.d."}, {"authors": [None, {"name": "Ada Example"}]},
    {"doi": 7, "cited_url": ["x"]},
])
def test_unusual_reference_fields_do_not_stop_the_matching(tmp_path, broken):
    odd = {**WIDGETS, "doi": None, "ref_uid": "odd", **broken}
    assert match(tmp_path, pdf(WIDGETS_PAGE), references=[odd, "row", WIDGETS])["state"] in {"assigned", "several"}


def test_a_reference_whose_title_was_read_with_the_whole_citation(tmp_path):
    """Extraction without an LLM can leave authors, year and venue in the title."""
    raw = {"ref_uid": "raw", "title": "A. Example and B. Sample. 2021. Synthetic widgets in everyday practice. Journal of Examples 4, 2",
           "authors": [], "year": 2021}
    references = [{**raw, "doi": "10.5555/widgets.21"}, GADGETS]
    assert state(match(tmp_path, pdf([*WIDGETS_PAGE, "https://doi.org/10.5555/widgets.21"]), references=references)) == ("assigned", ["raw"])
    result = match(tmp_path, pdf(WIDGETS_PAGE), references=[raw, GADGETS])
    assert state(result) == ("uncertain", ["raw"]) and "contains the title" in result["reason"]
    assert state(match(tmp_path, pdf(["Journal of Examples 4, 2", "Other work"]), references=[raw])) == ("none", [])


def test_corrected_references_match_by_what_was_verified(tmp_path):
    wrong = {"ref_uid": "wrong", "title": "Widgets, synthetic", "authors": ["X. Wrong"], "year": 2001,
             "verified_title": WIDGETS["title"], "verified_authors": ["Ada Example"], "verified_year": 2021}
    assert state(match(tmp_path, pdf(WIDGETS_PAGE), references=[wrong])) == ("assigned", ["wrong"])
