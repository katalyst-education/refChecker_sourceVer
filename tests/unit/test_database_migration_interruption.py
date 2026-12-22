"""An interrupted init_db migration is completed by the next start, exactly once."""

import asyncio
import json
import sqlite3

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
