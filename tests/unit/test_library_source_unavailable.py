"""The library tells a source that did not answer from a record that was not found (B43)."""

import asyncio
import json
from pathlib import Path

import pytest

from backend.database import Database
from backend.user_verdict import apply_user_verdict

CASES = json.loads((Path(__file__).parents[1] / "fixtures" / "source_unavailable_cases.json").read_text(encoding="utf-8"))


@pytest.fixture
def library(tmp_path):
    database = Database(str(tmp_path / "library.db"))
    asyncio.run(database.init_db())
    return database


def _only_row(database):
    [row] = asyncio.run(database.list_verified_references())
    return row


# The status of a row can hide its outage behind another error; the library still names it.
LIBRARY_CASES = [case for case in CASES if case["name"] not in ("real error beside a provider failure", "never checked")]


def test_an_outage_beside_another_error_is_named(library):
    asyncio.run(library.upsert_verified_reference({
        "title": "Synthetic widgets in practice", "status": "error", "errors": [
            {"error_type": "citation_placeholder"}, {"error_type": "unverified", "verification_reason": "provider_failure"}]}))
    assert _only_row(library)["source_unavailable"] is True


@pytest.mark.parametrize("case", LIBRARY_CASES, ids=lambda case: case["name"])
def test_a_row_says_whether_a_source_did_not_answer(library, case):
    reference = {"title": "Synthetic widgets in practice", "authors": ["Ada Example"], "year": 2021, **case["reference"]}
    asyncio.run(library.upsert_verified_reference(reference))
    row = _only_row(library)
    assert row["source_unavailable"] is case["unavailable"]
    assert "result_json" not in row


def test_the_latest_result_decides(library):
    reference = {"title": "Synthetic widgets in practice", "authors": ["Ada Example"], "year": 2021, "status": "unverified"}
    for reason, unavailable in (("timeout", True), ("no_match", False)):
        errors = [{"error_type": "unverified", "verification_reason": reason}]
        asyncio.run(library.upsert_verified_reference({**reference, "errors": errors}))
        assert _only_row(library)["source_unavailable"] is unavailable


def test_the_latest_result_says_whether_the_cited_page_could_not_be_read(library):
    reference = {"title": "Synthetic project page", "authors": ["Ada Example"], "year": 2024, "status": "unverified"}
    for reason, unreadable in (("url_access_failed", True), ("no_match", False), ("provider_failure", False)):
        errors = [{"error_type": "unverified", "verification_reason": reason}]
        asyncio.run(library.upsert_verified_reference({**reference, "errors": errors}))
        assert _only_row(library)["page_unreadable"] is unreadable


def test_a_page_behind_a_login_could_not_be_read(library):
    finding = {"error_type": "authentication_required", "verification_reason": "authentication_required", "is_warning": True}
    asyncio.run(library.upsert_verified_reference({
        "title": "Synthetic project page", "authors": ["Ada Example"], "year": 2024, "status": "warning", "warnings": [finding]}))
    assert _only_row(library)["page_unreadable"] is True


@pytest.mark.parametrize(("reason", "note"), [
    ("timeout", "source_unavailable"), ("url_access_failed", "page_unreadable"), ("no_match", None)])
def test_the_decision_of_the_user_keeps_the_reason_of_the_check(library, reason, note):
    reference = {"title": "Synthetic widgets in practice", "authors": ["Ada Example"], "year": 2021, "status": "unverified",
                 "errors": [{"error_type": "unverified", "verification_reason": reason}]}
    asyncio.run(library.upsert_verified_reference(apply_user_verdict(reference, "unverified")))
    row = _only_row(library)
    assert [name for name in ("source_unavailable", "page_unreadable") if row[name]] == ([note] if note else [])


def test_a_malformed_finding_does_not_block_the_library(library):
    asyncio.run(library.upsert_verified_reference({"title": "Synthetic widgets in practice", "status": "unverified"}))

    async def damage():
        import aiosqlite

        async with aiosqlite.connect(library.db_path) as db:
            await db.execute("UPDATE verified_reference_identity SET result_json = ?",
                             (json.dumps({"status": "verified", "warnings": [None, "x"]}),))
            await db.commit()

    asyncio.run(damage())
    assert _only_row(library)["page_unreadable"] is False


def test_an_unreadable_stored_result_names_no_outage(library):
    async def damage():
        import aiosqlite

        await library.upsert_verified_reference({"title": "Synthetic widgets in practice", "status": "unverified"})
        async with aiosqlite.connect(library.db_path) as db:
            await db.execute("UPDATE verified_reference_identity SET result_json = '{broken'")
            await db.commit()

    asyncio.run(damage())
    row = _only_row(library)
    assert (row["source_unavailable"], row["page_unreadable"]) == (False, False)
