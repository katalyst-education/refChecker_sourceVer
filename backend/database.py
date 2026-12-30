"""
Database module for storing check history and LLM configurations
"""
import aiosqlite
import base64
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
from contextlib import suppress
from datetime import datetime
from typing import List, Optional, Dict, Any, Iterable, NamedTuple
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4
from cryptography.fernet import Fernet, InvalidToken

from backend import check_attachments
from backend.reference_status import (
    SOURCE_UNAVAILABLE_REASONS, effective_reference_status as _get_effective_reference_status,
)
from backend.user_verdict import revert_user_verdict
from refchecker.utils.venue_abbreviations import container_title_candidate, venues_identity_match
from refchecker.utils.web_citations import URL_REFERENCE, without_url_stand_in

# Module logger. Several call sites in this file (Seen-Refs backstop,
# fernet decrypt warnings, etc.) reference `logger` directly; without
# this definition any check that hits those paths crashes with
# `NameError: name 'logger' is not defined` — surfaced especially on
# LLM-extracted runs where the Seen-Refs backstop fires.
logger = logging.getLogger(__name__)


_REFERENCE_UID_FIELDS = (
    "id", "title", "authors", "year", "venue", "journal", "doi", "DOI",
    "arxiv_id", "pmid", "cited_url", "url", "raw", "raw_text", "type",
)

_LIBRARY_REPORT_IDENTITY = "_library_report_identity"
_LIBRARY_LOCAL_KEY_PREFIX = "unmerged:"
_LIBRARY_STRONG_KEY_PREFIXES = ("doi:", "arxiv:")
# Keys replaced by the explicit duplicate merge (backend/library_dedupe.py).
# The table stays empty until that command is applied.
LIBRARY_ALIAS_DDL = """
    CREATE TABLE IF NOT EXISTS verified_reference_identity_alias (
        alias_key TEXT PRIMARY KEY,
        identity_key TEXT NOT NULL,
        migration_id TEXT NOT NULL
    )
"""
# Which check contained which library row. A check saves a reference many times
# (first result, recheck rounds, completion) but counts once in times_seen.
# Zero or a negative check_id marks a row counted before this table existed:
# every check up to that number may be part of its times_seen already.
LIBRARY_SIGHTING_DDL = """
    CREATE TABLE IF NOT EXISTS verified_reference_sighting (
        identity_key TEXT NOT NULL,
        check_id INTEGER NOT NULL,
        PRIMARY KEY (identity_key, check_id)
    ) WITHOUT ROWID
"""


_LIBRARY_RESULT_UPDATE = ", ".join(f"{column} = excluded.{column}" for column in (
    "title", "authors", "year", "venue", "verified_url", "matched_db", "status", "result_json", "logic_version"))
_LIBRARY_LAST_SEEN_UPDATE = "last_seen = excluded.last_seen, " + ", ".join(
    f"{column} = COALESCE(excluded.{column}, verified_reference_identity.{column})"
    for column in ("last_seen_check_id", "last_seen_paper_title"))


class LibraryRestore(NamedTuple):
    """Adding library rows from saved checks again: when the check ran, and the rows created so far."""
    seen_at: str
    created: set[str]


class _ReportDesignation(NamedTuple):
    base: str
    label: str
    number: str
    series: str

    def compatible_with(self, other: "_ReportDesignation") -> bool:
        return (not self.number or not other.number or self.number == other.number) and (
            not self.series or not other.series or self.series == other.series
        )


def ensure_reference_uids(results: Any) -> Any:
    """Return reference rows with a stable, collision-safe ``ref_uid``.

    Citation ``index`` values are document metadata, not row identifiers: PDFs
    can contain duplicate or malformed numbering and editing can renumber the
    list. Existing UIDs therefore win; legacy rows receive a deterministic UID
    derived from cited metadata plus their occurrence among exact duplicates.
    Once any mutation is persisted, that UID travels with the row permanently.
    """
    if not isinstance(results, list):
        return results

    used: set[str] = set()
    occurrences: Dict[str, int] = {}
    identified: List[Any] = []
    for ref in results:
        if not isinstance(ref, dict):
            identified.append(ref)
            continue

        row = dict(ref)
        existing = str(row.get("ref_uid") or "").strip()
        if existing and existing not in used:
            uid = existing
        else:
            identity = {
                key: row.get(key)
                for key in _REFERENCE_UID_FIELDS
                if row.get(key) not in (None, "", [])
            }
            signature = json.dumps(
                identity, sort_keys=True, ensure_ascii=False, default=str,
                separators=(",", ":"),
            )
            occurrence = occurrences.get(signature, 0)
            occurrences[signature] = occurrence + 1
            seed = f"{signature}\x1f{occurrence}"
            uid = f"ref-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:24]}"
            collision = 1
            while uid in used:
                collision_seed = f"{seed}\x1f{collision}"
                uid = f"ref-{hashlib.sha256(collision_seed.encode('utf-8')).hexdigest()[:24]}"
                collision += 1

        row["ref_uid"] = uid
        used.add(uid)
        identified.append(row)
    return identified


class ReferenceSearchLimitReached(Exception):
    """Raised when a user already has the allowed number of live searches."""


def _sanitize_loaded_reference_results(results: Any) -> Any:
    """Refresh citation-specific suggestions and corrections in stored rows."""
    if not isinstance(results, list):
        return results
    from refchecker.utils.reference_suggestions import suppress_redundant_arxiv_suggestions
    from backend.reference_result import safe_correction_candidate

    cleaned = []
    for ref in results:
        if not isinstance(ref, dict):
            cleaned.append(ref)
            continue
        # Result-level arxiv_id may come from the verified database record, so
        # use the preserved cited URL as the evidence that the citation itself
        # already contained arXiv. DOI is safe to keep: whether cited or resolved,
        # it makes an additional optional arXiv URL redundant in the UI.
        cited = {
            "url": ref.get("cited_url"),
            "doi": ref.get("doi"),
            "DOI": ref.get("DOI"),
            "verified_doi": ref.get("verified_doi"),
        }
        normalized = suppress_redundant_arxiv_suggestions(ref, cited)
        if normalized.get("corrected_reference"):
            normalized["corrected_reference"] = safe_correction_candidate(
                normalized["corrected_reference"],
                [*(normalized.get("errors") or []), *(normalized.get("warnings") or [])],
            )
        # Backfill the explicit state for decisions stored before
        # `match_decision` existed. Those rows already recorded the rejected
        # confirmation warning, but still carried an active correction and
        # therefore reappeared as a generic "Apply fix" after refresh.
        dismissed_possible_match = any(
            (warning.get("error_type") or warning.get("warning_type")) == "possible_alternative"
            and warning.get("user_decision") == "dismissed"
            for warning in (normalized.get("dismissed_warnings") or [])
            if isinstance(warning, dict)
        )
        if dismissed_possible_match:
            normalized["match_decision"] = "kept_cited"
            candidate = normalized.get("corrected_reference")
            if candidate and not normalized.get("dismissed_corrected_reference"):
                normalized["dismissed_corrected_reference"] = candidate
            normalized["corrected_reference"] = None
        cleaned.append(normalized)
    # The UID of an older row depends on the authors it was stored with.
    return [without_url_stand_in(row) for row in ensure_reference_uids(cleaned)]


def _read_kept_references(value: Optional[str]) -> List[Dict[str, Any]]:
    """Removed or unchecked references of a check; they already carry their UID."""
    return [without_url_stand_in(item) for item in json.loads(value or "[]")]


def _read_provider_health(value: Optional[str]) -> List[Dict[str, Any]]:
    """Older checks and incomplete snapshots have an empty availability history."""
    try:
        providers = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return [provider for provider in providers if isinstance(provider, dict)] if isinstance(providers, list) else []


def _read_reference_lists(value: Optional[str]) -> List[Dict[str, str]]:
    if value is None:
        return [
            {"id": "further_checks", "name": "Further Checks"},
            {"id": "could_not_find", "name": "Could not Find"},
        ]
    return json.loads(value)


SECRET_VALUE_PREFIX = "enc:"
SECRET_KEY_ENV_VAR = "REFCHECKER_SECRET_KEY"
SECRET_KEY_FILE_NAME = ".secret.key"
_fernet_instance: Optional[Fernet] = None


def _normalize_secret_key(raw_value: str) -> bytes:
    """Normalize environment-provided key material into a Fernet key."""
    candidate = raw_value.strip().encode("utf-8")
    try:
        decoded = base64.urlsafe_b64decode(candidate)
        if len(decoded) == 32:
            return candidate
    except Exception:
        pass
    return base64.urlsafe_b64encode(hashlib.sha256(candidate).digest())


def _get_secret_key_path() -> Path:
    return get_data_dir() / SECRET_KEY_FILE_NAME


def _get_or_create_secret_key() -> bytes:
    configured_key = os.environ.get(SECRET_KEY_ENV_VAR, "").strip()
    if configured_key:
        return _normalize_secret_key(configured_key)

    key_path = _get_secret_key_path()
    if key_path.exists():
        return key_path.read_bytes().strip()

    key = Fernet.generate_key()
    key_path.write_bytes(key)
    if os.name != "nt":
        os.chmod(key_path, 0o600)
    return key


def _get_fernet() -> Fernet:
    global _fernet_instance
    if _fernet_instance is None:
        _fernet_instance = Fernet(_get_or_create_secret_key())
    return _fernet_instance


def _is_encrypted_secret(value: Optional[str]) -> bool:
    return bool(value and value.startswith(SECRET_VALUE_PREFIX))


def _is_legacy_fernet_token(value: str) -> bool:
    """Check if a value looks like a bare Fernet token (no enc: prefix)."""
    return bool(value and value.startswith('gAAAAA') and len(value) > 40)


def encrypt_secret(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if value == "" or _is_encrypted_secret(value):
        return value
    # If it's already a legacy Fernet token, just add the prefix
    if _is_legacy_fernet_token(value):
        return f"{SECRET_VALUE_PREFIX}{value}"
    token = _get_fernet().encrypt(value.encode("utf-8")).decode("ascii")
    return f"{SECRET_VALUE_PREFIX}{token}"


def decrypt_secret(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if value == "":
        return value
    if _is_encrypted_secret(value):
        token = value[len(SECRET_VALUE_PREFIX):].encode("ascii")
        try:
            return _get_fernet().decrypt(token).decode("utf-8")
        except Exception:
            logger.warning("Failed to decrypt stored secret (encryption key may have changed)")
            return None
    # Handle legacy Fernet tokens without the enc: prefix
    if _is_legacy_fernet_token(value):
        try:
            return _get_fernet().decrypt(value.encode("ascii")).decode("utf-8")
        except Exception:
            pass
    return value


def current_verification_logic_version() -> int:
    """Version of the checking logic that produced a cached verdict.

    Read from the shared core so every path agrees on the value. Imported
    lazily because ``backend.database`` is loaded during startup, before the
    ``src`` tree is guaranteed to be on ``sys.path``. Falls back to 0 — a
    version that never matches anything stored — so a broken import makes the
    cache abstain rather than silently replay results of unknown vintage.
    """
    try:
        from refchecker.core.verification_logic_version import VERIFICATION_LOGIC_VERSION
        return int(VERIFICATION_LOGIC_VERSION)
    except Exception:
        logger.debug("Could not read the verification logic version; treating cache as stale")
        return 0


def cached_result_is_current(row: Any) -> bool:
    """True if a cached verification row was produced by the current logic.

    Rows written before the stamp existed have ``logic_version`` NULL and are
    always stale: the fixes made since then would otherwise never reach any
    reference the app had already seen.
    """
    try:
        stored = row["logic_version"]
    except (KeyError, IndexError, TypeError):
        # Column missing entirely (older schema, or a SELECT that didn't ask
        # for it) — can't prove the row is current, so don't trust it.
        return False
    if stored is None:
        return False
    try:
        return int(stored) == current_verification_logic_version()
    except (TypeError, ValueError):
        return False


def get_data_dir() -> Path:
    """Get platform-appropriate user data directory for refchecker.
    
    If REFCHECKER_DATA_DIR environment variable is set, use that path.
    Otherwise, use platform-specific defaults:
    
    Windows: %LOCALAPPDATA%\refchecker
    macOS: ~/Library/Application Support/refchecker
    Linux: ~/.local/share/refchecker
    """
    # Check for environment variable override (useful for Docker)
    env_data_dir = os.environ.get("REFCHECKER_DATA_DIR")
    if env_data_dir:
        data_dir = Path(env_data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir
    
    if sys.platform == "win32":
        # Windows: use LOCALAPPDATA
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        # macOS: use Application Support
        base = Path.home() / "Library" / "Application Support"
    else:
        # Linux/Unix: use XDG_DATA_HOME or ~/.local/share
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    
    data_dir = base / "refchecker"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_logs_dir() -> Path:
    """Get directory for refchecker log files.

    Honors REFCHECKER_LOG_DIR for installs that want logs on a different
    volume than the SQLite DB / uploads (e.g. background database-refresh
    logs that can grow into the tens of gigabytes).  Falls back to
    ``get_data_dir() / "logs"``.
    """
    env_log_dir = os.environ.get("REFCHECKER_LOG_DIR")
    if env_log_dir:
        log_dir = Path(env_log_dir)
    else:
        log_dir = get_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir



def _compute_reference_buckets_from_results(
    results: List[Dict[str, Any]],
    is_complete: bool,
    stored_total_refs: Optional[int] = None,
) -> Dict[str, int]:
    """Compute display and persistence counters from reference results."""
    latest_results_by_citation: Dict[str, Dict[str, Any]] = {}
    for fallback_index, ref in enumerate(ensure_reference_uids(results)):
        if not isinstance(ref, dict):
            continue
        status = str(ref.get("status") or "").strip().lower()
        if not status or status in {"pending", "checking", "in_progress", "queued", "processing", "started", "unchecked"}:
            continue
        cited_identity = {
            key: ref.get(key)
            for key in _REFERENCE_UID_FIELDS
            if ref.get(key) not in (None, "", [])
        }
        citation_key = json.dumps(
            {"index": ref.get("index"), "cited": cited_identity},
            sort_keys=True,
            ensure_ascii=False,
            default=str,
            separators=(",", ":"),
        )
        if not cited_identity and ref.get("index") is None:
            citation_key = f"fallback:{fallback_index}"
        latest_results_by_citation[citation_key] = ref

    counters = {
        "errors_count": 0,
        "warnings_count": 0,
        "suggestions_count": 0,
        "refs_with_errors": 0,
        "refs_with_warnings_only": 0,
        "refs_with_suggestions_only": 0,
        "unverified_count": 0,
        "verified_count": 0,
        "refs_verified": 0,
    }
    for ref in latest_results_by_citation.values():
        if ref.get("review_list"):
            continue
        effective_status = _get_effective_reference_status(ref, is_complete)
        errors = ref.get("errors") or []
        warnings = ref.get("warnings") or []
        suggestions = ref.get("suggestions") or []
        counters["errors_count"] += sum(
            1 for error in errors
            if str((error or {}).get("error_type") or "").lower() != "unverified"
        )
        counters["warnings_count"] += len(warnings)
        counters["suggestions_count"] += len(suggestions)
        if effective_status == "error":
            counters["refs_with_errors"] += 1
        elif effective_status == "warning":
            counters["refs_with_warnings_only"] += 1
        elif effective_status == "suggestion":
            counters["refs_with_suggestions_only"] += 1
        elif effective_status == "unverified":
            counters["unverified_count"] += 1
        if effective_status in {"verified", "suggestion"}:
            counters["refs_verified"] += 1
            counters["verified_count"] += 1

    processed_refs = len(latest_results_by_citation)
    try:
        stored_total = int(stored_total_refs) if stored_total_refs is not None else 0
    except (TypeError, ValueError):
        stored_total = 0
    return {
        "processed_refs": processed_refs,
        "total_refs": max(stored_total, processed_refs),
        **counters,
    }


class CheckRunningError(ValueError):
    """The scan still owns the bibliography rows."""


class Database:
    """Handles SQLite database operations for check history and LLM configs"""

    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            db_path = str(get_data_dir() / "refchecker_history.db")
        self.db_path = db_path

    async def _get_connection(self):
        """Get a database connection with proper settings for concurrent access"""
        db = await aiosqlite.connect(self.db_path)
        # Enable WAL mode for better concurrent read/write
        await db.execute("PRAGMA journal_mode=WAL")
        # Set busy timeout to 5 seconds
        await db.execute("PRAGMA busy_timeout=5000")
        return db

    async def init_db(self):
        """Initialize database schema"""
        async with aiosqlite.connect(self.db_path) as db:
            # Enable WAL mode for better concurrent access
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=5000")
            # Check history table
            await db.execute("""
                CREATE TABLE IF NOT EXISTS check_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    paper_title TEXT NOT NULL,
                    paper_source TEXT NOT NULL,
                    source_type TEXT DEFAULT 'url',
                    custom_label TEXT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    completed_at DATETIME,
                    duration_ms INTEGER,
                    input_bytes INTEGER,
                    source_host TEXT,
                    paper_identifier_type TEXT,
                    paper_identifier_value TEXT,
                    paper_key TEXT,
                    issue_type_counts_json TEXT,
                    cache_hit BOOLEAN DEFAULT 0,
                    bibliography_source_kind TEXT,
                    failure_class TEXT,
                    cancel_reason TEXT,
                    batch_size INTEGER,
                    total_refs INTEGER,
                    errors_count INTEGER,
                    warnings_count INTEGER,
                    suggestions_count INTEGER DEFAULT 0,
                    unverified_count INTEGER,
                    refs_with_errors INTEGER DEFAULT 0,
                    refs_with_warnings_only INTEGER DEFAULT 0,
                    refs_verified INTEGER DEFAULT 0,
                    results_json TEXT,
                    unchecked_references_json TEXT,
                    citation_order_json TEXT,
                    incomplete_extraction_json TEXT,
                    retraction_lookup_json TEXT,
                    provider_health_json TEXT,
                    reference_lists_json TEXT,
                    removed_references_json TEXT,
                    llm_provider TEXT,
                    llm_model TEXT,
                    llm_config_id TEXT,
                    extraction_method TEXT,
                    status TEXT DEFAULT 'completed',
                    team_id INTEGER REFERENCES teams(id)
                )
            """)

            await db.execute("""
                CREATE TABLE IF NOT EXISTS reference_investigation_evidence (
                    id TEXT PRIMARY KEY,
                    check_id INTEGER NOT NULL REFERENCES check_history(id),
                    reference_uid TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            await db.execute("CREATE INDEX IF NOT EXISTS idx_reference_evidence_check ON reference_investigation_evidence(check_id, reference_uid)")
            await db.execute("""
                CREATE TRIGGER IF NOT EXISTS delete_reference_investigation_evidence
                AFTER DELETE ON check_history
                BEGIN
                    DELETE FROM reference_investigation_evidence WHERE check_id = OLD.id;
                END
            """)

            # LLM configurations table
            await db.execute("""
                CREATE TABLE IF NOT EXISTS llm_configs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT,
                    endpoint TEXT,
                    reasoning_effort TEXT,
                    max_tokens INTEGER,
                    context_length INTEGER,
                    timeout_seconds INTEGER,
                    api_key_encrypted TEXT,
                    is_default BOOLEAN DEFAULT 0,
                    user_id INTEGER REFERENCES users(id),
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # App settings table (for Semantic Scholar key, etc.)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value_encrypted TEXT,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)

            await db.execute("""
                CREATE TABLE IF NOT EXISTS user_preferences (
                    user_id INTEGER NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, key)
                )
            """)

            # Verification cache table - stores results keyed by reference content hash
            await db.execute("""
                CREATE TABLE IF NOT EXISTS verification_cache (
                    cache_key TEXT PRIMARY KEY,
                    result_json TEXT NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Background, per-reference "Search all DBs" operations. API keys
            # are deliberately never stored here; only display-safe progress
            # and the final projected reference are persisted.
            await db.execute("""
                CREATE TABLE IF NOT EXISTS reference_search_operations (
                    operation_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL UNIQUE,
                    user_id INTEGER NOT NULL DEFAULT -1,
                    check_id INTEGER NOT NULL,
                    reference_key TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    progress_json TEXT NOT NULL DEFAULT '{}',
                    result_json TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    completed_at DATETIME
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_reference_search_active
                ON reference_search_operations(user_id, check_id, reference_key, status)
            """)

            # Identity-keyed reference table. The verification_cache above is
            # keyed by the verbatim reference string a paper used; this one
            # lives alongside it, keyed by canonical identifiers (DOI / ArXiv
            # ID / normalized title). Lets the app reuse verifications across
            # checks regardless of how a given paper happened to cite the
            # source, and powers the "Seen References" tab.
            await db.execute("""
                CREATE TABLE IF NOT EXISTS verified_reference_identity (
                    identity_key TEXT PRIMARY KEY,
                    title TEXT,
                    authors TEXT,
                    year INTEGER,
                    doi TEXT,
                    arxiv_id TEXT,
                    venue TEXT,
                    verified_url TEXT,
                    matched_db TEXT,
                    status TEXT,
                    result_json TEXT NOT NULL,
                    times_seen INTEGER DEFAULT 1,
                    first_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
                    last_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
                    last_seen_check_id INTEGER,
                    last_seen_paper_title TEXT,
                    logic_version INTEGER
                )
            """)
            await db.execute("CREATE INDEX IF NOT EXISTS idx_vri_doi ON verified_reference_identity(doi)")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_vri_arxiv ON verified_reference_identity(arxiv_id)")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_vri_last_seen ON verified_reference_identity(last_seen DESC)")
            await db.execute(LIBRARY_ALIAS_DDL)
            # Best-effort column add for existing installs — ignore errors
            # since the columns may already exist from a previous startup.
            for ddl in (
                "ALTER TABLE verified_reference_identity ADD COLUMN last_seen_check_id INTEGER",
                "ALTER TABLE verified_reference_identity ADD COLUMN last_seen_paper_title TEXT",
                # NULL on existing rows, which is exactly right: they were
                # written by older checking logic and must be re-verified.
                "ALTER TABLE verified_reference_identity ADD COLUMN logic_version INTEGER",
            ):
                try:
                    await db.execute(ddl)
                except Exception:
                    pass

            # Users table (for multi-user mode)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    email TEXT,
                    name TEXT,
                    avatar_url TEXT,
                    is_admin BOOLEAN DEFAULT 0,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(provider, provider_id)
                )
            """)

            # OAuth accounts table (links OAuth identities to users)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS oauth_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    provider TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(provider, provider_id)
                )
            """)

            # Teams (issue #66). A team is owned by one user and groups any
            # number of member users. Owner-gated mutations live in main.py;
            # the schema is idempotent (CREATE TABLE IF NOT EXISTS) and mirrors
            # the migration style used by users/oauth_accounts above.
            await db.execute("""
                CREATE TABLE IF NOT EXISTS teams (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    owner_user_id INTEGER NOT NULL REFERENCES users(id),
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS team_members (
                    team_id INTEGER NOT NULL REFERENCES teams(id),
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    role TEXT NOT NULL DEFAULT 'member',
                    joined_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (team_id, user_id)
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_team_members_user ON team_members(user_id)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_teams_owner ON teams(owner_user_id)"
            )
            # Per-team audit log: who added/removed whom (and other team changes),
            # so the team view can show an activity feed. actor/target emails are
            # denormalised so the log stays readable even if a user later leaves.
            await db.execute("""
                CREATE TABLE IF NOT EXISTS team_activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    team_id INTEGER NOT NULL REFERENCES teams(id),
                    actor_user_id INTEGER REFERENCES users(id),
                    actor_email TEXT,
                    action TEXT NOT NULL,
                    target_user_id INTEGER,
                    target_email TEXT,
                    detail TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_team_activity_team ON team_activity(team_id, id)"
            )

            # Tiny key/value store for one-time migrations. Keeps the
            # bump-schema-and-clean-stale-rows logic out of the column
            # additions in `_ensure_columns` so each migration is a
            # named step we can extend later.
            await db.execute("""
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)

            await db.execute("""
                CREATE TABLE IF NOT EXISTS check_folders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER REFERENCES users(id),
                    name TEXT NOT NULL,
                    term TEXT,
                    note TEXT,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
            await check_attachments.create_schema(db)
            # One transaction up to the commit below: a start that dies in between
            # must not leave a new column behind without its recomputed values.
            await db.execute("BEGIN IMMEDIATE")
            await self._ensure_columns(db)
            await self._migrate_plaintext_secrets(db)
            await self._migrate_stale_verified_identity(db)
            await self._create_library_sightings(db)
            
            # Create index for batch queries
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_check_history_batch_id 
                ON check_history(batch_id)
            """)
            # Create index for per-user history queries
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_check_history_user_id
                ON check_history(user_id)
            """)
            # v0.7.46: composite index on (user_id, timestamp DESC) and
            # raw (timestamp DESC) so the `ORDER BY timestamp DESC LIMIT N`
            # query the sidebar fires on every page load doesn't scan the
            # whole table. After the 800-paper batch landed users had
            # 1600+ rows and /history timed out at 30s because the planner
            # was doing a full sort.
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_check_history_timestamp
                ON check_history(timestamp DESC)
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_check_history_user_timestamp
                ON check_history(user_id, timestamp DESC)
            """)
            # R26: index team-shared checks so get_team_checks /
            # team-member batch reads don't scan the whole table.
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_check_history_team_id
                ON check_history(team_id)
            """)
            await db.execute("CREATE INDEX IF NOT EXISTS idx_check_history_folder_id ON check_history(folder_id)")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_check_folders_user_id ON check_folders(user_id)")
            await db.commit()

    async def _ensure_columns(self, db: aiosqlite.Connection):
        """Ensure new columns exist for older databases."""
        async with db.execute("PRAGMA table_info(check_history)") as cursor:
            columns = {row[1] async for row in cursor}
        if "folder_id" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN folder_id INTEGER REFERENCES check_folders(id)")
        if "pending_folder_id" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN pending_folder_id INTEGER")
        if "source_type" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN source_type TEXT DEFAULT 'url'")
        if "custom_label" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN custom_label TEXT")
        if "reference_lists_json" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN reference_lists_json TEXT")
        if "removed_references_json" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN removed_references_json TEXT")
        if "unchecked_references_json" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN unchecked_references_json TEXT")
        if "provider_health_json" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN provider_health_json TEXT")
        if "citation_order_json" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN citation_order_json TEXT")
        if "incomplete_extraction_json" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN incomplete_extraction_json TEXT")
        if "retraction_lookup_json" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN retraction_lookup_json TEXT")
        if "suggestions_count" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN suggestions_count INTEGER DEFAULT 0")
        if "refs_with_errors" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN refs_with_errors INTEGER DEFAULT 0")
        if "refs_with_warnings_only" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN refs_with_warnings_only INTEGER DEFAULT 0")
        recompute_history_counts = False
        if "refs_with_suggestions_only" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN refs_with_suggestions_only INTEGER DEFAULT 0")
            recompute_history_counts = True
        if "refs_verified" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN refs_verified INTEGER DEFAULT 0")
        if "llm_config_id" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN llm_config_id TEXT")
        if "extraction_method" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN extraction_method TEXT")
        if "thumbnail_path" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN thumbnail_path TEXT")
        if "bibliography_source_path" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN bibliography_source_path TEXT")
        if "batch_id" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN batch_id TEXT")
        if "batch_label" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN batch_label TEXT")
        if "original_filename" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN original_filename TEXT")
        if "user_id" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN user_id INTEGER REFERENCES users(id)")
        if "started_at" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN started_at DATETIME")
        if "completed_at" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN completed_at DATETIME")
        if "duration_ms" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN duration_ms INTEGER")
        if "input_bytes" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN input_bytes INTEGER")
        if "source_host" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN source_host TEXT")
        if "paper_identifier_type" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN paper_identifier_type TEXT")
        if "paper_identifier_value" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN paper_identifier_value TEXT")
        if "paper_key" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN paper_key TEXT")
        if "issue_type_counts_json" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN issue_type_counts_json TEXT")
        if "cache_hit" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN cache_hit BOOLEAN DEFAULT 0")
        if "bibliography_source_kind" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN bibliography_source_kind TEXT")
        if "failure_class" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN failure_class TEXT")
        if "cancel_reason" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN cancel_reason TEXT")
        if "batch_size" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN batch_size INTEGER")
        # Team-scoped sharing (issue #66 / R26). A check (and therefore its
        # batch) can be shared with one team; non-null means members of that
        # team may read it in addition to the owner. Nullable so single-user
        # mode and unshared checks behave exactly as before.
        if "team_id" not in columns:
            await db.execute("ALTER TABLE check_history ADD COLUMN team_id INTEGER REFERENCES teams(id)")

        await db.execute(
            "UPDATE check_history SET started_at = COALESCE(started_at, timestamp) WHERE started_at IS NULL"
        )

        if recompute_history_counts:
            await self._recompute_history_counts(db)

        # Ensure user_id column in llm_configs
        async with db.execute("PRAGMA table_info(llm_configs)") as cursor:
            llm_columns = {row[1] async for row in cursor}
        if "user_id" not in llm_columns:
            await db.execute("ALTER TABLE llm_configs ADD COLUMN user_id INTEGER REFERENCES users(id)")
        if "api_key_encrypted" not in llm_columns:
            await db.execute("ALTER TABLE llm_configs ADD COLUMN api_key_encrypted TEXT")
        if "reasoning_effort" not in llm_columns:
            await db.execute("ALTER TABLE llm_configs ADD COLUMN reasoning_effort TEXT")
        if "max_tokens" not in llm_columns:
            await db.execute("ALTER TABLE llm_configs ADD COLUMN max_tokens INTEGER")
        if "context_length" not in llm_columns:
            await db.execute("ALTER TABLE llm_configs ADD COLUMN context_length INTEGER")
        if "timeout_seconds" not in llm_columns:
            await db.execute("ALTER TABLE llm_configs ADD COLUMN timeout_seconds INTEGER")

        # Ensure is_admin column in users
        async with db.execute("PRAGMA table_info(users)") as cursor:
            user_columns = {row[1] async for row in cursor}
        if "is_admin" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN is_admin BOOLEAN DEFAULT 0")

    async def _read_saved_results(self, db: aiosqlite.Connection, check_id: int, columns: str) -> Optional[list]:
        """Read ``columns`` and the parsed results of one check for a walk over all checks.

        Returns None, after logging the check, if the row cannot be used: raising
        would undo a migration and block every later start. Text is fetched as
        a BLOB and decoded here, because SQLite reports invalid UTF-8 with the
        same exception type as a full disk; database errors do propagate.
        """
        try:
            async with db.execute(
                f"SELECT {columns}, CAST(results_json AS BLOB) FROM check_history WHERE id = ?", (check_id,)
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return None  # deleted meanwhile
            values = [value.decode("utf-8") if isinstance(value, bytes) else value for value in row]
            values[-1] = json.loads(values[-1])
            if not isinstance(values[-1], list):
                raise ValueError("the saved results are not a list")
            return values
        except (ValueError, RecursionError, MemoryError) as e:
            logger.warning("Saved results of check %s left out: %s: %s", check_id, type(e).__name__, e)
            return None

    async def _recompute_history_counts(self, db: aiosqlite.Connection):
        """Recompute aggregate count columns for existing check_history rows.

        Used as a one-time migration when a new bucket column is added so that
        previously saved entries match the reference-level totals derived from
        their stored ``results_json``.
        """
        async with db.execute(
            "SELECT id FROM check_history WHERE results_json IS NOT NULL AND results_json != ''"
        ) as cursor:
            check_ids = [row[0] for row in await cursor.fetchall()]

        for check_id in check_ids:
            saved = await self._read_saved_results(db, check_id, "CAST(status AS BLOB), total_refs")
            if saved is None:
                continue
            status, stored_total, parsed = saved
            if not parsed:
                continue
            try:
                buckets = _compute_reference_buckets_from_results(
                    parsed,
                    is_complete=status in {"completed", "cancelled", "error"},
                    stored_total_refs=stored_total,
                )
            except Exception as e:
                # Raising would undo the migration and block every later start.
                logger.warning("History counts of check %s kept as stored: %s", check_id, e)
                continue
            await db.execute(
                """
                UPDATE check_history
                   SET total_refs = ?,
                       errors_count = ?,
                       warnings_count = ?,
                       suggestions_count = ?,
                       unverified_count = ?,
                       refs_with_errors = ?,
                       refs_with_warnings_only = ?,
                       refs_with_suggestions_only = ?,
                       refs_verified = ?
                 WHERE id = ?
                """,
                (
                    buckets["total_refs"],
                    buckets["errors_count"],
                    buckets["warnings_count"],
                    buckets["suggestions_count"],
                    buckets["unverified_count"],
                    buckets["refs_with_errors"],
                    buckets["refs_with_warnings_only"],
                    buckets["refs_with_suggestions_only"],
                    buckets["refs_verified"],
                    check_id,
                ),
            )

    async def _migrate_plaintext_secrets(self, db: aiosqlite.Connection):
        """Encrypt any legacy plaintext values left in secret storage columns."""
        async with db.execute(
            "SELECT id, api_key_encrypted FROM llm_configs WHERE api_key_encrypted IS NOT NULL AND api_key_encrypted != ''"
        ) as cursor:
            llm_rows = await cursor.fetchall()
        for config_id, api_key in llm_rows:
            encrypted = encrypt_secret(api_key)
            if encrypted != api_key:
                await db.execute(
                    "UPDATE llm_configs SET api_key_encrypted = ? WHERE id = ?",
                    (encrypted, config_id),
                )

        async with db.execute(
            "SELECT key, value_encrypted FROM app_settings WHERE value_encrypted IS NOT NULL AND value_encrypted != ''"
        ) as cursor:
            setting_rows = await cursor.fetchall()
        for key, value in setting_rows:
            encrypted = encrypt_secret(value)
            if encrypted != value:
                await db.execute(
                    "UPDATE app_settings SET value_encrypted = ?, updated_at = CURRENT_TIMESTAMP WHERE key = ?",
                    (encrypted, key),
                )

    @staticmethod
    async def _create_library_sightings(db: aiosqlite.Connection):
        """Add the sightings table if needed, with what the older version recorded about its rows."""
        async with db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'verified_reference_sighting'"
        ) as cursor:
            exists = await cursor.fetchone()
        if not exists:
            await db.execute(LIBRARY_SIGHTING_DDL)
            # Every write used to count, so a count of one is a single write, and the row names
            # its check. That record is complete; all other rows are marked.
            await db.execute(
                "INSERT INTO verified_reference_sighting (identity_key, check_id) "
                "SELECT identity_key, CASE WHEN times_seen = 1 AND last_seen_check_id > 0 THEN last_seen_check_id "
                "ELSE -(SELECT COALESCE(MAX(id), 0) FROM check_history) END "
                "FROM verified_reference_identity WHERE identity_key IS NOT NULL"
            )
        async with db.execute("SELECT 1 FROM schema_meta WHERE key = 'library_sightings_v'") as cursor:
            repaired = await cursor.fetchone()
        if not repaired:
            if exists:
                await Database._mark_inferred_sightings(db)
            await db.execute("INSERT INTO schema_meta(key, value) VALUES('library_sightings_v', '1')")
        # A later check overwrites "last seen in", the only check an old row names.
        await db.execute(
            "INSERT OR IGNORE INTO verified_reference_sighting (identity_key, check_id) "
            "SELECT r.identity_key, r.last_seen_check_id FROM verified_reference_identity r "
            "WHERE r.last_seen_check_id > 0 AND EXISTS (SELECT 1 FROM verified_reference_sighting s "
            "WHERE s.identity_key = r.identity_key AND s.check_id <= 0)"
        )

    @staticmethod
    async def _mark_inferred_sightings(db: aiosqlite.Connection):
        """Mark rows whose sightings an earlier version did not record but infer.

        Removing a check replaced the mark of an old row by zero and by the checks whose
        saved results cite it. Undoing a merge left the united sightings to its rows.
        """
        suspects = "SELECT identity_key FROM verified_reference_sighting WHERE check_id = 0"
        async with db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'verified_reference_identity_dedupe_journal'"
        ) as cursor:
            if await cursor.fetchone():
                undone = "FROM verified_reference_identity_dedupe_journal WHERE rolled_back_at IS NOT NULL"
                suspects += f" UNION SELECT identity_key {undone} UNION SELECT target_key {undone}"
        await db.execute(
            "INSERT OR IGNORE INTO verified_reference_sighting (identity_key, check_id) "
            "SELECT identity_key, -(SELECT COALESCE(MAX(id), 0) FROM check_history) "
            f"FROM verified_reference_identity WHERE identity_key IN ({suspects})"
        )

    async def _migrate_stale_verified_identity(self, db: aiosqlite.Connection):
        """Drop pre-fix rows from the Seen-Refs cache.

        Rows written before the v0.7 bug round had two issues that the
        per-read code can't fully cover:

        1. Identity keys were computed from cited fields only, so the
           same paper could appear under multiple keys depending on
           which version of the cascade saw it first. New writes use a
           cascade that prefers DOI/arXiv from authoritative_urls, so
           old keys are inconsistent with the new ones.
        2. result_json carried the pre-split shape (verified canonical
           values overwrote cited title/authors/year) — replaying those
           through the verify endpoint would re-introduce the "mixed
           up" metadata that #13 fixed.

        Migration is one-shot, gated on `schema_meta.key = 'seen_refs_v'`.
        We DELETE rows whose result_json is missing every `verified_*`
        sibling AND has a status of verified/warning (i.e. they came
        from a real verification, not a bare insert). Bare-insert rows
        with status=unverified are left alone — they don't carry stale
        canonical metadata.
        """
        async with db.execute(
            "SELECT value FROM schema_meta WHERE key = 'seen_refs_v'"
        ) as cursor:
            row = await cursor.fetchone()
        current_version = int(row[0]) if row and row[0] else 0
        # v3 forces a backfill from every completed check_history row.
        # Reason: v0.7.7 - v0.7.10 had a latent NameError in the
        # Seen-Refs backstop (database.py used `logger` without
        # importing logging). New checks failed to populate the
        # library silently. v0.7.11 fixed the logger but a user
        # who'd already installed an earlier version would still see
        # an empty library. This migration sweeps every persisted
        # check result and re-upserts so the library catches up.
        TARGET_VERSION = 3
        if current_version >= TARGET_VERSION:
            return

        # Cleanup, backfill and marker belong together: a failed backfill undoes
        # all of them, so the next start repeats it without counting refs twice.
        await db.execute("SAVEPOINT seen_refs_migration")

        # Rows whose status was a real verification but whose result has none of
        # the new keys are pre-split. Matched in SQL: parsing the JSON per row
        # would balloon for big caches, and one undecodable row would block the start.
        cursor = await db.execute(
            """
            DELETE FROM verified_reference_identity
            WHERE status IN ('verified', 'warning')
              AND result_json != ''
              AND instr(result_json, 'verified_title') = 0
              AND instr(result_json, 'verified_authors') = 0
              AND instr(result_json, 'verified_year') = 0
              AND instr(result_json, 'verified_doi') = 0
              AND instr(result_json, 'verified_arxiv_id') = 0
            """
        )
        if cursor.rowcount > 0:
            logger.info(
                "seen-refs migration: deleted %d pre-fix verified rows so the cache repopulates with the new identity-key cascade",
                cursor.rowcount,
            )
        # v3 backfill: walk every completed check's results_json and
        # upsert each ref. A key bumps times_seen once per check.
        # Cheap: SQLite indexed reads + one INSERT per ref.
        if current_version < 3:
            try:
                async with db.execute(
                    "SELECT id FROM check_history WHERE status IN ('completed', 'cancelled') "
                    "AND results_json IS NOT NULL AND results_json != '' ORDER BY id"
                ) as cursor:
                    check_ids = [row[0] for row in await cursor.fetchall()]
                backfilled = 0
                skipped = 0
                for check_id in check_ids:
                    saved = await self._read_saved_results(db, check_id, "CAST(paper_title AS BLOB)")
                    if saved is None:
                        continue
                    paper_title, results = saved
                    counted = set()
                    for ref in results:
                        if not isinstance(ref, dict):
                            continue
                        try:
                            ident = self.reference_identity_key(ref)
                            if not ident:
                                skipped += 1
                                continue
                            if ident in counted:
                                continue
                            authors_field = (
                                ref.get("authors") if isinstance(ref.get("authors"), str)
                                else json.dumps(ref.get("authors") or [], default=str)
                            )
                            year_val = (
                                int(ref.get("year")) if str(ref.get("year") or "").isdigit() else None
                            )
                            await db.execute(
                                """
                                INSERT INTO verified_reference_identity
                                    (identity_key, title, authors, year, doi, arxiv_id, venue,
                                     verified_url, matched_db, status, result_json,
                                     times_seen, first_seen, last_seen,
                                     last_seen_check_id, last_seen_paper_title)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, ?, ?)
                                ON CONFLICT(identity_key) DO UPDATE SET
                                    times_seen = verified_reference_identity.times_seen + 1,
                                    last_seen = CURRENT_TIMESTAMP,
                                    last_seen_check_id = COALESCE(excluded.last_seen_check_id, verified_reference_identity.last_seen_check_id),
                                    last_seen_paper_title = COALESCE(excluded.last_seen_paper_title, verified_reference_identity.last_seen_paper_title)
                                """,
                                (
                                    ident,
                                    ref.get("title"),
                                    authors_field,
                                    year_val,
                                    (ref.get("doi") or "").strip() or None,
                                    (ref.get("arxiv_id") or "").strip() or None,
                                    ref.get("venue"),
                                    ref.get("verified_url"),
                                    (
                                        ref.get("matched_database")
                                        or ref.get("matched_db")
                                        or ref.get("_matched_database")
                                    ),
                                    ref.get("status") or "",
                                    json.dumps(ref, default=str),
                                    check_id,
                                    paper_title,
                                ),
                            )
                            counted.add(ident)
                            backfilled += 1
                        except (sqlite3.InterfaceError, sqlite3.ProgrammingError,
                                sqlite3.DataError, sqlite3.IntegrityError):
                            skipped += 1  # this ref can never be stored
                        except (sqlite3.Error, MemoryError):
                            raise  # disk full, I/O, lock: the run is incomplete
                        except Exception:
                            skipped += 1  # malformed ref
                logger.info(
                    "seen-refs backfill (v3): wrote %d refs, skipped %d (no identity key or unusable)",
                    backfilled, skipped,
                )
            except Exception as e:
                if not db.in_transaction:
                    raise  # SQLite already rolled back everything, not just the savepoint
                await db.execute("ROLLBACK TO seen_refs_migration")
                await db.execute("RELEASE seen_refs_migration")
                logger.warning("seen-refs v3 backfill failed, retrying on the next start: %s", e)
                return

        async with db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'verified_reference_sighting'"
        ) as cursor:
            if await cursor.fetchone():
                # An earlier attempt failed after which sightings were recorded, but of rows
                # that may just have been replaced or counted again: none of them is evidence.
                await db.execute(
                    "INSERT OR IGNORE INTO verified_reference_sighting (identity_key, check_id) "
                    "SELECT identity_key, -(SELECT COALESCE(MAX(id), 0) FROM check_history) FROM verified_reference_identity "
                    "WHERE identity_key IS NOT NULL"
                )
        await db.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('seen_refs_v', ?)",
            (str(TARGET_VERSION),),
        )
        await db.execute("RELEASE seen_refs_migration")

    async def save_check(self,
                         paper_title: str,
                         paper_source: str,
                         source_type: str,
                         total_refs: int,
                         errors_count: int,
                         warnings_count: int,
                         suggestions_count: int,
                         unverified_count: int,
                         refs_with_errors: int,
                         refs_with_warnings_only: int,
                         refs_verified: int,
                         results: List[Dict[str, Any]],
                         llm_provider: Optional[str] = None,
                         llm_model: Optional[str] = None,
                         extraction_method: Optional[str] = None,
                         refs_with_suggestions_only: int = 0) -> int:
        """Save a check result to database"""
        results = ensure_reference_uids(results)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("""
                INSERT INTO check_history
                (paper_title, paper_source, source_type, total_refs, errors_count, warnings_count,
                 suggestions_count, unverified_count, refs_with_errors, refs_with_warnings_only,
                 refs_with_suggestions_only,
                 refs_verified, results_json, llm_provider, llm_model, extraction_method)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                paper_title,
                paper_source,
                source_type,
                total_refs,
                errors_count,
                warnings_count,
                suggestions_count,
                unverified_count,
                refs_with_errors,
                refs_with_warnings_only,
                refs_with_suggestions_only,
                refs_verified,
                json.dumps(results),
                llm_provider,
                llm_model,
                extraction_method
            ))
            await db.commit()
            return cursor.lastrowid

    async def get_history(self, limit: int = 50, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Get recent check history, optionally filtered by user.

        ``results_json`` is pulled and returned as ``results``, bounded by
        ``limit`` (50 by default).  History cards use those references to
        apply the same citation-style/cosmetic-issue filtering as the
        selected-check Summary.  Returning only persisted aggregate columns
        made a cold page load show different buckets until the user clicked
        the row and the detail endpoint supplied its references.

        The result data is also used to recompute persisted counters, which
        may be stale during an in-progress run or after older application
        versions.  The 800-paper-batch case that originally motivated a
        compact history response remains bounded because the frontend asks
        for at most 50 rows.
        """
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            select_cols = (
                "id, paper_title, paper_source, custom_label, timestamp, "
                "total_refs, errors_count, warnings_count, suggestions_count, unverified_count, "
                "refs_with_errors, refs_with_warnings_only, refs_with_suggestions_only, refs_verified, "
                "llm_provider, llm_model, llm_config_id, "
                "status, source_type, batch_id, batch_label, "
                "bibliography_source_kind, original_filename, results_json, reference_lists_json, provider_health_json, "
                "incomplete_extraction_json, citation_order_json, removed_references_json IS NOT NULL AS has_removed_references"
            )
            if user_id is not None:
                query = f"""
                    SELECT {select_cols}
                    FROM check_history
                    WHERE user_id = ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                """
                params = (user_id, limit)
            else:
                query = f"""
                    SELECT {select_cols}
                    FROM check_history
                    ORDER BY timestamp DESC
                    LIMIT ?
                """
                params = (limit,)
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
                history = []
                for row in rows:
                    item = dict(row)
                    # Completed checks open directly from history on startup.
                    # Include their saved lists and citation numbering report
                    # alongside the reference rows.
                    item["reference_lists"] = _read_reference_lists(item.pop("reference_lists_json", None))
                    item["provider_health"] = _read_provider_health(item.pop("provider_health_json", None))
                    item["incomplete_extraction"] = json.loads(item.pop("incomplete_extraction_json") or "null")
                    item["citation_order"] = json.loads(item.pop("citation_order_json") or "null")
                    raw_results = item.pop('results_json', None)
                    has_removed = item.pop('has_removed_references')
                    # v0.7.65: recompute display stats from results_json
                    # so processed_refs / unverified_count reflect the
                    # actual reference array (the persisted aggregate
                    # columns can be stale during in-progress runs).
                    if raw_results:
                        try:
                            parsed_results = _sanitize_loaded_reference_results(
                                json.loads(raw_results)
                            )
                        except Exception:
                            parsed_results = []
                        if isinstance(parsed_results, list) and (parsed_results or has_removed):
                            # Keep the references on the history item.  The
                            # frontend deliberately derives all visible
                            # summary buckets from reference objects when
                            # available; this makes a cold load identical to
                            # the detail state loaded after selecting a row.
                            item['results'] = parsed_results
                            buckets = _compute_reference_buckets_from_results(
                                parsed_results,
                                is_complete=item.get('status') in {'completed', 'cancelled', 'error'},
                                stored_total_refs=item.get('total_refs'),
                            )
                            # buckets carries a reconciled total_refs (>= processed_refs)
                            # so the sidebar card never renders "59/43".
                            item.update(buckets)
                    history.append(item)
                return history

    @staticmethod
    def _check_access_filter(user_id, team_ids):
        if user_id is None:
            return "1", ()  # Single-user mode.
        if not team_ids:
            return "check_history.user_id = ?", (user_id,)
        placeholders = ", ".join("?" for _ in team_ids)
        return f"(check_history.user_id = ? OR check_history.team_id IN ({placeholders}))", (user_id, *team_ids)

    async def get_check_by_id(
        self,
        check_id: int,
        user_id: Optional[int] = None,
        team_ids: Optional[List[int]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Get specific check result by ID, optionally enforcing user ownership.

        When ``team_ids`` is provided alongside ``user_id``, a check is also
        visible if it is shared with one of those teams (``team_id`` in
        ``team_ids``) — the single-check counterpart of the team-aware batch
        reads, so a team member can open a check shared with them (R26). With
        ``user_id`` None there is no scoping (single-user mode)."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            access, params = self._check_access_filter(user_id, team_ids)
            async with db.execute(
                f"SELECT * FROM check_history WHERE id = ? AND {access}", (check_id, *params)
            ) as cursor:
                row = await cursor.fetchone()
                if row:
                    result = dict(row)
                    # Folder membership is private even when the check is team-shared.
                    result.pop("folder_id", None)
                    result.pop("pending_folder_id", None)
                    result["reference_lists"] = _read_reference_lists(result.pop("reference_lists_json", None))
                    result["removed_references"] = _read_kept_references(result.pop("removed_references_json"))
                    unchecked_json = result.pop("unchecked_references_json", None)
                    if unchecked_json:
                        result["unchecked_references"] = _read_kept_references(unchecked_json)
                    result["provider_health"] = _read_provider_health(result.pop("provider_health_json", None))
                    result["incomplete_extraction"] = json.loads(result.pop("incomplete_extraction_json") or "null")
                    citation_order_json = result.pop("citation_order_json", None)
                    result["citation_order"] = json.loads(citation_order_json) if citation_order_json else None
                    result["retraction_lookup"] = json.loads(result.pop("retraction_lookup_json", None) or "{}")
                    # Parse JSON results
                    if result['results_json']:
                        result['results'] = _sanitize_loaded_reference_results(
                            json.loads(result['results_json'])
                        )
                        if isinstance(result['results'], list) and (result['results'] or result['removed_references']):
                            # Pass the stored total so the recompute reconciles it
                            # up to the real processed count (never < processed_refs),
                            # keeping the selected-check Summary <= 100%.
                            result.update(_compute_reference_buckets_from_results(
                                result['results'],
                                is_complete=result.get('status') in {'completed', 'cancelled', 'error'},
                                stored_total_refs=result.get('total_refs'),
                            ))
                    if result.get('issue_type_counts_json'):
                        result['issue_type_counts'] = json.loads(result['issue_type_counts_json'])
                    return result
                return None

    async def save_check_citation_order(
        self, check_id: int, report: Dict[str, Any], *, user_id: Optional[int],
        expected_results_json: Optional[str], expected_unchecked: List[Dict[str, Any]],
    ) -> bool:
        """Store only the citation report, provided its reference snapshot is still current."""
        async with aiosqlite.connect(self.db_path) as conn:
            row = await self._read_bibliography_for_edit(conn, check_id, user_id)
            self._require_terminal_bibliography(row)
            if (row["results_json"] != expected_results_json
                    or _read_kept_references(row["unchecked_references_json"]) != expected_unchecked):
                return False
            await conn.execute(
                "UPDATE check_history SET citation_order_json = ? WHERE id = ?",
                (json.dumps(report), check_id),
            )
            await conn.commit()
            return True

    async def merge_check_retraction_lookup(self, check_id: int, lookup: Dict[str, Any]) -> None:
        """Merge DOI observations without touching the bibliography or check status."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT retraction_lookup_json FROM check_history WHERE id = ?", (check_id,)
            ) as cursor:
                row = await cursor.fetchone()
            if row:
                existing = json.loads(row[0] or "{}")
                existing.update(lookup)
                await db.execute(
                    "UPDATE check_history SET retraction_lookup_json = ? WHERE id = ?",
                    (json.dumps(existing), check_id),
                )
            await db.commit()

    async def _delete_checks(self, condition: str, value: Any, user_id: Optional[int]) -> List[Dict[str, Any]]:
        """Delete checks and return what names their stored files, see check_sources."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            owned, values = ("", (value,)) if user_id is None else (" AND user_id = ?", (value, user_id))
            where = condition + owned
            # Lock out other writers before reading the rows we will delete.
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT id, source_type, paper_source, bibliography_source_path "
                f"FROM check_history WHERE {where}", values,
            ) as cursor:
                deleted = [dict(row) for row in await cursor.fetchall()]
            await db.execute(f"DELETE FROM check_history WHERE {where}", values)
            await db.commit()
            return deleted

    async def delete_check(self, check_id: int, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Delete a check from history, optionally enforcing user ownership. Returns the deleted rows."""
        return await self._delete_checks("id = ?", check_id, user_id)

    async def update_check_label(self, check_id: int, label: str, user_id: Optional[int] = None) -> bool:
        """Update the custom label for a check, optionally enforcing user ownership."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            if user_id is not None:
                cursor = await db.execute(
                    "UPDATE check_history SET custom_label = ? WHERE id = ? AND user_id = ?",
                    (label, check_id, user_id)
                )
            else:
                cursor = await db.execute(
                    "UPDATE check_history SET custom_label = ? WHERE id = ?",
                    (label, check_id)
                )
            await db.commit()
            return cursor.rowcount > 0

    async def update_check_title(self, check_id: int, paper_title: str) -> bool:
        """Update the paper title for a check"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(
                "UPDATE check_history SET paper_title = ? WHERE id = ?",
                (paper_title, check_id)
            )
            await db.commit()
            return True

    async def create_pending_check(self,
                                    paper_title: str,
                                    paper_source: str,
                                    source_type: str,
                                    llm_provider: Optional[str] = None,
                                    llm_model: Optional[str] = None,
                                    batch_id: Optional[str] = None,
                                    batch_label: Optional[str] = None,
                                    original_filename: Optional[str] = None,
                                    user_id: Optional[int] = None,
                                    started_at: Optional[str] = None,
                                    input_bytes: Optional[int] = None,
                                    source_host: Optional[str] = None,
                                    paper_identifier_type: Optional[str] = None,
                                    paper_identifier_value: Optional[str] = None,
                                    paper_key: Optional[str] = None,
                                    batch_size: Optional[int] = None,
                                    *, pending_folder_id: Optional[int] = None,
                                    llm_config_id: Optional[int | str] = None) -> int:
        """Create a pending check entry before verification starts"""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("""
                INSERT INTO check_history
                (paper_title, paper_source, source_type, total_refs, errors_count, warnings_count,
                 suggestions_count, unverified_count, results_json, llm_provider, llm_model, llm_config_id,
                 status,
                 batch_id, batch_label, original_filename, user_id, started_at, input_bytes,
                 source_host, paper_identifier_type, paper_identifier_value, paper_key, batch_size,
                 pending_folder_id)
                VALUES (?, ?, ?, 0, 0, 0, 0, 0, '[]', ?, ?, ?, 'in_progress', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                paper_title,
                paper_source,
                source_type,
                llm_provider,
                llm_model,
                llm_config_id,
                batch_id,
                batch_label,
                original_filename,
                user_id,
                started_at,
                input_bytes,
                source_host,
                paper_identifier_type,
                paper_identifier_value,
                paper_key,
                batch_size,
                pending_folder_id,
            ))
            await db.commit()
            return cursor.lastrowid

    async def update_check_incomplete_extraction(self, check_id: int, lost: Dict[str, int]) -> None:
        """Keep how many LLM blocks of the reference list were lost, however the check ends."""
        async with aiosqlite.connect(self.db_path) as connection:
            await connection.execute("PRAGMA busy_timeout=5000")
            await connection.execute(
                "UPDATE check_history SET incomplete_extraction_json = ? WHERE id = ?", (json.dumps(lost), check_id))
            await connection.commit()

    async def update_check_provider_health(self, check_id: int, providers: List[Dict[str, Any]]) -> bool:
        """Keep the scan's availability observations alongside its reference results."""
        async with aiosqlite.connect(self.db_path) as connection:
            await connection.execute("PRAGMA busy_timeout=5000")
            cursor = await connection.execute(
                "UPDATE check_history SET provider_health_json = ? WHERE id = ?",
                (json.dumps(providers), check_id),
            )
            await connection.commit()
            return cursor.rowcount > 0

    async def update_check_results(self,
                                    check_id: int,
                                    paper_title: Optional[str],
                                    total_refs: int,
                                    errors_count: int,
                                    warnings_count: int,
                                    suggestions_count: int,
                                    unverified_count: int,
                                    refs_with_errors: int,
                                    refs_with_warnings_only: int,
                                    refs_verified: int,
                                    results: List[Dict[str, Any]],
                                    status: str = 'completed',
                                    extraction_method: Optional[str] = None,
                                    completed_at: Optional[str] = None,
                                    duration_ms: Optional[int] = None,
                                    paper_identifier_type: Optional[str] = None,
                                    paper_identifier_value: Optional[str] = None,
                                    paper_key: Optional[str] = None,
                                    issue_type_counts: Optional[Dict[str, int]] = None,
                                    cache_hit: Optional[bool] = None,
                                    bibliography_source_kind: Optional[str] = None,
                                    failure_class: Optional[str] = None,
                                    refs_with_suggestions_only: int = 0,
                                    citation_order: Optional[Dict[str, Any]] = None,
                                    *, incomplete_extraction: Optional[Dict[str, int]] = None,
                                    complete_folder_upload: bool = False) -> bool:
        """Update a check with its results. If paper_title is None, don't update it."""
        results = ensure_reference_uids(results)
        async with aiosqlite.connect(self.db_path) as db:
            updates = []
            params: List[Any] = []

            if paper_title is not None:
                updates.append("paper_title = ?")
                params.append(paper_title)

            updates.extend([
                "total_refs = ?",
                "errors_count = ?",
                "warnings_count = ?",
                "suggestions_count = ?",
                "unverified_count = ?",
                "refs_with_errors = ?",
                "refs_with_warnings_only = ?",
                "refs_with_suggestions_only = ?",
                "refs_verified = ?",
                "results_json = ?",
                "status = ?",
                "extraction_method = ?",
            ])
            params.extend([
                total_refs,
                errors_count,
                warnings_count,
                suggestions_count,
                unverified_count,
                refs_with_errors,
                refs_with_warnings_only,
                refs_with_suggestions_only,
                refs_verified,
                json.dumps(results),
                status,
                extraction_method,
            ])

            if citation_order is not None:
                updates.append("citation_order_json = ?")
                params.append(json.dumps(citation_order))
            if incomplete_extraction is not None:
                updates.append("incomplete_extraction_json = ?")
                params.append(json.dumps(incomplete_extraction))
            if completed_at is not None:
                updates.append("completed_at = ?")
                params.append(completed_at)
            if duration_ms is not None:
                updates.append("duration_ms = ?")
                params.append(duration_ms)
            if paper_identifier_type is not None:
                updates.append("paper_identifier_type = ?")
                params.append(paper_identifier_type)
            if paper_identifier_value is not None:
                updates.append("paper_identifier_value = ?")
                params.append(paper_identifier_value)
            if paper_key is not None:
                updates.append("paper_key = ?")
                params.append(paper_key)
            if issue_type_counts is not None:
                updates.append("issue_type_counts_json = ?")
                params.append(json.dumps(issue_type_counts, sort_keys=True))
            if cache_hit is not None:
                updates.append("cache_hit = ?")
                params.append(1 if cache_hit else 0)
            if bibliography_source_kind is not None:
                updates.append("bibliography_source_kind = ?")
                params.append(bibliography_source_kind)
            if failure_class is not None:
                updates.append("failure_class = ?")
                params.append(failure_class)

            # Never overwrite edits on a row already made terminal (e.g. by cancellation).
            where = "id = ? AND status = 'in_progress'"
            if complete_folder_upload:
                if status != "completed":
                    raise ValueError("Folder assignment requires successful completion")
                where += " AND pending_folder_id IS NOT NULL"
                # If the folder no longer exists for this owner, keep the check in Recent.
                updates.extend([
                    "folder_id = (SELECT f.id FROM check_folders f WHERE f.id = check_history.pending_folder_id "
                    "AND f.user_id IS check_history.user_id)",
                    "pending_folder_id = NULL",
                ])
            params.append(check_id)
            cursor = await db.execute(
                f"UPDATE check_history SET {', '.join(updates)} WHERE {where}",
                params,
            )
            await db.commit()
            if not cursor.rowcount:
                return False

        # Backstop: when a check finishes, walk every result and upsert
        # it into the Seen-Refs library. Without this, refs that didn't
        # flow through the per-emit hook (cache hits, manually added
        # refs, follow-up re-verifies that mutated state) silently
        # missed the library. Errors here mustn't block the check write
        # we just committed.
        if status in ("completed", "cancelled"):
            # v0.7.69: capture before-count so we can report NEW rows
            # added separately from existing-row updates. The "120
            # plateau" symptom is that every upsert hits ON CONFLICT
            # and bumps times_seen but never INSERTs — without this
            # diagnostic the user can't tell whether identity-key
            # collisions are stranding new refs.
            before_count = 0
            try:
                async with aiosqlite.connect(self.db_path) as _diag_db:
                    cur = await _diag_db.execute("SELECT COUNT(*) FROM verified_reference_identity")
                    row = await cur.fetchone()
                    before_count = int(row[0] if row else 0)
            except Exception:
                pass
            written = 0
            for ref in (results or []):
                try:
                    # Stamp the source check_id + paper_title on each
                    # backstop write so Seen Refs rows link back to
                    # the originating check.
                    key = await self.upsert_verified_reference(
                        ref, check_id=check_id, paper_title=paper_title,
                    )
                    if key is not None:
                        written += 1
                except Exception as e:
                    # Promoted DEBUG→WARNING in v0.7.69 so user logs
                    # surface backstop failures (silent DEBUG-level
                    # failures hid the v0.7.64 incomplete fix for
                    # months).
                    logger.warning("Seen-Refs backstop upsert failed for ref: %s", e)
            after_count = before_count
            try:
                async with aiosqlite.connect(self.db_path) as _diag_db:
                    cur = await _diag_db.execute("SELECT COUNT(*) FROM verified_reference_identity")
                    row = await cur.fetchone()
                    after_count = int(row[0] if row else 0)
            except Exception:
                pass
            new_rows = max(0, after_count - before_count)
            logger.info(
                "Seen-Refs backstop: wrote %d/%d refs for check %d (%d NEW, %d updated, total now %d)",
                written, len(results or []), check_id,
                new_rows, max(0, written - new_rows), after_count,
            )
        return True

    async def update_check_progress(self,
                                     check_id: int,
                                     total_refs: int,
                                     errors_count: int,
                                     warnings_count: int,
                                     suggestions_count: int,
                                     unverified_count: int,
                                     refs_with_errors: int = 0,
                                     refs_with_warnings_only: int = 0,
                                     refs_verified: int = 0,
                                     results: List[Dict[str, Any]] = None,
                                     refs_with_suggestions_only: int = 0) -> bool:
        """Incrementally update a check's results as references are verified.
        
        This is called after each reference is checked to persist progress,
        so interrupted checks retain their partial results.
        """
        results = ensure_reference_uids(results or [])
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            cursor = await db.execute("""
                UPDATE check_history
                SET total_refs = ?, errors_count = ?, warnings_count = ?,
                    suggestions_count = ?, unverified_count = ?,
                    refs_with_errors = ?,
                    refs_with_warnings_only = ?,
                    refs_with_suggestions_only = ?,
                    refs_verified = ?, results_json = ?
                WHERE id = ? AND status = 'in_progress'
            """, (
                total_refs,
                errors_count,
                warnings_count,
                suggestions_count,
                unverified_count,
                refs_with_errors,
                refs_with_warnings_only,
                refs_with_suggestions_only,
                refs_verified,
                json.dumps(results),
                check_id
            ))
            await db.commit()
            return cursor.rowcount > 0

    async def update_check_status(self,
                                  check_id: int,
                                  status: str,
                                  failure_class: Optional[str] = None,
                                  cancel_reason: Optional[str] = None,
                                  completed_at: Optional[str] = None,
                                  duration_ms: Optional[int] = None,
                                  *, only_in_progress: bool = False,
                                  cancelled_snapshot: Optional[tuple] = None) -> bool:
        """Update status, atomically saving any supplied cancellation snapshot."""
        async with aiosqlite.connect(self.db_path) as db:
            updates = ["status = ?"]
            params: List[Any] = [status]
            if cancelled_snapshot is not None:
                finished, unchecked = cancelled_snapshot
                counts = _compute_reference_buckets_from_results(
                    finished, is_complete=True, stored_total_refs=len(finished) + len(unchecked),
                )
                counts.pop("processed_refs")  # Derived on read, not a stored column.
                counts.pop("verified_count")
                for column, count in counts.items():
                    updates.append(f"{column} = ?")
                    params.append(count)
                updates.extend(["results_json = ?", "unchecked_references_json = ?"])
                params.extend([json.dumps(finished), json.dumps(unchecked)])
            if failure_class is not None:
                updates.append("failure_class = ?")
                params.append(failure_class)
            if cancel_reason is not None:
                updates.append("cancel_reason = ?")
                params.append(cancel_reason)
            if completed_at is not None:
                updates.append("completed_at = ?")
                params.append(completed_at)
            if duration_ms is not None:
                updates.append("duration_ms = ?")
                params.append(duration_ms)
            where = "id = ?"
            if only_in_progress:
                where += " AND status = 'in_progress'"
                updates.append("pending_folder_id = NULL")
            params.append(check_id)
            cursor = await db.execute(
                f"UPDATE check_history SET {', '.join(updates)} WHERE {where}",
                params,
            )
            await db.commit()
            return bool(cursor.rowcount) if only_in_progress else True

    async def update_check_extraction_method(self, check_id: int, extraction_method: str) -> bool:
        """Update the extraction method for a check"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE check_history SET extraction_method = ? WHERE id = ?",
                (extraction_method, check_id)
            )
            await db.commit()
            return True

    async def update_check_thumbnail(self, check_id: int, thumbnail_path: str) -> bool:
        """Update the thumbnail path for a check"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE check_history SET thumbnail_path = ? WHERE id = ?",
                (thumbnail_path, check_id)
            )
            await db.commit()
            return True

    async def update_check_bibliography_source(self, check_id: int, bibliography_source_path: str) -> bool:
        """Update the bibliography source file path for a check"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE check_history SET bibliography_source_path = ? WHERE id = ?",
                (bibliography_source_path, check_id)
            )
            await db.commit()
            return True

    async def cancel_stale_in_progress(self) -> int:
        """Mark any in-progress checks as cancelled (e.g., after a server restart)."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "UPDATE check_history SET status = 'cancelled', pending_folder_id = NULL "
                "WHERE status = 'in_progress'"
            )
            await db.commit()
            return cursor.rowcount

    @staticmethod
    def _is_check_stale(
        results: List[Dict[str, Any]],
        total_refs: int,
        last_activity: Optional[str],
        stale_after_seconds: float,
    ) -> bool:
        """Decide whether an orphaned in_progress row is safe to finalize.

        A row is stale when either:
          • its references are all in (processed >= total_refs > 0) — the run
            finished the work but never wrote the terminal status (the classic
            "59/43 stuck forever" symptom, where a background task or a
            server restart killed run_check between the last ref and the
            'completed' emit); OR
          • its last-activity timestamp is older than ``stale_after_seconds``
            — covers checks that died mid-extraction with no usable refs.

        Time is the *fallback*, never the only signal, so a finished-but-stuck
        check unsticks immediately on the next poll instead of waiting out the
        clock. Callers MUST already have excluded rows present in the live
        active_checks map — those are genuinely running and must be left alone.
        """
        processed = 0
        if isinstance(results, list):
            for fallback_index, ref in enumerate(results):
                status = str((ref or {}).get("status") or "").strip().lower()
                if not status or status in {
                    "pending", "checking", "in_progress", "queued", "processing", "started"
                }:
                    continue
                processed += 1
        if total_refs and processed >= total_refs:
            return True

        if not last_activity:
            # No timestamp to reason about — only the processed-count signal
            # above can finalize it; otherwise leave it alone.
            return False
        from datetime import timezone as _tz
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
            try:
                ts = datetime.strptime(str(last_activity)[:26], fmt)
                break
            except ValueError:
                continue
        else:
            return False
        now = datetime.now(_tz.utc).replace(tzinfo=None)
        return (now - ts).total_seconds() >= stale_after_seconds

    async def find_stale_in_progress_checks(
        self,
        active_check_ids: Optional[set] = None,
        stale_after_seconds: float = 180.0,
    ) -> List[Dict[str, Any]]:
        """Find orphaned in_progress checks that are safe to finalize.

        Returns rows whose status is ``in_progress``, whose id is NOT in the
        live ``active_check_ids`` set (so a genuinely-running check is never
        returned), and that are stale per :meth:`_is_check_stale`. Used by the
        reconciler at startup (sweep all) and on the /history/{id} GET path
        (unstick a single polling check on demand)."""
        active = {int(cid) for cid in (active_check_ids or set())}
        candidates: List[Dict[str, Any]] = []
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT id, total_refs, results_json, "
                "COALESCE(completed_at, started_at, timestamp) AS last_activity "
                "FROM check_history WHERE status = 'in_progress'"
            ) as cursor:
                rows = [dict(r) async for r in cursor]

        for row in rows:
            if int(row["id"]) in active:
                continue
            try:
                results = json.loads(row.get("results_json") or "[]")
            except (ValueError, TypeError):
                results = []
            if not isinstance(results, list):
                results = []
            if self._is_check_stale(
                results,
                int(row.get("total_refs") or 0),
                row.get("last_activity"),
                stale_after_seconds,
            ):
                candidates.append(row)
        return candidates

    async def finalize_stale_check(
        self,
        check_id: int,
        reason: str = "reconciled (orphaned session)",
    ) -> Optional[str]:
        """Finalize a single orphaned in_progress check to a terminal status.

        Computes the terminal status from the stored references (reusing the
        same bucket logic the live path uses): ``completed`` when there is at
        least one processed reference, ``error`` when there are none (the run
        died before producing any usable result). Writes ``completed_at``, a
        ``cancel_reason`` of ``reason``, and the recomputed aggregate count
        columns so history cards/Summary render correct numbers. If
        Idempotent and race-safe: returns ``None`` (no-op) if the row is not
        (or no longer) ``in_progress`` — so it can never clobber a check that
        a concurrent live run just finalized, or downgrade an already-terminal
        row. Returns the terminal status string on success."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT status, total_refs, results_json "
                "FROM check_history WHERE id = ?",
                (check_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return None
            if str(row["status"] or "").strip().lower() != "in_progress":
                # Already terminal (or a live run finalized it first) — never
                # overwrite a genuine terminal status.
                return None

            try:
                results = json.loads(row["results_json"] or "[]")
            except (ValueError, TypeError):
                results = []
            if not isinstance(results, list):
                results = []

            buckets = _compute_reference_buckets_from_results(
                results, is_complete=True, stored_total_refs=row["total_refs"],
            )
            terminal_status = "completed" if buckets["processed_refs"] > 0 else "error"
            # Reconciled total never sits below the real processed count, so a
            # finalized orphan can't persist "processed > total" (>100% progress).
            total_refs = buckets["total_refs"]

            from datetime import timezone as _tz
            completed_at = datetime.now(_tz.utc).strftime("%Y-%m-%d %H:%M:%S")

            updates = [
                "status = ?",
                "completed_at = ?",
                "cancel_reason = ?",
                "pending_folder_id = NULL",
                "total_refs = ?",
                "errors_count = ?",
                "warnings_count = ?",
                "suggestions_count = ?",
                "unverified_count = ?",
                "refs_with_errors = ?",
                "refs_with_warnings_only = ?",
                "refs_with_suggestions_only = ?",
                "refs_verified = ?",
            ]
            params: List[Any] = [
                terminal_status,
                completed_at,
                reason,
                total_refs,
                buckets["errors_count"],
                buckets["warnings_count"],
                buckets["suggestions_count"],
                buckets["unverified_count"],
                buckets["refs_with_errors"],
                buckets["refs_with_warnings_only"],
                buckets["refs_with_suggestions_only"],
                buckets["refs_verified"],
            ]


            params.extend((check_id, row["status"]))
            cursor = await db.execute(
                f"UPDATE check_history SET {', '.join(updates)} WHERE id = ? AND status = ?",
                params,
            )
            await db.commit()
            return terminal_status if cursor.rowcount else None

    async def reconcile_stale_in_progress(
        self,
        active_check_ids: Optional[set] = None,
        stale_after_seconds: float = 180.0,
        reason: str = "reconciled (orphaned session)",
    ) -> int:
        """Sweep all orphaned in_progress checks and finalize each.

        Returns the number of rows actually finalized. Safe to call repeatedly
        (each finalize is idempotent and guards on still being in_progress)."""
        stale = await self.find_stale_in_progress_checks(
            active_check_ids=active_check_ids,
            stale_after_seconds=stale_after_seconds,
        )
        finalized = 0
        for row in stale:
            try:
                if await self.finalize_stale_check(int(row["id"]), reason=reason):
                    finalized += 1
            except Exception as e:  # noqa: BLE001 — one bad row mustn't abort the sweep
                logger.warning("Failed to finalize stale check %s: %s", row.get("id"), e)
        return finalized

    # LLM Configuration methods

    async def get_llm_configs(self, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Get all LLM configurations with has_key flag, optionally filtered by user, newest first."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if user_id is not None:
                query = """
                    SELECT id, name, provider, model, endpoint, reasoning_effort,
                           max_tokens, context_length, timeout_seconds, is_default, created_at,
                           (api_key_encrypted IS NOT NULL AND api_key_encrypted != '') AS has_key
                    FROM llm_configs
                    WHERE user_id = ?
                    ORDER BY id DESC
                """
                params = (user_id,)
            else:
                query = """
                    SELECT id, name, provider, model, endpoint, reasoning_effort,
                           max_tokens, context_length, timeout_seconds, is_default, created_at,
                           (api_key_encrypted IS NOT NULL AND api_key_encrypted != '') AS has_key
                    FROM llm_configs
                    ORDER BY id DESC
                """
                params = ()
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
                return [{**dict(row), 'has_key': bool(row['has_key'])} for row in rows]

    async def get_llm_config_by_id(self, config_id: int, user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Get a specific LLM config by ID, optionally checking ownership."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if user_id is not None:
                query = "SELECT * FROM llm_configs WHERE id = ? AND user_id = ?"
                params = (config_id, user_id)
            else:
                query = "SELECT * FROM llm_configs WHERE id = ?"
                params = (config_id,)
            async with db.execute(query, params) as cursor:
                row = await cursor.fetchone()
                if row:
                    result = dict(row)
                    # Expose stored key as api_key for use during checks
                    result['api_key'] = decrypt_secret(result.pop('api_key_encrypted', None))
                    return result
                return None

    async def create_llm_config(self,
                                 name: str,
                                 provider: str,
                                 model: Optional[str] = None,
                                 endpoint: Optional[str] = None,
                                 api_key: Optional[str] = None,
                                 user_id: Optional[int] = None,
                                 reasoning_effort: Optional[str] = None,
                                 max_tokens: Optional[int] = None,
                                 context_length: Optional[int] = None,
                                 timeout_seconds: Optional[int] = None) -> int:
        """Create a new LLM configuration"""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("""
                INSERT INTO llm_configs (
                    name, provider, model, endpoint, reasoning_effort, max_tokens,
                    context_length, timeout_seconds,
                    api_key_encrypted, user_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                name, provider, model, endpoint, reasoning_effort, max_tokens,
                context_length, timeout_seconds,
                encrypt_secret(api_key), user_id,
            ))
            await db.commit()
            return cursor.lastrowid

    async def update_llm_config(self,
                                 config_id: int,
                                 name: Optional[str] = None,
                                 provider: Optional[str] = None,
                                 model: Optional[str] = None,
                                 endpoint: Optional[str] = None,
                                 api_key: Optional[str] = None,
                                 user_id: Optional[int] = None,
                                 reasoning_effort: Optional[str] = None,
                                 max_tokens: Optional[int] = None,
                                 context_length: Optional[int] = None,
                                 timeout_seconds: Optional[int] = None,
                                 clear_max_tokens: bool = False,
                                 clear_context_length: bool = False,
                                 clear_timeout_seconds: bool = False) -> bool:
        """Update an existing LLM configuration"""
        updates = []
        params = []

        if name is not None:
            updates.append("name = ?")
            params.append(name)
        if provider is not None:
            updates.append("provider = ?")
            params.append(provider)
        if model is not None:
            updates.append("model = ?")
            params.append(model)
        if endpoint is not None:
            updates.append("endpoint = ?")
            params.append(endpoint)
        if reasoning_effort is not None:
            updates.append("reasoning_effort = ?")
            params.append(reasoning_effort)
        if clear_max_tokens:
            updates.append("max_tokens = NULL")
        elif max_tokens is not None:
            updates.append("max_tokens = ?")
            params.append(max_tokens)
        if clear_context_length:
            updates.append("context_length = NULL")
        elif context_length is not None:
            updates.append("context_length = ?")
            params.append(context_length)
        if clear_timeout_seconds:
            updates.append("timeout_seconds = NULL")
        elif timeout_seconds is not None:
            updates.append("timeout_seconds = ?")
            params.append(timeout_seconds)
        if api_key is not None:
            updates.append("api_key_encrypted = ?")
            params.append(encrypt_secret(api_key))

        if not updates:
            return False

        params.append(config_id)
        where_clause = "id = ?"
        if user_id is not None:
            where_clause += " AND user_id = ?"
            params.append(user_id)

        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"UPDATE llm_configs SET {', '.join(updates)} WHERE {where_clause}",
                params
            )
            await db.commit()
            return cursor.rowcount > 0

    async def delete_llm_config(self, config_id: int, user_id: Optional[int] = None) -> bool:
        """Delete an LLM configuration, optionally enforcing user ownership."""
        async with aiosqlite.connect(self.db_path) as db:
            if user_id is not None:
                cursor = await db.execute("DELETE FROM llm_configs WHERE id = ? AND user_id = ?", (config_id, user_id))
            else:
                cursor = await db.execute("DELETE FROM llm_configs WHERE id = ?", (config_id,))
            await db.commit()
            return cursor.rowcount > 0

    async def set_default_llm_config(self, config_id: int, user_id: Optional[int] = None) -> bool:
        """Set an LLM config as the default (unsets others for the same user)"""
        async with aiosqlite.connect(self.db_path) as db:
            # Unset all defaults for this user (or globally if no user)
            if user_id is not None:
                await db.execute("UPDATE llm_configs SET is_default = 0 WHERE user_id = ?", (user_id,))
            else:
                await db.execute("UPDATE llm_configs SET is_default = 0")
            # Set the new default
            if user_id is not None:
                cursor = await db.execute(
                    "UPDATE llm_configs SET is_default = 1 WHERE id = ? AND user_id = ?",
                    (config_id, user_id)
                )
            else:
                cursor = await db.execute(
                    "UPDATE llm_configs SET is_default = 1 WHERE id = ?",
                    (config_id,)
                )
            await db.commit()
            return cursor.rowcount > 0

    async def get_default_llm_config(self, user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Get the default LLM configuration, optionally filtered by user."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if user_id is not None:
                query = "SELECT * FROM llm_configs WHERE is_default = 1 AND user_id = ?"
                params = (user_id,)
            else:
                query = "SELECT * FROM llm_configs WHERE is_default = 1"
                params = ()
            async with db.execute(query, params) as cursor:
                row = await cursor.fetchone()
                if row:
                    result = dict(row)
                    result['api_key'] = decrypt_secret(result.pop('api_key_encrypted', None))
                    return result
                return None

    # App Settings methods (for Semantic Scholar key, etc.)

    # User management methods

    async def create_or_update_user(self,
                                     provider: str,
                                     provider_id: str,
                                     email: Optional[str] = None,
                                     name: Optional[str] = None,
                                     avatar_url: Optional[str] = None,
                                     login: Optional[str] = None) -> int:
        """Create a new user or update an existing one. Returns the user's internal ID.

        Also upserts the matching row in ``oauth_accounts``.
        """
        async with aiosqlite.connect(self.db_path) as db:
            # Look up via oauth_accounts first (new schema), then fall back to
            # the legacy UNIQUE(provider, provider_id) on the users table.
            async with db.execute(
                "SELECT user_id FROM oauth_accounts WHERE provider = ? AND provider_id = ?",
                (provider, provider_id)
            ) as cursor:
                oa_row = await cursor.fetchone()

            if oa_row:
                user_id = oa_row[0]
                # Re-evaluate admin status on every login so config changes take effect
                is_admin = await self._should_be_admin(db, email, login, provider)
                await db.execute("""
                    UPDATE users SET email = ?, name = ?, avatar_url = ?, is_admin = ?
                    WHERE id = ?
                """, (email, name, avatar_url, 1 if is_admin else 0, user_id))
            else:
                # Try the legacy users unique constraint (existing rows pre-migration)
                async with db.execute(
                    "SELECT id FROM users WHERE provider = ? AND provider_id = ?",
                    (provider, provider_id)
                ) as cursor:
                    legacy_row = await cursor.fetchone()

                if legacy_row:
                    user_id = legacy_row[0]
                    is_admin = await self._should_be_admin(db, email, login, provider)
                    await db.execute("""
                        UPDATE users SET email = ?, name = ?, avatar_url = ?, is_admin = ?
                        WHERE id = ?
                    """, (email, name, avatar_url, 1 if is_admin else 0, user_id))
                else:
                    is_admin = await self._should_be_admin(db, email, login, provider)
                    cursor = await db.execute("""
                        INSERT INTO users (provider, provider_id, email, name, avatar_url, is_admin)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (provider, provider_id, email, name, avatar_url, 1 if is_admin else 0))
                    user_id = cursor.lastrowid

            # Upsert oauth_accounts record
            await db.execute("""
                INSERT INTO oauth_accounts (user_id, provider, provider_id)
                VALUES (?, ?, ?)
                ON CONFLICT(provider, provider_id) DO UPDATE SET user_id = excluded.user_id
            """, (user_id, provider, provider_id))
            await db.commit()
            return user_id

    @staticmethod
    def _load_admin_users() -> tuple:
        """Load admin identifiers from config file + env vars.

        Returns ``(qualified, unqualified)`` where *qualified* is a set of
        ``"provider:identity"`` strings and *unqualified* is a set of bare
        identities (email or username) that match any provider.

        Entries support two formats:
        - ``github:markrussinovich`` — provider-qualified (recommended)
        - ``user@example.com`` — bare email / username, matches any provider

        Sources:
        1. ``admin_users.conf`` file (one entry per line, ``#`` comments).
        2. ``REFCHECKER_ADMINS`` env var (comma-separated).
        """
        import os, pathlib
        qualified: set = set()    # e.g. {"github:markrussinovich"}
        unqualified: set = set()  # e.g. {"user@example.com"}

        def _add(raw: str) -> None:
            raw = raw.lstrip("@").lower()
            if ":" in raw:
                qualified.add(raw)  # already provider:identity
            else:
                unqualified.add(raw)

        # 1. Config file
        for candidate in [
            pathlib.Path(__file__).resolve().parent.parent / "admin_users.conf",
            pathlib.Path("admin_users.conf"),
        ]:
            if candidate.is_file():
                try:
                    for line in candidate.read_text().splitlines():
                        entry = line.strip()
                        if entry and not entry.startswith("#"):
                            _add(entry)
                except OSError:
                    pass
                break

        # 2. REFCHECKER_ADMINS env var
        for val in os.environ.get("REFCHECKER_ADMINS", "").split(","):
            val = val.strip()
            if val:
                _add(val)

        return qualified, unqualified

    async def _should_be_admin(self, db: aiosqlite.Connection,
                               email: Optional[str],
                               login: Optional[str] = None,
                               provider: Optional[str] = None) -> bool:
        """Return True if the user should be granted admin rights.

        A user is an admin if:
        1. They are the very first user in the database, OR
        2. Their provider-qualified identity (e.g. ``github:markrussinovich``)
           or bare email/username is in the admin users list.
        """
        qualified, unqualified = self._load_admin_users()
        if qualified or unqualified:
            # Check provider-qualified entries first (most specific)
            if provider and login:
                if f"{provider}:{login.lower()}" in qualified:
                    return True
            if provider and email:
                if f"{provider}:{email.lower()}" in qualified:
                    return True
            # Then check unqualified entries
            if email and email.lower() in unqualified:
                return True
            if login and login.lower() in unqualified:
                return True

        # First user heuristic: no existing users yet
        async with db.execute("SELECT COUNT(*) FROM users") as cursor:
            row = await cursor.fetchone()
            user_count = row[0] if row else 0
        return user_count == 0

    async def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Get a user by their internal ID."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT id, provider, provider_id, email, name, avatar_url, is_admin, created_at FROM users WHERE id = ?",
                (user_id,)
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def get_user_by_provider(self, provider: str, provider_id: str) -> Optional[Dict[str, Any]]:
        """Get a user by OAuth provider and provider-specific ID."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT id, provider, provider_id, email, name, avatar_url, is_admin, created_at FROM users WHERE provider = ? AND provider_id = ?",
                (provider, provider_id)
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """Get a user by email (case-insensitive). Used to add members by email."""
        if not email:
            return None
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT id, provider, provider_id, email, name, avatar_url, is_admin, created_at "
                "FROM users WHERE email IS NOT NULL AND LOWER(email) = LOWER(?)",
                (email.strip(),)
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    # ------------------------------------------------------------------
    # Teams (issue #66)
    # ------------------------------------------------------------------

    async def create_team(self, name: str, owner_user_id: int) -> Dict[str, Any]:
        """Create a team owned by ``owner_user_id`` and add the owner as a member.

        Returns the created team row (with id, name, owner_user_id, created_at).
        """
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "INSERT INTO teams (name, owner_user_id) VALUES (?, ?)",
                (name, owner_user_id),
            )
            team_id = cursor.lastrowid
            # Owner is always a member with the 'owner' role.
            await db.execute(
                "INSERT OR IGNORE INTO team_members (team_id, user_id, role) VALUES (?, ?, 'owner')",
                (team_id, owner_user_id),
            )
            await db.commit()
            async with db.execute(
                "SELECT id, name, owner_user_id, created_at FROM teams WHERE id = ?",
                (team_id,),
            ) as c:
                row = await c.fetchone()
                return dict(row)

    async def get_team(self, team_id: int) -> Optional[Dict[str, Any]]:
        """Get a single team by id, or None."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT id, name, owner_user_id, created_at FROM teams WHERE id = ?",
                (team_id,),
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def get_teams_for_user(self, user_id: int) -> List[Dict[str, Any]]:
        """List teams the user owns or is a member of, with member counts."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT t.id, t.name, t.owner_user_id, t.created_at,
                       tm.role AS my_role,
                       (SELECT COUNT(*) FROM team_members m WHERE m.team_id = t.id) AS member_count
                FROM teams t
                JOIN team_members tm ON tm.team_id = t.id
                WHERE tm.user_id = ?
                ORDER BY t.created_at DESC, t.id DESC
                """,
                (user_id,),
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]

    async def is_team_member(self, team_id: int, user_id: int) -> bool:
        """Return whether the user belongs to the team."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT 1 FROM team_members WHERE team_id = ? AND user_id = ?",
                (team_id, user_id),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def get_user_team_ids(self, user_id: int) -> List[int]:
        """Return the ids of every team the user belongs to.

        Used to widen batch/check visibility so a team member can read a check
        shared with a team they belong to (R26). Returns [] for users in no
        team (and for the single-user pseudo-user, which has no rows)."""
        async with aiosqlite.connect(self.db_path) as db:
            return await self._select_user_team_ids(db, user_id)

    @staticmethod
    async def _select_user_team_ids(db, user_id):
        async with db.execute("SELECT team_id FROM team_members WHERE user_id = ?", (user_id,)) as cursor:
            return [int(row[0]) for row in await cursor.fetchall()]

    async def get_team_members(self, team_id: int) -> List[Dict[str, Any]]:
        """List members of a team joined with their user profile fields."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT tm.user_id, tm.role, tm.joined_at,
                       u.email, u.name, u.avatar_url
                FROM team_members tm
                JOIN users u ON u.id = tm.user_id
                WHERE tm.team_id = ?
                ORDER BY tm.joined_at ASC, tm.user_id ASC
                """,
                (team_id,),
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]

    async def add_team_member(self, team_id: int, user_id: int, role: str = "member") -> bool:
        """Add a user to a team. Idempotent: returns True if a new row was added."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            cursor = await db.execute(
                "INSERT OR IGNORE INTO team_members (team_id, user_id, role) VALUES (?, ?, ?)",
                (team_id, user_id, role),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def remove_team_member(self, team_id: int, user_id: int) -> bool:
        """Remove a user from a team. Returns True if a membership row was deleted."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            cursor = await db.execute(
                "DELETE FROM team_members WHERE team_id = ? AND user_id = ?",
                (team_id, user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def count_team_members(self, team_id: int) -> int:
        """Return the number of members in a team."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT COUNT(*) FROM team_members WHERE team_id = ?",
                (team_id,),
            ) as cursor:
                row = await cursor.fetchone()
                return int(row[0]) if row else 0

    async def log_team_activity(
        self,
        team_id: int,
        actor_user_id: Optional[int],
        actor_email: Optional[str],
        action: str,
        target_user_id: Optional[int] = None,
        target_email: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> None:
        """Append one entry to a team's activity/audit log.

        Best-effort: never raises (an audit-log failure must not break the
        underlying team operation)."""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("PRAGMA busy_timeout=5000")
                await db.execute(
                    """INSERT INTO team_activity
                       (team_id, actor_user_id, actor_email, action,
                        target_user_id, target_email, detail)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (team_id, actor_user_id, actor_email, action,
                     target_user_id, target_email, detail),
                )
                await db.commit()
        except Exception as e:  # noqa: BLE001
            logger.debug("log_team_activity failed: %s", e)

    async def get_team_activity(self, team_id: int, limit: int = 100) -> List[Dict[str, Any]]:
        """Return a team's activity log, newest first."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """SELECT id, team_id, actor_user_id, actor_email, action,
                          target_user_id, target_email, detail, created_at
                   FROM team_activity
                   WHERE team_id = ?
                   ORDER BY id DESC
                   LIMIT ?""",
                (team_id, int(limit)),
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]


    async def get_setting(self, key: str, decrypt: bool = True) -> Optional[str]:
        """Get an app setting value."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT value_encrypted FROM app_settings WHERE key = ?",
                (key,)
            ) as cursor:
                row = await cursor.fetchone()
                if row and row['value_encrypted']:
                    value = row['value_encrypted']
                    return decrypt_secret(value) if decrypt else value
                return None

    async def set_setting(self, key: str, value: str) -> bool:
        """Set an app setting value."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO app_settings (key, value_encrypted, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(key) DO UPDATE SET
                    value_encrypted = excluded.value_encrypted,
                    updated_at = CURRENT_TIMESTAMP
            """, (key, encrypt_secret(value)))
            await db.commit()
            return True

    async def get_user_preference(self, user_id: int, key: str) -> Optional[str]:
        """Get a per-user preference value."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT value FROM user_preferences WHERE user_id = ? AND key = ?",
                (user_id, key),
            ) as cursor:
                row = await cursor.fetchone()
                return row["value"] if row else None

    async def set_user_preference(self, user_id: int, key: str, value: str) -> bool:
        """Set a per-user preference value."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                INSERT INTO user_preferences (user_id, key, value, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id, key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = CURRENT_TIMESTAMP
            """, (user_id, key, value))
            await db.commit()
            return True

    async def delete_setting(self, key: str) -> bool:
        """Delete an app setting"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM app_settings WHERE key = ?", (key,))
            await db.commit()
            return True

    async def has_setting(self, key: str) -> bool:
        """Check if an app setting exists"""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT 1 FROM app_settings WHERE key = ? AND value_encrypted IS NOT NULL",
                (key,)
            ) as cursor:
                row = await cursor.fetchone()
                return row is not None

    # Verification cache methods

    def _compute_reference_cache_key(self, reference: Dict[str, Any]) -> str:
        """Use the shared complete-citation fingerprint for cached judgments."""
        from refchecker.utils.verification_cache import build_verification_cache_key

        return build_verification_cache_key(reference, logic_version=current_verification_logic_version())

    async def get_cached_verification(self, reference: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Get cached verification result for a reference.
        
        Returns the cached result if found, None otherwise.
        """
        import time
        import tempfile
        from pathlib import Path
        
        debug_file = Path(tempfile.gettempdir()) / "refchecker_debug.log"
        
        start = time.time()
        cache_key = self._compute_reference_cache_key(reference)
        key_time = time.time() - start
        
        connect_start = time.time()
        async with aiosqlite.connect(self.db_path) as db:
            connect_time = time.time() - connect_start
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            
            query_start = time.time()
            async with db.execute(
                "SELECT result_json FROM verification_cache WHERE cache_key = ?",
                (cache_key,)
            ) as cursor:
                row = await cursor.fetchone()
                query_time = time.time() - query_start
                
                total_time = time.time() - start
                if total_time > 0.05:
                    with open(debug_file, "a") as f:
                        f.write(f"[TIMING] Cache lookup: total={total_time:.3f}s, key={key_time:.3f}s, connect={connect_time:.3f}s, query={query_time:.3f}s\n")
                
                if row and row['result_json']:
                    try:
                        return json.loads(row['result_json'])
                    except json.JSONDecodeError:
                        return None
                return None

    async def store_cached_verification(self, reference: Dict[str, Any], result: Dict[str, Any]) -> bool:
        """
        Store a verification result in the cache.
        
        Only caches successful verifications (not errors/timeouts).
        """
        # Don't cache error results or timeouts - only cache verified/warning/suggestion/unverified
        status = result.get('status', '').lower()
        if status in ('error', 'cancelled', 'timeout', 'checking', 'pending'):
            return False
        
        # Don't cache timeout results that slipped through as 'unverified'
        for err in result.get('errors', []):
            if 'timed out' in (err.get('error_details') or '').lower():
                return False
        
        cache_key = self._compute_reference_cache_key(reference)
        
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute("""
                INSERT INTO verification_cache (cache_key, result_json, created_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(cache_key) DO UPDATE SET
                    result_json = excluded.result_json,
                    created_at = CURRENT_TIMESTAMP
            """, (cache_key, json.dumps(result)))
            await db.commit()
            return True

    @staticmethod
    def _reference_operation_user_id(user_id: Optional[int]) -> int:
        return -1 if user_id is None else int(user_id)

    @staticmethod
    def _decode_reference_operation(row: Any) -> Optional[Dict[str, Any]]:
        if not row:
            return None
        item = dict(row)
        for source, destination, fallback in (
            ("progress_json", "progress", {}),
            ("result_json", "reference", None),
        ):
            raw = item.pop(source, None)
            try:
                item[destination] = json.loads(raw) if raw else fallback
            except Exception:
                item[destination] = fallback
        return item

    async def create_reference_search_operation(
        self, operation_id: str, session_id: str, check_id: int,
        reference_key: str, user_id: Optional[int] = None,
        max_active_per_user: Optional[int] = None,
    ) -> tuple[Dict[str, Any], bool]:
        """Create one operation, or return the active duplicate atomically.

        When ``max_active_per_user`` is set, enforce that user-wide limit in
        the same write transaction so simultaneous requests cannot both pass a
        process-level pre-check.
        """
        owner_id = self._reference_operation_user_id(user_id)
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA busy_timeout=5000")
            await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute(
                """SELECT * FROM reference_search_operations
                   WHERE user_id = ? AND check_id = ? AND reference_key = ?
                     AND status IN ('queued', 'running', 'cancelling')
                   ORDER BY created_at DESC LIMIT 1""",
                (owner_id, check_id, reference_key),
            )
            existing = await cursor.fetchone()
            if existing:
                await conn.commit()
                return self._decode_reference_operation(existing), False
            if max_active_per_user is not None:
                cursor = await conn.execute(
                    """SELECT COUNT(*) AS active_count
                       FROM reference_search_operations
                      WHERE user_id = ?
                        AND status IN ('queued', 'running', 'cancelling')""",
                    (owner_id,),
                )
                active_count = int((await cursor.fetchone())["active_count"] or 0)
                if active_count >= max_active_per_user:
                    await conn.rollback()
                    raise ReferenceSearchLimitReached()
            await conn.execute(
                """INSERT INTO reference_search_operations
                   (operation_id, session_id, user_id, check_id, reference_key, status)
                   VALUES (?, ?, ?, ?, ?, 'queued')""",
                (operation_id, session_id, owner_id, check_id, reference_key),
            )
            await conn.commit()
            cursor = await conn.execute(
                "SELECT * FROM reference_search_operations WHERE operation_id = ?",
                (operation_id,),
            )
            return self._decode_reference_operation(await cursor.fetchone()), True

    async def get_reference_search_operation(
        self, operation_id: str, user_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        owner_id = self._reference_operation_user_id(user_id)
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            cursor = await conn.execute(
                "SELECT * FROM reference_search_operations WHERE operation_id = ? AND user_id = ?",
                (operation_id, owner_id),
            )
            return self._decode_reference_operation(await cursor.fetchone())

    async def list_reference_search_operations_for_check(
        self, check_id: int, reference_key: str, user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Return recent persisted runs, including their terminal summaries."""
        owner_id = self._reference_operation_user_id(user_id)
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            cursor = await conn.execute(
                """SELECT * FROM reference_search_operations
                   WHERE user_id = ? AND check_id = ? AND reference_key = ?
                   ORDER BY created_at DESC, rowid DESC LIMIT 5""",
                (owner_id, check_id, reference_key),
            )
            return [self._decode_reference_operation(row) for row in await cursor.fetchall()]

    async def list_active_reference_search_operations(
        self, user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        owner_id = self._reference_operation_user_id(user_id)
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            cursor = await conn.execute(
                """SELECT * FROM reference_search_operations
                   WHERE user_id = ? AND status IN ('queued', 'running', 'cancelling')
                   ORDER BY created_at""",
                (owner_id,),
            )
            return [self._decode_reference_operation(row) for row in await cursor.fetchall()]

    async def update_reference_search_operation(
        self, operation_id: str, *, status: Optional[str] = None,
        progress: Optional[Dict[str, Any]] = None,
        reference: Optional[Dict[str, Any]] = None,
        error_code: Optional[str] = None, error_message: Optional[str] = None,
        terminal: bool = False,
    ) -> bool:
        assignments = ["updated_at = CURRENT_TIMESTAMP"]
        values: List[Any] = []
        if status is not None:
            assignments.append("status = ?")
            values.append(status)
        if progress is not None:
            assignments.append("progress_json = ?")
            values.append(json.dumps(progress))
        if reference is not None:
            assignments.append("result_json = ?")
            values.append(json.dumps(reference))
        if error_code is not None:
            assignments.append("error_code = ?")
            values.append(error_code)
        if error_message is not None:
            assignments.append("error_message = ?")
            values.append(error_message)
        if terminal:
            assignments.append("completed_at = CURRENT_TIMESTAMP")
        values.append(operation_id)
        async with aiosqlite.connect(self.db_path) as conn:
            cursor = await conn.execute(
                f"UPDATE reference_search_operations SET {', '.join(assignments)} WHERE operation_id = ?",
                values,
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def get_check_references(self, check_id: int, user_id: Optional[int] = None) -> Optional[List[Dict[str, Any]]]:
        return await self._read_reference_rows("results_json", check_id, user_id)

    async def get_unchecked_references(self, check_id: int, user_id: Optional[int] = None) -> Optional[List[Dict[str, Any]]]:
        """Rows a cancelled scan never reached; they are kept apart from its results."""
        return await self._read_reference_rows("unchecked_references_json", check_id, user_id)

    async def _read_reference_rows(self, column: str, check_id: int, user_id: Optional[int]) -> Optional[List[Dict[str, Any]]]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if user_id is None:
                cursor = await db.execute(f"SELECT {column} FROM check_history WHERE id = ?", (check_id,))
            else:
                cursor = await db.execute(f"SELECT {column} FROM check_history WHERE id = ? AND user_id = ?", (check_id, user_id))
            row = await cursor.fetchone()
            if not row:
                return None
            try:
                return _sanitize_loaded_reference_results(
                    json.loads(row[column] or "[]")
                )
            except Exception:
                return []

    @staticmethod
    async def _read_bibliography_for_edit(conn, check_id, user_id):
        """Lock before reading so Remove and Restore cannot overwrite each other."""
        await conn.execute("PRAGMA busy_timeout=5000")
        await conn.execute("BEGIN IMMEDIATE")
        conn.row_factory = aiosqlite.Row
        query = ("SELECT results_json, total_refs, removed_references_json, reference_lists_json, status, "
                 "unchecked_references_json FROM check_history WHERE id = ?")
        params = [check_id]
        if user_id is not None:
            query += " AND user_id = ?"
            params.append(user_id)
        return await (await conn.execute(query, params)).fetchone()

    @staticmethod
    def _bibliography_slot(position, removed):
        """Translate an active-list position to a slot including removed rows."""
        for item in sorted(removed, key=lambda item: item["position"]):
            if item["position"] <= position:
                position += 1
        return position

    async def replace_check_references(self, check_id, results, user_id=None, *, expected_uids=None):
        """Replace active rows without losing the check's reported-but-missing count."""
        async with aiosqlite.connect(self.db_path) as conn:
            row = await self._read_bibliography_for_edit(conn, check_id, user_id)
            if row is None:
                return False
            old_results = json.loads(row["results_json"] or "[]")
            # An edit prepared before a Remove/Restore must not overwrite the new active list.
            if expected_uids is not None and expected_uids != [ref.get("ref_uid") for ref in ensure_reference_uids(old_results)]:
                return False
            removed = json.loads(row["removed_references_json"] or "[]")
            missing = max(0, (row["total_refs"] or 0) - len(old_results) - len(removed))
            await self._write_updated_reference_rows(
                conn, check_id, results, reported_total=len(results) + len(removed) + missing,
            )
            await conn.commit()
            return True

    async def insert_check_reference(self, check_id, reference, *, user_id, expected_uids, insert_at_index=None):
        """Allocate manual indices against both active and undoable rows under the write lock."""
        async with aiosqlite.connect(self.db_path) as conn:
            row = await self._read_bibliography_for_edit(conn, check_id, user_id)
            if row is None:
                return None
            self._require_terminal_bibliography(row)
            results = _sanitize_loaded_reference_results(json.loads(row["results_json"] or "[]"))
            if expected_uids != [ref.get("ref_uid") for ref in results]:
                return None
            removed = json.loads(row["removed_references_json"] or "[]")
            reported_total = max(row["total_refs"] or 0, len(results) + len(removed)) + 1
            reserved = {self._stored_reference_index(item["reference"]) for item in removed}
            if insert_at_index is not None and 0 <= insert_at_index <= len(results):
                position = insert_at_index
                slot = self._bibliography_slot(position, removed)
                results.insert(position, dict(reference))
                # Legacy positional Add still renumbers active rows, skipping
                # indices reserved for a removed row.
                index = 1
                for ref in results:
                    while index in reserved:
                        index += 1
                    ref["index"] = index
                    index += 1
                for item in removed:
                    if item["position"] >= slot:
                        item["position"] += 1
                if removed:
                    await self._write_removed_references(conn, check_id, removed)
            else:
                position = len(results)
                highest = max(reserved | {self._stored_reference_index(ref) for ref in results} | {0})
                results.append({**reference, "index": highest + 1})
            results = ensure_reference_uids(results)
            await self._write_updated_reference_rows(conn, check_id, results, reported_total=reported_total)
            await conn.commit()
            return results, position

    @staticmethod
    def _stored_reference_index(reference):
        try:
            return int(reference.get("index") or 0)
        except (TypeError, ValueError, OverflowError):
            return 0

    @staticmethod
    async def _write_removed_references(conn, check_id, removed):
        await conn.execute(
            "UPDATE check_history SET removed_references_json = ? WHERE id = ?",
            (json.dumps(removed, default=str) if removed else None, check_id),
        )

    # While a check runs, the checker rewrites the whole reference list on each progress write.
    FINISHED_CHECK_STATUSES = frozenset({"completed", "cancelled", "error"})

    @classmethod
    def _require_terminal_bibliography(cls, row):
        if row is None:
            raise LookupError("Check not found")
        if row["status"] not in cls.FINISHED_CHECK_STATUSES:
            raise CheckRunningError("Wait for the check to finish, then try again.")

    async def remove_check_reference(self, check_id, user_id, find_index):
        async with aiosqlite.connect(self.db_path) as conn:
            row = await self._read_bibliography_for_edit(conn, check_id, user_id)
            self._require_terminal_bibliography(row)
            results = _sanitize_loaded_reference_results(json.loads(row["results_json"] or "[]"))
            index = find_index(results)
            if index is None:
                raise LookupError("Reference not found in check")
            removed = json.loads(row["removed_references_json"] or "[]")
            position = self._bibliography_slot(index, removed)
            snapshot = {"position": position, "reference": results.pop(index)}
            removed.append(snapshot)
            await self._write_removed_references(conn, check_id, removed)
            await self._write_updated_reference_rows(
                conn, check_id, results, reported_total=max(row["total_refs"] or 0, len(results) + len(removed)),
            )
            await conn.commit()
            return snapshot, len(results)

    async def restore_check_reference(self, check_id, user_id, ref_uid):
        async with aiosqlite.connect(self.db_path) as conn:
            row = await self._read_bibliography_for_edit(conn, check_id, user_id)
            self._require_terminal_bibliography(row)
            removed = _read_kept_references(row["removed_references_json"])
            snapshot = next((item for item in removed if item["reference"]["ref_uid"] == ref_uid), None)
            if snapshot is None:
                raise LookupError("Removed reference not found in check")
            results = _sanitize_loaded_reference_results(json.loads(row["results_json"] or "[]"))
            if any(ref.get("ref_uid") == ref_uid for ref in results):
                raise ValueError("Reference is already present in this check")
            removed.remove(snapshot)
            position = snapshot["position"] - sum(item["position"] < snapshot["position"] for item in removed)
            position = min(position, len(results))
            reference = snapshot["reference"]
            list_id = reference.get("review_list")
            if list_id and all(
                item["id"] != list_id for item in _read_reference_lists(row["reference_lists_json"])
            ):
                # Its list was deleted meanwhile: same outcome as for the rows
                # that were still active then (update_reference_lists).
                from backend.reference_result import mark_reference_unverified

                reference = mark_reference_unverified(reference)
            results.insert(position, reference)
            await self._write_removed_references(conn, check_id, removed)
            await self._write_updated_reference_rows(conn, check_id, results)
            await conn.commit()
            return reference, position, len(results)

    async def replace_check_reference_if_unchanged(self, check_id, expected, updated, user_id=None, citation_choice=None):
        """Replace one unchanged row while preserving concurrent edits to others.

        Returns 'check_running' for an unfinished check: the scan rewrites the
        whole list on its next progress or completion write, so the edit would
        be lost. The status is read under the same write lock as the row. The
        scan itself and Remove/Restore do not write through this method.
        """
        async with aiosqlite.connect(self.db_path) as conn:
            await conn.execute('PRAGMA busy_timeout=5000')
            await conn.execute('BEGIN IMMEDIATE')
            query, params = 'SELECT results_json, reference_lists_json, status FROM check_history WHERE id = ?', [check_id]
            if user_id is not None:
                query += ' AND user_id = ?'
                params.append(user_id)
            row = await (await conn.execute(query, params)).fetchone()
            if row is None:
                return 'not_found'
            if row[2] not in self.FINISHED_CHECK_STATUSES:
                return 'check_running'
            results = _sanitize_loaded_reference_results(json.loads(row[0] or '[]'))
            matches = [i for i, ref in enumerate(results) if ref.get('ref_uid') == expected.get('ref_uid')]
            if len(matches) != 1 or results[matches[0]] != expected:
                return 'reference_changed'
            destination = updated.get("review_list")
            if destination and all(item["id"] != destination for item in _read_reference_lists(row[1])):
                return 'list_not_found'
            results[matches[0]] = updated
            await self._write_updated_reference_rows(conn, check_id, results)
            if citation_choice is not None:
                owner, key, choice = citation_choice
                await conn.execute('''INSERT INTO user_preferences(user_id, key, value, updated_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP''',
                    (owner, key, json.dumps(choice)))
            await conn.commit()
            return 'saved'

    async def save_first_reference_check(self, check_id, expected, updated, user_id=None):
        """Move one never-checked row of a cancelled check into its results.

        Decisions as in replace_check_reference_if_unchanged. A cancelled scan
        saves its results in completion order; the results and the places of
        removed rows are put in document order, as the reader sees them while
        unchecked rows remain.
        """
        async with aiosqlite.connect(self.db_path) as conn:
            row = await self._read_bibliography_for_edit(conn, check_id, user_id)
            if row is None:
                return 'not_found'
            if row["status"] not in self.FINISHED_CHECK_STATUSES:
                return 'check_running'
            unchecked = _sanitize_loaded_reference_results(json.loads(row["unchecked_references_json"] or "[]"))
            if expected not in unchecked:
                return 'reference_changed'
            unchecked.remove(expected)
            index = self._stored_reference_index
            results = _sanitize_loaded_reference_results(json.loads(row["results_json"] or "[]"))
            results = sorted([*results, updated], key=index)
            removed = json.loads(row["removed_references_json"] or "[]")
            bibliography = [*results, *(item["reference"] for item in removed)]
            for item in removed:
                item["position"] = sum(index(ref) < index(item["reference"]) for ref in bibliography)
            if removed:
                await self._write_removed_references(conn, check_id, removed)
            await self._write_updated_reference_rows(conn, check_id, results)
            await conn.execute(
                "UPDATE check_history SET unchecked_references_json = ? WHERE id = ?",
                (json.dumps(unchecked, default=str), check_id),
            )
            await conn.commit()
            return 'saved'

    @staticmethod
    async def _write_updated_reference_rows(conn, check_id, results, *, reported_total=None):
        results = ensure_reference_uids(results)
        buckets = _compute_reference_buckets_from_results(results, is_complete=True)
        columns = ('errors_count', 'warnings_count', 'suggestions_count',
                   'unverified_count', 'refs_with_errors', 'refs_with_warnings_only',
                   'refs_with_suggestions_only', 'refs_verified')
        total_expr = 'MAX(COALESCE(total_refs, 0), ?)' if reported_total is None else '?'
        await conn.execute(
            f'UPDATE check_history SET results_json = ?, total_refs = {total_expr}, '
            + ', '.join(f'{name} = ?' for name in columns) + ' WHERE id = ?',
            [json.dumps(results, default=str), len(results) if reported_total is None else reported_total,
             *(buckets[name] for name in columns), check_id],
        )

    async def update_reference_lists(self, check_id, user_id, *, list_id=None, name=None):
        """Create or rename a list, or remove a list and return its entries to Unverified."""
        async with aiosqlite.connect(self.db_path) as conn:
            row = await self._read_bibliography_for_edit(conn, check_id, user_id)
            if row is None:
                raise LookupError("Check not found.")
            lists = _read_reference_lists(row["reference_lists_json"])
            current = next((item for item in lists if item["id"] == list_id), None)
            if list_id is not None and current is None:
                raise LookupError("Reference list not found.")
            if name is not None and any(
                item["id"] != list_id and item["name"].casefold() == name.casefold() for item in lists
            ):
                raise ValueError("A reference list with this name already exists.")

            changed_rows = []
            if current is None:
                current = {"id": str(uuid4()), "name": name}
                lists.append(current)
            elif name is not None:
                current["name"] = name
            else:
                from backend.reference_result import mark_reference_unverified

                lists.remove(current)
                results = _sanitize_loaded_reference_results(json.loads(row["results_json"] or "[]"))
                for position, reference in enumerate(results):
                    if reference.get("review_list") == list_id:
                        updated = mark_reference_unverified(reference)
                        results[position] = updated
                        changed_rows.append(updated)
                if changed_rows:
                    self._require_terminal_bibliography(row)
                    await self._write_updated_reference_rows(conn, check_id, results)
                current = None

            await conn.execute(
                "UPDATE check_history SET reference_lists_json = ? WHERE id = ?",
                (json.dumps(lists), check_id),
            )
            await conn.commit()
            return {"lists": lists, "list": current, "references": changed_rows}

    async def commit_reference_investigation(
        self, check_id: int, expected: Dict[str, Any], updated: Optional[Dict[str, Any]],
        evidence: Dict[str, Any], user_id: Optional[int] = None,
    ) -> str:
        """Atomically compare and update one row and retain its investigation.

        BEGIN IMMEDIATE protects the read-modify-write of the JSON list. Other
        rows are read inside the transaction, not copied from the initial read.
        Even an unsaved/stale investigation retains its evidence for audit.
        """
        async with aiosqlite.connect(self.db_path) as conn:
            await conn.execute("PRAGMA busy_timeout=5000")
            await conn.execute("BEGIN IMMEDIATE")
            query = "SELECT results_json, status FROM check_history WHERE id = ?"
            params = [check_id]
            if user_id is not None:
                query += " AND user_id = ?"
                params.append(user_id)
            row = await (await conn.execute(query, params)).fetchone()
            if row is None:
                await conn.rollback()
                return 'not_found'
            results = _sanitize_loaded_reference_results(json.loads(row[0] or '[]'))
            uid = expected.get('ref_uid')
            matches = [i for i, ref in enumerate(results) if (
                ref.get('ref_uid') == uid if uid else
                ref.get('id') == expected.get('id') if expected.get('id') is not None else
                ref.get('index') == expected.get('index') and ref.get('title') == expected.get('title')
            )]
            unchanged = len(matches) == 1 and results[matches[0]] == expected
            decision = 'reference_changed' if not unchanged else 'saved' if updated is not None else 'recorded'
            if decision == 'saved' and row[1] not in self.FINISHED_CHECK_STATUSES:
                decision = 'check_running'
            if decision == 'saved':
                results[matches[0]] = updated
                await self._write_updated_reference_rows(conn, check_id, results)
            await conn.execute(
                "INSERT INTO reference_investigation_evidence (id, check_id, reference_uid, decision, evidence_json) VALUES (?, ?, ?, ?, ?)",
                (evidence['id'], check_id, str(uid or expected.get('id') or expected.get('index') or ''),
                 decision, json.dumps({**evidence, 'save_decision': decision}, default=str)),
            )
            await conn.commit()
            return decision

    async def list_reference_investigations(
        self,
        check_id: int,
        reference_uid: str,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Return a reference's investigation audit trail, newest first.

        Joining through ``check_history`` applies the same ownership boundary as
        the rest of the history APIs.  The evidence payload remains intact so
        callers can render both saved confirmations and inconclusive attempts.
        """
        query = """
            SELECT evidence.id, evidence.decision, evidence.evidence_json,
                   evidence.created_at
            FROM reference_investigation_evidence AS evidence
            JOIN check_history AS history ON history.id = evidence.check_id
            WHERE evidence.check_id = ? AND evidence.reference_uid = ?
        """
        params: List[Any] = [check_id, reference_uid]
        if user_id is not None:
            query += " AND history.user_id = ?"
            params.append(user_id)
        query += " ORDER BY evidence.created_at DESC, evidence.rowid DESC"

        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            rows = await (await conn.execute(query, params)).fetchall()

        investigations = []
        for row in rows:
            try:
                evidence = json.loads(row["evidence_json"] or "{}")
            except (TypeError, ValueError):
                evidence = {}
            investigations.append({
                "id": row["id"],
                "decision": row["decision"],
                "created_at": row["created_at"],
                "evidence": evidence if isinstance(evidence, dict) else {},
            })
        return investigations

    async def clear_verification_cache(self) -> int:
        """Clear all cached verification results. Returns count of deleted entries."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("DELETE FROM verification_cache")
            await db.commit()
            return cursor.rowcount

    async def clear_reference_caches(self) -> Dict[str, int]:
        """Clear cached verification results and the saved-reference cache.

        This deliberately leaves application settings, encrypted API keys, LLM
        configurations, and check history untouched.
        """
        async with aiosqlite.connect(self.db_path) as db:
            verification_cursor = await db.execute("DELETE FROM verification_cache")
            identity_cursor = await db.execute(
                "SELECT COUNT(*) FROM verified_reference_identity"
            )
            identity_row = await identity_cursor.fetchone()
            await db.execute("DELETE FROM verified_reference_identity")
            await db.execute("DELETE FROM verified_reference_identity_alias")
            await db.execute("DELETE FROM verified_reference_sighting")
            await db.commit()

        return {
            "verification_count": max(verification_cursor.rowcount, 0),
            "reference_count": int(identity_row[0] if identity_row else 0),
        }

    # ---------------------------------------------------------------
    # Identity-keyed reference cache (DOI / ArXiv / normalized title)
    # ---------------------------------------------------------------

    @staticmethod
    def _normalize_title(title: Optional[str]) -> str:
        if not title:
            return ""
        # Collapse whitespace, lowercase, strip non-alphanumerics for fuzzy
        # equivalence ("BERT: Pre-training..." == "BERT Pre training").
        import re
        return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()

    @staticmethod
    def _doi_from_authoritative_urls(ref: Dict[str, Any]) -> Optional[str]:
        """Pull a canonical DOI out of the result's authoritative_urls list.
        The main check pipeline writes verified DOIs there (not into
        ``ref["doi"]``), so without this the identity key can't see them
        and the reference is silently dropped from the Seen Refs cache.
        URL-decode so the same DOI cited as percent-encoded and decoded
        ("10.1000%2Ffoo" vs "10.1000/foo") collapses to one identity.
        """
        from urllib.parse import unquote
        for u in (ref.get("authoritative_urls") or []):
            url = (u or {}).get("url") or ""
            if "doi.org/" in url:
                doi = url.split("doi.org/", 1)[1].split("?", 1)[0].split("#", 1)[0]
                return unquote(doi).strip().lower()
        return None

    @staticmethod
    def _arxiv_from_authoritative_urls(ref: Dict[str, Any]) -> Optional[str]:
        """Pull a canonical arXiv id out of authoritative_urls. Strips
        query, fragment, and trailing version suffix so 2310.02238v1 and
        2310.02238v2 dedupe to the same paper (versions are listed by
        arXiv as updates to one record, not distinct papers)."""
        import re as _re
        for u in (ref.get("authoritative_urls") or []):
            url = (u or {}).get("url") or ""
            if "arxiv.org/abs/" in url:
                aid = url.split("arxiv.org/abs/", 1)[1]
                aid = aid.split("?", 1)[0].split("#", 1)[0].strip().lower()
                # Drop the version tag (vN) so all versions cache as one.
                return _re.sub(r"v\d+$", "", aid)
        return None

    @classmethod
    def reference_identity_key(cls, ref: Dict[str, Any]) -> Optional[str]:
        """Pick the canonical identity key for a reference.

        Order: DOI -> ArXiv ID -> numbered report -> (normalized title + year) ->
        (normalized title alone) -> (title+authors+year hash).

        Falls back to ``authoritative_urls`` when the result dict
        doesn't carry top-level doi/arxiv_id, since the main check
        pipeline only surfaces verified ids through that list.

        Threshold for title-only was relaxed from 30 chars to 12 (and
        the 3-token requirement dropped) so single-author medical /
        humanities papers like "TNM Staging Atlas" or "Vesalius 1543"
        still produce a usable key. False-dedupe is still avoided by
        the title+year preferred path; this only fires when year is
        missing entirely.
        """
        if not isinstance(ref, dict):
            return None
        doi = (
            (ref.get("doi") or "").strip().lower()
            or (ref.get("verified_doi") or "").strip().lower()
            or (cls._doi_from_authoritative_urls(ref) or "")
        )
        if doi:
            return f"doi:{doi}"
        arxiv = (
            (ref.get("arxiv_id") or "").strip().lower()
            or (ref.get("verified_arxiv_id") or "").strip().lower()
            or (cls._arxiv_from_authoritative_urls(ref) or "")
        )
        if arxiv:
            return f"arxiv:{arxiv}"
        raw_title = ref.get("title") or ref.get("verified_title")
        year = ref.get("year") or ref.get("verified_year")
        authors = cls._key_authors(ref) or []
        report = cls._report_title_parts(raw_title, cls._report_snapshot(ref))
        if report.base and report.number:
            surname = cls._first_author_surname(cls._author_names(authors) or list(authors))
            return f"title:{report.base}:{year or '_'}:report:{surname}:{report.series or '_'}:{quote(report.number, safe='')}"
        return cls._title_identity_key(ref)

    @classmethod
    def _key_authors(cls, ref: Dict[str, Any]) -> Any:
        """A bare URL keeps the key it had when "URL Reference" was stored as its author."""
        authors = ref.get("authors")
        if not authors and (ref.get("url_reference") or cls._cited_fields(ref).get("url_reference")):
            return [URL_REFERENCE]
        return authors

    @classmethod
    def _title_identity_key(cls, ref: Dict[str, Any]) -> Optional[str]:
        """The pre-report title/year key, kept for exact legacy matches."""
        title = cls._normalize_title(ref.get("title") or ref.get("verified_title"))
        year = ref.get("year") or ref.get("verified_year")
        authors = cls._key_authors(ref) or []
        if title and year:
            return f"title:{title}:{year}"
        # Title-only fallback for refs without a year. Mix in the
        # normalized first-author surname so distinct refs that happen to
        # share an identical title (review titles, generic "Introduction"
        # entries, multi-author book chapters with different authors) do
        # NOT collapse onto the same key. Without this the Seen-Refs
        # counter plateaus around the unique-title floor instead of
        # tracking distinct refs.
        if title and len(title) >= 12:
            first_surname = ""
            if isinstance(authors, list) and authors:
                first = str(authors[0] or "")
                if first:
                    tokens = first.split()
                    last = tokens[-1] if tokens else ""
                    first_surname = re.sub(r"[^a-z]", "", last.lower())
            return f"title:{title}:_:{first_surname}" if first_surname else f"title:{title}:_"
        # Hash-of-everything last resort, so refs without title still
        # land in the Seen-Refs library (manual entries, etc.). Uses
        # the ref's id when present + a hash of its identifying bits.
        import hashlib
        bits = "|".join(str(v) for v in [
            ref.get("id"),
            (ref.get("title") or "")[:200],
            (authors or [""])[0] if isinstance(authors, list) else authors[:80],
            ref.get("year"),
        ] if v)
        if bits:
            digest = hashlib.sha1(bits.encode("utf-8", errors="ignore")).hexdigest()[:16]
            return f"hash:{digest}"
        return None

    @classmethod
    def _report_title_parts(cls, title: Optional[str], cited: Dict[str, Any], *, saved=("", "")) -> _ReportDesignation:
        """Normalized base title, printed designation and canonical cited number."""
        from refchecker.utils.text_normalization import (
            split_title_work_notes, title_report_designation_parts,
        )

        title = split_title_work_notes(title or "")[0]
        base, label, printed_number, printed_series = title_report_designation_parts(title)
        number = cited.get("report_number")
        structured = str(number).strip() if type(number) in (str, int) else ""
        number = structured or saved[0] or printed_number
        number = re.sub(r"\s*[-\u2010-\u2014]\s*", "-", number.replace("{", "").replace("}", ""))
        series = cls._normalize_title(str(cited.get("series") or printed_series or saved[1]))
        return _ReportDesignation(cls._normalize_title(base), cls._normalize_title(label),
                                  number.strip().rstrip(".").casefold(), series)

    @classmethod
    def _report_snapshot(cls, ref: Dict[str, Any]) -> Dict[str, Any]:
        cited = cls._cited_fields(ref)
        if cited is ref and isinstance(ref.get("original_reference"), dict):
            return ref["original_reference"]
        return cited

    @classmethod
    def _stored_report_parts(cls, row: Dict[str, Any]) -> _ReportDesignation:
        result = cls._decode_cached_result(row)
        saved = result.get(_LIBRARY_REPORT_IDENTITY)
        if not isinstance(saved, list) or len(saved) != 2 or not all(isinstance(part, str) for part in saved):
            saved = ("", "")
        return cls._report_title_parts(row.get("title"), cls._report_snapshot(result), saved=saved)

    async def _report_designation_identity(
        self, db, ref: Dict[str, Any], ident: str, *, require_number_match: bool = False,
        possible_keys: Optional[set[str]] = None,
    ) -> tuple[str, Optional[str], tuple[str, str]]:
        """Reuse a compatible existing title key without rekeying stored rows."""
        incoming_title = ref.get("title") or ref.get("verified_title")
        if not ident.startswith(("title:", _LIBRARY_LOCAL_KEY_PREFIX + "title:")):
            return ident, incoming_title, ("", "")
        report = self._report_title_parts(incoming_title, self._report_snapshot(ref))
        new_row = (ident, incoming_title, (report.number, report.series))
        if ident.startswith(_LIBRARY_LOCAL_KEY_PREFIX):
            # Keep the report evidence, but do not rematch a separated citation via a legacy title key.
            return new_row
        undesignated_key = ident + ":undesignated"
        bare_key = await self._resolve_identity_alias(db, undesignated_key, ref)
        if bare_key != undesignated_key:
            # Keep the split even without a local row. The remaining candidates
            # cannot establish that the designation is no longer ambiguous.
            return bare_key, incoming_title, (report.number, report.series)
        year = str(ref.get("year") or ref.get("verified_year") or "")
        surname = self._first_author_surname(self._author_names(ref.get("authors")))
        family = len(report.base) >= 12 and bool(surname) and re.fullmatch(r"\d{4}", year) is not None
        legacy_exact = self._title_identity_key(ref)
        base_key = f"title:{report.base}:{year}" if family else None
        cursor = await db.execute(
            """
            SELECT identity_key, title, authors, result_json FROM verified_reference_identity
            WHERE identity_key IN (?, ?, ?, ?) OR identity_key LIKE ? OR identity_key LIKE ?
            ORDER BY identity_key = ? DESC, first_seen, identity_key
            """,
            (ident, legacy_exact, base_key, bare_key, f"title:{report.base} %:{year}" if family else None,
             f"{base_key}:report:%" if family else None, ident),
        )
        candidates = []
        for key, title, authors, result_json in await cursor.fetchall():
            stored = self._stored_report_parts({"title": title, "result_json": result_json})
            exact = key == ident or key == bare_key or (key == legacy_exact and not family)
            if not exact and (stored.base != report.base or self._first_author_surname(self._author_names(authors)) != surname):
                continue
            if report.number and (require_number_match or not family) and report.number != stored.number:
                continue
            if not report.compatible_with(stored):
                continue
            if not exact and not (report.number or stored.number) and report.label and stored.label and report.label != stored.label:
                continue
            candidates.append((key, stored, title if stored.label and not report.label else incoming_title))

        if possible_keys is not None:
            # Today's preferred row is not necessarily the one that existed when
            # an old citation lacking a number or series was originally counted.
            possible_keys.update(key for key, _, _ in candidates)

        if any(key == bare_key for key, _, _ in candidates):
            # Keep an already-separated citation stable if one candidate was later removed.
            return bare_key, incoming_title, (report.number, report.series)

        ambiguous_number = not report.number and len({s.number for _, s, _ in candidates if s.number}) > 1
        ambiguous_series = not report.series and len({s.series for _, s, _ in candidates if s.series}) > 1
        if ambiguous_number or ambiguous_series:
            # A bare citation must not update a numbered legacy row just because its old key is exact.
            occupied = any(key == ident and ((ambiguous_number and s.number) or (ambiguous_series and s.series))
                           for key, s, _ in candidates)
            return (bare_key, incoming_title, (report.number, report.series)) if occupied else new_row

        if require_number_match and not report.number:
            candidates = [candidate for candidate in candidates if candidate[0] == ident]
        if not candidates:
            return new_row
        key, stored, title = max(candidates, key=lambda entry: (
            entry[0] == ident,
            bool(report.number and entry[1].number == report.number),
            entry[0] == legacy_exact,
        ))
        return key, title, (report.number or stored.number, report.series or stored.series)

    async def upsert_verified_reference(
        self,
        ref: Dict[str, Any],
        check_id: Optional[int] = None,
        paper_title: Optional[str] = None,
        *,
        already_counted: bool = False,
        restore: Optional[LibraryRestore] = None,
    ) -> Optional[str]:
        """Persist a single verified reference into the global identity index.

        Every call stores the latest result and refreshes `last_seen`
        without touching first_seen. `times_seen` grows once per
        ``check_id``; without one, on every call unless
        ``already_counted``. Skips refs without a safe identity key.
        With ``restore``, only rows it created follow the result, at the time of
        the check; every other row just counts the check if it had not yet.

        ``check_id`` and ``paper_title`` (when provided) are stored as
        ``last_seen_check_id`` / ``last_seen_paper_title`` so the Seen
        Refs view can link each row back to the most recent check that
        produced it.
        """
        ident = self.reference_identity_key(ref)
        if not ident:
            # Promoted DEBUG→WARNING in v0.7.69 — silent drops here are
            # the root cause of the "120 plateau". Surfaces title +
            # first author so the user can spot patterns (e.g. all
            # Vancouver-style refs missing DOIs).
            _authors = ref.get("authors") or []
            _first_author = ""
            if isinstance(_authors, list) and _authors:
                _first_author = str(_authors[0])[:60]
            elif isinstance(_authors, str):
                _first_author = _authors[:60]
            logger.warning(
                "Seen-Refs upsert skipped (no identity key): title=%r author=%r doi=%r arxiv=%r",
                (ref.get("title") or "")[:80], _first_author,
                ref.get("doi"), ref.get("arxiv_id"),
            )
            return None
        status = ref.get("status") or ""
        # Cache every ref the user has checked, regardless of verdict.
        # Previously error refs were skipped — but the user
        # wants to see EVERYTHING that has flowed through a check, so the
        # Seen Refs library doubles as a curation log. The status column
        # records the verdict; the UI can filter by status to hide
        # unverified ones when desired.
        from refchecker.utils.reference_metadata import REFERENCE_SOURCE_FIELDS

        result = {
            field: value for field, value in ref.items()
            if field not in REFERENCE_SOURCE_FIELDS
            and field not in {"review_list", "review_revision", "correction_applied", _LIBRARY_REPORT_IDENTITY}
        }
        async with aiosqlite.connect(self.db_path) as db:
            # A stored row with invalid UTF-8 must not fail the write and leave its lock behind.
            db.text_factory = lambda text: text.decode("utf-8", "replace")
            await db.execute("PRAGMA busy_timeout=5000")
            # Serialize matching and writing the designation so concurrent
            # reports cannot both claim an as-yet undesignated row.
            await db.execute("BEGIN IMMEDIATE")
            ident = await self._resolve_identity_alias(db, ident, ref)
            ident, library_title, report_identity = await self._report_designation_identity(db, ref, ident)
            ident = await self._resolve_identity_alias(db, ident, ref)
            if report_identity[0]:
                # Preserve identity evidence, not citation metadata, across a bare re-citation.
                result[_LIBRARY_REPORT_IDENTITY] = report_identity
            # A new row must not inherit the sightings of a former one with the same key.
            await db.execute(
                "DELETE FROM verified_reference_sighting WHERE identity_key = ? AND NOT EXISTS "
                "(SELECT 1 FROM verified_reference_identity WHERE identity_key = ?)",
                (ident, ident),
            )
            if check_id is not None:
                already_counted = not await self._record_sighting(db, ident, check_id)
            updates = [_LIBRARY_RESULT_UPDATE, _LIBRARY_LAST_SEEN_UPDATE]
            if restore:
                cursor = await db.execute(
                    "SELECT title, result_json, last_seen FROM verified_reference_identity WHERE identity_key = ?", (ident,))
                stored = await cursor.fetchone()
                if stored and (ident not in restore.created or stored[2] > restore.seen_at):
                    updates = []
                    # A designation still has to claim its row, or the next report would join it as well.
                    if designated := self._designated_row(stored, ident, library_title, report_identity, already_counted):
                        await db.execute(
                            "UPDATE verified_reference_identity SET title = ?, result_json = ? WHERE identity_key = ?",
                            (*designated, ident))
                elif not stored:
                    restore.created.add(ident)
            await db.execute(
                f"""
                INSERT INTO verified_reference_identity
                    (identity_key, title, authors, year, doi, arxiv_id, venue,
                     verified_url, matched_db, status, result_json,
                     times_seen, first_seen, last_seen,
                     last_seen_check_id, last_seen_paper_title, logic_version)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1,
                        COALESCE(?, CURRENT_TIMESTAMP), COALESCE(?, CURRENT_TIMESTAMP), ?, ?, ?)
                ON CONFLICT(identity_key) DO UPDATE SET
                    {", ".join([*updates, "times_seen = verified_reference_identity.times_seen + ?"])}
                """,
                (
                    ident,
                    library_title,
                    ref.get("authors") if isinstance(ref.get("authors"), str) else json.dumps(ref.get("authors") or [], default=str),
                    int(ref.get("year")) if str(ref.get("year") or "").isdigit() else None,
                    (ref.get("doi") or "").strip() or None,
                    (ref.get("arxiv_id") or "").strip() or None,
                    ref.get("venue"),
                    ref.get("verified_url"),
                    (
                        ref.get("matched_database")
                        or ref.get("matched_db")
                        or ref.get("_matched_database")
                    ),
                    status,
                    json.dumps(result, default=str),
                    *[restore.seen_at if restore else None] * 2,
                    check_id,
                    paper_title,
                    current_verification_logic_version(),
                    0 if already_counted else 1,
                ),
            )
            await db.commit()
        return ident

    @classmethod
    def _designated_row(
        cls, stored, ident: str, title: Optional[str], report_identity: tuple[str, str], already_counted: bool,
    ) -> Optional[tuple[str, str]]:
        """Title and result of a stored row with the report number, series or label it lacked; None if it lacks nothing.

        The verdict stays that of the row's own citation.

        A bare citation drops a series without a number from the row again, so a check
        that was counted before does not bring it back.
        """
        if not ident.startswith(("title:", _LIBRARY_LOCAL_KEY_PREFIX + "title:")):
            return None
        try:
            result = json.loads(stored[1] or "{}")
        except ValueError:
            return None
        if not isinstance(result, dict):
            return None
        old = cls._stored_report_parts({"title": stored[0], "result_json": stored[1]})
        new = cls._report_title_parts(title, {}, saved=report_identity)
        labels = new.label and not old.label
        if not (labels or (new.number and not old.number) or (new.series and not old.series and not already_counted)):
            return None
        result[_LIBRARY_REPORT_IDENTITY] = report_identity
        return title if labels else stored[0], json.dumps(result, default=str)

    @staticmethod
    async def _record_sighting(db, ident: str, check_id: int) -> bool:
        """Note that a check contains a row; False if the row counted that check before."""
        cursor = await db.execute(
            "INSERT OR IGNORE INTO verified_reference_sighting (identity_key, check_id) SELECT ?, ? "
            "WHERE NOT EXISTS (SELECT 1 FROM verified_reference_sighting WHERE identity_key = ? AND check_id <= ?)",
            (ident, check_id, ident, -check_id),
        )
        return cursor.rowcount > 0

    @staticmethod
    def _cited_fields(ref: Dict[str, Any]) -> Dict[str, Any]:
        cited = ref.get("cited_metadata")
        return cited if isinstance(cited, dict) else ref

    @staticmethod
    def _decode_cached_result(row: Dict[str, Any]) -> Dict[str, Any]:
        try:
            result = json.loads(row.get("result_json") or "{}")
        except (TypeError, ValueError):
            return {}
        if not isinstance(result, dict):
            return {}
        result.pop("correction_applied", None)
        return without_url_stand_in(result)

    @classmethod
    def _cached_citation_year_matches(cls, ref: Dict[str, Any], result: Dict[str, Any]) -> bool:
        # A snapshot lacking a year means the citation did not give one;
        # do not fill that gap from an enriched result's year.
        return len({
            str(item.get("year") or "").strip()
            for item in (ref, cls._cited_fields(result), result)
        }) == 1

    @staticmethod
    def _citation_doi(cited: Dict[str, Any]) -> str:
        from refchecker.utils.doi_utils import extract_doi_from_url, normalize_doi

        for field in ("doi", "DOI"):
            if doi := normalize_doi(str(cited.get(field) or "").strip().lower()):
                return doi
        for field in ("cited_url", "url"):
            if doi := extract_doi_from_url(str(cited.get(field) or "").strip().lower()):
                return normalize_doi(doi)
        return ""

    @classmethod
    def _citation_version_kind(cls, cited: Dict[str, Any]) -> Optional[str]:
        from refchecker.utils.url_utils import extract_arxiv_id_from_url

        doi = cls._citation_doi(cited)
        urls = [str(cited.get(field) or "").strip().lower() for field in ("cited_url", "url")]
        if doi.startswith("10.48550/arxiv."):
            return "arxiv"
        # Published works can also have an arXiv ID; a cited publication
        # DOI takes priority over that secondary identifier.
        if doi.startswith("10.") and "/" in doi:
            return "publication"
        if cited.get("arxiv_id") or any(extract_arxiv_id_from_url(url) for url in urls if url):
            return "arxiv"
        if any(
            str(cited.get(field) or "").strip().lower() in {"arxiv", "arxiv.org", "arxiv preprint"}
            for field in ("venue", "journal")
        ):
            return "arxiv"
        return None

    async def lookup_reference_identity(self, ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Read a Seen Refs identity, independent of verdict replay eligibility."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN")  # Keep the key and its row in the same read snapshot.
            return await self.find_reference_identity(db, ref)

    async def library_rows_for_citation(self, db, ref: Dict[str, Any]) -> set[str]:
        """Stored rows an old citation could have been counted on, not today's preferred upsert row."""
        ident = self.reference_identity_key(ref)
        if not ident:
            return set()
        ident = await self._resolve_identity_alias(db, ident, ref)
        possible: set[str] = set()
        ident, _, _ = await self._report_designation_identity(db, ref, ident, possible_keys=possible)
        ident = await self._resolve_identity_alias(db, ident, ref)
        if not possible or ident not in possible:
            if await self._select_reference_identity(db, ident):
                possible.add(ident)
        return possible

    async def find_reference_identity(self, db, ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The same on an open connection whose rows are ``aiosqlite.Row``."""
        ident = self.reference_identity_key(ref)
        if not ident:
            return None
        ident = await self._resolve_identity_alias(db, ident, ref)
        row = await self._select_reference_identity(db, ident)
        if not ident.startswith("title:"):
            return row
        if ":report:" in ident or (row and self._stored_report_parts(row).number):
            resolved, _, _ = await self._report_designation_identity(db, ref, ident, require_number_match=True)
            resolved = await self._resolve_identity_alias(db, resolved, ref)
            return row if resolved == ident else await self._select_reference_identity(db, resolved)
        undesignated_key = ident + ":undesignated"
        fallback = await self._resolve_identity_alias(db, undesignated_key, ref)
        if row is not None and fallback == undesignated_key:
            return row
        return await self._select_reference_identity(db, fallback)

    @classmethod
    async def _resolve_identity_alias(cls, db, ident: str, ref: Optional[Dict[str, Any]] = None) -> str:
        """Follow strong aliases only, and give exact stored rows precedence.

        A weak alias reserves its old key for rollback. Derive a separate
        key from a full reference, never from the mutable alias target. A
        bare old key cannot address either the target or the separate row.
        """
        if not ident or ident.startswith(_LIBRARY_LOCAL_KEY_PREFIX):
            return ident
        strong = ident.startswith(_LIBRARY_STRONG_KEY_PREFIXES)
        if not strong and ref is None:
            return ident
        cursor = await db.execute(
            """SELECT alias.identity_key FROM verified_reference_identity_alias AS alias
            WHERE alias.alias_key = ? AND NOT EXISTS (
                SELECT 1 FROM verified_reference_identity WHERE identity_key = alias.alias_key
            )""",
            (ident,),
        )
        alias = await cursor.fetchone()
        if not alias:
            return ident
        return alias[0] if strong else cls._local_library_key(ident, ref)

    @classmethod
    def _local_library_key(cls, ident: str, ref: Dict[str, Any]) -> str:
        names = []
        for name in cls._author_names(ref.get("authors")):
            surname, comma, given = name.partition(",")
            if comma and given.strip():
                name = f"{given.strip()} {surname.strip()}"
            names.append(name.casefold())
        digest = hashlib.sha256(json.dumps([ident, names]).encode("utf-8")).hexdigest()
        return f"{_LIBRARY_LOCAL_KEY_PREFIX}{ident.split(':', 1)[0]}:{digest}"

    @staticmethod
    async def _select_reference_identity(db, ident: str) -> Optional[Dict[str, Any]]:
        cursor = await db.execute("SELECT * FROM verified_reference_identity WHERE identity_key = ?", (ident,))
        row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def lookup_verified_reference(self, ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Return an exact identity hit only if its citation verdict can be replayed."""
        data = await self.lookup_reference_identity(ref)
        if not data or not cached_result_is_current(data):
            return None
        result = self._decode_cached_result(data)
        if not result or not self._cached_citation_year_matches(ref, result):
            return None
        if not self._cached_report_number_matches(ref, data, result):
            return None
        ref_kind = self._citation_version_kind(self._cited_fields(ref))
        cached_kind = self._citation_version_kind(self._cited_fields(result))
        if ref_kind and cached_kind and ref_kind != cached_kind:
            return None
        result.pop(_LIBRARY_REPORT_IDENTITY, None)
        data["result"] = result
        return data

    @classmethod
    def _cached_report_number_matches(cls, ref: Dict[str, Any], row: Dict[str, Any], result: Dict[str, Any]) -> bool:
        key = row.get("identity_key") or ""
        if key.startswith(("doi:", "arxiv:")) and key == cls.reference_identity_key(ref):
            return True
        # Library identity can preserve evidence across citations. Replay
        # may only use the number printed in the cached verdict's own citation.
        cited, cached = cls._report_snapshot(ref), cls._report_snapshot(result)
        incoming = cls._report_title_parts(cited.get("title"), cited)
        stored = cls._report_title_parts(cached.get("title"), cached)
        return incoming.number == stored.number and (not incoming.number or incoming.series == stored.series)

    async def find_verified_by_fuzzy(self, ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Pre-LLM fuzzy cache lookup against Seen-Refs.

        v0.7.48: complementary to the strict `lookup_verified_reference`
        — that one keys on exact DOI / arXiv / normalized title+year and
        misses any cited ref with a minor formatting difference. This
        looser lookup hits when:
          - normalized-title prefix (60 chars) matches a cached entry
          - first-author surname matches that entry
          - cited and cached years agree and versions do not conflict

        Returns the cached entry's full row + its `result` JSON so the
        caller can short-circuit the LLM and network checks entirely.
        Drops LLM bills materially on bibliographies that re-cite the
        same handful of seminal papers across many documents — the
        user's 800-paper batch was the trigger.

        None when no confident match was found. Rows separated from a weak
        alias require an exact lookup. A weak alias target requires the
        incoming strong key, not fuzzy evidence.
        """
        import re as _re
        title = (ref.get("title") or "").strip().lower()
        if len(title) < 12:
            return None
        norm = _re.sub(r"[^a-z0-9 ]+", " ", title)
        norm = _re.sub(r"\s+", " ", norm).strip()
        if len(norm) < 12:
            return None
        # v0.7.54 (per ML review): reject corrections/errata in the
        # PRE-LLM fuzzy lookup so a citation matching a Correction
        # record doesn't inherit the original paper's clean status.
        _correction_markers = (
            "correction to", "correction:", "erratum",
            "retraction", "retracted", "withdrawn",
            "author correction", "publisher correction",
            "reply to", "comment on", "response to", "addendum",
        )
        if any(norm.startswith(marker) for marker in _correction_markers):
            return None
        # Longer prefix on long medical titles — 60 chars collide for
        # NEJM/Lancet review titles that share the first sentence.
        prefix = norm[:80] if len(norm) >= 100 else norm[:60]
        from refchecker.utils.doi_utils import normalize_doi

        ref_surname = self._first_author_surname(self._author_names(ref.get("authors")))
        cited = self._cited_fields(ref)
        ref_doi = self._citation_doi(cited)
        ref_kind = self._citation_version_kind(cited)
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("PRAGMA busy_timeout=5000")
                db.row_factory = aiosqlite.Row
                await db.execute("BEGIN")
                strong_key = self.reference_identity_key(ref) or ""
                if strong_key.startswith(_LIBRARY_STRONG_KEY_PREFIXES):
                    strong_key = await self._resolve_identity_alias(db, strong_key)
                cursor = await db.execute(
                    """
                    SELECT identity_key, title, authors, year, doi, arxiv_id, venue,
                           verified_url, matched_db, status, result_json,
                           times_seen, logic_version
                    FROM verified_reference_identity
                    WHERE LOWER(title) LIKE ?
                      AND identity_key NOT GLOB ?
                      AND (identity_key = ? OR NOT EXISTS (
                          SELECT 1 FROM verified_reference_identity_alias AS alias
                          WHERE alias.identity_key = verified_reference_identity.identity_key
                            AND alias.alias_key NOT GLOB 'doi:*' AND alias.alias_key NOT GLOB 'arxiv:*'
                      ))
                    -- The first of equally good rows is used.
                    ORDER BY LOWER(title) = ? DESC, last_seen DESC, identity_key
                    LIMIT 25
                    """,
                    (f"{prefix}%", f"{_LIBRARY_LOCAL_KEY_PREFIX}*", strong_key, title),
                )
                rows = await cursor.fetchall()
        except Exception:
            return None
        best = None
        best_score = 0
        for r in rows:
            if not cached_result_is_current(r):
                continue
            cached_surname = self._first_author_surname(self._author_names(r["authors"]))
            if not ref_surname or cached_surname != ref_surname:
                continue
            data = dict(r)
            result = self._decode_cached_result(data)
            if not result or not self._cached_citation_year_matches(ref, result):
                continue
            if not self._cached_report_number_matches(ref, data, result):
                continue
            cached_cited = self._cited_fields(result)
            # The identity key can contain a verified DOI even when the
            # DOI column is empty. Some older rows only have a resolver URL.
            identity_key = r["identity_key"] or ""
            cached_doi = (
                normalize_doi(str(r["doi"] or "").strip().lower())
                or (normalize_doi(identity_key[4:]) if identity_key.startswith("doi:") else "")
                or self._citation_doi(cached_cited)
            )
            if cached_doi and ref_doi and cached_doi != ref_doi:
                continue
            cached_kind = self._citation_version_kind(cached_cited)
            if ref_kind and cached_kind and ref_kind != cached_kind:
                continue
            # Score only replay-eligible rows; prefer a verified entry.
            score = 1 + (2 if r["year"] is not None else 0) + (r["status"] == "verified")
            if score > best_score:
                data.pop("result_json", None)
                result.pop(_LIBRARY_REPORT_IDENTITY, None)
                data["result"] = result
                data["_fuzzy_match_score"] = score
                best = data
                best_score = score
        return best

    @staticmethod
    def _author_names(value: Any) -> List[str]:
        """Normalize an authors value into a plain list of names.

        Cached rows store authors as JSON (``'["K. Meng", "D. Bau"]'``) while a
        live reference carries a real list or a comma-joined string. Comparing
        those two shapes directly made ``"K. Meng"`` look different from
        ``K. Meng`` — the JSON quoting and brackets were treated as part of the
        surname, so the first-author guard fired on every single cached ref.
        """
        import json as _json

        if value is None:
            return []
        if isinstance(value, (list, tuple)):
            items = list(value)
        else:
            text = str(value).strip()
            if not text:
                return []
            items = None
            if text.startswith("["):
                try:
                    parsed = _json.loads(text)
                    if isinstance(parsed, list):
                        items = parsed
                except (ValueError, TypeError):
                    items = None
            if items is None:
                items = re.split(r"[,;]| and ", text)

        names = []
        for item in items:
            name = str(item or "").strip().strip('"\'[]')
            name = re.sub(r"\s+", " ", name).strip()
            if name and name != URL_REFERENCE:
                names.append(name)
        return names

    @staticmethod
    def _first_author_surname(names: List[str]) -> str:
        """Return the lowercased surname of the first author, or ''.

        Handles both ``"K. Meng"`` and ``"Meng, K."`` and ignores any
        punctuation so quoting differences never register as a real mismatch.
        """
        if not names:
            return ""
        first = names[0]
        # "Meng, K." — surname leads when the entry itself contains a comma.
        if "," in first:
            candidate = first.split(",")[0]
        else:
            candidate = first.split()[-1] if first.split() else ""
        candidate = re.sub(r"[^A-Za-z\u00C0-\u024F\-']", "", candidate)
        return candidate.lower()

    async def citation_comparison(self, ref, warning):
        """Hydrate older saved warnings with full citation options."""
        from refchecker.utils.citation_choices import citation_snapshot
        previous = warning.get('previous_citation')
        if not previous:
            async with aiosqlite.connect(self.db_path) as conn:
                conn.row_factory = aiosqlite.Row
                cursor = await conn.execute(
                    'SELECT * FROM verified_reference_identity WHERE identity_key = ?',
                    (await self._resolve_identity_alias(conn, warning.get('cached_identity')),),
                )
                row = await cursor.fetchone()
            previous = dict(row) if row else {'title': warning.get('cached_title')}
            previous['authors'] = self._author_names(previous.get('authors'))
            # Saved differences describe the exact earlier snapshot even if the
            # cache entry has since been refreshed.
            for diff in warning.get('diffs') or []:
                previous[diff['field']] = diff.get('cached')
        return {**warning, 'current_citation': citation_snapshot(ref),
                'previous_citation': citation_snapshot(previous)}

    async def get_check_owner_id(self, check_id):
        async with aiosqlite.connect(self.db_path) as conn:
            row = await (await conn.execute('SELECT user_id FROM check_history WHERE id = ?', (check_id,))).fetchone()
            return row[0] if row else None

    @staticmethod
    def _same_venue_read_differently(first: str, second: str) -> bool:
        """Extraction adds the volume, the publisher or the series to a venue in one run and not in another."""
        names = [" ".join(container_title_candidate(venue).casefold().split()) for venue in (first, second)]
        if not all(names) or venues_identity_match(first, second):
            return True  # A publisher alone names no venue.
        shorter, longer = sorted(names, key=len)
        rest = longer[len(shorter):].lstrip()
        # "Journal of Physics: Condensed Matter" is another journal, "Report 7. Lab" by the same lab is not.
        return longer.startswith(shorter) and (rest[:1] == "(" or rest[:1] in tuple(",.;:") and set(
            re.findall(r"\w+", rest)) <= set(re.findall(r"\w+", shorter)))

    async def cross_check_seen_refs(self, ref: Dict[str, Any], user_id=None) -> List[Dict[str, Any]]:
        """Cross-reference a cited ref against the Seen-Refs cache.

        Detects citation inconsistencies across uploads — e.g. when the
        same paper title appears in a new document with different
        authors, year, venue, or DOI compared to the metadata we
        verified for that title previously. Returns one entry per
        cached row that matched the title but disagreed on at least one
        identifying field. Each entry carries the diffs so the FE can
        render them as a "potential mismatch" signal.

        Title match is normalized prefix LIKE (case-insensitive,
        non-alphanumeric stripped) to catch typos and punctuation
        differences without enumerating fuzzy distances. Identity-key
        equal-DOI / equal-arXiv matches are skipped — those go through
        the regular cache-hit path with no need to flag a discrepancy.

        A generic title ("Introduction") names no work by itself. It needs
        the same full title and the same first author, or the same year and venue.
        """
        import re as _re
        title = (ref.get("title") or "").strip().lower()
        if len(title) < 12:
            return []
        norm = _re.sub(r"[^a-z0-9 ]+", " ", title)
        norm = _re.sub(r"\s+", " ", norm).strip()
        if len(norm) < 12:
            return []
        # Use the first 60 chars of normalized title for the LIKE prefix.
        # Longer than 60 risks LIKE failing on truncated cache rows;
        # shorter risks collisions across unrelated papers.
        prefix = norm[:60]
        ident_self = self.reference_identity_key(ref)
        out: List[Dict[str, Any]] = []
        try:
            async with aiosqlite.connect(self.db_path) as db:
                db.row_factory = aiosqlite.Row
                cursor = await db.execute(
                    """
                    SELECT identity_key, title, authors, year, doi, arxiv_id, venue, result_json
                    FROM verified_reference_identity
                    WHERE LOWER(title) LIKE ?
                    LIMIT 10
                    """,
                    (f"{prefix}%",),
                )
                rows = await cursor.fetchall()
        except Exception:
            return []
        ref_author_names = self._author_names(ref.get("authors"))
        ref_authors_str = ", ".join(ref_author_names)
        ref_first_surname = self._first_author_surname(ref_author_names)
        generic_title = len(norm.split()) <= 3
        ref_doi = (ref.get("doi") or "").strip().lower()
        ref_arxiv = (ref.get("arxiv_id") or "").strip().lower()
        ref_year = str(ref.get("year") or "").strip()
        ref_venue = (ref.get("venue") or "").strip().lower()
        ref_kind = self._citation_version_kind(self._cited_fields(ref))
        for r in rows:
            cached_ident = r["identity_key"] or ""
            data = dict(r)
            cached_cited = self._cited_fields(self._decode_cached_result(data) or data)
            cached_kind = self._citation_version_kind(cached_cited)
            version_pair = {ref_kind, cached_kind} == {"arxiv", "publication"}
            if ident_self and cached_ident == ident_self and not version_pair:
                # Same identity — handled by the regular cache-hit
                # path, not a discrepancy.
                continue
            cached_author_names = self._author_names(r["authors"])
            cached_first_surname = self._first_author_surname(cached_author_names)
            same_author = bool(ref_first_surname) and cached_first_surname == ref_first_surname
            same_place = bool(ref_year and ref_venue) and (ref_year, ref_venue) == (
                str(r["year"] or "").strip(), (r["venue"] or "").strip().lower())
            if generic_title and (
                self._normalize_title(r["title"]) != self._normalize_title(title) or not (same_author or same_place)
            ):
                continue
            # DOI, year and venue can legitimately differ by version;
            # an author or conflicting explicit arXiv IDs still matter.
            diffs: List[Dict[str, str]] = []
            # DOI mismatch is the strongest signal — if the same title
            # already maps to a verified DOI, a new citation with a
            # different DOI is likely a typo or fabrication.
            cached_doi = (r["doi"] or "").strip().lower()
            if not version_pair and cached_doi and ref_doi and cached_doi != ref_doi:
                diffs.append({"field": "doi", "cached": r["doi"], "cited": ref.get("doi")})
            cached_arxiv = (r["arxiv_id"] or "").strip().lower()
            if cached_arxiv and ref_arxiv and cached_arxiv != ref_arxiv:
                diffs.append({"field": "arxiv_id", "cached": r["arxiv_id"], "cited": ref.get("arxiv_id")})
            cached_year = str(r["year"] or "").strip()
            if not version_pair and cached_year and ref_year and cached_year != ref_year:
                diffs.append({"field": "year", "cached": r["year"], "cited": ref.get("year")})
            # Only flag if the FIRST author's surname differs — author-order,
            # et-al truncation and formatting differences shouldn't trigger
            # noise. Both sides are normalized first: cached rows hold JSON,
            # live refs hold a list or a joined string.
            if cached_author_names and ref_author_names:
                if (
                    cached_first_surname
                    and ref_first_surname
                    and cached_first_surname != ref_first_surname
                ):
                    diffs.append({
                        "field": "authors",
                        "cached": ", ".join(cached_author_names)[:120],
                        "cited": ref_authors_str[:120],
                    })
            cached_venue = (r["venue"] or "").strip().lower()
            if (not version_pair and cached_venue and ref_venue and cached_venue != ref_venue
                    and not self._same_venue_read_differently(r["venue"], ref["venue"])):
                diffs.append({"field": "venue", "cached": r["venue"], "cited": ref.get("venue")})
            if diffs and all(diffs != entry["diffs"] for entry in out):
                from refchecker.utils.citation_choices import citation_snapshot, citation_signature, choice_key
                previous = dict(r)
                previous['authors'] = cached_author_names
                comparison = {
                    "cached_title": r["title"],
                    "cached_identity": cached_ident,
                    "diffs": diffs,
                    "current_citation": citation_snapshot(ref),
                    "previous_citation": citation_snapshot(previous),
                }
                if user_id is not None:
                    saved = await self.get_user_preference(user_id, choice_key(ref, previous))
                    if saved:
                        choice = json.loads(saved)
                        if citation_signature(ref) in choice['accepted']:
                            continue
                        comparison['preferred_citation'] = choice['citations'][0]
                out.append(comparison)
        return out

    @staticmethod
    def _seen_references_filter(q: Optional[str] = None, status: Optional[str] = None,
                                keys: Optional[Iterable[str]] = None):
        """WHERE clause and parameters shared by the Seen Refs list and its counts.

        status is "verified" or "unverified"; unverified means every row whose
        stored verdict is not exactly "verified". q matches title, authors, DOI
        and the venue and year shown on each row. keys limits the list to these rows.
        """
        clauses: List[str] = []
        params: List[Any] = []
        if keys is not None:
            clauses.append("identity_key IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(list(keys)))
        if q:
            like = f"%{q.lower()}%"
            clauses.append(
                "(LOWER(title) LIKE ? OR LOWER(authors) LIKE ? OR LOWER(doi) LIKE ?"
                " OR LOWER(venue) LIKE ? OR CAST(year AS TEXT) LIKE ?)"
            )
            params.extend([like] * 5)
        if status == "verified":
            clauses.append("status = 'verified'")
        elif status == "unverified":
            clauses.append("COALESCE(status, '') != 'verified'")
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    async def list_verified_references(self, limit: int = 200, offset: int = 0, q: Optional[str] = None,
                                       status: Optional[str] = None) -> List[Dict[str, Any]]:
        """Page through the identity-keyed reference table for the Seen Refs tab."""
        async with aiosqlite.connect(self.db_path) as db:
            return await self._select_seen_references(db, limit, offset, q, status)

    @classmethod
    async def _select_seen_references(cls, db, limit, offset, q, status, *, keys=None, user_id=None) -> List[Dict[str, Any]]:
        access, access_params = cls._check_access_filter(
            user_id, await cls._select_user_team_ids(db, user_id) if user_id is not None else [],
        )
        where, params = cls._seen_references_filter(q, status, keys)
        db.row_factory = aiosqlite.Row
        # The cache is global, but the origin is a check, not cached public metadata.
        # In particular the cached title can be left over from a different check.
        cursor = await db.execute(
            f"""
            SELECT library.identity_key, library.title, library.authors, library.year, library.doi,
                   library.arxiv_id, library.venue, library.verified_url, library.matched_db,
                   library.status, library.times_seen, library.first_seen, library.last_seen, library.result_json,
                   check_history.id AS last_seen_check_id, check_history.paper_title AS last_seen_paper_title
            FROM (
                SELECT * FROM verified_reference_identity{where}
                ORDER BY last_seen DESC LIMIT ? OFFSET ?
            ) AS library
            LEFT JOIN check_history ON check_history.id = library.last_seen_check_id AND {access}
            ORDER BY library.last_seen DESC
            """,
            (*params, limit, offset, *access_params),
        )
        rows = [dict(r) for r in await cursor.fetchall()]
        for row in rows:
            result = cls._decode_cached_result(row)
            with suppress(LookupError):  # the row says what the check found, also after the user's decision
                result = revert_user_verdict(result)
            reasons = {issue.get("verification_reason") for issue in (*(result.get("errors") or ()), *(result.get("warnings") or ()))
                       if isinstance(issue, dict)}
            row["source_unavailable"] = not reasons.isdisjoint(SOURCE_UNAVAILABLE_REASONS)
            row["page_unreadable"] = not reasons.isdisjoint(("url_access_failed", "authentication_required"))
            del row["result_json"]
            if row["authors"] == json.dumps([URL_REFERENCE]):
                row["authors"] = "[]"
        return rows

    async def count_verified_references(self, q: Optional[str] = None, status: Optional[str] = None) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            return await self._count_seen_references(db, q, status)

    @classmethod
    async def _count_seen_references(cls, db, q=None, status=None, keys=None) -> int:
        where, params = cls._seen_references_filter(q, status, keys)
        cursor = await db.execute(f"SELECT COUNT(*) FROM verified_reference_identity{where}", params)
        row = await cursor.fetchone()
        return int(row[0] if row else 0)

    async def seen_references_page(self, limit: int = 200, offset: int = 0, q: Optional[str] = None,
                                   status: Optional[str] = None, *, keys: Optional[Iterable[str]] = None,
                                   user_id: Optional[int] = None) -> Dict[str, Any]:
        """Read one library page with its counters from a single snapshot.

        Checks add rows while the library is open. Separate reads could count a
        row as verified that the total did not include yet.
        """
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("BEGIN")  # every read below sees the same committed state
            return await self._seen_references_page(db, limit, offset, q, status, keys=keys, user_id=user_id)

    async def _seen_references_page(self, db, limit, offset, q, status, *, keys=None, user_id=None):
        items = await self._select_seen_references(db, limit, offset, q, status, keys=keys, user_id=user_id)
        total = await self._count_seen_references(db)
        matched = await self._count_seen_references(db, q, keys=keys)
        verified = await self._count_seen_references(db, q, "verified", keys)
        recent_growth = await self._select_seen_references_recent_growth(db)
        return {
            "items": items, "total": total,
            "counts": {"all": matched, "verified": verified, "unverified": matched - verified},
            "recent_growth": recent_growth,
        }

    async def library_check_status(self, check_id: int, user_id: Optional[int], *, include_teams: bool = True) -> Optional[str]:
        async with aiosqlite.connect(self.db_path) as db:
            return await self._library_check_status(db, check_id, user_id, include_teams=include_teams)

    async def _library_check_status(self, db, check_id, user_id, *, include_teams=True):
        teams = await self._select_user_team_ids(db, user_id) if include_teams and user_id is not None else []
        access, params = self._check_access_filter(user_id, teams)
        cursor = await db.execute(f"SELECT status FROM check_history WHERE id = ? AND {access}", (check_id, *params))
        row = await cursor.fetchone()
        return row[0] if row is not None else None

    async def list_library_checks(self, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Finished checks with references the user may open, newest first, without their results."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            access, params = self._check_access_filter(
                user_id, await self._select_user_team_ids(db, user_id) if user_id is not None else [])
            finished = ", ".join("?" * len(self.FINISHED_CHECK_STATUSES))
            cursor = await db.execute(
                "SELECT id, custom_label, paper_title, paper_source, source_type, timestamp FROM check_history "
                f"WHERE {access} AND status IN ({finished}) AND (total_refs > 0 OR EXISTS ("
                "SELECT 1 FROM verified_reference_sighting s WHERE s.check_id = check_history.id)) "
                "ORDER BY timestamp DESC, id DESC",
                (*params, *self.FINISHED_CHECK_STATUSES),
            )
            return [dict(row) for row in await cursor.fetchall()]

    @staticmethod
    async def _select_seen_references_recent_growth(db) -> Dict[str, int]:
        """Count the rows first seen in the last 24 hours and 7 days for the growth chip."""
        cursor = await db.execute(
            "SELECT COUNT(CASE WHEN first_seen >= datetime('now', '-1 day') THEN 1 END), COUNT(*) "
            "FROM verified_reference_identity WHERE first_seen >= datetime('now', '-7 days')"
        )
        last_24h, last_7d = await cursor.fetchone()
        return {"last_24_hours": last_24h, "last_7_days": last_7d}

    async def clear_verified_references(self) -> int:
        """Empty the global identity-keyed reference cache. Returns the
        number of rows that existed before the wipe."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            cursor = await db.execute("SELECT COUNT(*) FROM verified_reference_identity")
            row = await cursor.fetchone()
            before = int(row[0] if row else 0)
            await db.execute("DELETE FROM verified_reference_identity")
            # An emptied library has no merged rows left for an old key to point at.
            await db.execute("DELETE FROM verified_reference_identity_alias")
            await db.execute("DELETE FROM verified_reference_sighting")
            await db.commit()
        return before

    async def delete_verified_reference(self, identity_key: str) -> bool:
        """Remove a single reference from the global identity-keyed cache.

        Counterpart to :meth:`upsert_verified_reference` — deletes just the
        one row addressed by its key or by a strong DOI/arXiv alias. A
        weak alias alone never addresses its target. Powers the per-reference
        'Remove from Library' control, complementing the whole-library
        :meth:`clear_verified_references` wipe.

        Idempotent / no-op safe: returns ``False`` when ``identity_key`` is
        blank or no matching row exists, ``True`` when a row was removed.
        """
        if not identity_key:
            return False
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute("BEGIN IMMEDIATE")
            stored_key = await self._resolve_identity_alias(db, identity_key)
            cursor = await db.execute(
                "DELETE FROM verified_reference_identity WHERE identity_key = ?", (stored_key,),
            )
            await db.execute("DELETE FROM verified_reference_sighting WHERE identity_key = ?", (stored_key,))
            await db.commit()
            return cursor.rowcount > 0

    async def backfill_seen_references(self) -> Dict[str, Any]:
        """Manually re-run the Seen-Refs backfill on demand.

        Walks every completed/cancelled `check_history` row that has a
        `results_json` payload and upserts every reference into the global
        identity index via :meth:`upsert_verified_reference`. Missing rows
        come back with the times of their checks. Existing rows keep their
        result, times and "last seen in"; `times_seen` only grows for checks
        not counted yet, so this is safe to invoke repeatedly.

        Used as a recovery workaround when the per-emit hook + post-check
        backstop silently dropped references in earlier versions (the
        "120 plateau" bug). The diagnostic counters returned by this method
        also let the user see, from the FE, whether their recent checks
        legitimately produce new identity keys or whether everything is
        being treated as a duplicate.

        Returns a dict with: ``before_count``, ``after_count``,
        ``walked_checks``, ``walked_refs``, ``inserted``, ``updated``,
        ``skipped_no_identity``, ``duration_seconds``.
        """
        import time as _time
        t0 = _time.perf_counter()
        before_count = await self.count_verified_references()
        walked_checks = 0
        walked_refs = 0
        skipped_no_identity = 0
        errors = 0
        created: set[str] = set()
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("PRAGMA busy_timeout=5000")
                # Oldest first, so that a restored row ends with its latest check.
                async with db.execute(
                    "SELECT id, COALESCE(datetime(completed_at), datetime(started_at), datetime(timestamp), "
                    "CURRENT_TIMESTAMP) AS seen_at FROM check_history "
                    "WHERE status IN ('completed', 'cancelled') AND results_json IS NOT NULL ORDER BY seen_at, id"
                ) as cursor:
                    checks = await cursor.fetchall()
                for check_id, seen_at in checks:
                    walked_checks += 1
                    if walked_checks % 100 == 0:
                        logger.info(
                            "backfill_seen_references: walked %d checks (%d refs so far)",
                            walked_checks, walked_refs,
                        )
                    saved = await self._read_saved_results(db, check_id, "CAST(paper_title AS BLOB)")
                    if saved is None:
                        continue
                    paper_title, results = saved
                    for ref in results:
                        if not isinstance(ref, dict):
                            continue
                        walked_refs += 1
                        try:
                            # Pre-check the identity key so we can count
                            # "skipped" without paying the upsert's open/
                            # commit overhead for refs that would no-op
                            # anyway.
                            if not self.reference_identity_key(ref):
                                skipped_no_identity += 1
                                continue
                            await self.upsert_verified_reference(
                                ref,
                                check_id=check_id,
                                paper_title=paper_title,
                                restore=LibraryRestore(seen_at, created),
                            )
                        except Exception as e:
                            # One bad ref must not abort the rest.
                            errors += 1
                            logger.warning(
                                "backfill_seen_references: upsert failed for one ref: %s",
                                e,
                            )
        except Exception as e:
            logger.warning("backfill_seen_references walk failed: %s", e)
        after_count = await self.count_verified_references()
        inserted = max(0, after_count - before_count)
        # "updated" = refs that had a valid identity key but didn't grow
        # the table (i.e. ON CONFLICT path). Errors are excluded so the
        # numbers add up to walked_refs cleanly.
        updated = max(
            0,
            walked_refs - skipped_no_identity - inserted - errors,
        )
        duration = _time.perf_counter() - t0
        logger.info(
            "backfill_seen_references: walked %d checks / %d refs in %.2fs "
            "(+%d new, %d updated, %d skipped no-identity, %d errors)",
            walked_checks, walked_refs, duration,
            inserted, updated, skipped_no_identity, errors,
        )
        return {
            "before_count": before_count,
            "after_count": after_count,
            "walked_checks": walked_checks,
            "walked_refs": walked_refs,
            "inserted": inserted,
            "updated": updated,
            "skipped_no_identity": skipped_no_identity,
            "errors": errors,
            "duration_seconds": round(duration, 3),
        }

    # Batch operations

    async def get_batch_checks(self, batch_id: str, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Get all checks belonging to a batch, optionally filtered by user."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            query = """
                SELECT id, paper_title, paper_source, custom_label, timestamp,
                       total_refs, errors_count, warnings_count, suggestions_count, unverified_count,
                       refs_with_errors, refs_with_warnings_only, refs_verified,
                      llm_provider, llm_model, llm_config_id,
                      status, failure_class, source_type, batch_id, batch_label,
                      bibliography_source_kind, original_filename, provider_health_json, reference_lists_json
                FROM check_history
                WHERE batch_id = ?
            """
            params: tuple[Any, ...]
            if user_id is not None:
                query += " AND user_id = ?"
                params = (batch_id, user_id)
            else:
                params = (batch_id,)
            query += " ORDER BY timestamp ASC"
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
                checks = [dict(row) for row in rows]
                for check in checks:
                    check["provider_health"] = _read_provider_health(check.pop("provider_health_json", None))
                    check["reference_lists"] = _read_reference_lists(check.pop("reference_lists_json", None))
                return checks

    async def get_batch_summary(self, batch_id: str, user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Get aggregated summary for a batch, optionally filtered by user."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            query = """
                SELECT 
                    batch_id,
                    batch_label,
                    COUNT(*) as total_papers,
                    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) as completed_papers,
                    SUM(CASE WHEN status = 'in_progress' THEN 1 ELSE 0 END) as in_progress_papers,
                    SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) as error_papers,
                    SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) as cancelled_papers,
                    SUM(total_refs) as total_refs,
                    SUM(errors_count) as total_errors,
                    SUM(warnings_count) as total_warnings,
                    SUM(suggestions_count) as total_suggestions,
                    SUM(unverified_count) as total_unverified,
                    MIN(timestamp) as started_at
                FROM check_history
                WHERE batch_id = ?
            """
            params: tuple[Any, ...]
            if user_id is not None:
                query += " AND user_id = ?"
                params = (batch_id, user_id)
            else:
                params = (batch_id,)
            query += " GROUP BY batch_id"
            async with db.execute(query, params) as cursor:
                row = await cursor.fetchone()
                if row:
                    return dict(row)
                return None

    @staticmethod
    def _batch_access_clause(user_id: Optional[int], team_ids: Optional[List[int]]) -> tuple[str, list]:
        """Build the WHERE fragment + params for an access-scoped batch read.

        When ``user_id`` is None (single-user mode) there is no scoping. When it
        is set, a row is visible if the requester owns it OR it is shared with a
        team the requester belongs to (``team_id`` in ``team_ids``). Mirrors the
        owner-only ``user_id = ?`` filter used by the non-team variants (R26)."""
        if user_id is None:
            return "", []
        clauses = ["user_id = ?"]
        params: list = [user_id]
        for tid in (team_ids or []):
            clauses.append("team_id = ?")
            params.append(tid)
        return " AND (" + " OR ".join(clauses) + ")", params

    async def get_batch_checks_accessible(
        self, batch_id: str, user_id: Optional[int], team_ids: Optional[List[int]] = None
    ) -> List[Dict[str, Any]]:
        """Like ``get_batch_checks`` but also returns rows shared with one of the
        requester's teams (R26). Owner rows + team-shared rows, deduped by id."""
        access_sql, access_params = self._batch_access_clause(user_id, team_ids)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            query = (
                """
                SELECT id, paper_title, paper_source, custom_label, timestamp,
                       total_refs, errors_count, warnings_count, suggestions_count, unverified_count,
                       refs_with_errors, refs_with_warnings_only, refs_verified,
                      llm_provider, llm_model,
                      status, failure_class, source_type, batch_id, batch_label, team_id,
                      bibliography_source_kind, original_filename, provider_health_json, reference_lists_json
                FROM check_history
                WHERE batch_id = ?
                """
                + access_sql
                + " ORDER BY timestamp ASC"
            )
            async with db.execute(query, (batch_id, *access_params)) as cursor:
                rows = await cursor.fetchall()
                checks = [dict(row) for row in rows]
                for check in checks:
                    check["provider_health"] = _read_provider_health(check.pop("provider_health_json", None))
                    check["reference_lists"] = _read_reference_lists(check.pop("reference_lists_json", None))
                return checks

    async def get_batch_summary_accessible(
        self, batch_id: str, user_id: Optional[int], team_ids: Optional[List[int]] = None
    ) -> Optional[Dict[str, Any]]:
        """Like ``get_batch_summary`` but also returns a batch shared with one of
        the requester's teams (R26)."""
        access_sql, access_params = self._batch_access_clause(user_id, team_ids)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            query = (
                """
                SELECT
                    batch_id,
                    batch_label,
                    MAX(team_id) as team_id,
                    COUNT(*) as total_papers,
                    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) as completed_papers,
                    SUM(CASE WHEN status = 'in_progress' THEN 1 ELSE 0 END) as in_progress_papers,
                    SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) as error_papers,
                    SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) as cancelled_papers,
                    SUM(total_refs) as total_refs,
                    SUM(errors_count) as total_errors,
                    SUM(warnings_count) as total_warnings,
                    SUM(suggestions_count) as total_suggestions,
                    SUM(unverified_count) as total_unverified,
                    MIN(timestamp) as started_at
                FROM check_history
                WHERE batch_id = ?
                """
                + access_sql
                + " GROUP BY batch_id"
            )
            async with db.execute(query, (batch_id, *access_params)) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def set_check_team(self, check_id: int, team_id: Optional[int]) -> bool:
        """Share (or unshare with ``None``) a check with a team. Returns True if
        a row was updated. The caller is responsible for verifying that the
        requester owns the check and belongs to the team (R26)."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            cursor = await db.execute(
                "UPDATE check_history SET team_id = ? WHERE id = ?",
                (team_id, check_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def set_batch_team(
        self, batch_id: str, team_id: Optional[int], user_id: Optional[int] = None
    ) -> int:
        """Share every check in a batch with a team (or unshare with ``None``).

        Owner-scoped when ``user_id`` is set so a member can't reassign a batch
        they only have read access to. Returns the number of rows updated (R26)."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            if user_id is not None:
                cursor = await db.execute(
                    "UPDATE check_history SET team_id = ? WHERE batch_id = ? AND user_id = ?",
                    (team_id, batch_id, user_id),
                )
            else:
                cursor = await db.execute(
                    "UPDATE check_history SET team_id = ? WHERE batch_id = ?",
                    (team_id, batch_id),
                )
            await db.commit()
            return cursor.rowcount

    async def get_team_checks(self, team_id: int) -> List[Dict[str, Any]]:
        """List checks shared with a team, newest first (R26)."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT id, paper_title, paper_source, custom_label, timestamp,
                       total_refs, errors_count, warnings_count, suggestions_count, unverified_count,
                       refs_with_errors, refs_with_warnings_only, refs_verified,
                       status, source_type, batch_id, batch_label, team_id, user_id,
                       original_filename
                FROM check_history
                WHERE team_id = ?
                ORDER BY timestamp DESC
                """,
                (team_id,),
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]

    async def get_check_batch_team(self, check_id: int) -> Optional[Dict[str, Any]]:
        """Return ``{batch_id, team_id}`` for a check, or None if it doesn't
        exist. Used by the realtime layer to fan a per-check result out to the
        batch's presence room (R26)."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT batch_id, team_id FROM check_history WHERE id = ?",
                (check_id,),
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def cancel_batch(self, batch_id: str, user_id: Optional[int] = None, *,
                           return_ids: bool = False) -> int | set[int]:
        """Cancel every non-terminal check in a batch (in_progress, pending,
        queued, etc.). Returns count of cancelled checks.

        v0.7.51: previously this only flipped `status = 'in_progress'`
        rows. Children queued behind the concurrency limiter sat as
        `pending` and got missed — the user saw "Cancel doesn't kill
        them all at once" because the limiter then released them one
        by one, each running through extraction + verification before
        observing the cancel. Now we cancel ANYTHING that isn't
        already in a terminal state (completed, cancelled, error),
        so a Cancel All immediately stops the entire pipeline.
        """
        terminal = ("completed", "cancelled", "error")
        placeholders = ",".join("?" for _ in terminal)
        returning = "RETURNING id" if return_ids else ""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            if user_id is not None:
                cursor = await db.execute(
                    f"""
                    UPDATE check_history
                    SET status = 'cancelled', pending_folder_id = NULL
                    WHERE batch_id = ? AND user_id = ?
                          AND status NOT IN ({placeholders}) {returning}
                    """,
                    (batch_id, user_id, *terminal),
                )
            else:
                cursor = await db.execute(
                    f"""
                    UPDATE check_history
                    SET status = 'cancelled', pending_folder_id = NULL
                    WHERE batch_id = ?
                          AND status NOT IN ({placeholders}) {returning}
                    """,
                    (batch_id, *terminal),
                )
            cancelled = {row[0] for row in await cursor.fetchall()} if return_ids else cursor.rowcount
            await db.commit()
            return cancelled

    async def delete_batch(self, batch_id: str, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Delete all checks in a batch. Returns the deleted rows."""
        return await self._delete_checks("batch_id = ?", batch_id, user_id)

    async def update_batch_label(self, batch_id: str, label: str, user_id: Optional[int] = None) -> bool:
        """Update the label for all checks in a batch, optionally enforcing user ownership."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            if user_id is not None:
                cursor = await db.execute(
                    "UPDATE check_history SET batch_label = ? WHERE batch_id = ? AND user_id = ?",
                    (label, batch_id, user_id)
                )
            else:
                cursor = await db.execute(
                    "UPDATE check_history SET batch_label = ? WHERE batch_id = ?",
                    (label, batch_id)
                )
            await db.commit()
            return cursor.rowcount > 0


# Global database instance
db = Database()
