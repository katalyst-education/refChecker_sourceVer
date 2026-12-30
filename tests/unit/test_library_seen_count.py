"""The library's "Seen" counts checks, not saves (B42).

Real on-disk SQLite. A scan saves each reference several times: on its first
result, in every recheck round and again when the check is stored.
"""

import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest

import backend.database as database_module
from backend import library_dedupe
from backend.database import Database
from backend.refchecker_wrapper import ProgressRefChecker

WIDGETS = {"title": "Synthetic widgets in practice", "authors": ["Ada Example"], "year": 2021,
           "doi": "10.5555/widgets", "status": "unverified"}
GADGETS = {"title": "Synthetic gadgets at rest", "authors": ["Bo Sample"], "year": 2019, "status": "unverified"}


@pytest.fixture
def library(tmp_path):
    database = Database(str(tmp_path / "library.db"))
    asyncio.run(database.init_db())
    return database


def _seen(database):
    return {row["title"]: row["times_seen"] for row in asyncio.run(database.list_verified_references())}


async def _start(database):
    return await database.create_pending_check("Synthetic paper", "synthetic.txt", "file")


async def _finish(database, check_id, results, status="completed"):
    assert await database.update_check_results(
        check_id=check_id, paper_title="Synthetic paper", total_refs=len(results), errors_count=0,
        warnings_count=0, suggestions_count=0, unverified_count=len(results), refs_with_errors=0,
        refs_with_warnings_only=0, refs_verified=0, results=results, status=status)


async def _scan(database, refs, rounds=3, status="completed"):
    check_id = await _start(database)
    for _ in range(rounds):
        for ref in refs:
            await database.upsert_verified_reference(ref, check_id=check_id)
    await _finish(database, check_id, refs, status)
    return check_id


@pytest.mark.parametrize("status", ["completed", "cancelled"])
def test_a_check_counts_once_however_often_it_saves(library, status):
    asyncio.run(_scan(library, [WIDGETS, GADGETS], status=status))
    assert _seen(library) == {WIDGETS["title"]: 1, GADGETS["title"]: 1}
    asyncio.run(_scan(library, [WIDGETS], rounds=1, status=status))
    assert _seen(library) == {WIDGETS["title"]: 2, GADGETS["title"]: 1}


def test_the_row_appears_during_the_run_and_follows_every_result(library, monkeypatch):
    monkeypatch.setattr(database_module, "db", library)

    async def run():
        check_id = await _start(library)
        checker = SimpleNamespace(check_id=check_id, progress_callback=None)
        for status in ("unverified", "unverified", "verified"):
            await ProgressRefChecker.emit_progress(checker, "reference_result", {**WIDGETS, "status": status})
            [row] = await library.list_verified_references()
            assert (row["status"], row["times_seen"], row["last_seen_check_id"]) == (status, 1, check_id)

    asyncio.run(run())


def test_a_run_without_a_check_id_counts_once_per_run(library, monkeypatch):
    """The command line has no stored check."""
    monkeypatch.setattr(database_module, "db", library)
    for expected in (1, 2):
        checker = SimpleNamespace(check_id=None, progress_callback=None)
        for _ in range(3):
            asyncio.run(ProgressRefChecker.emit_progress(checker, "reference_result", dict(WIDGETS)))
        assert _seen(library) == {WIDGETS["title"]: expected}


def test_a_work_listed_twice_in_one_check_counts_once(library):
    asyncio.run(_scan(library, [WIDGETS, {**WIDGETS, "authors": ["A. Example"]}]))
    assert _seen(library) == {WIDGETS["title"]: 1}


def test_interleaved_checks_count_once_each(library):
    async def run():
        checks = [await _start(library) for _ in range(4)]
        await asyncio.gather(*(
            library.upsert_verified_reference(WIDGETS, check_id=check_id) for _ in range(3) for check_id in checks))
        for check_id in checks:
            await _finish(library, check_id, [WIDGETS])

    asyncio.run(run())
    assert _seen(library) == {WIDGETS["title"]: 4}


def test_a_restart_in_the_middle_of_a_check_does_not_count_again(library):
    async def before():
        check_id = await _start(library)
        await library.upsert_verified_reference(WIDGETS, check_id=check_id)
        return check_id

    async def after(check_id):
        restarted = Database(library.db_path)
        await restarted.init_db()
        await restarted.upsert_verified_reference(WIDGETS, check_id=check_id)
        await _finish(restarted, check_id, [WIDGETS])

    asyncio.run(after(asyncio.run(before())))
    assert _seen(library) == {WIDGETS["title"]: 1}


def test_the_backfill_counts_each_check_once(library):
    asyncio.run(_scan(library, [WIDGETS]))
    asyncio.run(_scan(library, [WIDGETS, GADGETS]))
    asyncio.run(library.backfill_seen_references())
    assert _seen(library) == {WIDGETS["title"]: 2, GADGETS["title"]: 1}

    # An emptied or thinned out library is rebuilt from the stored checks.
    asyncio.run(library.clear_verified_references())
    for _ in range(2):
        asyncio.run(library.backfill_seen_references())
        assert _seen(library) == {WIDGETS["title"]: 2, GADGETS["title"]: 1}
    assert asyncio.run(library.delete_verified_reference("doi:10.5555/widgets"))
    asyncio.run(library.backfill_seen_references())
    assert _seen(library) == {WIDGETS["title"]: 2, GADGETS["title"]: 1}


def _as_written_by_an_older_version(database, times_seen):
    with sqlite3.connect(database.db_path) as con:
        con.execute("DROP TABLE IF EXISTS verified_reference_sighting")
        con.execute("UPDATE verified_reference_identity SET times_seen = ?", (times_seen,))


def test_an_older_database_keeps_its_numbers_and_counts_new_checks(library):
    asyncio.run(_scan(library, [WIDGETS]))
    running = asyncio.run(_start(library))
    _as_written_by_an_older_version(library, 8)

    for _ in range(2):
        asyncio.run(library.init_db())
        assert _seen(library) == {WIDGETS["title"]: 8}
    # Everything stored so far is part of the 8 already.
    asyncio.run(library.backfill_seen_references())
    asyncio.run(_finish(library, running, [WIDGETS]))
    assert _seen(library) == {WIDGETS["title"]: 8}

    asyncio.run(_scan(library, [WIDGETS]))
    assert _seen(library) == {WIDGETS["title"]: 9}


def test_a_row_without_a_key_does_not_keep_an_older_database_shut(library):
    """SQLite lets a text primary key be empty; older versions could store such a row."""
    asyncio.run(_scan(library, [WIDGETS]))
    _as_written_by_an_older_version(library, 8)
    with sqlite3.connect(library.db_path) as con:
        con.execute("INSERT INTO verified_reference_identity (identity_key, title, result_json) VALUES (NULL, 'No key', '{}')")

    asyncio.run(library.init_db())
    asyncio.run(_scan(library, [WIDGETS]))
    assert _seen(library) == {WIDGETS["title"]: 9, "No key": 1}


def test_a_row_removed_by_an_older_version_is_counted_anew(library):
    for _ in range(2):
        asyncio.run(_scan(library, [WIDGETS]))
    with sqlite3.connect(library.db_path) as con:  # it does not know the sightings
        con.execute("DELETE FROM verified_reference_identity")
    asyncio.run(library.backfill_seen_references())
    assert _seen(library) == {WIDGETS["title"]: 2}


def test_the_first_start_after_an_old_version_counts_a_check_once(library):
    asyncio.run(_scan(library, [WIDGETS, WIDGETS, GADGETS]))
    _as_written_by_an_older_version(library, 1)
    with sqlite3.connect(library.db_path) as con:
        con.execute("DELETE FROM verified_reference_identity")
        con.execute("UPDATE schema_meta SET value = '2' WHERE key = 'seen_refs_v'")
    asyncio.run(library.init_db())
    assert _seen(library) == {WIDGETS["title"]: 1, GADGETS["title"]: 1}


def _two_rows_for_one_work(database, first_checks, second_checks):
    ref = {**WIDGETS, "status": "verified"}
    for check_id in first_checks:
        asyncio.run(database.upsert_verified_reference(ref, check_id=check_id))
    with sqlite3.connect(database.db_path) as con:
        for table in ("verified_reference_identity", "verified_reference_sighting"):
            con.execute(f"UPDATE {table} SET identity_key = 'doi:doi:10.5555/widgets'")
    for check_id in second_checks:
        asyncio.run(database.upsert_verified_reference(ref, check_id=check_id))


def test_merged_rows_count_a_shared_check_once(library):
    _two_rows_for_one_work(library, [1, 2], [2, 3])
    report = library_dedupe.run(library.db_path, apply=True)
    assert report["merged_groups"] == 1
    assert _seen(library) == {WIDGETS["title"]: 3}
    assert library_dedupe.rollback(library.db_path, apply=True)["restored_rows"] == 2
    assert [row["times_seen"] for row in asyncio.run(library.list_verified_references())] == [2, 2]


def test_a_merged_row_knows_the_checks_of_both_rows(library):
    _two_rows_for_one_work(library, [1, 2], [2, 3])
    library_dedupe.run(library.db_path, apply=True)
    for check_id in (1, 2, 3, 4):
        asyncio.run(library.upsert_verified_reference({**WIDGETS, "status": "verified"}, check_id=check_id))
    assert _seen(library) == {WIDGETS["title"]: 4}


def test_a_library_from_before_the_table_can_still_be_merged(library):
    _two_rows_for_one_work(library, [1, 2], [2, 3])
    _as_written_by_an_older_version(library, 4)
    library_dedupe.run(library.db_path, apply=True)
    assert _seen(library) == {WIDGETS["title"]: 8}


def test_clearing_leaves_no_trace_of_the_removed_references(library):
    asyncio.run(_scan(library, [WIDGETS, GADGETS]))
    asyncio.run(library.clear_verified_references())
    with sqlite3.connect(library.db_path) as con:
        assert con.execute("SELECT COUNT(*) FROM verified_reference_sighting").fetchone() == (0,)
