"""Folder helpers for check history. Owner scoping is ``user_id IS ?`` (NULL = local user).

Commit contract: these functions never BEGIN, commit or roll back. Every write is a single
self-validating statement, hence atomic by itself. The caller (DB class) must ``commit()``
after a successful return and ``rollback()`` if anything raises. FolderNotFound and
InvalidFolderChecks are raised only when no row was changed.
"""
import json

import aiosqlite

from refchecker.utils.web_citations import without_url_stand_in

from .pasted_text_title import apply_display_titles

MAX_MOVE_IDS = 100
MAX_SQLITE_ID = 2**63 - 1
_COLS = "id, name, term, note, created_at"


class FolderNotFound(Exception):
    """Folder is missing or belongs to another owner."""


class InvalidFolderChecks(Exception):
    """Check ids are malformed, foreign, missing or not completed."""


async def _rows(db, sql, params=()):
    async with db.execute(sql, params) as cur:
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in await cur.fetchall()]


async def _write(db, sql, params):
    async with db.execute(sql, params) as cur:
        return cur.rowcount, cur.lastrowid


def _name(name):
    name = name.strip() if isinstance(name, str) else ""
    if not name:
        raise ValueError("folder name required")
    return name


async def get_owned_folder(db, user_id, folder_id):
    sql = f"SELECT {_COLS} FROM check_folders WHERE id = ? AND user_id IS ?"
    rows = await _rows(db, sql, (folder_id, user_id))
    if not rows:
        raise FolderNotFound(folder_id)
    return rows[0]


async def list_folders(db: aiosqlite.Connection, user_id):
    return await _rows(
        db,
        f"SELECT {_COLS}, (SELECT COUNT(*) FROM check_history h WHERE h.folder_id = f.id "
        "AND h.user_id IS f.user_id) AS check_count FROM check_folders f "
        "WHERE user_id IS ? ORDER BY name COLLATE NOCASE, id",
        (user_id,),
    )


async def create_folder(db: aiosqlite.Connection, user_id, name, term=None, note=None):
    sql = "INSERT INTO check_folders (user_id, name, term, note) VALUES (?, ?, ?, ?)"
    _, folder_id = await _write(db, sql, (user_id, _name(name), term, note))
    return await get_owned_folder(db, user_id, folder_id)


async def rename_folder(db: aiosqlite.Connection, user_id, folder_id, name):
    sql = "UPDATE check_folders SET name = ? WHERE id = ? AND user_id IS ?"
    changed, _ = await _write(db, sql, (_name(name), folder_id, user_id))
    if not changed:
        raise FolderNotFound(folder_id)
    return await get_owned_folder(db, user_id, folder_id)


async def list_folder_checks(db: aiosqlite.Connection, user_id, folder_id):
    await get_owned_folder(db, user_id, folder_id)
    rows = apply_display_titles(await _rows(
        db,
        "SELECT id, status, paper_title, total_refs, timestamp, source_type, paper_source "
        "FROM check_history WHERE folder_id = ? AND user_id IS ? ORDER BY timestamp DESC, id DESC",
        (folder_id, user_id),
    ))
    for row in rows:  # only needed for the display title; keep the response shape
        del row["source_type"], row["paper_source"]
    return rows


async def move_checks(db: aiosqlite.Connection, user_id, folder_id, check_ids):
    """Move completed, owned checks into an owned folder; all or nothing. Returns the count."""
    if not check_ids or len(check_ids) > MAX_MOVE_IDS or any(type(i) is not int or not 1 <= i <= MAX_SQLITE_ID for i in check_ids):
        raise InvalidFolderChecks(f"need 1-{MAX_MOVE_IDS} positive integer check ids")
    ids = list(dict.fromkeys(check_ids))
    marks = ",".join("?" * len(ids))
    # UPDATE-first (no leading WITH) so sqlite3 reports rowcount; the subqueries validate.
    changed, _ = await _write(
        db,
        "UPDATE check_history SET folder_id = ? "
        f"WHERE user_id IS ? AND id IN ({marks}) "
        "AND EXISTS (SELECT 1 FROM check_folders WHERE id = ? AND user_id IS ?) "
        "AND (SELECT COUNT(*) FROM check_history WHERE user_id IS ? "
        f"AND status = 'completed' AND id IN ({marks})) = ?",
        (folder_id, user_id, *ids, folder_id, user_id, user_id, *ids, len(ids)),
    )
    if changed != len(ids):  # the statement matched nothing, so nothing was written
        await get_owned_folder(db, user_id, folder_id)  # raises FolderNotFound
        raise InvalidFolderChecks("checks must all be owned and completed")
    return changed


async def unlink_check(db: aiosqlite.Connection, user_id, folder_id, check_id):
    """Detach only the selected membership, keeping the check in Recent."""
    sql = (
        "UPDATE check_history SET folder_id = NULL WHERE id = ? AND user_id IS ? "
        "AND folder_id = ? AND EXISTS (SELECT 1 FROM check_folders WHERE id = ? AND user_id IS ?)"
    )
    changed, _ = await _write(db, sql, (check_id, user_id, folder_id, folder_id, user_id))
    if not changed:
        raise InvalidFolderChecks(check_id)


async def load_report(db: aiosqlite.Connection, user_id, folder_id):
    """Return the folder name and completed member content from one read snapshot."""
    rows = await _rows(
        db,
        "SELECT f.name, h.id, h.paper_title, h.custom_label, h.timestamp, h.results_json, "
        "h.source_type, h.paper_source "
        "FROM check_folders f LEFT JOIN check_history h ON h.folder_id = f.id "
        "AND h.user_id IS f.user_id AND h.status = 'completed' "
        "WHERE f.id = ? AND f.user_id IS ? ORDER BY h.timestamp DESC, h.id DESC",
        (folder_id, user_id),
    )
    if not rows:
        raise FolderNotFound(folder_id)
    label = rows[0]["name"]
    checks = []
    for row in rows:
        if row["id"] is not None:
            row.pop("name")
            results = json.loads(row.pop("results_json") or "[]")
            row["results"] = [
                without_url_stand_in(ref) for ref in results if isinstance(ref, dict)
            ] if isinstance(results, list) else []
            checks.append(row)
    return label, checks
