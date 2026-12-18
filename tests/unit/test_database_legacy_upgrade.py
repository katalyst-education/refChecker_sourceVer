"""init_db upgrades a database from before folders, lists and removals in place."""

import asyncio
import json
import sqlite3

from backend.database import Database

# check_history as it looked before this feature set: no folder, list, removal,
# unchecked-reference, provider-health, citation-order or retraction columns.
LEGACY_SCHEMA = """
CREATE TABLE check_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_title TEXT NOT NULL,
    paper_source TEXT NOT NULL,
    source_type TEXT DEFAULT 'url',
    custom_label TEXT,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    total_refs INTEGER,
    errors_count INTEGER,
    warnings_count INTEGER,
    unverified_count INTEGER,
    results_json TEXT,
    llm_provider TEXT,
    llm_model TEXT,
    status TEXT DEFAULT 'completed',
    batch_id TEXT,
    batch_label TEXT,
    user_id INTEGER,
    team_id INTEGER
);
"""
LEGACY_COLUMNS = (
    "id, paper_title, paper_source, source_type, custom_label, timestamp, total_refs, errors_count, "
    "warnings_count, unverified_count, results_json, llm_provider, llm_model, status, batch_id, batch_label, "
    "user_id, team_id"
)
ADDED_COLUMNS = ("folder_id", "pending_folder_id", "reference_lists_json", "removed_references_json")
REFERENCE = {"ref_uid": "legacy-1", "index": 1, "title": "Legacy source", "status": "verified",
             "errors": [], "warnings": []}


def _snapshot(path):
    with sqlite3.connect(path) as conn:
        schema = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall()
        tables = [name for kind, name, _ in schema if kind == "table" and not name.startswith("sqlite_")]
        rows = {table: conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall() for table in tables}
        legacy = conn.execute(f"SELECT {LEGACY_COLUMNS} FROM check_history ORDER BY id").fetchall()
    return schema, rows, legacy


def test_init_db_upgrades_a_legacy_database_once_and_keeps_data_and_assignments(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(LEGACY_SCHEMA)
        conn.executemany(
            "INSERT INTO check_history (paper_title, paper_source, source_type, custom_label, total_refs, "
            "errors_count, warnings_count, unverified_count, results_json, status, batch_id, batch_label, "
            "user_id, team_id) VALUES (?, ?, 'file', ?, 1, 0, 0, 0, ?, 'completed', ?, ?, ?, ?)",
            [
                ("Own paper", "own.pdf", "My label", json.dumps([REFERENCE]), "batch-1", "Seminar", 7, 3),
                ("Other paper", "other.pdf", None, json.dumps([REFERENCE]), None, None, 8, None),
            ],
        )
    _, _, legacy_before = _snapshot(path)
    database = Database(str(path))

    asyncio.run(database.init_db())
    schema, rows, legacy_after = _snapshot(path)
    asyncio.run(database.init_db())

    assert _snapshot(path) == (schema, rows, legacy_after), "a second start changes nothing"
    assert legacy_after == legacy_before, "titles, results and user/team/batch assignments are untouched"
    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(check_history)")}
        assert set(ADDED_COLUMNS) <= columns
        assert conn.execute(f"SELECT {', '.join(ADDED_COLUMNS)} FROM check_history").fetchall() == [(None,) * 4] * 2
    # The upgraded rows work with the new features and stay owner-scoped.
    own = asyncio.run(database.get_check_by_id(1, user_id=7))
    assert (own["results"], own["removed_references"]) == ([REFERENCE], [])
    assert [item["id"] for item in own["reference_lists"]] == ["further_checks", "could_not_find"]
    assert asyncio.run(database.get_check_by_id(1, user_id=8)) is None
    assert asyncio.run(database.get_check_by_id(1, user_id=9, team_ids=[3]))["id"] == 1
