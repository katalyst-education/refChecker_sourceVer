"""A correction with the title of its article is not the cited article."""

import pytest

from refchecker.checkers.crossref import CrossRefReferenceChecker

TITLE = "Synthetic enzymatic widgets and their performance in cold storage"
REFERENCE = {"title": TITLE, "authors": ["Ada Example"], "year": 2025}


def work(doi, title=TITLE, updates=None, kind="erratum"):
    found = {"DOI": doi, "title": [title], "type": "journal-article", "author": [{"given": "Ada", "family": "Example"}],
             "published": {"date-parts": [[2025, 11]]}}
    return {**found, "update-to": [{"DOI": updates, "type": kind}]} if updates else found


ARTICLE = work("10.5555/article")


def verified_doi(monkeypatch, results, reference=REFERENCE):
    checker = CrossRefReferenceChecker()
    monkeypatch.setattr(checker, "search_works", lambda *args, **kwargs: results)
    monkeypatch.setattr(checker, "search_works_bibliographic", lambda *args, **kwargs: [])
    found, _, _ = checker.verify_reference(reference)
    return found and found["DOI"]


@pytest.mark.parametrize("kind", ["erratum", "correction", "retraction", "expression_of_concern"])
def test_the_article_is_found_and_not_its_notice(monkeypatch, kind):
    notice = work("10.5555/notice", updates="10.5555/ARTICLE", kind=kind)
    for results in ([notice, ARTICLE], [ARTICLE, notice]):
        assert verified_doi(monkeypatch, results) == "10.5555/article"


def test_a_cited_notice_is_still_found(monkeypatch):
    title = "Correction: " + TITLE
    notice = work("10.5555/notice", title=title, updates="10.5555/article")
    assert verified_doi(monkeypatch, [ARTICLE, notice], {**REFERENCE, "title": title}) == "10.5555/notice"


def test_a_notice_without_its_article_stays_a_result(monkeypatch):
    assert verified_doi(monkeypatch, [work("10.5555/notice", updates="10.5555/article")]) == "10.5555/notice"


PLACED_ARTICLE = {**ARTICLE, "container-title": ["Example Science"], "volume": "28", "issue": "11", "article-number": "113802", "page": "113802"}
PLACED_NOTICE = {**work("10.5555/notice", updates="10.5555/article"),
                 "container-title": ["Example Science"], "volume": "28", "issue": "12", "article-number": "114109", "page": "114109"}


@pytest.mark.parametrize("cited, expected", [
    ({"volume": "28", "issue": "12", "pages": "114109"}, "10.5555/notice"), ({"volume": "28", "issue": "12"}, "10.5555/notice"),
    ({"volume": "28", "article_number": "114109"}, "10.5555/notice"), ({"volume": "28", "issue": "11", "pages": "113802"}, "10.5555/article"),
    ({"volume": "28"}, "10.5555/article"), ({}, "10.5555/article"),
])
def test_issue_and_page_tell_whether_the_notice_is_cited(monkeypatch, cited, expected):
    reference = {**REFERENCE, "venue": "Example Science", **cited}
    for results in ([PLACED_NOTICE, PLACED_ARTICLE], [PLACED_ARTICLE, PLACED_NOTICE]):
        checker = CrossRefReferenceChecker()
        for found_by_title in (results, []):  # Otherwise by volume and page.
            monkeypatch.setattr(checker, "search_works", lambda *args, **kwargs: found_by_title)
            monkeypatch.setattr(checker, "search_works_bibliographic", lambda *args, **kwargs: results)
            if not found_by_title and cited.keys() <= {"volume", "issue"} and cited:
                continue
            found, _, _ = checker.verify_reference(reference)
            assert found and found["DOI"] == expected


def test_a_place_that_contradicts_the_notice_counts_against_it(monkeypatch):
    bare = {key: value for key, value in PLACED_ARTICLE.items() if key not in {"volume", "issue", "page", "article-number"}}
    reference = {**REFERENCE, "volume": "28", "issue": "11"}
    assert verified_doi(monkeypatch, [PLACED_NOTICE, bare], reference) == "10.5555/article"


def test_titles_in_other_scripts_are_compared(monkeypatch):
    article, notice = work("10.5555/article", title="合成酵素"), work("10.5555/notice", title="别的标题", updates="10.5555/article")
    assert verified_doi(monkeypatch, [article, notice], {**REFERENCE, "title": "别的标题"}) == "10.5555/notice"


@pytest.mark.parametrize("updates", [5, "10.5555/article", {"DOI": "10.5555/article"}, [5], [{"DOI": 7, "type": ["erratum"]}], [{"type": "erratum"}]])
def test_unusual_records_do_not_stop_the_check(monkeypatch, updates):
    assert verified_doi(monkeypatch, [{**ARTICLE, "update-to": updates}]) == "10.5555/article"


def test_two_notices_about_each_other_are_not_both_dropped(monkeypatch):
    assert verified_doi(monkeypatch, [work("10.5555/one", updates="10.5555/two"), work("10.5555/two", updates="10.5555/one")])


def test_a_new_version_is_no_notice(monkeypatch):
    version = work("10.5555/version.2", updates="10.5555/article", kind="new_version")
    assert verified_doi(monkeypatch, [version, ARTICLE]) == "10.5555/version.2"


def test_searches_ask_for_what_a_record_updates(monkeypatch):
    checker, asked = CrossRefReferenceChecker(), []
    monkeypatch.setattr(checker, "_request_works", lambda endpoint, params, **kwargs: asked.append(params["select"].split(",")) or [])
    checker._search_works_uncached("widgets")
    checker._search_works_bibliographic_uncached("Example A. Widgets. 2025")
    assert len(asked) == 2 and all("update-to" in fields for fields in asked)
