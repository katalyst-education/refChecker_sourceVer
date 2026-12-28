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


def test_a_new_version_is_no_notice(monkeypatch):
    version = work("10.5555/version.2", updates="10.5555/article", kind="new_version")
    assert verified_doi(monkeypatch, [version, ARTICLE]) == "10.5555/version.2"


def test_searches_ask_for_what_a_record_updates(monkeypatch):
    checker, asked = CrossRefReferenceChecker(), []
    monkeypatch.setattr(checker, "_request_works", lambda endpoint, params, **kwargs: asked.append(params["select"].split(",")) or [])
    checker._search_works_uncached("widgets")
    checker._search_works_bibliographic_uncached("Example A. Widgets. 2025")
    assert len(asked) == 2 and all("update-to" in fields for fields in asked)
