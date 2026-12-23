"""Remove the references of one check from the shared reference library.

A row that only this check contained is deleted. A row that anything else has
seen as well stays and counts one check less. The check itself is not changed.
"""

import logging
from collections import defaultdict
from typing import Dict, List, NamedTuple, Optional, Set

import aiosqlite

logger = logging.getLogger(__name__)

# A mark that covers no check. It remains to say that the counter is from an older version.
_OLD_COUNTER = 0

# identity key -> saved checks that contain the row
_SavedChecks = Dict[str, Set[int]]


class _Kept(NamedTuple):
    key: str
    times_seen: int
    was_last_seen_here: bool
    others: Set[int]
    # Checks to note one by one: the mark "every check up to here counts" would still include the removed one.
    replaces_mark: Optional[Set[int]]


class _Plan(NamedTuple):
    removed: List[str]
    kept: List[_Kept]

    def counts(self) -> Dict[str, int]:
        return {"removed": len(self.removed), "kept": len(self.kept)}


async def preview(database, check_id: int) -> Dict[str, int]:
    """What remove() would do now, without changing anything."""
    saved = await _saved_checks(database, check_id)
    async with aiosqlite.connect(database.db_path) as db:
        return (await _plan(db, check_id, saved)).counts()


async def remove(database, check_id: int) -> Dict[str, int]:
    # Read before the write lock is taken: only checks from before the
    # sightings table matter here, and those do not gain references any more.
    saved = await _saved_checks(database, check_id)
    async with aiosqlite.connect(database.db_path) as db:
        await db.execute("PRAGMA busy_timeout=5000")
        await db.execute("BEGIN IMMEDIATE")
        plan = await _plan(db, check_id, saved)
        for key in plan.removed:
            await db.execute("DELETE FROM verified_reference_identity WHERE identity_key = ?", (key,))
            await db.execute("DELETE FROM verified_reference_sighting WHERE identity_key = ?", (key,))
        for row in plan.kept:
            await _uncount(db, row, check_id)
        await db.commit()
    return plan.counts()


async def _uncount(db, row: _Kept, check_id: int) -> None:
    await db.execute(
        "UPDATE verified_reference_identity SET times_seen = ? WHERE identity_key = ?", (row.times_seen, row.key))
    await db.execute(
        "DELETE FROM verified_reference_sighting WHERE identity_key = ? AND check_id = ?", (row.key, check_id))
    if row.replaces_mark is not None:
        await db.execute(
            "DELETE FROM verified_reference_sighting WHERE identity_key = ? AND check_id <= 0", (row.key,))
        await db.executemany(
            "INSERT OR IGNORE INTO verified_reference_sighting (identity_key, check_id) VALUES (?, ?)",
            [(row.key, other) for other in (_OLD_COUNTER, *row.replaces_mark)])
    if row.was_last_seen_here:
        # The newest other check that still exists; none if all of them were deleted.
        marks = ", ".join("?" * len(row.others))
        cursor = await db.execute(
            f"SELECT id, paper_title FROM check_history WHERE id IN ({marks}) ORDER BY id DESC LIMIT 1", [*row.others])
        latest = await cursor.fetchone() or (None, None)
        await db.execute(
            "UPDATE verified_reference_identity SET last_seen_check_id = ?, last_seen_paper_title = ? "
            "WHERE identity_key = ?", (*latest, row.key))


async def _plan(db, check_id: int, saved: _SavedChecks) -> _Plan:
    cursor = await db.execute(
        """
        SELECT library.identity_key, library.times_seen, library.last_seen_check_id, sighting.check_id
        FROM verified_reference_identity AS library
        JOIN verified_reference_sighting AS sighting ON sighting.identity_key = library.identity_key
        WHERE library.identity_key IN (
            SELECT identity_key FROM verified_reference_sighting WHERE check_id = ? OR check_id <= ?)
        """,
        (check_id, -check_id),
    )
    rows, sightings = {}, defaultdict(set)
    for key, times_seen, last_check, sighted in await cursor.fetchall():
        rows[key] = (times_seen or 0, last_check)
        sightings[key].add(sighted)

    plan = _Plan([], [])
    for key, (times_seen, last_check) in rows.items():
        checks = {sighted for sighted in sightings[key] if sighted > 0}
        # A negative number marks a row counted before the table existed (see LIBRARY_SIGHTING_DDL).
        mark = -min(sightings[key]) if min(sightings[key]) <= 0 else None
        counted_before: Set[int] = set()
        if mark is not None:
            counted_before = {check for check in (*saved.get(key, ()), last_check) if check and check <= mark}
        if check_id not in checks | counted_before:
            continue
        others = (checks | counted_before) - {check_id}
        if mark is None:
            # Seen by a run without a stored check, which only the counter knows about.
            seen_elsewhere = times_seen > len(checks)
        else:
            # An old counter is no evidence, it grew several times per check. But a row that
            # is older than this check has been seen before, even if that check was deleted.
            seen_elsewhere = _OLD_COUNTER < mark < check_id
        if not others and not seen_elsewhere:
            plan.removed.append(key)
            continue
        plan.kept.append(_Kept(
            key, max(times_seen - 1, 1), last_check == check_id, others,
            counted_before - {check_id} if check_id in counted_before else None,
        ))
    return plan


async def _saved_checks(database, check_id: int) -> _SavedChecks:
    """Which saved checks contain the rows of this check that were counted before sightings were stored."""
    async with aiosqlite.connect(database.db_path) as db:
        cursor = await db.execute(
            "SELECT MIN(check_id) FROM verified_reference_sighting WHERE check_id <= ? OR (check_id <= 0 AND "
            "identity_key IN (SELECT identity_key FROM verified_reference_sighting WHERE check_id = ?))",
            (-check_id, check_id),
        )
        (mark,) = await cursor.fetchone()
        if not mark:
            return {}
        cursor = await db.execute(
            "SELECT identity_key FROM verified_reference_sighting WHERE check_id = ? "
            "UNION SELECT identity_key FROM verified_reference_identity WHERE last_seen_check_id = ?",
            (check_id, check_id),
        )
        wanted = {key for (key,) in await cursor.fetchall()}
        for ref in await _saved_references(database, db, check_id):
            wanted.add(await _library_key(database, ref))
        wanted.discard(None)
        cursor = await db.execute("SELECT alias_key FROM verified_reference_identity_alias")
        addresses = wanted | {alias for (alias,) in await cursor.fetchall()}

        found: Dict[str, Set[int]] = defaultdict(set)
        cursor = await db.execute(
            "SELECT id FROM check_history WHERE id <= ? AND results_json IS NOT NULL AND results_json != ''", (-mark,))
        for (saved_id,) in await cursor.fetchall():
            for ref in await _saved_references(database, db, saved_id):
                key = await _library_key(database, ref, addresses)
                if key in wanted:
                    found[key].add(saved_id)
    return found


async def _saved_references(database, db, check_id: int) -> list:
    saved = await database._read_saved_results(db, check_id, "id")
    return saved[-1] if saved else []


async def _library_key(database, ref, addresses: Optional[Set[str]] = None) -> Optional[str]:
    """The key of the library row for a saved reference; with ``addresses``, skip DOIs and arXiv IDs outside them."""
    try:
        key = database.reference_identity_key(ref)
        # A DOI or arXiv ID names its row directly. Only a title has to be compared with stored rows.
        if addresses is not None and key and key.startswith(("doi:", "arxiv:")) and key not in addresses:
            return None
        row = await database.lookup_reference_identity(ref)
    except (AttributeError, TypeError, ValueError) as error:
        logger.warning("A saved reference could not be matched with the library: %s", error)
        return None
    return row["identity_key"] if row else None
