"""Remove the references of one check from the shared reference library.

A row that only this check contained is deleted. A row that anything else has
seen as well stays and counts one check less. The check itself is not changed.
"""

import hashlib
import json
import logging
from collections import defaultdict
from typing import Dict, List, NamedTuple, Optional, Set

import aiosqlite

from .reference_editing import UNCHECKED_REFERENCE_STATUSES

logger = logging.getLogger(__name__)

# A mark that covers no check. It remains to say that the counter is from an older version.
_OLD_COUNTER = 0

# identity key -> saved checks that contain the row
_SavedChecks = Dict[str, Set[int]]
_ReportFamily = tuple[str, str, str]


class _Kept(NamedTuple):
    key: str
    times_seen: int
    was_last_seen_here: bool
    others: Set[int]
    # Checks to note one by one: the mark "every check up to here counts" would still include the removed one.
    replaces_mark: Optional[Set[int]]
    # Set when the removed check was the one that first_seen came from.
    first_seen: Optional[str]


class _Plan(NamedTuple):
    removed: List[str]
    kept: List[_Kept]
    skipped: List[str]

    def stays(self) -> dict[str, bool]:
        return {**dict.fromkeys(self.removed, False), **{row.key: True for row in self.kept}}

    def etag(self) -> str:
        data = (sorted(self.removed), sorted(self.skipped), [
            (row.key, row.times_seen, row.was_last_seen_here, sorted(row.others),
             sorted(row.replaces_mark) if row.replaces_mark is not None else None, row.first_seen)
            for row in sorted(self.kept, key=lambda row: row.key)
        ])
        return '"' + hashlib.sha256(json.dumps(data).encode()).hexdigest() + '"'

    def counts(self) -> Dict[str, int]:
        counts = {"removed": len(self.removed), "kept": len(self.kept)}
        if self.skipped:
            counts["skipped"] = len(self.skipped)
        return counts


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


async def confirmation(database, check_id: int) -> tuple[Dict[str, int], str]:
    plan = await _planned(database, check_id)
    return plan.counts(), plan.etag()


async def _planned(database, check_id: int) -> "_Plan":
    async with aiosqlite.connect(database.db_path) as db:
        await db.execute("BEGIN")
        return await _plan(database, db, check_id)


class PlanChanged(Exception):
    """The previously shown plan no longer describes this removal."""


async def remove(database, check_id: int, *, expected_plan: Optional[str] = None) -> Dict[str, int]:
    async with aiosqlite.connect(database.db_path) as db:
        await db.execute("PRAGMA busy_timeout=5000")
        await db.execute("BEGIN IMMEDIATE")
        plan = await _plan(database, db, check_id)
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
        "UPDATE verified_reference_identity SET times_seen = ?, first_seen = COALESCE(?, first_seen) "
        "WHERE identity_key = ?", (row.times_seen, row.first_seen, row.key))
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


async def _plan(database, db, check_id: int) -> _Plan:
    saved, uncertain = await _saved_checks(database, db, check_id)
    cursor = await db.execute(
        """
        SELECT library.identity_key, library.times_seen, library.last_seen_check_id, library.first_seen,
               library.seen_without_check, library.legacy_provenance_unknown, sighting.check_id
        FROM verified_reference_identity AS library
        JOIN verified_reference_sighting AS sighting ON sighting.identity_key = library.identity_key
        WHERE library.identity_key IN (
            SELECT identity_key FROM verified_reference_sighting WHERE check_id = ? OR check_id <= ?)
        """,
        (check_id, -check_id),
    )
    rows, sightings = {}, defaultdict(set)
    for key, times_seen, last_check, first_seen, unscoped, lost_provenance, sighted in await cursor.fetchall():
        rows[key] = (times_seen or 0, last_check, first_seen, bool(unscoped), lost_provenance)
        sightings[key].add(sighted)
    cursor = await db.execute("SELECT id, timestamp FROM check_history WHERE timestamp IS NOT NULL")
    started = dict(await cursor.fetchall())

    plan = _Plan([], [], [])
    for key, (times_seen, last_check, first_seen, unscoped, lost_provenance) in rows.items():
        checks = {sighted for sighted in sightings[key] if sighted > 0}
        # A negative number marks a row counted before the table existed (see LIBRARY_SIGHTING_DDL).
        mark = -min(sightings[key]) if min(sightings[key]) <= 0 else None
        counted_before: Set[int] = set()
        if mark is not None:
            counted_before = {check for check in saved.get(key, ()) if check <= mark}
            if last_check:
                counted_before.add(last_check)
        known_checks = checks | counted_before
        unknown_checks = {check for check in uncertain.get(key, ()) if mark is not None and check <= mark} - known_checks
        if check_id not in known_checks | unknown_checks:
            continue
        if lost_provenance or unknown_checks or (mark is not None and times_seen < len(known_checks) + unscoped):
            # Neither change the count nor turn any guess into a permanent sighting.
            plan.skipped.append(key)
            continue
        others = known_checks - {check_id}
        first_seen_now = None
        if mark is None:
            # Seen by a run without a stored check, which only the counter knows about.
            seen_elsewhere = times_seen > len(checks)
        else:
            # An old counter is no evidence, it grew several times per check. But a row that
            # is older than the checks known to contain it was seen by one that is deleted now.
            known = [started[check] for check in (check_id, *others) if check in started]
            older = bool(first_seen) and all(first_seen < start for start in known)
            seen_elsewhere = older or _OLD_COUNTER < mark < check_id
            if others and not older and others <= started.keys():
                first_seen_now = max(first_seen or "", min(started[check] for check in others))
        if not others and not seen_elsewhere and not unscoped:
            if mark is not None and times_seen > len(known_checks):
                # The excess might be old overcounting, but might remember a
                # CLI run or deleted check. It cannot authorize hard deletion.
                plan.skipped.append(key)
                continue
            plan.removed.append(key)
            continue
        plan.kept.append(_Kept(
            key, max(times_seen - 1, 1), last_check == check_id, others,
            counted_before - {check_id} if mark is not None and check_id <= mark else None, first_seen_now,
        ))
    return plan


async def _saved_checks(database, db, check_id: int) -> tuple[_SavedChecks, _SavedChecks]:
    """Known and possible old sightings, using the same snapshot as the plan."""
    db.row_factory = aiosqlite.Row
    cursor = await db.execute(
        "SELECT MIN(check_id) FROM verified_reference_sighting WHERE check_id <= ? OR (check_id <= 0 AND "
        "identity_key IN (SELECT identity_key FROM verified_reference_sighting WHERE check_id = ?))",
        (-check_id, check_id),
    )
    (mark,) = await cursor.fetchone()
    if not mark:
        return {}, {}
    cursor = await db.execute(
        "SELECT identity_key FROM verified_reference_sighting WHERE check_id = ? "
        "UNION SELECT identity_key FROM verified_reference_identity WHERE last_seen_check_id = ?",
        (check_id, check_id),
    )
    wanted = {key for (key,) in await cursor.fetchall()}
    selected, selected_unresolved = await _saved_references(database, db, check_id)
    for ref in selected:
        wanted.update(await _library_keys(database, db, ref))
    if selected_unresolved:
        cursor = await db.execute("SELECT identity_key FROM verified_reference_sighting WHERE check_id <= ?", (-check_id,))
        wanted.update(key for (key,) in await cursor.fetchall())
    cursor = await db.execute("SELECT alias_key FROM verified_reference_identity_alias")
    addresses = wanted | {alias for (alias,) in await cursor.fetchall()}

    found: _SavedChecks = defaultdict(set)
    uncertain: _SavedChecks = defaultdict(set)
    numbers: dict[_ReportFamily, set[str]] = defaultdict(set)
    series: dict[_ReportFamily, set[str]] = defaultdict(set)
    report_matches: list[tuple[int, _ReportFamily, set[str]]] = []
    cursor = await db.execute(
        "SELECT id FROM check_history WHERE id <= ? AND ((results_json IS NOT NULL AND results_json != '') "
        "OR status IN ('error', 'cancelled'))", (-mark,))
    for (saved_id,) in await cursor.fetchall():
        references, unresolved = await _saved_references(database, db, saved_id)
        if unresolved:
            # Missing verified identity or unreadable results: do not invent a sighting.
            for key in wanted:
                uncertain[key].add(saved_id)
        for ref in references:
            keys = await _library_keys(database, db, ref, addresses)
            matches = wanted & keys
            if len(keys) > 1:
                for key in matches:
                    uncertain[key].add(saved_id)
            report = _report_evidence(database, ref)
            if report:
                family, number, label_series = report
                numbers[family].add(number)
                series[family].add(label_series)
                if len(keys) == 1 and matches:
                    report_matches.append((saved_id, family, matches))
            elif len(keys) == 1:
                for key in matches:
                    found[key].add(saved_id)

    # Also look for competing numbers/series in the old results, not just in
    # today's rows. Deleting a candidate earlier does not make the history unique.
    ambiguous = {family for variants in (numbers, series) for family, values in variants.items()
                 if "" in values and len(values) > 2}
    for saved_id, family, matches in report_matches:
        target = uncertain if family in ambiguous else found
        for key in matches:
            target[key].add(saved_id)
    return found, uncertain


def _report_evidence(database, ref) -> Optional[tuple[_ReportFamily, str, str]]:
    """The title/author/year family used for assigning report designations."""
    try:
        key = database.reference_identity_key(ref)
        if not key or not key.startswith("title:"):
            return None
        report = database._report_title_parts(ref.get("title") or ref.get("verified_title"), database._report_snapshot(ref))
        surname = database._first_author_surname(database._author_names(ref.get("authors")))
        year = str(ref.get("year") or ref.get("verified_year") or "")
        return (report.base, year, surname), report.number, report.series
    except (AttributeError, KeyError, TypeError, ValueError):
        return None  # _library_keys already logged the malformed reference.


async def _saved_references(database, db, check_id: int) -> tuple[list, bool]:
    """Saved citations before any local edits, and whether some identities are missing."""
    try:
        saved = await database._read_saved_results(db, check_id, "status, CAST(removed_references_json AS BLOB)")
        if saved is None:
            return [], True
        status, removed, results = saved
        references = results + [item["reference"] for item in json.loads(removed or "[]")]
    except (KeyError, TypeError, ValueError):
        return [], True
    original_refs = []
    unresolved = status in ("error", "cancelled")
    for ref in references:
        edit = ref.get("manual_edit") if isinstance(ref, dict) else None
        if not isinstance(edit, dict):
            # Add-reference and incomplete scans can save citations without
            # verifying or storing them in the library. Real sightings still count.
            status = ref.get("status") if isinstance(ref, dict) else None
            if not isinstance(status, str) or status not in UNCHECKED_REFERENCE_STATUSES:
                original_refs.append(ref)
            continue
        if edit.get("original_was_unchecked") is True:
            continue
        original = edit.get("original")
        key = edit.get("original_library_key")
        if not key and str(ref.get("id", "")).startswith("manual-"):
            # Older builds did not say whether the added citation was verified
            # before its local edit. Do not treat the edited result as proof.
            unresolved = True
            continue
        scheme, _, ident = key.partition(":") if isinstance(key, str) else (None, None, None)
        if scheme in ("doi", "arxiv") and ident:
            original_refs.append({"doi" if scheme == "doi" else "arxiv_id": ident})
        elif isinstance(original, dict):
            try:
                original_key = database.reference_identity_key(original)
            except (AttributeError, KeyError, TypeError, ValueError):
                original_key = None
            if original_key and (original_key == key or original_key.startswith(("doi:", "arxiv:"))):
                original_refs.append(original)
            else:
                unresolved = True
        else:
            unresolved = True
    return original_refs, unresolved


async def _library_keys(database, db, ref, addresses: Optional[Set[str]] = None) -> Set[str]:
    """Possible keys for a saved reference; skip unrelated strong identifiers."""
    try:
        key = database.reference_identity_key(ref)
        # A DOI or arXiv ID names its row directly. Only a title has to be compared with stored rows.
        if addresses is not None and key and key.startswith(("doi:", "arxiv:")) and key not in addresses:
            return set()
        return await database.legacy_sighting_keys(db, ref)
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        # Without a key it could not be stored in the library either.
        logger.warning("A saved reference could not be matched with the library: %r", error)
        return set()
