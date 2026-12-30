"""Adding references from earlier checks restores what is missing and leaves the rest alone (B61).

Real on-disk SQLite.
"""

import asyncio
import json
import sqlite3

import pytest

from backend import library_check_removal
from backend.database import Database

WIDGETS = {"title": "Synthetic widgets in practice", "authors": ["Ada Example"], "year": 2021,
           "doi": "10.5555/widgets", "status": "unverified"}
GADGETS = {"title": "Synthetic gadgets at rest", "authors": ["Bo Sample"], "year": 2019, "status": "unverified"}
REPORT = {"title": "Synthetic annual measurements", "authors": ["Cy Sample"], "year": 2020, "status": "unverified"}


@pytest.fixture
def library(tmp_path):
    database = Database(str(tmp_path / "library.db"))
    asyncio.run(database.init_db())
    return database


def _sql(database, statement, *params):
    with sqlite3.connect(database.db_path) as con:
        con.row_factory = sqlite3.Row
        con.text_factory = lambda text: text.decode("utf-8", "replace")
        return [dict(row) for row in con.execute(statement, params).fetchall()]


def _check(database, refs, finished, title="Synthetic paper", store=True):
    """A finished check; its library rows carry the time at which it ran."""
    async def run():
        check_id = await database.create_pending_check(title, "synthetic.txt", "file")
        await database.update_check_results(
            check_id=check_id, paper_title=title, total_refs=len(refs), errors_count=0, warnings_count=0,
            suggestions_count=0, unverified_count=len(refs), refs_with_errors=0, refs_with_warnings_only=0,
            refs_verified=0, results=refs, status="completed", completed_at=finished)
        return check_id

    before = {row["identity_key"] for row in _rows(database).values()}
    check_id = asyncio.run(run())
    _sql(database, "UPDATE verified_reference_identity SET last_seen = ? WHERE last_seen_check_id = ?", finished, check_id)
    _sql(database, "UPDATE verified_reference_identity SET first_seen = ? WHERE last_seen_check_id = ? AND identity_key "
                   "NOT IN (SELECT value FROM json_each(?))", finished, check_id, json.dumps(sorted(before)))
    return check_id


def _rows(database):
    return {row["identity_key"]: row for row in _sql(database, "SELECT * FROM verified_reference_identity")}


def _sightings(database):
    return {(row["identity_key"], row["check_id"]) for row in _sql(database, "SELECT * FROM verified_reference_sighting")}


def _restore(database):
    return asyncio.run(database.backfill_seen_references())


def test_a_complete_library_stays_exactly_as_it_is(library):
    _check(library, [WIDGETS, GADGETS], "2024-01-01 10:00:00", "First")
    _check(library, [WIDGETS], "2024-02-01 10:00:00", "Second")
    before, sightings = _rows(library), _sightings(library)
    result = _restore(library)
    assert (result["inserted"], result["updated"], result["errors"]) == (0, 3, 0)
    assert _rows(library) == before
    assert _sightings(library) == sightings


def test_an_older_saved_result_does_not_replace_a_newer_one(library):
    first = _check(library, [WIDGETS], "2024-01-01 10:00:00")
    asyncio.run(library.upsert_verified_reference({**WIDGETS, "status": "verified", "venue": "Rechecked"}, check_id=first))
    before = _rows(library)
    _restore(library)
    assert _rows(library) == before


def test_a_removed_check_returns_with_its_own_time_and_order(library):
    old = _check(library, [WIDGETS, GADGETS], "2024-01-01 10:00:00", "Old")
    _check(library, [WIDGETS], "2024-02-01 10:00:00", "New")
    before, sightings = _rows(library), _sightings(library)
    order = [row["identity_key"] for row in asyncio.run(library.list_verified_references())]
    assert asyncio.run(library_check_removal.remove(library, old)) == {"removed": 1, "kept": 1}

    result = _restore(library)
    assert (result["inserted"], result["updated"]) == (1, 2)
    assert _rows(library) == before
    assert _sightings(library) == sightings
    assert [row["identity_key"] for row in asyncio.run(library.list_verified_references())] == order


def test_only_the_count_of_a_shared_row_changes(library):
    """The newest check left the row: it is counted again, the row keeps what it says now."""
    _check(library, [WIDGETS], "2024-01-01 10:00:00", "Old")
    new = _check(library, [WIDGETS], "2024-02-01 10:00:00", "New")
    asyncio.run(library_check_removal.remove(library, new))
    [before] = _rows(library).values()
    _restore(library)
    [after] = _rows(library).values()
    assert (before["times_seen"], after["times_seen"]) == (1, 2)
    assert {**after, "times_seen": 1} == before
    assert {check for _, check in _sightings(library)} == {1, new}


def test_an_emptied_library_is_rebuilt_in_the_order_of_the_checks(library):
    """A check that ran again later is the newest one although its number is lower."""
    rerun = _check(library, [{**WIDGETS, "venue": "Newest"}], "2024-03-01 10:00:00", "Ran again")
    other = _check(library, [{**WIDGETS, "venue": "Older"}, GADGETS], "2024-02-01 10:00:00", "Other")
    asyncio.run(library.clear_verified_references())
    for _ in range(2):
        _restore(library)
        widgets, gadgets = sorted(_rows(library).values(), key=lambda row: -row["times_seen"])
        assert (widgets["first_seen"], widgets["last_seen"]) == ("2024-02-01 10:00:00", "2024-03-01 10:00:00")
        assert (widgets["venue"], widgets["last_seen_check_id"], widgets["last_seen_paper_title"]) == ("Newest", rerun, "Ran again")
        assert (gadgets["first_seen"], gadgets["last_seen"], gadgets["last_seen_check_id"]) == (
            "2024-02-01 10:00:00", "2024-02-01 10:00:00", other)
        assert (widgets["times_seen"], gadgets["times_seen"]) == (2, 1)


@pytest.mark.parametrize("finished, expected", [
    (None, "2023-05-05 05:05:05"), ("garbage", "2023-05-05 05:05:05"),
    ("2024-01-01T11:00:00+01:00", "2024-01-01 10:00:00"),
])
def test_the_time_of_a_check_is_read_from_what_was_saved(library, finished, expected):
    check_id = _check(library, [WIDGETS], "2024-01-01 10:00:00")
    _sql(library, "UPDATE check_history SET completed_at = ?, started_at = NULL, timestamp = '2023-05-05 05:05:05' "
                  "WHERE id = ?", finished, check_id)
    asyncio.run(library.clear_verified_references())
    _restore(library)
    [row] = _rows(library).values()
    assert (row["first_seen"], row["last_seen"]) == (expected, expected)


def test_a_check_that_finishes_meanwhile_is_not_overwritten(library, monkeypatch):
    _check(library, [{**WIDGETS, "venue": "First"}], "2024-01-01 10:00:00")
    _check(library, [{**WIDGETS, "venue": "Second"}], "2024-02-01 10:00:00")
    asyncio.run(library.clear_verified_references())
    upsert, calls = library.upsert_verified_reference, []

    async def interleaved(ref, **options):
        key = await upsert(ref, **options)
        if not calls:
            calls.append(key)
            await upsert({**WIDGETS, "venue": "Live"}, check_id=99, paper_title="Live")
        return key

    monkeypatch.setattr(library, "upsert_verified_reference", interleaved)
    _restore(library)
    [row] = _rows(library).values()
    assert (row["venue"], row["last_seen_check_id"], row["times_seen"]) == ("Live", 99, 3)
    assert row["last_seen"] > "2024-02-01 10:00:00"


@pytest.mark.parametrize("first, second", [
    ({"report_number": "12"}, {"report_number": "13"}),
    ({"title": REPORT["title"] + ". Technical Report"}, {"title": REPORT["title"] + ". Working Paper"}),
])
def test_reports_stay_apart_when_a_row_without_designation_exists(library, first, second):
    """The first designation claims the old row, as in a check, so the second one cannot join it."""
    checks = [_check(library, [{**REPORT, **fields}], f"2024-0{month}-01 10:00:00") for month, fields in ((1, first), (2, second))]
    asyncio.run(library.clear_verified_references())
    asyncio.run(library.upsert_verified_reference(REPORT))
    [before] = _rows(library).values()
    for _ in range(2):
        _restore(library)
        rows = _rows(library)
        assert len(rows) == 2
        first_rows, second_rows = ({key for key, seen in _sightings(library) if seen == check} for check in checks)
        assert first_rows == {before["identity_key"]} and second_rows == set(rows) - first_rows
        kept = set(before) - {"title", "result_json", "times_seen"}
        assert {field: rows[before["identity_key"]][field] for field in kept} == {field: before[field] for field in kept}


@pytest.mark.parametrize("old", [
    {"report_number": "12"}, {"series": "Blue"}, {"title": REPORT["title"] + ". Technical Report"},
    {"report_number": "12", "series": "Blue"},
])
def test_an_older_report_does_not_replace_the_verdict_of_the_row_it_joins(library, old):
    _check(library, [{**REPORT, **old}], "2024-01-01 10:00:00")
    asyncio.run(library.clear_verified_references())
    _check(library, [{**REPORT, "status": "verified", "venue": "Newer"}], "2024-02-01 10:00:00")
    _restore(library)
    row = _rows(library)["title:synthetic annual measurements:2020"]
    assert (row["status"], row["venue"], row["last_seen_check_id"], row["times_seen"]) == ("verified", "Newer", 2, 2)
    replayed = asyncio.run(library.lookup_verified_reference(REPORT))
    assert (replayed["status"], replayed["result"]["venue"]) == ("verified", "Newer")
    if "report_number" in old:  # nor does the numbered report inherit the verdict of the bare one
        assert asyncio.run(library.lookup_verified_reference({**REPORT, **old})) is None


def test_a_damaged_result_of_an_existing_row_stays(library):
    _check(library, [{**REPORT, "report_number": "12"}], "2024-01-01 10:00:00")
    asyncio.run(library.clear_verified_references())
    _check(library, [REPORT], "2024-02-01 10:00:00")
    _sql(library, "UPDATE verified_reference_identity SET result_json = '{damaged'")
    assert _restore(library)["errors"] == 0
    assert {row["result_json"] for row in _rows(library).values()} == {"{damaged"}


@pytest.mark.parametrize("ref", [WIDGETS, REPORT])
def test_a_row_with_broken_text_does_not_lock_the_library(library, ref):
    broken = _check(library, [ref], "2024-01-01 10:00:00")
    removed = _check(library, [GADGETS], "2024-02-01 10:00:00")
    asyncio.run(library_check_removal.remove(library, removed))
    _sql(library, "UPDATE verified_reference_identity SET result_json = CAST(X'7B22FF227D' AS TEXT)")
    result = _restore(library)
    assert (result["inserted"], result["updated"], result["errors"]) == (1, 1, 0)
    assert {check for _, check in _sightings(library)} == {broken, removed}
    [stored] = _sql(library, "SELECT hex(result_json) AS bytes FROM verified_reference_identity WHERE last_seen_check_id = ?", broken)
    assert stored["bytes"] == "7B22FF227D"

    # The next check with this reference stores a sound result again.
    again = _check(library, [{**ref, "venue": "Again"}], "2024-03-01 10:00:00")
    [row] = _sql(library, "SELECT venue, times_seen, result_json FROM verified_reference_identity WHERE last_seen_check_id = ?", again)
    assert (row["venue"], row["times_seen"], json.loads(row["result_json"])["venue"]) == ("Again", 2, "Again")


@pytest.mark.parametrize("column", ["paper_title", "results_json"])
def test_a_damaged_check_does_not_stop_the_others(library, column):
    damaged = _check(library, [WIDGETS], "2024-01-01 10:00:00")
    _check(library, [GADGETS], "2024-02-01 10:00:00")
    _sql(library, f"UPDATE check_history SET {column} = CAST(X'FF' AS TEXT) WHERE id = ?", damaged)
    asyncio.run(library.clear_verified_references())
    assert _restore(library)["walked_checks"] == 2
    assert [row["title"] for row in _rows(library).values()] == [GADGETS["title"]]


def test_an_unusable_reference_is_reported_and_does_not_stop_the_others(library):
    check_id = _check(library, [GADGETS], "2024-01-01 10:00:00")
    _sql(library, "UPDATE check_history SET results_json = ? WHERE id = ?",
         json.dumps([{**WIDGETS, "doi": None, "title": 5}, GADGETS]), check_id)
    asyncio.run(library.clear_verified_references())
    result = _restore(library)
    assert (result["walked_refs"], result["inserted"], result["updated"], result["errors"]) == (2, 1, 0, 1)


def test_a_check_deleted_meanwhile_stays_deleted(library, monkeypatch):
    _check(library, [WIDGETS], "2024-01-01 10:00:00")
    deleted = _check(library, [GADGETS], "2024-02-01 10:00:00")
    _check(library, [REPORT], "2024-03-01 10:00:00")
    asyncio.run(library.clear_verified_references())
    upsert = library.upsert_verified_reference

    async def deleting(ref, **options):
        await library.delete_check(deleted)
        return await upsert(ref, **options)

    monkeypatch.setattr(library, "upsert_verified_reference", deleting)
    assert _restore(library)["errors"] == 0
    assert {row["title"] for row in _rows(library).values()} == {WIDGETS["title"], REPORT["title"]}


def test_a_series_that_a_later_citation_left_out_does_not_return(library):
    _check(library, [{**REPORT, "series": "Blue", "venue": "Older"}], "2024-01-01 10:00:00")
    _check(library, [{**REPORT, "venue": "Newer"}], "2024-02-01 10:00:00")
    before = _rows(library)
    _restore(library)
    assert _rows(library) == before


def test_a_restored_check_can_be_removed_again(library):
    old = _check(library, [WIDGETS, GADGETS], "2024-01-01 10:00:00")
    _check(library, [WIDGETS], "2024-02-01 10:00:00")
    for _ in range(2):
        assert asyncio.run(library_check_removal.remove(library, old)) == {"removed": 1, "kept": 1}
        _restore(library)
