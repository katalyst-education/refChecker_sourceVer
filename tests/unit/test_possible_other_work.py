"""A database match for a cited web page of an organization can be another work (QA B91)."""
import pytest

from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.utils.correction_patch import _identity_unresolved

PAGE = {"title": "Example General License, Version 3", "authors": ["Example Software Foundation"], "year": 2007,
        "url": "https://www.example.org/licenses/v3.html"}
ARTICLE = {"title": "Die Example General License, Version 3", "authors": [{"name": "Axel Muster"}, {"name": "Andreas Beispiel"}],
           "year": 2007, "journal": "Computer und Recht", "externalIds": {"DOI": "10.1000/cr.2007.1"}}


def _assess(cited, found):
    checker = object.__new__(EnhancedHybridReferenceChecker)
    return checker._assess_candidate_identity(cited, found)


def test_an_article_about_a_cited_page_is_marked_and_offers_no_correction():
    identity = _assess(PAGE, ARTICLE)
    assert (identity["status"], identity.get("possible_other_work")) == ("same_work", True)
    assert _identity_unresolved({"candidate_identity_assessment": identity}, [])


def test_a_date_placeholder_in_the_venue_is_no_venue():
    assert _assess({**PAGE, "venue": "n.d."}, ARTICLE).get("possible_other_work") is True


@pytest.mark.parametrize("cited", [
    {"authors": ["Axel Muster"]}, {"authors": ["Erika Falsch", "Otto Falsch"]}, {"journal": "Computer und Recht"},
    {"doi": "10.1000/cr.2007.1"}, {"url": "https://www.example.org/report.pdf"}, {"url": None}, {"pages": "121-128"},
], ids=lambda change: "-".join(change))
def test_other_citations_keep_their_correction(cited):
    identity = _assess({**PAGE, **cited}, ARTICLE)
    assert "possible_other_work" not in identity


def test_the_mark_changes_nothing_else():
    marked = _assess(PAGE, ARTICLE)
    marked.pop("possible_other_work")
    assert marked == _assess({**PAGE, "pages": "121-128"}, ARTICLE)
