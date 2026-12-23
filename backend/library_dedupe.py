"""Merge legacy duplicate rows of the global library, explicitly and reversibly.

The library (``verified_reference_identity``) is keyed by an identity key that
older versions derived inconsistently, so one work can sit under several keys.
This module merges only the groups that are safe by construction and is never
run by the app itself: call :func:`run` / :func:`rollback` or the
``library-dedupe`` command. Without ``apply`` nothing is written.

A group is merged only if every pair of its rows agrees (no transitive
conclusions): the same normalized primary DOI, or else arXiv ID, evidenced in
fields outside the stored key on each row, the same normalized title, year and
author list, the same report number and series, the same edition, type, version
and publication/preprint kind (stated on both rows or on neither), no differing
secondary arXiv ID, and no conflicting verdict.

The merged row keeps the most recently seen row unchanged except for the key
and the sighting counters. Strong replaced keys stay resolvable through the
alias table; weak keys are reserved for rollback. The full rows before and
after are journalled for the rollback.
"""

import json
import re
import sqlite3
from pathlib import Path
from collections import Counter, defaultdict
from itertools import combinations
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit
from uuid import uuid4

from backend.database import Database, LIBRARY_ALIAS_DDL

RULES_VERSION = 1
BUSY_TIMEOUT_MS = 5000
TABLE = "verified_reference_identity"
ALIASES = "verified_reference_identity_alias"
JOURNAL = "verified_reference_identity_dedupe_journal"
SIGHTINGS = "verified_reference_sighting"
_JOURNAL_DDL = f"""
    CREATE TABLE IF NOT EXISTS {JOURNAL} (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        migration_id TEXT NOT NULL,
        target_key TEXT NOT NULL,
        role TEXT NOT NULL,
        identity_key TEXT NOT NULL,
        row_json TEXT NOT NULL,
        identifier_kind TEXT NOT NULL,
        rules_version INTEGER NOT NULL,
        applied_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        rolled_back_at DATETIME
    )
"""
_DISCRIMINATORS = (
    ("edition", "edition_number", "edition-number", "edition_name"),
    ("type", "bibtex_type", "publication_type"),
    ("version", "arxiv_version", "cited_version"),
)


class UnknownMigration(Exception):
    """The named migration does not exist or was rolled back already."""

    def __init__(self):
        super().__init__("no merge with this ID is waiting to be rolled back")


class RollbackConflict(Exception):
    """Rows of the migration changed afterwards; nothing was restored."""

    def __init__(self, report: Dict[str, Any]):
        super().__init__(f"{report['conflicts']} merged group(s) changed after the migration")
        self.report = report


def _doi(value: Any) -> str:
    from refchecker.utils.doi_utils import normalize_doi

    text = str(value or "").strip()
    # Keep raw URL qualifiers before shared normalization can discard them.
    cut = re.search(r"[?#].*", text)
    doi = normalize_doi(text)
    # Old keys can carry the prefix twice ("doi:doi:10...").
    if not doi.startswith("10."):
        return ""
    # The shared normalization cuts a DOI at "?" and "#". Keep that part, so
    # two such DOIs stay apart; _facts leaves every row carrying one alone.
    return doi + (cut.group(0).lower() if cut else "")


def _arxiv(value: Any) -> Tuple[str, str]:
    """Return the arXiv ID without its version, and the version."""
    text = re.sub(r"^arxiv:\s*", "", str(value or "").strip().lower())
    match = re.fullmatch(r"(.+?)(v\d+)?", text)
    return (match.group(1), match.group(2) or "") if match else ("", "")


def _doi_url_evidence(result: Dict[str, Any]) -> List[str]:
    # Read each raw resolver URL: the live lookup strips queries and fragments
    # and keeps only the first DOI, which is not sufficient merge evidence.
    urls = result.get("authoritative_urls")
    if not isinstance(urls, list):
        return []
    values = []
    default_ports = {"http": ("80",), "https": ("443",), "": ("80", "443")}
    for entry in urls:
        raw = entry.get("url") if isinstance(entry, dict) else None
        if not isinstance(raw, str):
            continue
        raw = raw.strip()
        prefix = re.match(r"^(?:https?:)?//", raw, re.IGNORECASE)
        authority, slash, path = (raw[prefix.end():] if prefix else raw).partition("/")
        if not slash:
            continue
        try:
            url = urlsplit(raw if prefix else "//" + raw)
        except ValueError:
            continue
        host, colon, port = authority.lower().partition(":")
        if host != url.hostname or host not in {"doi.org", "dx.doi.org", "www.doi.org"}:
            continue
        if colon and port not in default_ports[url.scheme]:
            continue
        # Retain the raw path, including any query/fragment and empty delimiters.
        values.append("https://doi.org/" + path)
    return values


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip().casefold()


def _facts(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What the merge rule compares, or None for a row without DOI and arXiv ID."""
    from refchecker.utils.citation_choices import citation_signature

    result = Database._decode_cached_result(row)
    cited = Database._cited_fields(result)
    key = row["identity_key"] or ""
    dois = {_doi(value) for value in (
        row["doi"], result.get("doi"), result.get("verified_doi"), *_doi_url_evidence(result),
    )} - {""}
    arxiv = [_arxiv(value) for value in (
        row["arxiv_id"], result.get("arxiv_id"), result.get("verified_arxiv_id"),
        Database._arxiv_from_authoritative_urls(result),
    ) if value]
    key_doi = _doi(key[4:]) if key.startswith("doi:") else ""
    key_arxiv = _arxiv(key[6:])[0] if key.startswith("arxiv:") else ""
    if dois or key_doi:
        kind, evidence, in_key = "doi", dois, key_doi
    else:
        kind, evidence, in_key = "arxiv", {base for base, _ in arxiv}, key_arxiv
    if not evidence and not in_key:
        return None
    verdict = result.get("user_verdict")
    verdict_status = verdict.get("status") if isinstance(verdict, dict) else None
    problem = None
    if not evidence:
        problem = "identifier_one_sided"
    elif len(evidence) > 1 or (in_key and in_key not in evidence) or any(re.search(r"[?#]", doi) for doi in dois):
        problem = "identifier_ambiguous"
    elif kind == "doi" and key.startswith("arxiv:"):
        # Stored as the preprint; the DOI it also carries belongs to the publication.
        problem = "publication_vs_preprint"
    elif verdict and not verdict_status:
        # Not comparable, and merging would drop it on all rows but one.
        problem = "user_verdict_without_status"
    report = Database._stored_report_parts(row)
    return {
        "key": key,
        "kind": kind,
        "identifiers": sorted(evidence | ({in_key} if in_key else set())),
        "problem": problem,
        "title": Database._normalize_title(row["title"]),
        "year": row["year"],
        "authors": [re.sub(r"[^\w ]", "", _text(name)) for name in Database._author_names(row["authors"])],
        "report": (report.number, report.series),
        "discriminators": [
            next((_text(source[field]) for source in (cited, result) for field in fields if source.get(field)), "")
            for fields in _DISCRIMINATORS
        ] + [next((version for _, version in arxiv if version), "")],
        "version_kind": Database._citation_version_kind(cited),
        "arxiv": {base for base, _ in arxiv},
        "status": row["status"] or "",
        "user_verdict": verdict_status,
        "citation": citation_signature(cited),
    }


def _pair_conflict(a: Dict[str, Any], b: Dict[str, Any]) -> Optional[str]:
    if not a["title"] or a["title"] != b["title"]:
        return "title_differs"
    if a["year"] is None or a["year"] != b["year"]:
        return "year_differs"
    if not a["authors"] or a["authors"] != b["authors"]:
        return "authors_differ"
    if a["report"] != b["report"]:
        return "report_designation_differs"
    # A value stated on one side only counts as a difference.
    if a["discriminators"] != b["discriminators"]:
        return "edition_type_version_differs"
    if a["version_kind"] != b["version_kind"]:
        return "publication_vs_preprint"
    if a["arxiv"] and b["arxiv"] and a["arxiv"] != b["arxiv"]:
        return "secondary_identifier_differs"
    if a["status"] != b["status"] or a["user_verdict"] != b["user_verdict"]:
        return "conflicting_verdicts"
    # A user's verdict judges one citation; it must not end up on another one.
    if a["user_verdict"] and a["citation"] != b["citation"]:
        return "user_verdict_citation_differs"
    return None


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def _plan(conn: sqlite3.Connection) -> Tuple[int, List[Tuple[str, str, List[str]]], Counter]:
    """Return the row count, the mergeable groups and the skipped groups by reason."""
    buckets = defaultdict(list)
    stored = set()
    for row in conn.execute(f"SELECT * FROM {TABLE} ORDER BY identity_key"):
        stored.add(row["identity_key"])
        facts = _facts(dict(row))
        for identifier in (facts or {}).get("identifiers", ()):
            buckets[(facts["kind"], identifier)].append(facts)
    aliases = (
        {key for (key,) in conn.execute(f"SELECT alias_key FROM {ALIASES}")} if _table_exists(conn, ALIASES) else set()
    )
    groups, skipped = [], Counter()
    for (kind, identifier), members in sorted(buckets.items()):
        if len(members) < 2:
            continue
        target = f"{kind}:{identifier}"
        keys = [member["key"] for member in members]
        reason = next((member["problem"] for member in members if member["problem"]), None)
        reason = reason or next(filter(None, (_pair_conflict(a, b) for a, b in combinations(members, 2))), None)
        # The target key is taken: by an alias, or by a row that is not part of this group.
        if not reason and (aliases & {target, *keys} or target in stored - set(keys)):
            reason = "key_conflict"
        if reason:
            skipped[reason] += 1
        else:
            groups.append((kind, target, keys))
    return len(stored), groups, skipped


def _select(conn: sqlite3.Connection, key: str) -> Optional[Dict[str, Any]]:
    row = conn.execute(f"SELECT * FROM {TABLE} WHERE identity_key = ?", (key,)).fetchone()
    return dict(row) if row is not None else None


def _insert(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    conn.execute(
        f"INSERT INTO {TABLE} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()),
    )


def _merge_sightings(conn: sqlite3.Connection, target: str, keys: List[str]) -> int:
    """Give the target the checks of every row; return how often a check counted more than once."""
    if not _table_exists(conn, SIGHTINGS):
        return 0
    marks = ", ".join("?" * len(keys))
    # Negative numbers mark counts from before the table existed, not a check.
    shared = conn.execute(
        f"SELECT COUNT(*) - COUNT(DISTINCT check_id) FROM {SIGHTINGS} WHERE identity_key IN ({marks}) AND check_id > 0",
        keys,
    ).fetchone()[0]
    if target not in keys:  # sightings of a former row with this key
        conn.execute(f"DELETE FROM {SIGHTINGS} WHERE identity_key = ?", (target,))
    # The replaced keys keep theirs for the rollback.
    conn.execute(
        f"INSERT OR IGNORE INTO {SIGHTINGS} (identity_key, check_id)"
        f" SELECT ?, check_id FROM {SIGHTINGS} WHERE identity_key IN ({marks})", (target, *keys),
    )
    return shared


def _mark_unattributed(conn: sqlite3.Connection, key: str) -> None:
    """Say that a restored row has counts nobody can assign: the merge united the sightings, an old journal has none."""
    if _table_exists(conn, SIGHTINGS):
        conn.execute(
            f"INSERT OR IGNORE INTO {SIGHTINGS} (identity_key, check_id)"
            " SELECT ?, -COALESCE(MAX(id), 0) FROM check_history", (key,),
        )


def _merge_group(conn: sqlite3.Connection, migration_id: str, kind: str, target: str, keys: List[str]) -> None:
    rows = [_select(conn, key) for key in keys]
    # Like a repeated check, the latest sighting wins; ties go to the smallest key.
    merged = dict(max(rows, key=lambda row: row["last_seen"] or ""))
    merged.update(
        identity_key=target,
        # Counts add up, except for checks known to have counted on several rows.
        times_seen=sum(row["times_seen"] or 0 for row in rows) - _merge_sightings(conn, target, keys),
        first_seen=min((row["first_seen"] for row in rows if row["first_seen"]), default=None),
    )
    conn.executemany(f"DELETE FROM {TABLE} WHERE identity_key = ?", [(key,) for key in keys])
    _insert(conn, merged)
    conn.executemany(
        f"INSERT INTO {ALIASES} (alias_key, identity_key, migration_id) VALUES (?, ?, ?)",
        [(key, target, migration_id) for key in keys if key != target],
    )
    conn.executemany(
        f"INSERT INTO {JOURNAL} (migration_id, target_key, role, identity_key, row_json, identifier_kind,"
        " rules_version) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(migration_id, target, role, row["identity_key"], json.dumps(row, sort_keys=True), kind, RULES_VERSION)
         for role, row in [("before", row) for row in rows] + [("after", merged)]],
    )


def _connect(db_path: str, apply: bool) -> sqlite3.Connection:
    # Never create a database: a mistyped path must not look like an empty library.
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=rw", uri=True, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={int(BUSY_TIMEOUT_MS)}")
    if not apply:
        conn.execute("PRAGMA query_only=ON")
    conn.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
    return conn


def _finish(conn: sqlite3.Connection, commit: bool) -> None:
    try:
        conn.execute("COMMIT" if commit else "ROLLBACK")
    finally:
        conn.close()


def run(db_path: str, apply: bool = False) -> Dict[str, Any]:
    """Report the mergeable duplicate groups and, with ``apply``, merge them in one transaction."""
    conn = _connect(db_path, apply)
    try:
        total, groups, skipped = _plan(conn)
        migration_id = uuid4().hex if apply and groups else None
        if migration_id:
            conn.execute(LIBRARY_ALIAS_DDL)
            conn.execute(_JOURNAL_DDL)
            for kind, target, keys in groups:
                _merge_group(conn, migration_id, kind, target, keys)
    except BaseException:
        _finish(conn, commit=False)
        raise
    _finish(conn, commit=apply)
    merged = groups if migration_id else []
    return {
        "mode": "apply" if apply else "dry-run",
        "rows_total": total,
        "mergeable_groups": len(groups),
        "mergeable_rows": sum(len(keys) for _, _, keys in groups),
        "skipped_groups": dict(sorted(skipped.items())),
        "merged_groups": len(merged),
        "rows_removed": sum(len(keys) - 1 for _, _, keys in merged),
        "aliases_created": sum(key != target for _, target, keys in merged for key in keys),
        "migration_id": migration_id,
    }


def rollback(db_path: str, migration_id: Optional[str] = None, apply: bool = False) -> Dict[str, Any]:
    """Restore the rows of one migration (default: the latest one not rolled back).

    Raises :class:`RollbackConflict` and writes nothing if a merged row, a
    replaced key or an alias changed after the migration, and
    :class:`UnknownMigration` if ``migration_id`` names nothing to undo.
    """
    conn = _connect(db_path, apply)
    try:
        entries: List[Dict[str, Any]] = []
        if _table_exists(conn, JOURNAL):
            if migration_id is None:
                latest = conn.execute(
                    f"SELECT migration_id FROM {JOURNAL} WHERE rolled_back_at IS NULL ORDER BY id DESC LIMIT 1"
                ).fetchone()
                migration_id = latest[0] if latest else None
            entries = [dict(row) for row in conn.execute(
                f"SELECT * FROM {JOURNAL} WHERE migration_id = ? AND rolled_back_at IS NULL ORDER BY id",
                (migration_id,),
            )]
        if migration_id is not None and not entries:
            raise UnknownMigration()
        targets = defaultdict(lambda: {"before": [], "after": None})
        for entry in entries:
            row = json.loads(entry["row_json"])
            if entry["role"] == "after":
                targets[entry["target_key"]]["after"] = row
            else:
                targets[entry["target_key"]]["before"].append(row)
        conflicts = 0
        for target, state in targets.items():
            replaced = [row["identity_key"] for row in state["before"] if row["identity_key"] != target]
            aliases = conn.execute(
                f"SELECT alias_key FROM {ALIASES} WHERE identity_key = ? AND migration_id = ? ORDER BY alias_key",
                (target, migration_id),
            ).fetchall()
            conflicts += (
                _select(conn, target) != state["after"]
                or any(_select(conn, key) is not None for key in replaced)
                or [key for (key,) in aliases] != sorted(replaced)
            )
        report = {
            "mode": "apply" if apply else "dry-run",
            "migration_id": migration_id if entries else None,
            "groups": len(targets),
            "restorable_rows": sum(len(state["before"]) for state in targets.values()),
            "conflicts": conflicts,
            "restored_rows": 0,
        }
        if conflicts and apply:
            raise RollbackConflict(report)
        if apply:
            for target, state in targets.items():
                conn.execute(f"DELETE FROM {TABLE} WHERE identity_key = ?", (target,))
                for row in state["before"]:
                    _insert(conn, row)
                    _mark_unattributed(conn, row["identity_key"])
            if entries:
                conn.execute(f"DELETE FROM {ALIASES} WHERE migration_id = ?", (migration_id,))
                conn.execute(
                    f"UPDATE {JOURNAL} SET rolled_back_at = CURRENT_TIMESTAMP WHERE migration_id = ?", (migration_id,),
                )
            report["restored_rows"] = report["restorable_rows"]
    except BaseException:
        _finish(conn, commit=False)
        raise
    _finish(conn, commit=apply)
    return report
