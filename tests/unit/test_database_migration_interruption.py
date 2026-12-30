"""An interrupted init_db migration is completed by the next start, exactly once."""

import asyncio
import json
import sqlite3
import tracemalloc

import aiosqlite
import pytest

from backend.database import Database


def _start(path):
    asyncio.run(Database(str(path)).init_db())


def _query(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _dump(path):
    conn = sqlite3.connect(path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def _reference(number, **extra):
    return {"title": f"Reference number {number}", "year": 2020, "doi": f"10.1/{number}",
            "status": "verified", "errors": [], "warnings": [], **extra}


def _library(path):
    return dict(_query(path, "SELECT identity_key, times_seen FROM verified_reference_identity"))


def _marker(path):
    return _query(path, "SELECT value FROM schema_meta WHERE key = 'seen_refs_v'")


def _database_before_backfill(path, checks):
    """A current schema whose library was last migrated by version 2."""
    _start(path)
    conn = sqlite3.connect(path)
    with conn:
        conn.executemany(
            "INSERT INTO check_history (paper_title, paper_source, results_json) VALUES ('Paper', 'p.pdf', ?)",
            [(json.dumps(references),) for references in checks],
        )
        conn.executemany(
            "INSERT INTO verified_reference_identity (identity_key, status, result_json, times_seen) "
            "VALUES (?, 'verified', ?, ?)",
            [("doi:10.1/1", json.dumps({"verified_title": "Known"}), 4), ("doi:10.1/stale", "{}", 2)],
        )
        conn.execute("UPDATE schema_meta SET value = '2' WHERE key = 'seen_refs_v'")
    conn.close()


CHECKS = [[_reference(1), _reference(2)], [_reference(2), _reference(3)]]
BACKFILLED = {"doi:10.1/1": 5, "doi:10.1/2": 2, "doi:10.1/3": 1}


@pytest.mark.parametrize("failing_write", [1, 2, 4])
def test_failed_seen_refs_backfill_is_repeated_without_counting_twice(tmp_path, monkeypatch, failing_write):
    path = tmp_path / "history.db"
    _database_before_backfill(path, CHECKS)
    before = _dump(path)
    writes = 0
    execute = aiosqlite.Connection.execute

    def disk_full_once(self, sql, *args):
        nonlocal writes
        if "INSERT INTO verified_reference_identity" in sql:
            writes += 1
            if writes == failing_write:
                raise sqlite3.OperationalError("database or disk is full")
        return execute(self, sql, *args)

    with monkeypatch.context() as patch:
        patch.setattr(aiosqlite.Connection, "execute", disk_full_once)
        _start(path)

    assert _marker(path) == [("2",)]
    assert _dump(path) == before, "the failed backfill leaves no partial rows or deletions"

    _start(path)
    assert (_marker(path), _library(path)) == ([("3",)], BACKFILLED)

    finished = _dump(path)
    _start(path)
    assert _dump(path) == finished


@pytest.mark.parametrize("malformed", [{"doi": 5}, {"venue": {"name": "Not a string"}}, {"year": "9" * 30}])
def test_unusable_reference_does_not_block_the_seen_refs_backfill(tmp_path, malformed):
    path = tmp_path / "history.db"
    _database_before_backfill(path, [[_reference("bad", **malformed)], *CHECKS])

    _start(path)

    assert (_marker(path), _library(path)) == ([("3",)], BACKFILLED)
    finished = _dump(path)
    _start(path)
    assert _dump(path) == finished


def test_fresh_database_is_unchanged_by_a_second_start(tmp_path):
    path = tmp_path / "history.db"
    _start(path)
    fresh = _dump(path)
    _start(path)
    assert _dump(path) == fresh


# check_history from before the per-reference count columns.
OLD_HISTORY = """
CREATE TABLE check_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_title TEXT NOT NULL,
    paper_source TEXT NOT NULL,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    total_refs INTEGER,
    errors_count INTEGER,
    warnings_count INTEGER,
    unverified_count INTEGER,
    results_json TEXT,
    status TEXT DEFAULT 'completed'
);
"""
COUNTS = "total_refs, errors_count, suggestions_count, refs_with_errors, refs_with_suggestions_only, refs_verified"


class Killed(BaseException):
    """The process dies here; nothing after it runs."""


def _old_database(path, *extra_results):
    results = [
        _reference(1),
        _reference(2, status="error", errors=[{"error_type": "title"}]),
        _reference(3, status="suggestion", suggestions=[{"error_type": "venue"}]),
    ]
    conn = sqlite3.connect(path)
    with conn:
        conn.executescript(OLD_HISTORY)
        conn.executemany(
            "INSERT INTO check_history (paper_title, paper_source, timestamp, total_refs, errors_count, "
            "warnings_count, unverified_count, results_json) VALUES ('Paper', 'p.pdf', '2025-01-01', 3, 9, 9, 9, ?)",
            [(json.dumps(item),) for item in (results, *extra_results)],
        )
    conn.close()


def _content(path):
    """Everything a start writes, except the wall-clock times of the backfill."""
    conn = sqlite3.connect(path)
    try:
        conn.execute("UPDATE verified_reference_identity SET first_seen = '', last_seen = ''")
        return list(conn.iterdump())
    finally:
        conn.close()


def test_start_killed_at_any_statement_is_completed_by_the_next_start(tmp_path, monkeypatch):
    undisturbed = tmp_path / "undisturbed.db"
    _old_database(undisturbed)
    statements = []
    kill_at = None
    execute, commit = aiosqlite.Connection.execute, aiosqlite.Connection.commit

    def step(name):
        statements.append(name)
        if len(statements) == kill_at:
            raise Killed(name)

    def counted_execute(self, sql, *args):
        step(" ".join(sql.split()))
        return execute(self, sql, *args)

    def counted_commit(self):
        step("COMMIT")
        return commit(self)

    with monkeypatch.context() as patch:
        patch.setattr(aiosqlite.Connection, "execute", counted_execute)
        patch.setattr(aiosqlite.Connection, "commit", counted_commit)
        _start(undisturbed)
        total = len(statements)
        assert any("ADD COLUMN refs_with_suggestions_only" in item for item in statements)
        assert statements[-1] == "COMMIT"

        killed = {}
        for kill_at in range(1, total + 1):
            statements.clear()
            path = killed[kill_at] = tmp_path / f"killed-{kill_at}.db"
            _old_database(path)
            with pytest.raises(Killed):
                _start(path)

    expected = _content(undisturbed)
    assert _query(undisturbed, f"SELECT {COUNTS} FROM check_history") == [(3, 1, 1, 1, 1, 2)]
    different = []
    for position, path in killed.items():
        _start(path)
        if _content(path) != expected:
            different.append(position)
    assert different == []


def test_unreadable_history_row_does_not_block_the_count_migration(tmp_path):
    path = tmp_path / "history.db"
    _old_database(path, [_reference(4, status="error", errors=["not an object"])])

    _start(path)

    assert _query(path, f"SELECT {COUNTS} FROM check_history ORDER BY id") == [
        (3, 1, 1, 1, 1, 2),
        (3, 9, 0, 0, 0, 0),  # kept as stored
    ]


def test_migrated_database_is_not_recomputed(tmp_path):
    path = tmp_path / "history.db"
    _old_database(path)
    _start(path)
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("UPDATE check_history SET refs_verified = 77")
    conn.close()
    before = _dump(path)

    _start(path)

    assert _dump(path) == before


UNDECODABLE = "CAST(x'5b7b2274223a22ff227d5d' AS TEXT)"  # [{"t":"<0xff>"}]


def _execute(path, sql):
    conn = sqlite3.connect(path)
    with conn:
        conn.execute(sql)
    conn.close()


def _raw(path, table):
    """All rows of a table without decoding their text."""
    conn = sqlite3.connect(path)
    conn.text_factory = bytes
    try:
        return conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
    finally:
        conn.close()


@pytest.mark.parametrize("unusable", [UNDECODABLE, "'[{'", "'{}'"], ids=["not utf-8", "not json", "not a list"])
def test_unusable_results_are_kept_logged_and_do_not_block_the_start(tmp_path, caplog, unusable):
    path = tmp_path / "history.db"
    _old_database(path, [_reference(4)], [_reference(5)])
    _execute(path, f"UPDATE check_history SET results_json = {unusable} WHERE id = 2")
    stored = _query(path, "SELECT hex(results_json) FROM check_history WHERE id = 2")

    _start(path)

    assert _query(path, f"SELECT {COUNTS} FROM check_history ORDER BY id") == [
        (3, 1, 1, 1, 1, 2),
        (3, 9, 0, 0, 0, 0),  # kept as stored
        (3, 0, 0, 0, 0, 1),
    ]
    assert _query(path, "SELECT hex(results_json) FROM check_history WHERE id = 2") == stored
    assert (_marker(path), sorted(_library(path))) == (
        [("3",)], ["doi:10.1/1", "doi:10.1/2", "doi:10.1/3", "doi:10.1/5"])
    logged = [record.getMessage() for record in caplog.records if "check 2 " in record.getMessage()]
    assert len(logged) == 2, "once for the counts, once for the library"

    finished = _raw(path, "check_history"), _raw(path, "verified_reference_identity")
    _start(path)
    assert (_raw(path, "check_history"), _raw(path, "verified_reference_identity")) == finished


@pytest.mark.parametrize("column", ["results_json", "paper_title"])
def test_undecodable_check_does_not_hold_up_the_seen_refs_backfill(tmp_path, caplog, column):
    path = tmp_path / "history.db"
    _database_before_backfill(path, [*CHECKS, [_reference(9)]])
    _execute(path, f"UPDATE check_history SET {column} = {UNDECODABLE} WHERE id = 3")

    _start(path)

    assert (_marker(path), _library(path)) == ([("3",)], BACKFILLED)
    assert any("check 3 " in record.getMessage() for record in caplog.records)


def test_undecodable_library_row_does_not_block_the_start(tmp_path):
    path = tmp_path / "history.db"
    _database_before_backfill(path, CHECKS)
    _execute(path, "INSERT INTO verified_reference_identity (identity_key, status, result_json, times_seen) "
                   "VALUES ('doi:10.1/kept', 'verified', CAST(x'76657269666965645f7469746c65ff' AS TEXT), 7)")

    _start(path)

    assert (_marker(path), _library(path)) == ([("3",)], {**BACKFILLED, "doi:10.1/kept": 7})


@pytest.mark.parametrize("statement, error", [
    ("SELECT CAST(status", "disk I/O error"),
    ("UPDATE check_history SET total_refs", "database or disk is full"),
])
def test_database_error_is_not_mistaken_for_an_unusable_row(tmp_path, monkeypatch, statement, error):
    path, undisturbed = tmp_path / "history.db", tmp_path / "undisturbed.db"
    for item in (path, undisturbed):
        _old_database(item, [_reference(4)])
    _start(undisturbed)
    before = _raw(path, "check_history")
    execute = aiosqlite.Connection.execute
    failed = 0

    def fail_on_the_second(self, sql, *args):
        nonlocal failed
        if " ".join(sql.split()).startswith(statement):
            failed += 1
            if failed == 2:
                raise sqlite3.OperationalError(error)
        return execute(self, sql, *args)

    with monkeypatch.context() as patch:
        patch.setattr(aiosqlite.Connection, "execute", fail_on_the_second)
        with pytest.raises(sqlite3.OperationalError, match=error):
            _start(path)
    assert _raw(path, "check_history") == before, "nothing of the failed migration stays"

    _start(path)
    assert _content(path) == _content(undisturbed)


def test_migration_holds_one_check_in_memory_at_a_time(tmp_path):
    path = tmp_path / "history.db"
    size, checks = 200_000, 40
    _old_database(path, *([_reference(number, abstract="x" * size)] for number in range(checks)))

    tracemalloc.start()
    try:
        _start(path)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert _marker(path) == [("3",)]
    assert peak < size * checks / 2
