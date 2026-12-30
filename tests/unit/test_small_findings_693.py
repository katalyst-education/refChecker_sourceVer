"""Findings of the check on 693d7ae2: size limit, generic titles, and volumes in the venue (QA B103, B104, B87)."""
import asyncio

import pytest

from backend import main
from backend.check_failures import classify_failure
from backend.database import Database
from backend.document_xml import DocumentXmlBudgetExceeded, UnsupportedCompression
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker


@pytest.mark.parametrize("error, failure_class", [
    (DocumentXmlBudgetExceeded("too large"), "document_too_large"), (UnsupportedCompression("LZMA"), "unreadable_file")])
def test_a_document_of_a_batch_names_the_size_limit_as_the_cause(monkeypatch, error, failure_class):
    async def check(_id):
        return {"id": 1}

    def refuse(_path):
        raise error

    monkeypatch.setattr(main.db, "get_check_by_id", check)
    monkeypatch.setattr(main, "_maybe_convert_to_text", refuse)
    with pytest.raises(ValueError) as raised:
        asyncio.run(main._convert_document(1, "paper.docx"))
    assert classify_failure(raised.value) == failure_class


INTRODUCTION = {"title": "Introduction", "authors": ["Ute Muster", "Michael Beispiel"], "year": 2009,
                "venue": "Synthetic Games: Mechanisms and Effects"}


def _status(cited, found):
    return object.__new__(EnhancedHybridReferenceChecker)._assess_candidate_identity(cited, found)["status"]


def test_a_generic_title_without_authors_in_another_book_is_another_work():
    assert _status(INTRODUCTION, {"title": "Introduction", "venue": "Geochemistry", "year": 2009}) == "wrong_match"


def test_the_book_of_a_generic_title_can_be_cited_as_booktitle():
    cited = {**INTRODUCTION, "booktitle": INTRODUCTION["venue"], "venue": ""}
    assert _status(cited, {"title": "Introduction", "venue": "Geochemistry", "year": 2009}) == "wrong_match"


@pytest.mark.parametrize("cited, found", [
    ({}, {"venue": "Synthetic Games: Mechanisms and Effects"}), ({}, {}), ({"venue": ""}, {"venue": "Geochemistry"}),
    ({}, {"venue": "Geochemistry", "authors": [{"name": "Ute Muster"}]}),
    ({"title": "Mechanisms of Synthetic Games in Schools"}, {"title": "Mechanisms of Synthetic Games in Schools", "venue": "Geochemistry"}),
    ({"doi": "10.1000/x.1"}, {"venue": "Geochemistry", "externalIds": {"DOI": "10.1000/x.1"}}),
])
def test_other_matches_stay(cited, found):
    assert _status({**INTRODUCTION, **cited}, {"title": "Introduction", "year": 2009, **found}) != "wrong_match"


SPRINGER = "Springer Science and Business Media Deutschland GmbH"


@pytest.mark.parametrize("before, now, warns", [
    ("Nature", "Nature 521", False), ("Nature", "Nature", False), ("Nature", "Science", True),
    (SPRINGER, f"2694 CCIS, {SPRINGER}", False), (f"Vol. 2694 CCIS, {SPRINGER}", SPRINGER, False),
    ("Lab Technical Report 2007-01", "Lab Technical Report 2007-01. Lab", False),
    ("ICT for Systems (Smart Innovation)", "ICT for Systems", False),
    ("Journal of Physics", "Journal of Physics: Condensed Matter", True), ("Lancet", "Lancet, Oncology", True),
    ("Lab Technical Report 2007-01", "Lab Technical Report 2007-01, Lab", False),
    ("Nature", "Nature Communications", True), ("Nature Communications", "Nature", True),
    ("Physical Review A", "Physical Review", True), (f"2694 CCIS, {SPRINGER}", f"16483 LNCS, {SPRINGER}", True),
])
def test_the_same_venue_read_differently_is_no_other_citation(tmp_path, before, now, warns):
    database = Database(str(tmp_path / "seen.db"))
    cited = {"title": "Deep synthetic learning of widgets", "authors": ["Yann Muster"], "year": 2015, "venue": before}

    async def compare():
        await database.init_db()
        await database.upsert_verified_reference({**cited, "doi": "10.1000/nature.1", "status": "verified"})
        return await database.cross_check_seen_refs({**cited, "venue": now})

    assert [d["field"] for entry in asyncio.run(compare()) for d in entry["diffs"]] == (["venue"] if warns else [])
