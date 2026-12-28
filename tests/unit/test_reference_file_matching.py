"""Assigning an attached file to its reference from identifiers, title, authors and year (AC6)."""

import pytest

from backend.reference_file_matching import comparable, file_evidence, match_reference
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
    (pdf(["Ada Example, 2021", *FILLER], title="Synthetic Widgets in Everyday Practice"), "pdf"),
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
    (["Comment on: Synthetic widgets in everyday practice", "Ada Example", "2021"], "similar"),
    (["Synthetic widgets in everyday practice", "Ada Example", "2021", "https://doi.org/10.5555/another.work"], "different DOI"),
])
def test_weak_evidence_is_only_suggested(tmp_path, page, reason):
    result = match(tmp_path, pdf(page))
    assert state(result) == ("uncertain", ["widgets"])
    assert reason in result["reason"]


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
