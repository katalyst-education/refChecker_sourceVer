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
    ["RETRACT AND REPLACE", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Commentary", "Synthetic widgets in everyday practice", "Someone Else", "2021"],
    ["Editorial expression of concern", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Discussion of", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Letter to the Editor", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Review of:", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Review of", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Compte rendu", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Synthetic widgets in everyday practice", "By Ada Example. 2021. Example Press.", "Reviewed by Someone Else"],
    ["Synthetic widgets in everyday practice", "By Ada Example. Example Press. 2021", "£10.99 (pb). 238 pp. ISBN 978-3-16-148410-0"],
    ["Synthetic widgets in everyday practice", "By Ada Example. Example Press. 2021", "Hardcover, US$ 45.00"],
    ["Synthetic widgets in everyday practice", "Ada Example, 2021, 238 pages, ISBN 978-3-16-148410-0", "This book describes widgets."],
    ["Synthetic widgets in everyday practice", "Bibliographical details: Ada Example, Example Press, 2021"],
    ["Synthetic widgets in everyday practice", "Bibliografische Angaben", "Ada Example, Example Press, 2021"],
    ["Synthetic widgets in everyday practice", "Written and directed by Ada Example, 2021"],
    ["Synthetic widgets in everyday practice", "Hosted by Ada Example, 2021"],
    ["Synthetic widgets in everyday practice", "Ada Example", "2021", "Peer review", "Review Timeline: Submission Date: 18th Mar 21"],
    ["Synthetic widgets in everyday practice", "Ada Example", "2021", "Reviewer #1 (Remarks to the Author):"],
    ["Hinges in theory and practice", "Someone Else", "Linked article", "Synthetic widgets in everyday practice", "Ada Example", DOI_LINE],
    ["Hinges in theory and practice", "Someone Else", "Refers to:", "Synthetic widgets in everyday practice", "Ada Example", DOI_LINE],
    ["Addition to \"Synthetic widgets in", "everyday practice\"", "Ada Example", "2021"],
    ["Synthetic widgets in everyday practice", "Edited by Ada Example", "Chapter 3", "Hinges between widgets", "Someone Else", "2021"],
    ["Repository Press", "Hinges in theory", "Someone Else", "You may also like", "Synthetic widgets in everyday practice", "Ada Example 2021"],
    ["References", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
])
def test_a_text_about_a_work_is_not_the_work(tmp_path, page):
    result = match(tmp_path, pdf([*page, *FILLER]))
    assert state(result) == ("uncertain", ["widgets"]), result


BY = ["Ada Example1, Bo Sample2", "1 Department of Examples", *FILLER]


@pytest.mark.parametrize("before, after", [
    (["1", "Supporting Information for"], []),
    (["S1", "Supporting Information"], []),
    (["ExampleChem", "SupportingInformation"], []),
    (["Supporting Information", "for Ex. Sci., DOI 10.5555/widgets.21"], []),
    (["Supporting Information (SI) for the paper"], []),
    (["1", "Supplementary Appendix for:"], []),
    (["Electronic Supplementary Information:"], []),
    (["The Example Journal, Volume 102", "Supplemental Data"], []),
    (["EXMP, Volume 35", "Supplemental information"], []),
    (["Online Data Supplement for"], []),
    (["Supplement to"], []),
    (["Appendix"], []),
    ([], ["Supplementary Material"]),
    ([], ["Supporting Information", "S1"]),
    ([], [*BY[:2], "Figure legends for Supplemental Figures", "Supplemental Figure S1. Alignment of widgets"]),
    ([], ["Figure S1. Liquid widgets", "Table S1. Kinds of widgets"]),
])
def test_a_supplement_is_not_the_work(tmp_path, before, after):
    page = [*before, "Synthetic widgets in", "everyday practice", *after, *BY]
    for title in (None, WIDGETS["title"]):
        result = match(tmp_path, pdf(page, title=title) if title else pdf(page))
        assert state(result) == ("uncertain", ["widgets"]), result
        assert "supplement" in result["reason"]


@pytest.mark.parametrize("page", [
    ["Peer Review File", "Synthetic widgets in everyday practice", "Corresponding Author: Dr Ada Example"],
    ["PEER REVIEW HISTORY", "Example Open publishes all reviews undertaken for accepted manuscripts.", "ARTICLE DETAILS", "Title (Provisional)",
     "Synthetic widgets in everyday practice", "Authors", "Example, Ada; Sample, Bo", "VERSION 1 - REVIEW"],
    ["Reviewer comments", "Synthetic widgets in everyday practice", "Ada Example"],
    ["Example Open is committed to open peer review. As part of this", "Synthetic widgets in everyday practice", "Ada Example"],
    ["Decision letter", "Synthetic widgets in everyday practice", "Ada Example"],
    ["Response to the reviewers", "Synthetic widgets in everyday practice", "Ada Example"],
])
def test_a_peer_review_file_is_not_the_work(tmp_path, page):
    result = match(tmp_path, pdf([*page, *FILLER, "2021"]))
    assert state(result) == ("uncertain", ["widgets"]), result
    assert "peer review" in result["reason"]


@pytest.mark.parametrize("page", [
    ["Synthetic widgets in everyday practice", "Ada Example and Bo Sample", "Corresponding author: Ada Example", "Review Timeline:", "Submission Date:",
     "2021-05-17", "Editorial Decision:", "2021-07-17"],
    ["Reports © 2021 The Reviewers; Decision Letters © 2021 The Reviewers and Editors", "Review History", "EXMP-2021-1.R0 (Original submission)",
     "Review form: Reviewer 1", "Synthetic widgets in everyday practice", "Ada Example", DOI_LINE],
])
def test_a_review_history_is_not_the_work(tmp_path, page):
    result = match(tmp_path, pdf([*page, *FILLER]))
    assert state(result) == ("uncertain", ["widgets"]), result
    assert "peer review" in result["reason"]


@pytest.mark.parametrize("sentence", [
    "In the originally published version of the paper, we found some errors in Table",
    "In the original version of this article, Figure 3 was wrong.",
    "This has now been corrected online. The authors apologize for the error.",
    "The authors regret that the name of Bo Sample was misspelled.",
    "The original article has been corrected.",
    "The Publisher has retracted this article.",
])
def test_a_correction_without_a_heading_is_not_the_work(tmp_path, sentence):
    """Manuscript versions of corrections carry only title and authors of the article."""
    page = ["Synthetic widgets in", "everyday practice", "Ada Example,", "Bo Sample", sentence, "Published in final edited form as: Example. 2021", *FILLER]
    for pages in ([page], [page[:4] + page[5:], [sentence]]):
        result = match(tmp_path, pdf(*pages, title=WIDGETS["title"]))
        assert state(result) == ("uncertain", ["widgets"]), result
        assert "correction" in result["reason"]


@pytest.mark.parametrize("doi", [None, "10.5555/widgets.21"])
def test_a_title_in_the_metadata_does_not_hide_the_line_above_it(tmp_path, doi):
    page = ["Example Science", "Correction", "Synthetic widgets in", "everyday practice", "Ada Example, Bo Sample", "2021", *FILLER,
            "https://doi.org/10.5555/widgets.21"]
    references = [{**WIDGETS, "doi": doi}]
    assert state(match(tmp_path, pdf(page, title=WIDGETS["title"]), references=references)) == ("uncertain", ["widgets"])


def test_a_retraction_named_like_the_article_is_not_the_article(tmp_path):
    licence = [f"Line {number} of the licence of this notice." for number in range(9)]
    page = ["Received: 4 May 2021", *licence, "Retraction", "RETRACTED: Synthetic widgets in", "everyday practice", "Ada Example", *FILLER]
    content = pdf(page, title="RETRACTED: Synthetic widgets in everyday practice")
    assert state(match(tmp_path, content, name="Example_2021_Synthetic widgets in everyday practice")) == ("uncertain", ["widgets"])
    page = ["Retractionof'Syntheticwidgetsin", "everydaypractice'", "AdaExample", "2021", "Abstract"]
    assert state(match(tmp_path, pdf(page), name="Example_2021_Synthetic widgets in everyday practice")) == ("uncertain", ["widgets"])


def test_a_file_with_its_own_other_doi_is_another_work(tmp_path):
    page = [*WIDGETS_PAGE, "This refers to https://doi.org/10.5555/widgets.21"]
    assert state(match(tmp_path, pdf(page, subject="doi:10.5555/notice.22"))) == ("uncertain", ["widgets"])


@pytest.mark.parametrize("name", [
    "41598_2024_75882_MOESM1_ESM", "mmc1", "pnas.2308950121.sapp", "an4c03115_si_001", "ADVS-11-2404245-s001", "journal.pone.0123456.s002",
    "DataSheet1", "Data_Sheet_1", "sj-pdf-1-ehi-10.1177_1178", "btx249_supp", "supp_079317", "Smith supplementary material",
    "bmjopen-2024-093955.reviewer_comments", "Peer Review File", "Additional file 2", "rspb20212144_review_history", "reviewer_reportE24-05-0218",
])
def test_the_file_name_of_a_supplement_raises_doubt(tmp_path, name):
    page = [*WIDGETS_PAGE, "Abstract", *FILLER, DOI_LINE]
    assert state(match(tmp_path, pdf(page), name=name)) == ("uncertain", ["widgets"])


@pytest.mark.parametrize("name", ["s41598-024-75882-4", "1-s2.0-S0140673620300969-main", "Example 2021 - Synthetic widgets", "suppliers", "journal.pone.0123456"])
def test_the_file_name_of_an_article_raises_no_doubt(tmp_path, name):
    assert state(match(tmp_path, pdf(WIDGETS_PAGE), name=name)) == ("assigned", ["widgets"])


def test_a_work_about_supplements_can_be_the_work(tmp_path):
    vitamins = [{"ref_uid": "vitamins", "title": "Supplementary data in synthetic journals", "authors": ["Ada Example"], "year": 2021}]
    page = ["Supplementary data in synthetic journals", "Ada Example", "2021", "Abstract", *FILLER]
    assert state(match(tmp_path, pdf(page), references=vitamins, name="Example supplementary data")) == ("assigned", ["vitamins"])


@pytest.mark.parametrize("kind", ["pdf", "docx"])
def test_title_and_authors_alone_do_not_show_that_it_is_the_work(tmp_path, kind):
    """Many supplements begin like the article and never say what they are."""
    page = ["Synthetic widgets in everyday practice", *BY, "Contents", "1 More about widgets"]
    result = match(tmp_path, pdf(page) if kind == "pdf" else docx(*page), kind)
    assert state(result) == ("uncertain", ["widgets"])
    assert "could be a supplement" in result["reason"]


@pytest.mark.parametrize("sign", [
    "Abstract. A short text.", "Keywords: widgets", "1. Introduction", "Received 4 May 2021", "Published by Example Press", "Copyright The Authors",
])
def test_signs_of_a_publication_confirm_title_and_author(tmp_path, sign):
    assert state(match(tmp_path, pdf(["Synthetic widgets in everyday practice", *BY, sign]))) == ("assigned", ["widgets"])


@pytest.mark.parametrize("mark", ["?", "!"])
def test_a_title_can_end_with_any_mark(tmp_path, mark):
    question = [{**WIDGETS, "title": "What are synthetic widgets good for" + mark, "doi": None}]
    page = ["What are synthetic widgets", "good for" + mark, "Ada Example", "2021"]
    assert state(match(tmp_path, pdf(page), references=question)) == ("assigned", ["widgets"])


def test_the_title_can_come_last_on_the_page_if_the_doi_agrees(tmp_path):
    page = ["Example Journal (2021) 15:7", DOI_LINE, *FILLER * 20, "Synthetic widgets in", "everyday practice", "Ada Example"]
    assert state(match(tmp_path, pdf(page))) == ("assigned", ["widgets"])
    assert state(match(tmp_path, pdf([*page[:2], "Abstract", *page[2:], DOI_LINE + "Example Journal"]))) == ("assigned", ["widgets"])
    assert match(tmp_path, pdf([page[0], *page[2:]]))["state"] == "none"


def test_the_foot_of_a_long_first_page_is_read(tmp_path):
    page = ["Synthetic widgets in everyday practice", *BY, *["We describe widgets in many neutral words and give no further details."] * 80]
    assert state(match(tmp_path, pdf(page))) == ("uncertain", ["widgets"])
    result = match(tmp_path, pdf([*page, "Example Reports (2021) 15:7 https://doi.org/10.5555/widgets.21"]))
    assert state(result) == ("assigned", ["widgets"]) and "DOI" in result["reason"]


def test_a_metadata_title_can_have_html_entities(tmp_path):
    hyphen = [{**WIDGETS, "title": "High-performance synthetic widgets in practice", "doi": None}]
    page = ["Vol. 4 High-performance synthetic widgets in practice Ada Example 2021", *FILLER]
    assert state(match(tmp_path, pdf(page, title="High&#x02010;performance synthetic widgets in practice"), references=hyphen)) == ("assigned", ["widgets"])


def test_licence_lines_above_the_title_do_not_hide_it(tmp_path):
    licence = [f"Line {number} of a licence that permits use and distribution of the work." for number in range(1, 13)]
    assert state(match(tmp_path, pdf([*licence, *WIDGETS_PAGE, DOI_LINE]))) == ("assigned", ["widgets"])
    assert match(tmp_path, pdf([*licence, "Hinges in theory", "Someone Else", "We continue", *WIDGETS_PAGE[:1], "by Ada Example."]))["state"] != "assigned"


def test_the_article_type_in_the_title_line_does_not_matter(tmp_path):
    page = ["Comment: Synthetic widgets in", "everyday practice", "Ada Example", "2021", "Abstract", *FILLER]
    assert match(tmp_path, pdf([*page, DOI_LINE]))["state"] == "uncertain"  # It could also be a comment on the work.


def test_a_sentence_with_correction_on_a_web_page_is_no_correction(tmp_path):
    page = html("<h2>Synthetic widgets in everyday practice</h2><p>Ada Example</p><p>2021</p><p>Correct Metadata for</p>"
                "<p>correction will be reviewed by a staff member</p>",
                '<meta name="citation_title" content="Synthetic widgets in everyday practice"><meta name="citation_doi" content="10.5555/widgets.21">')
    assert state(match(tmp_path, page, "html")) == ("assigned", ["widgets"])


@pytest.mark.parametrize("heading", [
    "Zusatzmaterial", "Zusätzliches Material", "Anhang", "Korrektur zu:", "Berichtigung", "Stellungnahme zu", "Rezensionen", "Inhaltsverzeichnis", "Contents",
    "Matériel supplémentaire", "Annexe", "Rectificatif", "Comptes rendus", "Réponse à",
    "Material suplementario", "Anexo", "Corrección", "Respuesta a", "Reseñas",
    "Online Resource 1", "Internet Appendix for", "PRISMA 2020 Checklist", "Withdrawn", "Corrections", "In reply",
])
def test_headings_in_other_languages_and_forms(tmp_path, heading):
    page = [heading, "Synthetic widgets in everyday practice", "Ada Example", "2021", "Zusammenfassung", *FILLER]
    assert state(match(tmp_path, docx(*page), "docx")) == ("uncertain", ["widgets"])


def test_a_web_page_with_a_correction_is_not_the_work(tmp_path):
    head = f'<meta name="citation_title" content="{WIDGETS["title"]}">'
    page = html(f"<p>Correction</p><p>Open access</p><p>Share</p><p>Cite</p><h1>{WIDGETS['title']}</h1><p>Ada Example</p><p>2021</p>"
                "<p>In the originally published article there was an error in Figure 2.</p>", head)
    assert state(match(tmp_path, page, "html")) == ("uncertain", ["widgets"])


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
    ("van der Berg, P.", "PIET VAN DER BERG"), ("J. Weiß", "Jan Weiss"), ("Vosshall, L.", "Leslie B. Vosshalla,b,1"), ("Beyrent, E.", "Erika Beyrenta,b"),
    ("Pascaretti, M.", "MathieuPascaretti,[a, b] EliotStarck,[a]"),
])
def test_authors_are_found_however_they_are_printed(tmp_path, cited, printed):
    page = html(f"<h1>Synthetic widgets in everyday practice</h1><p>{printed}</p><p>2021</p>")
    references = [{**WIDGETS, "doi": None, "authors": [cited]}]
    assert state(match(tmp_path, page, "html", references)) == ("assigned", ["widgets"])


def test_a_preprint_with_its_arxiv_doi_belongs_to_the_journal_version(tmp_path):
    page = [*WIDGETS_PAGE, "https://doi.org/10.48550/arXiv.2105.01234"]
    assert state(match(tmp_path, pdf(page))) == ("assigned", ["widgets"])


@pytest.mark.parametrize("page", [
    ["International Review of Examples 4", "Synthetic widgets in everyday practice", "Ada Example", "Edited by: Some One", "Reviewed by: Some Two", "Received 2021"],
    ["Synthetic widgets in everyday practice", "Ada Example", "Abstract. A text.", "Else et al. (1998) and Other (2003) asked before.",
     "Since 1995 this has been known."],
    ["Error correction letters", "Synthetic widgets in everyday practice", "Ada Example", "Comments are welcome.", "Abstract"],
    ["Review of Synthetic Instruments 92, 2021", "Synthetic widgets in everyday practice", "Ada Example"],
    ["Synthetic widgets in everyday practice", "Ada Example", "2021", "Contents", "Chapter 1 Basics", "Chapter 2 More"],
    ["Synthetic widgets in everyday practice", "Ada Example", "To cite: Example A. 2021", "Supplemental material for this paper is", "available online.", "Abstract"],
    ["Synthetic widgets in everyday practice", "Ada Example", "Electronic supplementary material is available", "online at https://example.org.", "2021"],
    ["Example Congress 2021 Abstracts", "S7", "Synthetic widgets in everyday practice", "Ada Example"],
    ["Commentary", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Contents lists available at Example Direct", "Synthetic widgets in everyday practice", "Ada Example", "2021"],
    ["Citation: Example A (2021)", "Peer Review History: The journal recognizes the benefits of", "transparency.", "Synthetic widgets in everyday practice", "Ada Example", "Abstract"],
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


@pytest.mark.parametrize("line", ["12", "", "S", "supplement", "original version", "- 1 -"])
def test_pages_of_repeated_lines_do_not_take_long(tmp_path, line):
    many = [{**WIDGETS, "ref_uid": f"r{n}", "doi": None} for n in range(300)]
    page = html("".join(f"<p>{line}&nbsp;</p>" for _ in range(1500)) + f"<p>{WIDGETS['title']}</p>")
    path = tmp_path / "stored"
    path.write_bytes(page)
    evidence = {**file_evidence(path, "html", "x.html"), "kind": "pdf", "first": ((line + "\n") * 4000)[:1200] + WIDGETS["title"] + "\n" + (line + "\n") * 1000}
    started = time.perf_counter()
    match_reference(evidence, comparable(many))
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


def test_a_title_after_a_full_first_page_is_only_suggested(tmp_path):
    second = ["Synthetic widgets in everyday practice", "Ada Example", "2021"]
    assert state(match(tmp_path, pdf(["Cover sheet of a repository", *FILLER * 8], second))) == ("uncertain", ["widgets"])


@pytest.mark.parametrize("front", [[[]], [["Example Series"], []], [["Ada Example", "Widgets"]]])
def test_a_book_begins_after_its_cover(tmp_path, front):
    title_page = ["Ada Example", "Synthetic widgets in everyday practice", "Second edition", "Example Press"]
    assert state(match(tmp_path, pdf(*front, title_page, FILLER * 9))) == ("assigned", ["widgets"])


def test_the_doi_in_the_imprint_is_the_one_of_the_book(tmp_path):
    """The author stands within the title, so that only the DOI confirms it."""
    book = [{**WIDGETS, "title": "Widgets: foundations, applications and exercises"}]
    pages = [[], ["Widgets"], ["Widgets", "Ada Example", "Foundations, applications", "and exercises"]]
    imprint = ["Ada Example, Town", "ISBN 978-3-16-148410-0", "DOI 10.5555/widgets.21", *FILLER * 6]
    assert state(match(tmp_path, pdf(*pages, imprint, *[FILLER] * 60), references=book)) == ("assigned", ["widgets"])
    assert match(tmp_path, pdf(*pages, FILLER * 8, ["See https://doi.org/10.5555/widgets.21"]), references=book)["state"] != "assigned"


def test_a_data_set_in_the_text_is_not_the_article(tmp_path):
    data = {"ref_uid": "data", "title": "Synthetic widget measurements data set", "authors": ["Ada Example"], "year": 2021, "doi": "10.5555/data.21"}
    page = [*WIDGETS_PAGE, "Abstract. We measure widgets.", *FILLER, "Data availability", data["title"], "Ada Example", "https://doi.org/10.5555/data.21"]
    assert match(tmp_path, pdf(page), references=[WIDGETS, data])["candidates"] != ["data"]
    assert match(tmp_path, pdf(page), references=[data])["state"] != "assigned"


def test_an_imprint_with_two_dois_does_not_identify_the_edition(tmp_path):
    first = [{**WIDGETS, "ref_uid": "first", "year": 2019, "doi": "10.5555/first.19"}]
    pages = [["Synthetic widgets in everyday practice", "Ada Example", "Second edition"],
             ["ISBN 978-3-16-148410-0", "DOI 10.5555/second.24", "First edition DOI 10.5555/first.19", "Example Press 2024", *FILLER * 6]]
    assert match(tmp_path, pdf(*pages), references=first)["state"] != "assigned"


def test_a_later_edition_is_not_the_cited_one(tmp_path):
    page = ["Synthetic widgets in everyday practice", "Ada Example", "Second edition", "Example Press 2022", *FILLER]
    assert state(match(tmp_path, pdf(page), references=[{**WIDGETS, "doi": None}])) == ("uncertain", ["widgets"])
    assert state(match(tmp_path, pdf(page), references=[{**WIDGETS, "doi": None, "year": 2022}])) == ("assigned", ["widgets"])


@pytest.mark.parametrize("line", ["Also in this series", "Also by Ada Example", "Other titles in this series", "In derselben Reihe"])
def test_another_book_of_the_series_is_not_the_book(tmp_path, line):
    pages = [["Hinges in theory", "Someone Else"], [line, "Synthetic widgets in everyday practice", "Ada Example", "Example Press 2021"], FILLER * 9]
    assert match(tmp_path, pdf(*pages))["state"] != "assigned"


def test_outdated_metadata_do_not_count_because_the_text_cites_the_work(tmp_path):
    page = ["Hinges for the next generation", "Ada Example, Bo Sample", "2021", "Abstract", "We extend our work Synthetic widgets in everyday practice to hinges.", *FILLER]
    assert match(tmp_path, pdf(page, title=WIDGETS["title"], author="Ada Example"))["state"] != "assigned"
    page = ["Review essay: Synthetic widgets in everyday practice", "Someone Else", "Ada Example has written a book.", "2021", *FILLER]
    assert match(tmp_path, pdf(page, title=WIDGETS["title"]))["state"] != "assigned"


@pytest.mark.parametrize("line", ["2", "II", "Part 2", "Volume 2", "Band 2"])
def test_a_sequel_with_its_number_in_the_next_line_is_another_work(tmp_path, line):
    page = ["Synthetic widgets in everyday practice", line, "Ada Example", "2021", "Abstract", *FILLER]
    assert state(match(tmp_path, pdf(page), references=[{**WIDGETS, "doi": None}])) == ("uncertain", ["widgets"])


@pytest.mark.parametrize("name", ["West_2021_systematic_review", "Example 2021 A review of widgets", "Executive summary"])
def test_ordinary_words_in_a_file_name_raise_no_doubt(tmp_path, name):
    assert state(match(tmp_path, pdf(WIDGETS_PAGE), name=name)) == ("assigned", ["widgets"])


def test_a_price_in_the_abstract_is_no_review(tmp_path):
    page = [*WIDGETS_PAGE[:3], "Abstract. Widgets cost $500 and are described on 238 pages.", *FILLER]
    assert state(match(tmp_path, pdf(page))) == ("assigned", ["widgets"])


def test_a_corrected_original_is_the_work(tmp_path):
    page = [*WIDGETS_PAGE, "Abstract", "This article has now been corrected.", *FILLER]
    assert state(match(tmp_path, pdf(page))) == ("assigned", ["widgets"])


SITE = "https://www.example.org/lexikon/"
NAMED = [
    {"ref_uid": "element", "title": "Chemisches Element", "authors": ["Example AG"], "year": 2020, "cited_url": SITE + "Chemisches_Element.html"},
    {"ref_uid": "molecule", "title": "Molekül", "authors": ["Example AG"], "year": 2020, "cited_url": SITE + "Molek%C3%BCl.html"},
    {"ref_uid": "forces", "title": "Zwischenmolekulare Kräfte", "authors": ["Example AG"], "year": 2020, "url": SITE + "Kraefte.html"},
    {"ref_uid": "theory", "title": "Molekulare Theorie: Eine Einführung", "authors": ["Müller, Lutz"], "year": 2015, "doi": "10.5555/theory"},
    {"ref_uid": "old", "title": "Chemie: Grundlagen und Aufbauwissen", "authors": ["Tester, Peter"], "year": 2015},
]
MENU = ["Über example.org", "Inhaltsverzeichnis", "Read everything about our portal.", "Copyright 1995-2022 Example AG", *FILLER]
ELEMENT = [*MENU, "Home", "Search", "Menu", "Shop", "News", "Jobs", "Help", "Chemisches Element", "This page explains it."]


@pytest.mark.parametrize("name, uid", [
    ("Example_2020_Chemisches_Element", "element"), ("Example_2020_Molekuel", "molecule"), ("Example 2020 Zwischenmolekulare Kräfte", "forces"),
])
def test_a_printed_web_page_is_known_by_its_file_name_and_its_site(tmp_path, name, uid):
    title = next(reference["title"] for reference in NAMED if reference["ref_uid"] == uid)
    page = [title if line == "Chemisches Element" else line for line in ELEMENT]
    result = match(tmp_path, docx(*page), "docx", NAMED, name)
    assert state(result) == ("assigned", [uid])
    assert "web page" in result["reason"]
    for other in ([], MENU, [line.replace("example.org", "another site") for line in page], [*MENU, *FILLER * 4, f"All about {title}."]):
        assert match(tmp_path, docx(*other), "docx", NAMED, name)["state"] != "assigned"


@pytest.mark.parametrize("name", [
    "Mueller_Lutz_Molekulare_Theorie_2015", "Müller - 2015 - Molekulare Theorie Eine Einführung", "Mueller_2015_Molekulare_Theorie_Kapitel_3", "Tester_Peter_Chemie_2015",
])
def test_the_file_name_of_a_book_is_only_a_hint(tmp_path, name):
    """Chapters, samples and reviews are named like the book, and carry its title in their running heads."""
    page = ["Molekulare Theorie", "3 Bindungen", "Chemie", "Copyright 2015 Example Press", *FILLER]
    assert match(tmp_path, pdf(page, FILLER * 9), references=NAMED, name=name)["state"] == "uncertain"


@pytest.mark.parametrize("name, page", [
    ("Chemisches_Element", ELEMENT), ("Example_Chemisches_Element", ELEMENT), ("2020_Chemisches_Element", ELEMENT), ("Example_2019_Chemisches_Element", ELEMENT),
    ("Example_2020", ELEMENT), ("Example_2020_Chemisches", ELEMENT), ("Example_2020_Chemisches_Element_Supplement", ELEMENT),
    ("Example_2020_Chemisches_Element_SI", ELEMENT), ("Example_2020_Chemisches_Element", ["Correction", *ELEMENT]),
    ("Example_2020_Chemisches_Element", ["Supporting Information", *ELEMENT]),
    ("Review_of_Example_2020_Chemisches_Element", ELEMENT), ("Example_2020_Chemisches_Element_Rezension", ELEMENT),
])
def test_an_incomplete_or_contradicted_file_name_does_not_assign(tmp_path, name, page):
    assert match(tmp_path, pdf(page), references=NAMED, name=name)["state"] != "assigned"


def test_a_file_name_does_not_outweigh_what_the_file_says(tmp_path):
    named = "Mueller_2015_Molekulare_Theorie"
    assert match(tmp_path, pdf(MENU, subject="doi:10.5555/other"), references=NAMED, name=named)["state"] == "uncertain"
    assert state(match(tmp_path, pdf(WIDGETS_PAGE), references=[*NAMED, WIDGETS], name=named)) == ("assigned", ["widgets"])


def test_a_web_page_with_its_own_title_is_not_what_its_file_name_says(tmp_path):
    page = html("<h1>Our summer reading list</h1><p>Copyright 2021 example.org</p><p>Chemisches Element</p>", "<title>Reading list</title>")
    assert match(tmp_path, page, "html", NAMED, "Example_2020_Chemisches_Element")["state"] != "assigned"


@pytest.mark.parametrize("count, listed, expected", [(9, 212, "uncertain"), (60, 212, "uncertain"), (60, 58, "assigned"), (220, 212, "assigned")])
def test_the_front_matter_of_a_book_is_not_the_book(tmp_path, count, listed, expected):
    pages = [["Synthetic widgets in everyday practice"], ["Synthetic widgets in everyday practice", "Ada Example", "Example Press"],
             ["Example Press 2021", "ISBN 978-3-16-148410-0", "DOI 10.5555/widgets.21"],
             ["Contents", "1 Introduction . . . 1", *(f"{n} More about widgets . . . {listed - 20 + n}" for n in range(2, 20))]]
    result = match(tmp_path, pdf(*pages, *[FILLER] * (count - len(pages))))
    assert state(result) == (expected, ["widgets"]), result


@pytest.mark.parametrize("head, body", [
    ('<meta name="citation_isbn" content="978-3-16-148410-0">', ""), ('<meta property="og:type" content="book">', ""), ("", "<p>ISBN (print): 978-3-16-148410-0</p>"),
])
def test_the_page_of_a_publisher_about_a_book_is_not_the_book(tmp_path, head, body):
    page = html(f"<h1>{WIDGETS['title']}</h1><p>Ada Example</p><p>2021</p>{body}",
                f'<meta name="citation_title" content="{WIDGETS["title"]}"><meta name="citation_doi" content="10.5555/widgets.21">{head}')
    assert state(match(tmp_path, page, "html")) == ("uncertain", ["widgets"])


@pytest.mark.parametrize("line", ["Chapter 3", "Kapitel 3", "Related research article", "See related article", "Notice of retraction", "Leserbrief zu",
                                  "Commentaire sur", "Invited commentary", "Statistical analysis plan"])
def test_more_lines_above_the_title_raise_doubt(tmp_path, line):
    page = [line, "Synthetic widgets in everyday practice", "Ada Example", "2021", "Abstract", *FILLER, DOI_LINE]
    assert match(tmp_path, pdf(page))["state"] != "assigned"


def test_two_references_that_a_file_name_fits_are_left_to_the_user(tmp_path):
    twice = [NAMED[0], {**NAMED[0], "ref_uid": "again"}]
    assert state(match(tmp_path, pdf(ELEMENT), references=twice, name="Example_2020_Chemisches_Element")) == ("several", ["element", "again"])


@pytest.mark.parametrize("content, reason", [
    (pdf(["Something else entirely", "Nobody Known", "2021", *FILLER]), "No reference"),
    (pdf([]), "no readable text"),
    (pdf([], title="Scan_20261228_0001"), "no readable text"),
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


def test_a_chapter_that_names_its_book_in_the_citation_is_not_the_book(tmp_path):
    page = ["Widgets at sea", "Bo Sample", "SAMPLE, B. Widgets at sea. In: EXAMPLE, A., ed.", "Synthetic widgets in everyday practice [online]. Town: Example Press, 2021.", *FILLER]
    assert match(tmp_path, pdf(page, title="Synthetic widgets in everyday practice", author="Ada Example"))["state"] != "assigned"


def test_the_type_of_a_web_page_says_that_it_is_about_a_book(tmp_path):
    head = '<meta name="DC.Type" content="Text.Book"><meta name="citation_title" content="Synthetic widgets in everyday practice"><meta name="citation_doi" content="10.5555/widgets.21">'
    assert match(tmp_path, html("<h1>Synthetic widgets in everyday practice</h1><p>Ada Example</p><p>2021</p>", head), "html")["state"] == "uncertain"


@pytest.mark.parametrize("ending", ["/full", "/html", "/full/html", "/pdf", "/abstract", "/FULL"])
def test_the_ending_of_a_web_address_is_no_part_of_the_doi(tmp_path, ending):
    reference = {**WIDGETS, "doi": f"10.5555/widgets.21{ending}"}
    page = pdf(WIDGETS_PAGE, subject="doi:10.5555/widgets.21")
    result = match(tmp_path, page, references=[reference])
    assert state(result) == ("assigned", ["widgets"]) and "DOI" in result["reason"]


def test_a_doi_of_repeated_endings_does_not_take_long(tmp_path):
    started = time.perf_counter()
    match(tmp_path, pdf(WIDGETS_PAGE, ["ISBN 978-3-16-148410-0", "10.5555/a" + "/pdf" * 25_000 + "x"], ["10.5555/a" + "/pdf" * 25_000]))
    assert time.perf_counter() - started < 2


def test_an_ending_that_is_the_whole_doi_stays(tmp_path):
    reference = {**WIDGETS, "doi": "10.5555/html"}
    assert match(tmp_path, pdf(WIDGETS_PAGE, subject="doi:10.5555/pdf"), references=[reference])["state"] == "uncertain"


@pytest.mark.parametrize("body, head", [
    ("<p>" + "\u2057" * 3900 + "</p><h1>Synthetic widgets in everyday practice</h1>", '<meta name="citation_doi" content="10.5555/widgets.21">'),
    ("<p>Text</p>", ('<meta name="dc.title" content="' + "\u2057" * 500 + '">') * 30),
    ("<p>Text</p>", ('<meta name="dc.title" content="' + "." * 500 + '">') * 4000),
    ("<p>Text</p>", '<meta name="dc.title" content="web">' * 4000),
])
def test_marks_and_titles_without_end_do_not_take_long(tmp_path, body, head):
    path = tmp_path / "stored"
    known = '<meta name="citation_title" content="Synthetic widgets in everyday practice"><meta name="citation_doi" content="10.5555/widgets.21">'
    path.write_bytes(html(body, head + known))
    evidence = file_evidence(path, "html", "file.html")
    started = time.perf_counter()
    match_reference(evidence, comparable(REFERENCES))
    assert time.perf_counter() - started < 1
