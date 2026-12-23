"""Remove the references of one check from the shared reference library.

A row that only this check contained is deleted. A row that anything else has
seen as well stays and counts one check less. The check itself is not changed.

Only recorded sightings count as evidence. A row from before they were recorded
is left alone unless its record is complete (see _create_library_sightings):
neither its counter nor a citation in the saved results tells which checks saw
this very row, because it may have been deleted and stored again since.
"""

import hashlib
import json
from collections import defaultdict
from typing import Dict, List, NamedTuple, Optional, Set

import aiosqlite


class _Kept(NamedTuple):
    key: str
    times_seen: int
    was_last_seen_here: bool
    others: Set[int]


class _Plan(NamedTuple):
    removed: List[str]
    kept: List[_Kept]
    # Rows from an older version that this check may have seen. They are reported and not changed.
    skipped: List[str]

    def stays(self) -> dict[str, bool]:
        return {**dict.fromkeys(self.removed, False), **{row.key: True for row in self.kept}}

    def etag(self) -> str:
        data = (sorted(self.removed), sorted(self.skipped),
                sorted((row.key, row.times_seen, row.was_last_seen_here, sorted(row.others)) for row in self.kept))
        return '"' + hashlib.sha256(json.dumps(data).encode()).hexdigest() + '"'

    def counts(self) -> Dict[str, int]:
        counts = {"removed": len(self.removed), "kept": len(self.kept)}
        if self.skipped:
            counts["skipped"] = len(self.skipped)
        return counts


class CheckNotFound(Exception):
    """The check does not exist, or the user may not open it."""


class CheckNotFinished(Exception):
    """The check may still store references in the library."""


class PlanChanged(Exception):
    """The previously shown plan no longer describes this removal."""


async def rows_of_check(database, check_id: int) -> Dict[str, bool]:
    """The library rows of a check, and whether remove() would keep them."""
    return (await _planned(database, check_id)).stays()


async def filtered_page(database, check_id: int, *, limit, offset, q, status, user_id) -> Optional[dict]:
    """Permission, rows, markers and counts must all come from one snapshot."""
    async with aiosqlite.connect(database.db_path) as db:
        await db.execute("BEGIN")
        if await database._library_check_status(db, check_id, user_id) is None:
            return None
        plan = await _plan(database, db, check_id)
        stays = plan.stays()
        page = await database._seen_references_page(db, limit, offset, q, status, keys=stays, user_id=user_id)
        for item in page["items"]:
            item["stays"] = stays[item["identity_key"]]
        return {**page, "check": plan.counts()}


async def preview(database, check_id: int) -> Dict[str, int]:
    """What remove() would do now, without changing anything."""
    return (await _planned(database, check_id)).counts()


async def confirmation(database, check_id: int, user_id: Optional[int] = None) -> tuple[Dict[str, int], str]:
    """The same with a token that remove() accepts only while the plan stays the same."""
    plan = await _planned(database, check_id, user_id)
    return plan.counts(), plan.etag()


async def _planned(database, check_id: int, user_id: Optional[int] = None) -> _Plan:
    async with aiosqlite.connect(database.db_path) as db:
        await db.execute("BEGIN")
        return await _plan_of_finished_check(database, db, check_id, user_id)


async def remove(
    database, check_id: int, *, expected_plan: Optional[str] = None, user_id: Optional[int] = None,
) -> Dict[str, int]:
    async with aiosqlite.connect(database.db_path) as db:
        await db.execute("PRAGMA busy_timeout=5000")
        await db.execute("BEGIN IMMEDIATE")
        plan = await _plan_of_finished_check(database, db, check_id, user_id)
        if expected_plan is not None and expected_plan != plan.etag():
            raise PlanChanged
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
    if row.was_last_seen_here:
        # The newest other check that still exists; none if all of them were deleted.
        marks = ", ".join("?" * len(row.others))
        cursor = await db.execute(
            f"SELECT id, paper_title FROM check_history WHERE id IN ({marks}) ORDER BY id DESC LIMIT 1", [*row.others])
        latest = await cursor.fetchone() or (None, None)
        await db.execute(
            "UPDATE verified_reference_identity SET last_seen_check_id = ?, last_seen_paper_title = ? "
            "WHERE identity_key = ?", (*latest, row.key))


async def _plan_of_finished_check(database, db, check_id: int, user_id: Optional[int]) -> _Plan:
    status = await database._library_check_status(db, check_id, user_id)
    if status is None:
        raise CheckNotFound
    if status not in database.FINISHED_CHECK_STATUSES:
        raise CheckNotFinished
    return await _plan(database, db, check_id)


async def _plan(database, db, check_id: int) -> _Plan:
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

    plan = _Plan([], [], [])
    possible: List[str] = []  # counted before sightings were recorded, maybe also by this check
    for key, (times_seen, last_check) in rows.items():
        checks = {sighted for sighted in sightings[key] if sighted > 0}
        # Zero or a negative number marks a row with counts from an older version (see LIBRARY_SIGHTING_DDL).
        mark = min(sightings[key])
        if mark <= 0 and check_id <= -mark:
            (plan.skipped if check_id in checks else possible).append(key)
            continue
        # Each of these checks counted once, and an older version counted at least once before.
        recorded = len({check for check in checks if check > -mark}) + 1 if mark <= 0 else len(checks)
        if times_seen < recorded:
            plan.skipped.append(key)
        elif times_seen == 1:
            plan.removed.append(key)
        else:
            plan.kept.append(_Kept(key, times_seen - 1, last_check == check_id, checks - {check_id}))
    if possible:
        cited = await _cited_rows(database, db, check_id)
        plan.skipped.extend(key for key in possible if cited is None or key in cited)
    return plan


async def _cited_rows(database, db, check_id: int) -> Optional[Set[str]]:
    """Library rows that the saved citations of a check could be stored in; None if nothing usable was saved.

    This only tells which old rows to report as unclear, it never allows a change.
    """
    db.row_factory = aiosqlite.Row
    try:
        removed, results = await database._read_saved_results(db, check_id, "CAST(removed_references_json AS BLOB)")
        references = results + [item["reference"] for item in json.loads(removed or "[]")]
    except (KeyError, TypeError, ValueError):
        return None
    if not references:
        return None
    rows: Set[str] = set()
    for reference in references:
        try:
            edit = reference.get("manual_edit")
            rows |= await database.library_rows_for_citation(db, reference)
            if isinstance(edit, dict) and isinstance(edit.get("original"), dict):
                rows |= await database.library_rows_for_citation(db, edit["original"])
        except (AttributeError, KeyError, TypeError, ValueError):
            return None  # a damaged entry may have been any of them
    return rows
