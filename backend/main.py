"""
FastAPI application for SourceVerifier Web UI
"""
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from collections import Counter
import asyncio
import functools
import time
import uuid
import os
import re
import shutil
import sys
import tempfile
import json
import threading
from pathlib import Path
from typing import Annotated, Any, Callable, Dict, List, Literal, Optional, Tuple, Union
from urllib.parse import urlparse
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File, Form, HTTPException, Body, Request, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic.fields import FieldInfo
from pydantic import BaseModel, Field
import logging
import math

# Source checkouts are commonly launched as ``python -m uvicorn
# backend.main:app`` (including start_webui.bat and web-ui/start.js).  In that
# form the repository root is on sys.path, but ``src`` is not.  Put it first
# before importing refchecker so the WebUI uses the same current shared core as
# the CLI and bulk paths instead of a possibly stale site-packages installation.
_SOURCE_ROOT = Path(__file__).resolve().parent.parent / "src"
if _SOURCE_ROOT.is_dir():
    _source_root_text = str(_SOURCE_ROOT)
    if _source_root_text in sys.path:
        sys.path.remove(_source_root_text)
    sys.path.insert(0, _source_root_text)

from refchecker.__version__ import __version__
from refchecker.checkers.dblp import DBLPReferenceChecker
from refchecker.utils.reference_metadata import (
    CITED_REFERENCE_FIELDS, REFERENCE_SOURCE_FIELDS, cited_metadata_changed, cited_metadata_snapshot,
)
from refchecker.utils.cache_utils import scan_cache_dir
from refchecker.utils.correction_patch import apply_correction_patch, build_correction_patch
from refchecker.utils.verification_cache import cached_verification_matches
from refchecker.utils.database_config import DATABASE_BUILD_DEPENDENCIES, DATABASE_FILE_ALIASES, DATABASE_LABELS, DATABASE_UPDATE_ORDER, resolve_database_paths, resolve_database_update_paths

# Fix Windows encoding issues with Unicode characters (e.g., Greek letters in paper titles).
# Skip this when running under pytest so we don't replace pytest's capture streams, which can
# lead to closed-file errors during teardown. PYTEST_CURRENT_TEST is not set while pytest is
# importing this module, so check for the imported pytest module as well; without that the
# replaced wrapper is garbage collected, closes pytest's capture file, and aborts the run.
if (
    sys.platform == 'win32'
    and "pytest" not in sys.modules
    and not os.environ.get("PYTEST_CURRENT_TEST")
):
    import io
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    if hasattr(sys.stderr, "buffer"):
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import aiosqlite
from . import admin_insights, check_folders, library_check_removal
from .database import (
    CheckRunningError,
    ReferenceSearchLimitReached,
    db,
    ensure_reference_uids,
    get_data_dir,
    get_logs_dir,
)
from .request_origin import RequestOriginMiddleware
from .websocket_manager import manager, presence
from .refchecker_wrapper import ProgressRefChecker
from .document_xml import DocumentXmlBudgetExceeded, UnsupportedCompression, unpacks_in_steps
from .docx_text import extract_docx_text
from .markup_text import extract_html_text, extract_rtf_text
from .odt_text import extract_odt_text
from .check_failures import DocumentTooLargeError, UnreadableFileError, classify_failure, without_key
from .debug_artifacts import ScanRun, git_commit  # scan log + opt-in REFCHECKER_DEBUG_DIR artifacts
from .pasted_text_title import (
    PASTED_TEXT_TITLE,
    apply_display_titles,
    derive_pasted_text_title,
    display_pasted_text_title,
    paste_dir,
)
from .reference_status import classify_verification_result, split_errors_and_warnings
from .reference_urls import build_authoritative_urls
from . import check_attachments
from . import check_sources
from .attachment_routes import attachment_router
from .folder_routes import folder_router
from .reference_result import (
    citation_verification_input,
    derive_corrected_reference,
    mark_reference_unverified,
    merge_fresh_verification,
    project_cited_evidence,
    project_verification_result,
    safe_correction_candidate,
)
from .reference_matching import find_reextracted_reference_index
from .user_verdict import apply_user_verdict, revert_user_verdict
from .retraction_screening import schedule_retraction_screening, screen_changed_doi
from refchecker.core.retraction import retraction_dois, retraction_report
from .reference_editing import (
    EDITABLE_REFERENCE_FIELDS,
    apply_manual_reference_edit,
    apply_reference_overrides,
    restore_extracted_reference_metadata,
)
from .models import CheckRequest, CheckHistoryItem
from .concurrency import (
    BATCH_MAX_CONCURRENT, DEFAULT_MAX_CONCURRENT, get_default_max_concurrent, get_limiter, in_batch, init_limiter,
    set_default_max_concurrent,
)
from .auth import (
    SITE_URL,
    is_multiuser_mode,
    reload_config as reload_auth_config,
    require_user,
    get_current_user,
    get_user_id_filter,
    get_available_providers,
    get_google_auth_url,
    get_github_auth_url,
    get_microsoft_auth_url,
    exchange_google_code,
    exchange_github_code,
    exchange_microsoft_code,
    create_access_token,
    decode_access_token,
    set_auth_cookie,
    clear_auth_cookie,
    UserInfo,
    _validate_oauth_state,
)
from .thumbnail import (
    generate_arxiv_thumbnail_async,
    generate_arxiv_preview_async,
    generate_pdf_thumbnail_async,
    generate_pdf_preview_async,
    generate_pdf_page_preview_async,
    get_pdf_page_count_async,
    get_pdf_storage_path,
    get_text_thumbnail_async,
    get_text_preview_async,
    get_thumbnail_cache_path,
    get_preview_cache_path,
    is_blank_text_thumbnail,
    has_current_text_card_font,
    is_probably_placeholder_thumbnail,
)
from .usage_tracking import (
    append_usage_event,
    build_issue_type_counts,
    extract_email_domain,
    get_usage_events,
    get_usage_log_path,
    get_request_metadata,
    get_usage_summary,
    infer_bibliography_source_kind,
    infer_paper_identity,
    infer_source_host,
    rotate_usage_log_if_oversized,
    utcnow_sqlite,
)
from refchecker.utils.url_utils import (
    validate_remote_fetch_url, extract_arxiv_id_from_url, is_local_path, paper_source_problem, remote_fetch_endpoint,
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

if sys.platform == 'win32' and not os.environ.get("PYTEST_CURRENT_TEST") and "pytest" not in sys.modules:
    # PYTEST_CURRENT_TEST alone is not enough: it is unset while pytest is
    # importing this module, and rebinding handlers onto pytest's capture
    # stream leaves them pointing at a temp file pytest later closes, which
    # crashes the whole run at teardown.
    loggers = [logging.getLogger()]
    loggers.extend(
        logger_obj
        for logger_obj in logging.Logger.manager.loggerDict.values()
        if isinstance(logger_obj, logging.Logger)
    )
    for configured_logger in loggers:
        for handler in configured_logger.handlers:
            if isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler):
                handler.setStream(sys.stderr)
logger = logging.getLogger(__name__)


def _form_default_value(value):
    if not isinstance(value, FieldInfo):
        return value
    default = value.default
    return None if str(default) == 'PydanticUndefined' else default

UPLOAD_CHUNK_SIZE = 1024 * 1024
MAX_UPLOAD_FILE_BYTES = int(os.environ.get("MAX_UPLOAD_FILE_BYTES", str(25 * 1024 * 1024)))
# Bulk-mode caps. Defaults raised in v0.7.42 after a user reported a
# 796-paper batch being truncated to 50. The new defaults cover that
# case with headroom: 1000 papers, 500 MB total post-extract, 250 MB
# zip archive. All three remain env-overridable so larger fleets can
# tune further without code changes.
MAX_BATCH_UPLOAD_TOTAL_BYTES = int(os.environ.get("MAX_BATCH_UPLOAD_TOTAL_BYTES", str(500 * 1024 * 1024)))
MAX_BATCH_ARCHIVE_BYTES = int(os.environ.get("MAX_BATCH_ARCHIVE_BYTES", str(250 * 1024 * 1024)))
MAX_BATCH_SIZE = int(os.environ.get("MAX_BATCH_SIZE", "1000"))
LLMConfigId = Union[int, str]
ENV_LLM_CONFIG_ID_PREFIX = "env:"


def get_uploads_dir() -> Path:
    """Return the base uploads directory, inside the persistent data dir."""
    d = get_data_dir() / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_attachments_dir() -> Path:
    """Reference files attached to checks; created with the first one."""
    return get_uploads_dir() / "attachments"


def _private_artifact_headers(extra_headers: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Prevent shared caches from storing authenticated user content."""
    headers = {
        "Cache-Control": "private, no-store, max-age=0",
        "Pragma": "no-cache",
        "Vary": "Cookie",
    }
    if extra_headers:
        headers.update(extra_headers)
    return headers


S2_BOOTSTRAP_MIN_FREE_GB = int(os.environ.get("REFCHECKER_S2_MIN_FREE_GB", "95"))
DEFAULT_DB_REFRESH_INTERVAL_HOURS = 24.0
# Semantic Scholar publishes weekly; a snapshot older than this means the
# refreshes are not landing, whatever the refresh logs say.
S2_SNAPSHOT_STALE_DAYS = 30.0


def _env_flag(name: str, default: bool = False) -> bool:
    """Read a boolean env var ('1/true/yes/on' vs '0/false/no/off')."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _db_refresh_interval_seconds() -> Optional[float]:
    """Interval between automatic local-DB refreshes; None disables the loop.

    Refreshes used to run once per process start only, so a deployment that
    stays up for weeks (the normal case on Render) never picked up new
    Semantic Scholar releases.
    """
    raw = os.environ.get("REFCHECKER_DB_REFRESH_INTERVAL_HOURS")
    try:
        hours = float(raw) if raw is not None and raw.strip() else DEFAULT_DB_REFRESH_INTERVAL_HOURS
    except ValueError:
        logger.warning("Invalid REFCHECKER_DB_REFRESH_INTERVAL_HOURS=%r; using default", raw)
        hours = DEFAULT_DB_REFRESH_INTERVAL_HOURS
    if hours <= 0:
        return None
    return hours * 3600.0


def _resolve_semantic_scholar_db_path(path_value: Optional[str]) -> Optional[Path]:
    """Resolve a configured local Semantic Scholar DB path to a concrete SQLite file."""
    if not path_value:
        return None

    resolved_path = Path(path_value).expanduser()
    if resolved_path.is_dir():
        for filename in DATABASE_FILE_ALIASES["s2"]:
            default_db = resolved_path / filename
            if default_db.is_file():
                return default_db
        return None

    return resolved_path


def _resolve_local_database_directory(path_value: Optional[str]) -> Optional[Path]:
    """Resolve a shared local database directory from a configured file or directory path."""
    if not path_value:
        return None

    resolved_path = Path(path_value).expanduser()
    if resolved_path.is_dir():
        return resolved_path
    if resolved_path.suffix.lower() == ".db" and resolved_path.parent.is_dir():
        return resolved_path.parent
    return None


def _validate_local_reference_database_file(db_path: Path) -> Dict[str, object]:
    """Validate a local reference database file and return summary metadata."""
    import sqlite3

    required = {
        "paperId",
        "title",
        "normalized_paper_title",
        "authors",
        "year",
        "externalIds_DOI",
        "externalIds_ArXiv",
    }

    try:
        with sqlite3.connect(str(db_path)) as conn:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(papers)").fetchall()}
            missing = required - cols
            if missing:
                raise HTTPException(status_code=400, detail=f"Database missing required columns: {', '.join(sorted(missing))}")

            indexes = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
            }
            row_count = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid database: {e}")

    warnings = []
    has_title_idx = any("title" in index_name.lower() for index_name in indexes)
    if not has_title_idx:
        warnings.append("No title index found — queries may be slow")

    return {
        "columns": cols,
        "row_count": row_count,
        "warnings": warnings,
    }


def _summarize_local_database_directory(directory_path: Path) -> Dict[str, object]:
    """Validate recognized local DB files in a directory and return a summary."""
    db_paths = resolve_database_paths(database_directory=str(directory_path))
    validated = {
        db_name: _validate_local_reference_database_file(Path(db_path))
        for db_name, db_path in db_paths.items()
    }
    return {
        "db_paths": db_paths,
        "validated": validated,
    }


def _read_semantic_scholar_db_snapshot(db_path: Optional[Path]) -> Optional[str]:
    """Read the stored Semantic Scholar snapshot release ID from local DB metadata."""
    if not db_path or not db_path.is_file():
        return None

    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT value FROM metadata WHERE key = 'last_release_id'"
            ).fetchone()
            return row[0] if row and row[0] else None
        finally:
            conn.close()
    except Exception as e:
        logger.warning(f"Failed to read Semantic Scholar snapshot metadata from {db_path}: {e}")
        return None


def _snapshot_age_days(snapshot: Optional[str]) -> Optional[float]:
    """Days since the S2 release the local DB last finished ingesting.

    Release ids are dates ("2026-08-05"), so this is the honest answer to
    "is the database actually being updated?" -- the file's mtime is not,
    since any failed refresh or schema touch bumps it.
    """
    if not snapshot:
        return None
    try:
        released = datetime.strptime(snapshot.strip(), "%Y-%m-%d").replace(
            tzinfo=timezone.utc
        )
    except (ValueError, AttributeError):
        return None
    return max(0.0, (datetime.now(timezone.utc) - released).total_seconds() / 86400.0)


async def _get_configured_semantic_scholar_db_path() -> Optional[Path]:
    """Return the configured local Semantic Scholar DB path, if any."""
    configured_path = (
        os.environ.get("REFCHECKER_DB_PATH")
        or os.environ.get("REFCHECKER_DATABASE_DIRECTORY")
        or await db.get_setting("db_path")
        or None
    )
    db_path = _resolve_semantic_scholar_db_path(configured_path)
    if not db_path:
        return None
    if not db_path.is_file():
        logger.warning(f"Skipping Semantic Scholar refresh because the configured DB was not found: {db_path}")
        return None
    return db_path


async def _get_configured_database_paths() -> Dict[str, str]:
    """Return configured local DB paths (S2 + optional DBs discovered from directory)."""
    configured_setting = os.environ.get("REFCHECKER_DB_PATH") or await db.get_setting("db_path") or None
    s2_path = await _get_configured_semantic_scholar_db_path()
    configured_s2 = str(s2_path) if s2_path else None
    database_directory = os.environ.get("REFCHECKER_DATABASE_DIRECTORY")
    if not database_directory:
        resolved_directory = _resolve_local_database_directory(configured_setting)
        database_directory = str(resolved_directory) if resolved_directory else None
    db_paths = resolve_database_paths(
        explicit_paths={
            "s2": configured_s2,
            "openalex": os.environ.get("REFCHECKER_OPENALEX_DB_PATH"),
            "crossref": os.environ.get("REFCHECKER_CROSSREF_DB_PATH"),
            "dblp": os.environ.get("REFCHECKER_DBLP_DB_PATH"),
            "acl": os.environ.get("REFCHECKER_ACL_DB_PATH"),
        },
        database_directory=database_directory,
    )
    filtered: Dict[str, str] = {}
    for name, path in db_paths.items():
        if os.path.isfile(path):
            filtered[name] = path
        else:
            logger.warning(
                "Configured local %s DB path was not found: %s",
                DATABASE_LABELS.get(name, name),
                path,
            )
    return filtered


async def _get_database_health_paths() -> Dict[str, str]:
    """Include explicitly configured missing files so their health remains visible."""
    paths = await _get_configured_database_paths()
    configured_s2 = os.environ.get("REFCHECKER_DB_PATH") or await db.get_setting("db_path")
    if configured_s2:
        candidate = _resolve_semantic_scholar_db_path(configured_s2)
        if candidate is not None:
            paths.setdefault("s2", str(candidate))
    for name, variable in (
        ("openalex", "REFCHECKER_OPENALEX_DB_PATH"),
        ("crossref", "REFCHECKER_CROSSREF_DB_PATH"),
        ("dblp", "REFCHECKER_DBLP_DB_PATH"),
        ("acl", "REFCHECKER_ACL_DB_PATH"),
    ):
        configured = os.environ.get(variable)
        if configured:
            paths.setdefault(name, str(Path(configured).expanduser()))
    return paths


async def _get_planned_s2_bootstrap_path() -> Optional[Path]:
    """Return where the S2 DB *should* live when it is configured but missing.

    ``_get_configured_database_paths()`` drops paths that don't exist yet, which
    means a deployment that declares ``REFCHECKER_DB_PATH`` on an empty disk
    (the Render blueprint does exactly this) never schedules the refresh that
    would create the DB — so every check silently falls back to the remote
    Semantic Scholar API forever. The CLI has no such gap: ``--update-databases``
    plans missing files via ``resolve_database_update_paths()``. This restores
    that parity for the server paths, for S2 only: the other databases are
    heavy opt-in builds driven from the admin UI.
    """
    if not _env_flag("REFCHECKER_DB_AUTO_BOOTSTRAP", default=True):
        return None

    configured = (
        os.environ.get("REFCHECKER_DB_PATH")
        or os.environ.get("REFCHECKER_DATABASE_DIRECTORY")
        or await db.get_setting("db_path")
        or None
    )
    if not configured:
        return None

    planned = resolve_database_update_paths(explicit_paths={"s2": configured}).get("s2")
    if not planned:
        candidate = Path(configured).expanduser()
        # A configured *file* path that doesn't exist yet is still the operator's
        # declared intent; resolve_database_update_paths() only plans directories.
        if candidate.suffix.lower() == ".db":
            planned = str(candidate)
    if not planned:
        return None

    planned_path = Path(planned).expanduser()
    if planned_path.is_file():
        return None
    return planned_path


def _has_room_for_s2_bootstrap(db_path: Path) -> bool:
    """Refuse to start a full S2 download that obviously cannot fit on disk.

    The finished database is ~90GB and the downloader ingests one compressed
    archive at a time, so the requirement is the database plus a few GB of
    working room -- not the database plus the whole compressed dataset, which
    is what an up-front download of every archive would have needed.
    """
    try:
        target_dir = db_path.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        free_gb = shutil.disk_usage(target_dir).free / 1e9
    except OSError as e:
        logger.warning("Could not check free disk space for %s: %s", db_path, e)
        return False
    if free_gb < S2_BOOTSTRAP_MIN_FREE_GB:
        logger.error(
            "Skipping Semantic Scholar bootstrap for %s: only %.1fGB free, need at least %dGB. "
            "Checks will fall back to the remote Semantic Scholar API (slower).",
            db_path, free_gb, S2_BOOTSTRAP_MIN_FREE_GB,
        )
        return False
    return True


async def _get_configured_cache_dir() -> Optional[str]:
    """Return the configured shared cache directory, if any."""
    configured_dir = os.environ.get('REFCHECKER_CACHE_DIR') or await db.get_setting("cache_dir")
    cache_dir = Path(configured_dir).expanduser() if configured_dir else get_data_dir() / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return str(cache_dir)


def _clear_cache_directory(cache_dir: Path, protected_paths: List[Path] = None, layout: Optional[Dict[str, Any]] = None) -> int:
    """Remove our own cache files, or those of the layout; protected and all other files stay."""
    if not cache_dir.is_dir():
        return 0

    protected = {path.resolve() for path in (protected_paths or [])}
    files, folders, _ = scan_cache_dir(str(cache_dir), layout)
    removed, failure = 0, None
    for path in files:
        if Path(path) in protected:
            continue
        try:
            os.unlink(path)
        except FileNotFoundError:
            continue
        except OSError as exc:  # One file in use must not keep the others.
            failure = exc
            continue
        removed += 1
    for folder in folders:
        try:
            os.rmdir(folder)
        except OSError:
            pass  # still holds other files
    if failure:
        raise failure
    return removed


async def _get_protected_cache_paths() -> List[Path]:
    """Databases and SQLite's files beside them stay, even in the cache folder under the name of a cache file."""
    databases = (db.db_path, *(await _get_configured_database_paths()).values())
    return [Path(f"{spelling}{ending}") for path in databases for spelling in (path, os.path.realpath(path))
            for ending in ("", "-wal", "-shm", "-journal")]


async def _run_semantic_scholar_refresh_subprocess(db_path: Path) -> None:
    """Refresh the configured local Semantic Scholar DB in a background subprocess."""
    await _run_database_refresh_subprocess('s2', db_path)


# Last refresh attempt per database, so operators can answer "is the local DB
# actually being maintained?" from the admin API instead of digging in logs.
_DB_REFRESH_STATE: Dict[str, Dict[str, object]] = {}

# Staging dirs renamed with this prefix are already condemned by a previous
# sweep and are deleted unconditionally on the next startup.
_ORPHAN_SWEEP_PREFIX = "orphan-sweep-"


def _record_refresh_result(db_name: str, status: str, detail: Optional[str]) -> None:
    state = _DB_REFRESH_STATE.setdefault(db_name, {})
    state["status"] = status
    state["finished_at"] = time.time()
    state["detail"] = detail
    state.setdefault("started_at", None)
    state.setdefault("db_path", None)


def _sweep_orphaned_refresh_tmpdirs() -> None:
    """Delete orphaned staging dirs left in DB directories by killed refreshes.

    The database builders stage downloads in tempfile.TemporaryDirectory(dir=
    db_parent); Python only removes those on graceful exit, so a build killed
    by a restart or crash strands a multi-GB tmp* dir on the data disk. Enough
    restarts fill the disk completely, which then breaks SQLite (disk I/O
    error) and takes the whole service down.

    Blocking: callers on the event loop must run this via asyncio.to_thread so
    a slow network disk cannot delay the server from accepting connections.
    """
    candidates = {get_data_dir(), get_data_dir() / "databases"}
    env_db_dir = os.environ.get("REFCHECKER_DATABASE_DIRECTORY")
    if env_db_dir:
        candidates.add(Path(env_db_dir))
    for root in candidates:
        try:
            entries = list(os.scandir(root))
        except OSError:
            continue
        for entry in entries:
            is_condemned = entry.name.startswith(_ORPHAN_SWEEP_PREFIX)
            if not is_condemned and not entry.name.startswith("tmp"):
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                # No refresh subprocess is running yet at startup, so a
                # staging dir here is orphaned; the age guard only protects
                # refreshes launched outside this process (e.g. the CLI).
                # Dirs already renamed by a previous sweep skip the guard:
                # a partial rmtree refreshes mtime, so an age check alone
                # would keep re-deferring them on a fast restart loop and
                # never reclaim the disk.
                target = Path(entry.path)
                if not is_condemned:
                    age = time.time() - entry.stat(follow_symlinks=False).st_mtime
                    if age < 1800:
                        continue
                    target = target.with_name(f"{_ORPHAN_SWEEP_PREFIX}{entry.name}")
                    os.rename(entry.path, target)
                # Deliberately no rglob size walk here: on a multi-GB staging
                # dir that walk costs more than the delete and delays startup.
                before = shutil.disk_usage(root).free
                shutil.rmtree(target, ignore_errors=True)
                reclaimed = max(0, shutil.disk_usage(root).free - before)
                logger.warning(
                    f"Removed orphaned refresh staging dir {target} "
                    f"({reclaimed / 1e9:.2f}GB reclaimed)"
                )
            except OSError as e:
                logger.warning(f"Could not remove staging dir {entry.path}: {e}")


async def _sweep_orphaned_refresh_tmpdirs_async() -> None:
    """Run the orphaned staging dir sweep off the event loop."""
    try:
        await asyncio.to_thread(_sweep_orphaned_refresh_tmpdirs)
    except Exception as e:
        logger.warning(f"Orphaned staging dir sweep failed: {e}")


def _collect_data_dir_entry_sizes(data_dir: Path) -> List[Tuple[int, str]]:
    """Size every top-level entry in the data dir (blocking; run in a thread)."""
    sizes: List[Tuple[int, str]] = []
    try:
        entries = list(os.scandir(data_dir))
    except OSError:
        return sizes
    for entry in entries:
        try:
            if entry.is_file(follow_symlinks=False):
                size = entry.stat(follow_symlinks=False).st_size
            elif entry.is_dir(follow_symlinks=False):
                size = sum(
                    f.stat(follow_symlinks=False).st_size
                    for f in Path(entry.path).rglob("*") if f.is_file()
                )
            else:
                continue
            sizes.append((size, entry.name))
        except OSError:
            continue
    return sizes


async def _run_database_refresh_subprocess(db_name: str, db_path: Path) -> Optional[str]:
    """Refresh a configured local database in a background subprocess when supported.

    Returns why the refresh failed, or None when it succeeded.
    """
    repo_root = Path(__file__).resolve().parent.parent
    script_path = repo_root / "scripts" / "update_local_database.py"
    if not script_path.is_file():
        logger.error(f"Local database refresh script not found: {script_path}")
        _record_refresh_result(db_name, "failed", "refresh script not found")
        return "refresh script not found"

    _DB_REFRESH_STATE[db_name] = {
        "status": "running",
        "started_at": time.time(),
        "finished_at": None,
        "detail": None,
        "db_path": str(db_path),
    }
    command = [
        sys.executable,
        str(script_path),
        "--database",
        db_name,
        "--db-path",
        str(db_path),
    ]
    openalex_since = os.environ.get('REFCHECKER_OPENALEX_SINCE')
    if db_name == 'openalex' and openalex_since:
        command.extend(['--openalex-since', openalex_since])
    openalex_min_year = os.environ.get('REFCHECKER_OPENALEX_MIN_YEAR')
    if db_name == 'openalex' and openalex_min_year:
        command.extend(['--openalex-min-year', openalex_min_year])

    if db_name == 'openalex' and os.name != 'nt':
        priority_prefix = []
        ionice_path = shutil.which('ionice')
        nice_path = shutil.which('nice')
        if ionice_path:
            priority_prefix.extend([ionice_path, '-c', '3'])
        if nice_path:
            priority_prefix.extend([nice_path, '-n', '10'])
        command = priority_prefix + command

    log_dir = get_logs_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"database-refresh-{db_name}.log"

    logger.info(
        "Launching background %s refresh for %s (log: %s)",
        DATABASE_LABELS.get(db_name, db_name),
        db_path,
        log_path,
    )
    # "wb", not "ab": these logs previously appended across runs forever and
    # reached gigabytes on disk-backed deployments; only the latest run's
    # output is needed for debugging.
    log_handle = log_path.open("wb", buffering=0)
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(repo_root),
        stdout=log_handle,
        stderr=asyncio.subprocess.STDOUT,
        env=os.environ.copy(),
    )
    try:
        return_code = await process.wait()
    except asyncio.CancelledError:
        if process.returncode is None:
            logger.info(
                "Terminating background %s refresh for %s",
                DATABASE_LABELS.get(db_name, db_name),
                db_path,
            )
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=10)
            except asyncio.TimeoutError:
                logger.warning(
                    "Killing unresponsive background %s refresh for %s",
                    DATABASE_LABELS.get(db_name, db_name),
                    db_path,
                )
                process.kill()
                await process.wait()
        _record_refresh_result(db_name, "cancelled", "refresh cancelled")
        raise
    finally:
        log_handle.close()
    if return_code == 0:
        logger.info(f"Background {DATABASE_LABELS.get(db_name, db_name)} refresh completed successfully for {db_path}")
        _record_refresh_result(db_name, "success", None)
        return None
    logger.error(f"Background {DATABASE_LABELS.get(db_name, db_name)} refresh failed for {db_path} with exit code {return_code}")
    _record_refresh_result(db_name, "failed", f"exit code {return_code}")
    return f"exit code {return_code}"


async def _schedule_semantic_scholar_refresh() -> Optional[asyncio.Task]:
    """Schedule a non-blocking local Semantic Scholar DB refresh when configured."""
    db_path = await _get_configured_semantic_scholar_db_path()
    if not db_path:
        return None

    task = asyncio.create_task(
        _run_semantic_scholar_refresh_subprocess(db_path),
        name="semantic-scholar-db-refresh",
    )
    logger.info(f"Scheduled background Semantic Scholar refresh for {db_path}")
    return task


async def _schedule_database_refreshes() -> Dict[str, asyncio.Task]:
    """Schedule non-blocking refreshes for all discovered local databases."""
    db_paths = await _get_configured_database_paths()

    # A configured-but-missing S2 DB is the operator asking for a local DB on a
    # blank disk. Without this the refresh is never scheduled, the DB is never
    # created, and every check silently uses the (much slower) remote S2 API.
    if "s2" not in db_paths:
        bootstrap_path = await _get_planned_s2_bootstrap_path()
        if bootstrap_path and _has_room_for_s2_bootstrap(bootstrap_path):
            logger.warning(
                "Local Semantic Scholar DB %s does not exist yet; starting a full bootstrap download. "
                "Checks use the remote Semantic Scholar API until it completes.",
                bootstrap_path,
            )
            db_paths = {**db_paths, "s2": str(bootstrap_path)}

    tasks: Dict[str, asyncio.Task] = {}

    if "s2" in db_paths and not os.environ.get("SEMANTIC_SCHOLAR_API_KEY"):
        # The datasets API answers 401 without a key, so every refresh below
        # will fail instantly and the snapshot will silently rot.
        logger.warning(
            "SEMANTIC_SCHOLAR_API_KEY is not set — the Semantic Scholar datasets "
            "API requires it, so the local S2 database at %s cannot be built or "
            "updated and will grow stale.",
            db_paths["s2"],
        )

    # Every refresh stages multi-GB downloads onto the same data disk, so running
    # them concurrently multiplies the peak free space required and makes them
    # compete for the same I/O. On a disk sized for the Semantic Scholar database
    # alone that is how the disk fills. Refreshes therefore take turns; the
    # dependency ordering below still decides who goes first.
    refresh_gate = asyncio.Lock()

    async def run_with_dependencies(
        db_name: str,
        db_path: str,
        dependency_names: Tuple[str, ...],
    ) -> None:
        for dependency_name in dependency_names:
            dependency_task = tasks.get(dependency_name)
            if dependency_task is None:
                continue
            try:
                await dependency_task
            except Exception as exc:
                logger.warning(
                    "Background refresh dependency %s failed before %s: %s",
                    dependency_name,
                    db_name,
                    exc,
                )
        async with refresh_gate:
            await _run_database_refresh_subprocess(db_name, Path(db_path))

    scheduled_names = set()
    for db_name in DATABASE_UPDATE_ORDER:
        db_path = db_paths.get(db_name)
        if not db_path:
            continue
        dependency_names = tuple(
            dependency_name
            for dependency_name in DATABASE_BUILD_DEPENDENCIES.get(db_name, ())
            if dependency_name in db_paths
        )
        task = asyncio.create_task(
            run_with_dependencies(db_name, db_path, dependency_names),
            name=f"db-refresh-{db_name}",
        )
        tasks[db_name] = task
        scheduled_names.add(db_name)
        if dependency_names:
            logger.info(
                "Scheduled background refresh for %s DB at %s after %s",
                DATABASE_LABELS.get(db_name, db_name),
                db_path,
                ", ".join(DATABASE_LABELS.get(name, name) for name in dependency_names),
            )
        else:
            logger.info(f"Scheduled background refresh for {DATABASE_LABELS.get(db_name, db_name)} DB at {db_path}")

    for db_name, db_path in sorted(db_paths.items()):
        if db_name in scheduled_names:
            continue
        task = asyncio.create_task(
            run_with_dependencies(db_name, db_path, ()),
            name=f"db-refresh-{db_name}",
        )
        tasks[db_name] = task
        logger.info(f"Scheduled background refresh for {DATABASE_LABELS.get(db_name, db_name)} DB at {db_path}")
    return tasks


async def _database_refresh_loop() -> None:
    """Refresh local databases at startup and then on a repeating interval.

    Previously refreshes ran exactly once per process start, so a server that
    stays up (the normal case for a hosted deployment) never picked up new
    Semantic Scholar releases — the local DB silently drifted months behind.
    """
    interval = _db_refresh_interval_seconds()
    while True:
        tasks = await _schedule_database_refreshes()
        if tasks:
            await asyncio.gather(*tasks.values(), return_exceptions=True)
        if interval is None:
            logger.info("Automatic local database refreshes are disabled; not rescheduling")
            return
        logger.info("Next local database refresh in %.1f hours", interval / 3600.0)
        await asyncio.sleep(interval)


def _ensure_allowed_web_llm_provider(provider_name: Optional[str]) -> None:
    """Reject web-only providers that are unsafe in multi-user deployments."""
    normalized = (provider_name or "").strip().lower()
    if is_multiuser_mode() and normalized in {"vllm", "lmstudio"}:
        raise HTTPException(
            status_code=403,
            detail=f"{provider_name} is only supported in single-user local deployments",
        )


def _normalize_llm_provider_name(provider_name: Optional[str]) -> str:
    normalized = (provider_name or "").strip().lower()
    return "google" if normalized == "gemini" else normalized


def _env_llm_config_for_provider(provider_name: str) -> Optional[Dict[str, Any]]:
    """Return non-secret metadata for a provider configured via server env vars."""
    from refchecker.config.settings import DEFAULT_EXTRACTION_MODELS, resolve_api_key, resolve_endpoint

    provider = _normalize_llm_provider_name(provider_name)
    if provider in {"vllm", "lmstudio"} or provider not in DEFAULT_EXTRACTION_MODELS:
        return None
    if not resolve_api_key(provider):
        return None

    endpoint = resolve_endpoint(provider)
    return {
        "id": f"{ENV_LLM_CONFIG_ID_PREFIX}{provider}",
        "name": f"{provider.title()} (server environment)",
        "provider": provider,
        "model": DEFAULT_EXTRACTION_MODELS[provider],
        "endpoint": endpoint,
        "is_default": False,
        "created_at": None,
        "has_key": True,
        "key_source": "environment",
        "is_environment": True,
        "env_key_available": True,
        "env_endpoint_available": bool(endpoint),
    }


def _all_env_llm_configs() -> Dict[str, Dict[str, Any]]:
    from refchecker.config.settings import DEFAULT_EXTRACTION_MODELS

    configs: Dict[str, Dict[str, Any]] = {}
    for provider in DEFAULT_EXTRACTION_MODELS:
        config = _env_llm_config_for_provider(provider)
        if config:
            configs[provider] = config
    return configs


def _merge_env_llm_configs(configs: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
    """Annotate DB configs with env-key availability and add missing env configs."""
    env_configs = _all_env_llm_configs()
    merged: list[Dict[str, Any]] = []
    seen_providers: set[str] = set()

    for config in configs:
        enriched = dict(config)
        provider = _normalize_llm_provider_name(enriched.get("provider"))
        if provider:
            seen_providers.add(provider)
        env_config = env_configs.get(provider)
        if env_config:
            enriched["env_key_available"] = True
            enriched["env_endpoint_available"] = env_config.get("env_endpoint_available", False)
            if not enriched.get("endpoint") and env_config.get("endpoint"):
                enriched["endpoint"] = env_config["endpoint"]
                enriched["endpoint_source"] = "environment"
            if not enriched.get("has_key"):
                enriched["has_key"] = True
                enriched["key_source"] = "environment"
            else:
                enriched.setdefault("key_source", "database")
        else:
            enriched.setdefault("env_key_available", False)
            if enriched.get("has_key"):
                enriched.setdefault("key_source", "database")
        merged.append(enriched)

    default_provider = _normalize_llm_provider_name(os.environ.get("REFCHECKER_LLM_PROVIDER"))
    has_default = any(config.get("is_default") for config in merged)
    for provider, env_config in env_configs.items():
        if provider in seen_providers:
            continue
        synthetic = dict(env_config)
        if not has_default and provider == default_provider:
            synthetic["is_default"] = True
            has_default = True
        merged.append(synthetic)

    return merged


def _is_env_llm_config_id(config_id: Optional[LLMConfigId]) -> bool:
    return isinstance(config_id, str) and config_id.startswith(ENV_LLM_CONFIG_ID_PREFIX)


def _env_llm_config_from_id(config_id: LLMConfigId) -> Optional[Dict[str, Any]]:
    if not _is_env_llm_config_id(config_id):
        return None
    provider = str(config_id)[len(ENV_LLM_CONFIG_ID_PREFIX):]
    return _env_llm_config_for_provider(provider)


async def _matching_llm_configs(provider: str, model: Optional[str], user_id: Optional[int]) -> list[Dict[str, Any]]:
    """The user's profiles for this provider and model: their default first, then the latest one."""
    return sorted(
        (
            config for config in await db.get_llm_configs(user_id=user_id)
            if _normalize_llm_provider_name(config.get('provider')) == _normalize_llm_provider_name(provider)
            and (config.get('model') or None) == (model or None)
        ),
        key=lambda config: (bool(config.get('is_default')), config['id']),
        reverse=True,
    )


async def _used_llm_config_id(
    user_id: Optional[int], llm_config_id: Optional[LLMConfigId], provider: Optional[str], model: Optional[str],
) -> Optional[LLMConfigId]:
    """The profile :func:`_resolve_llm_config_for_request` takes, to be stored with the check.

    ``env:<provider>`` stands for a run without a profile of the user: key and
    endpoint come from the server, provider and model are those of the check.
    """
    if llm_config_id and not _is_env_llm_config_id(llm_config_id):
        if await db.get_llm_config_by_id(int(llm_config_id), user_id=user_id):
            return llm_config_id
    elif not llm_config_id and provider and model:
        if matching := await _matching_llm_configs(provider, model, user_id):
            return matching[0]['id']
    return f"{ENV_LLM_CONFIG_ID_PREFIX}{provider}" if provider else None


def _refuse_server_key_for_user_endpoint(
    provider: Optional[str], model: Optional[str], endpoint: Optional[str], api_key: Optional[str],
) -> None:
    """In multi-user mode no key of the server may reach an endpoint that a user entered.

    Refuse instead of going on without a key: the provider classes then read
    the key from the server environment themselves.
    """
    from refchecker.config.settings import resolve_endpoint

    name = _normalize_llm_provider_name(provider)
    if api_key or not endpoint or not is_multiuser_mode() or name in {"vllm", "lmstudio"}:
        return
    if endpoint.rstrip('/') != (resolve_endpoint(name) or '').rstrip('/'):
        raise HTTPException(status_code=409, detail=(
            f'The LLM profile {" / ".join(filter(None, (provider, model)))} has its own endpoint and needs its own API key. '
            'Add the key to this profile in Settings.'
        ))


async def _resolve_llm_config_for_request(
    *,
    user_id: Optional[int],
    use_llm: bool,
    llm_config_id: Optional[LLMConfigId],
    llm_provider: Optional[str],
    llm_model: Optional[str],
    api_key: Optional[str],
) -> tuple[
    Optional[str],
    Optional[str],
    Optional[str],
    Optional[str],
    Optional[str],
    Optional[int],
    Optional[int],
    Optional[int],
]:
    """Resolve provider/model/key/endpoint and generation settings."""
    if not use_llm:
        return llm_provider, llm_model, api_key, None, None, None, None, None

    effective_api_key = api_key
    endpoint = None
    reasoning_effort = None
    max_tokens = None
    context_length = None
    timeout_seconds = None
    provider = llm_provider
    model = llm_model

    # Saved checks carry provider/model. Recover their matching saved settings
    # so re-extraction uses the configured endpoint and generation limits.
    if not llm_config_id and provider and model:
        matching_configs = await _matching_llm_configs(provider, model, user_id)
        if matching_configs:
            llm_config_id = matching_configs[0]['id']

    if llm_config_id:
        config = _env_llm_config_from_id(llm_config_id)
        if not config and not _is_env_llm_config_id(llm_config_id):
            config = await db.get_llm_config_by_id(int(llm_config_id), user_id=user_id)
        if config:
            if not effective_api_key:
                effective_api_key = config.get('api_key')
            endpoint = config.get('endpoint')
            reasoning_effort = config.get('reasoning_effort')
            max_tokens = config.get('max_tokens')
            context_length = config.get('context_length')
            timeout_seconds = config.get('timeout_seconds')
            provider = config.get('provider', provider)
            model = config.get('model') or model
            logger.info(f"Using LLM config {llm_config_id}: {provider}/{model}")
        else:
            logger.warning(f"LLM config {llm_config_id} not found")

    if not effective_api_key and provider:
        effective_api_key = await _reuse_provider_key_for_new_config(
            provider=provider,
            user_id=user_id,
        )

    _ensure_allowed_web_llm_provider(provider)
    _refuse_server_key_for_user_endpoint(provider, model, endpoint, effective_api_key)

    if provider:
        from refchecker.config.settings import resolve_api_key, resolve_endpoint

        if not effective_api_key:
            effective_api_key = resolve_api_key(provider)
        if not endpoint:
            endpoint = resolve_endpoint(provider)

    return (
        provider,
        model,
        effective_api_key,
        endpoint,
        reasoning_effort,
        max_tokens,
        context_length,
        timeout_seconds,
    )


async def _llm_settings_of_saved_check(
    check: Dict[str, Any],
    user_id: Optional[int],
    llm_config_id: Optional[LLMConfigId] = None,
    api_key: Optional[str] = None,
) -> tuple[Optional[LLMConfigId], tuple]:
    """The profile a check ran with and its settings from :func:`_resolve_llm_config_for_request`.

    Refuses with 409 when that profile is gone, names another model by now or
    lacks its key. Checks from before the profile was stored take the matching one.
    ``api_key`` is the browser's key for ``llm_config_id`` and serves no other profile.
    """
    provider, model = check.get('llm_provider'), check.get('llm_model')
    if not provider:
        return None, (None,) * 8

    def refuse(problem: str, remedy: str = 'Start a new check with the profile you want to use.') -> HTTPException:
        name = " / ".join(filter(None, (provider, model)))
        return HTTPException(status_code=409, detail=f'The LLM profile of this check ({name}) {problem} {remedy}')

    try:
        _ensure_allowed_web_llm_provider(provider)
    except HTTPException as exc:
        raise refuse(f'cannot be used: {exc.detail}.') from exc

    profile_id = check.get('llm_config_id')
    if _is_env_llm_config_id(profile_id):
        profile = {'id': profile_id}  # No profile of the user, see _used_llm_config_id.
    elif profile_id:
        profile = await db.get_llm_config_by_id(profile_id, user_id=user_id)
        if profile and (
            _normalize_llm_provider_name(profile['provider']) != _normalize_llm_provider_name(provider)
            or (profile.get('model') or model) != model
        ):
            raise refuse('now names a different provider or model.')
    else:
        matches = await _matching_llm_configs(provider, model, user_id)
        environment = _env_llm_config_for_provider(provider)
        if environment and model in (None, environment['model']):
            matches.append(environment)
        # Prefer the match the browser has a key for.
        profile = next((item for item in matches if str(item['id']) == str(llm_config_id)), next(iter(matches), None))
    if not profile:
        raise refuse('is no longer available.')

    # The check names the model: the default one of the server environment is another.
    provider, _, *settings = await _resolve_llm_config_for_request(
        user_id=user_id, use_llm=True, llm_config_id=profile['id'], llm_provider=provider, llm_model=model,
        api_key=api_key if str(profile['id']) == str(llm_config_id) else None,
    )
    if not settings[0] and _normalize_llm_provider_name(provider) not in {"vllm", "lmstudio"}:
        raise refuse('has no API key.', 'Add the key in Settings, or start a new check with another profile.')
    return profile['id'], (provider, model, *settings)


async def _reuse_provider_key_for_new_config(
    *,
    provider: str,
    user_id: Optional[int],
) -> Optional[str]:
    """Return an existing same-provider key for single-user config creation."""
    if is_multiuser_mode():
        return None

    configs = await db.get_llm_configs(user_id=user_id)
    for existing in configs:
        if existing.get('provider') == provider and existing.get('has_key'):
            config = await db.get_llm_config_by_id(existing['id'], user_id=user_id)
            if config and config.get('api_key'):
                return config['api_key']
    return None


def _is_invalid_model_error(error: Exception) -> bool:
    """Return True for provider errors that mean the requested model is invalid."""
    message = str(error)
    error_lower = message.lower()
    status_code = getattr(error, 'status_code', None)
    if status_code is None and getattr(error, 'response', None) is not None:
        status_code = getattr(error.response, 'status_code', None)

    mentions_model = 'model' in error_lower
    invalid_model_terms = (
        'not found',
        'does not exist',
        'invalid model',
        'model_not_found',
        'not_found_error',
        'unsupported model',
    )
    return mentions_model and (
        status_code in (400, 404)
        or any(term in error_lower for term in invalid_model_terms)
    )


async def _validate_llm_connection_or_raise(
    *,
    provider: str,
    model: Optional[str],
    api_key: Optional[str],
    endpoint: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    max_tokens: Optional[int] = None,
    context_length: Optional[int] = None,
    timeout_seconds: Optional[int] = None,
) -> None:
    """Validate an LLM provider/model/key combination before persisting it."""
    _ensure_allowed_web_llm_provider(provider)

    try:
        from refchecker.llm.base import create_llm_provider

        llm_config = {}
        if model:
            llm_config['model'] = model
        if api_key:
            llm_config['api_key'] = api_key
        if endpoint:
            llm_config['endpoint'] = endpoint
        if reasoning_effort:
            llm_config['reasoning_effort'] = reasoning_effort
        if max_tokens:
            llm_config['max_tokens'] = max_tokens
        if context_length:
            llm_config['context_length'] = context_length
        if timeout_seconds:
            llm_config['timeout_seconds'] = timeout_seconds

        llm_provider = create_llm_provider(provider, llm_config)
        if not llm_provider:
            raise HTTPException(status_code=400, detail=f"Failed to create {provider} provider")
        if hasattr(llm_provider, 'is_available') and not llm_provider.is_available():
            raise HTTPException(status_code=400, detail=f"Provider '{provider}' is not available")

        llm_provider._call_llm("Respond with only the word 'ok'.")
    except HTTPException:
        raise
    except Exception as exc:
        error_msg = str(exc)
        error_lower = error_msg.lower()
        shown = without_key(error_msg, api_key)
        logger.error("LLM validation failed: %s", shown)

        if _is_invalid_model_error(exc):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid model name. The model '{model}' was not found for provider '{provider}'.",
            )
        if "401" in error_msg or "unauthorized" in error_lower or ("invalid" in error_lower and "api" in error_lower and "key" in error_lower):
            raise HTTPException(status_code=400, detail="Invalid API key")
        if "429" in error_msg or "quota" in error_lower or "rate limit" in error_lower or "rate-limit" in error_lower or "rate_limit" in error_lower or "billing" in error_lower:
            return
        raise HTTPException(status_code=400, detail=f"Validation failed: {shown}")


def _require_admin(current_user: UserInfo) -> None:
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Admin required")


async def _run_upload_worker(worker, *args, cleanup_paths, produced_paths=None):
    """Keep a cancelled request's files alive until the blocking worker stops."""
    future = asyncio.get_running_loop().run_in_executor(None, worker, *args)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        def cleanup(finished):
            paths = list(cleanup_paths)
            try:
                result = finished.result()
            except (asyncio.CancelledError, Exception):
                pass  # The worker already cleans up its own partial extraction on failure.
            else:
                if produced_paths is not None:
                    paths.extend(produced_paths(result))
            for path in paths:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not clean up cancelled upload %s: %s", path.name, exc)

        future.add_done_callback(cleanup)
        raise


async def _save_upload_file(upload: UploadFile, dest_path: Path, max_bytes: int) -> int:
    """Persist an uploaded file with a hard byte cap enforced while streaming."""
    total_bytes = 0
    try:
        with open(dest_path, "wb") as out_file:
            while True:
                chunk = await upload.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Upload exceeds maximum size of {max_bytes // (1024 * 1024)} MB",
                    )
                out_file.write(chunk)
    except Exception:
        if dest_path.exists():
            dest_path.unlink()
        raise
    return total_bytes


def _maybe_convert_to_text(source_path: Path) -> Optional[Path]:
    """Convert office/markup formats to plain text so the existing PDF /
    BibTeX / LaTeX / TXT pipeline can handle them.

    Returns the path to a sibling .txt file when conversion succeeded,
    or None when the file is already a supported native format (no
    conversion needed) OR the format isn't recognised (let the pipeline
    fail with a clearer error downstream).
    """
    suffix = source_path.suffix.lower()
    if suffix not in {".docx", ".odt", ".rtf", ".md", ".markdown", ".html", ".htm"}:
        return None
    out = source_path.with_suffix(source_path.suffix + ".txt")
    try:
        text: Optional[str] = None
        if suffix == ".docx":
            text = extract_docx_text(source_path)
        elif suffix == ".rtf":
            text = extract_rtf_text(source_path.read_bytes())
        elif suffix in (".md", ".markdown"):
            text = source_path.read_text(encoding="utf-8", errors="ignore")
        elif suffix in (".html", ".htm"):
            text = extract_html_text(source_path.read_bytes())
        elif suffix == ".odt":
            text = extract_odt_text(source_path)

        if not text:
            return None
        out.write_text(text, encoding="utf-8")
        logger.info("Converted %s -> %s (%d chars)", source_path.name, out.name, len(text))
        return out
    except DocumentXmlBudgetExceeded:
        raise
    except Exception as e:
        logger.warning("Conversion failed for %s: %s", source_path.name, e)
        return None


_TEXT_CONVERTIBLE_SUFFIXES = check_sources.CONVERTIBLE_SUFFIXES
_DIRECT_TEXT_SUFFIXES = {".txt", ".tex", ".bib", ".bbl"}
# Single files accepted for checking (WebUI: SINGLE_UPLOAD_EXTENSIONS in utils/uploadFiles.js).
_SINGLE_UPLOAD_SUFFIXES = (
    '.pdf', '.txt', '.tex', '.latex', '.bib', '.bbl',
    '.docx', '.odt', '.rtf', '.md', '.markdown', '.html', '.htm',
)


def _resolve_readable_text_source_path(paper_source: str) -> Optional[str]:
    """Return a readable text path for a source file, converting when needed.

    Handles normal text-like files and recovery for legacy rows where
    ``paper_source`` points to a missing converted sibling like ``.docx.txt``
    while the original ``.docx`` file still exists.
    """
    if not paper_source:
        return None

    source_path = Path(paper_source)

    def _existing_file(path: Path) -> bool:
        return path.exists() and path.is_file()

    def _convert_if_needed(path: Path) -> Optional[str]:
        suffix = path.suffix.lower()
        if suffix in _DIRECT_TEXT_SUFFIXES:
            return str(path)
        if suffix in _TEXT_CONVERTIBLE_SUFFIXES:
            try:
                converted = _maybe_convert_to_text(path)
            except DocumentXmlBudgetExceeded as exc:
                logger.warning("Conversion refused for %s: %s", path.name, exc)
                return None
            if converted is not None and _existing_file(converted):
                return str(converted)
            # Markdown/HTML remain readable as plain text even without conversion.
            if suffix in {".md", ".markdown", ".html", ".htm"}:
                return str(path)
            return None
        return str(path)

    if _existing_file(source_path):
        if source_path.suffix.lower() == ".pdf":
            return None
        return _convert_if_needed(source_path)

    # Recovery path: missing converted sibling (e.g. `paper.docx.txt`) but
    # original source still exists next to it.
    if source_path.suffix.lower() == ".txt":
        original = source_path.with_suffix("")
        if _existing_file(original):
            return _convert_if_needed(original)

    return None


def _extract_zip_batch_files(
    zip_path: Path, uploads_dir: Path, batch_id: str, max_batch_size: int,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Extract supported files from a ZIP archive with strict file-count and byte caps.

    Returns the files to check and the empty members that were skipped, the
    same rule as for individually uploaded files.
    """
    import zipfile

    files_to_process: list[dict[str, str]] = []
    skipped_files: list[dict[str, str]] = []
    created_paths: list[Path] = []
    total_bytes = 0
    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            for member in zf.infolist():
                name = member.filename
                if member.is_dir() or name.startswith('__') or '/.' in name or '\\.' in name:
                    continue

                lower_name = name.lower()
                if not lower_name.endswith(_SINGLE_UPLOAD_SUFFIXES):
                    continue
                if len(files_to_process) + len(skipped_files) >= max_batch_size:
                    break
                filename = os.path.basename(name)
                if member.file_size == 0:
                    skipped_files.append({"filename": filename, "reason": "The file is empty."})
                    continue
                if not unpacks_in_steps(member):
                    raise HTTPException(status_code=400, detail=f"Archive entry '{filename}' is compressed in a way that is not supported")
                if member.file_size > MAX_UPLOAD_FILE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Archive entry '{os.path.basename(name)}' exceeds maximum size of {MAX_UPLOAD_FILE_BYTES // (1024 * 1024)} MB",
                    )

                total_bytes += member.file_size
                if total_bytes > MAX_BATCH_UPLOAD_TOTAL_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Extracted archive content exceeds maximum size of {MAX_BATCH_UPLOAD_TOTAL_BYTES // (1024 * 1024)} MB",
                    )

                dest_path = uploads_dir / f"{batch_id}_{len(files_to_process) + 1}_{filename}"
                extracted_bytes = 0
                try:
                    with zf.open(member, 'r') as src:
                        chunk = src.read(UPLOAD_CHUNK_SIZE)
                        if not chunk:
                            skipped_files.append({"filename": filename, "reason": "The file is empty."})
                            continue
                        with open(dest_path, 'wb') as dest:
                            while chunk:
                                extracted_bytes += len(chunk)
                                if extracted_bytes > MAX_UPLOAD_FILE_BYTES:
                                    raise HTTPException(
                                        status_code=413,
                                        detail=f"Archive entry '{filename}' exceeds maximum size of {MAX_UPLOAD_FILE_BYTES // (1024 * 1024)} MB",
                                    )
                                dest.write(chunk)
                                chunk = src.read(UPLOAD_CHUNK_SIZE)
                except Exception:
                    if dest_path.exists():
                        dest_path.unlink()
                    raise

                created_paths.append(dest_path)
                files_to_process.append({
                    'path': str(dest_path),
                    'filename': filename,
                })
    except Exception:
        for path in created_paths:
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
        raise

    return files_to_process, skipped_files


# Pydantic models for requests
class LLMConfigCreate(BaseModel):
    name: str
    provider: str
    model: Optional[str] = None
    api_key: Optional[str] = None
    endpoint: Optional[str] = None
    reasoning_effort: Optional[Literal["default", "none", "minimal", "low", "medium", "high", "xhigh"]] = None
    max_tokens: Optional[int] = Field(default=None, ge=128, le=262144)
    context_length: Optional[int] = Field(default=None, ge=1024, le=1048576)
    timeout_seconds: Optional[int] = Field(default=None, ge=10, le=604800)


class LLMConfigUpdate(BaseModel):
    name: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None
    endpoint: Optional[str] = None
    reasoning_effort: Optional[Literal["default", "none", "minimal", "low", "medium", "high", "xhigh"]] = None
    max_tokens: Optional[int] = Field(default=None, ge=128, le=262144)
    context_length: Optional[int] = Field(default=None, ge=1024, le=1048576)
    timeout_seconds: Optional[int] = Field(default=None, ge=10, le=604800)


class LLMConfigValidate(BaseModel):
    """Model for validating LLM config without requiring name"""
    provider: str
    model: Optional[str] = None
    api_key: Optional[str] = None
    endpoint: Optional[str] = None
    reasoning_effort: Optional[Literal["default", "none", "minimal", "low", "medium", "high", "xhigh"]] = None
    max_tokens: Optional[int] = Field(default=None, ge=128, le=262144)
    context_length: Optional[int] = Field(default=None, ge=1024, le=1048576)
    timeout_seconds: Optional[int] = Field(default=None, ge=10, le=604800)


class CheckLabelUpdate(BaseModel):
    custom_label: str


class BatchLabelUpdate(BaseModel):
    # Both optional so a caller can update only the label, only the team share,
    # or both. ``team_id`` of ``None`` is "leave unchanged"; pass 0 to unshare
    # (R26). ``batch_label`` of ``None`` leaves the label untouched.
    batch_label: Optional[str] = None
    team_id: Optional[int] = None


class BatchUrlsRequest(BaseModel):
    """Request model for batch URL submission.

    Carries the same per-check configuration as the single-check endpoint —
    the /api/check/batch handler reads all of these off the request, so they
    must be declared here (previously only urls/batch_label were, which made
    the handler raise AttributeError -> HTTP 500 on the first config read)."""
    urls: list[str]
    batch_label: Optional[str] = None
    llm_config_id: Optional[LLMConfigId] = None
    llm_provider: str = "anthropic"
    llm_model: Optional[str] = None
    use_llm: bool = True
    api_key: Optional[str] = None
    semantic_scholar_api_key: Optional[str] = None
    google_books_api_key: Optional[str] = None
    paperclip_api_key: Optional[str] = None
    springer_nature_api_key: Optional[str] = None


class SourceKeysRequest(BaseModel):
    """Keys of the reference databases, which only the browser holds in multi-user mode."""
    semantic_scholar_api_key: Optional[str] = None
    google_books_api_key: Optional[str] = None
    paperclip_api_key: Optional[str] = None
    springer_nature_api_key: Optional[str] = None


class RecheckRequest(SourceKeysRequest):
    """The keys for a new run of a saved check; ``api_key`` belongs to the profile ``llm_config_id``."""
    llm_config_id: Optional[LLMConfigId] = None
    api_key: Optional[str] = None


class DatabaseHealthRequest(BaseModel):
    """Use the same per-request provider credentials as a reference check."""
    force: bool = False
    semantic_scholar_api_key: Optional[str] = None
    google_books_api_key: Optional[str] = None
    paperclip_api_key: Optional[str] = None
    springer_nature_api_key: Optional[str] = None


class TeamCreate(BaseModel):
    """Request model for creating a team (issue #66)."""
    name: str


class CheckShareRequest(BaseModel):
    """Request model for sharing a single check with a team (R26).

    ``team_id`` of 0/None unshares the check (clears its team)."""
    team_id: Optional[int] = None


class TeamMemberAdd(BaseModel):
    """Request model for adding a member to a team by email or user id."""
    email: Optional[str] = None
    user_id: Optional[int] = None
    role: str = "member"
    llm_provider: str = "anthropic"
    llm_model: Optional[str] = None
    use_llm: bool = True
    api_key: Optional[str] = None
    semantic_scholar_api_key: Optional[str] = None
    paperclip_api_key: Optional[str] = None


# Create FastAPI app
db_degraded = False


async def _run_startup_tasks() -> None:
    """Initialize persistent services used by the API."""
    global db_degraded
    try:
        from refchecker.authenticated_browser import configure_authenticated_browser_dir
        configure_authenticated_browser_dir(get_data_dir() / "authenticated-browser")
    except Exception as e:
        logger.debug("Authenticated browser profile setup skipped: %s", e)
    # Deliberately not awaited: reclaiming a multi-GB staging dir on a slow
    # network disk must not delay the server from accepting connections, or
    # Render's health check fails and restarts the instance mid-sweep.
    asyncio.create_task(_sweep_orphaned_refresh_tmpdirs_async())
    try:
        await db.init_db()
        db_degraded = False
        await _delete_unused_attachments()
    except Exception as e:
        db_degraded = True
        # A crash here turns a degraded data disk (full, bad WAL sidecars)
        # into a total outage: Render kills the instance, and SSH/Shell need
        # a running instance, so the disk can't even be inspected. Stay up
        # in degraded mode instead — /api/health has no DB dependency.
        logger.error(f"Database initialization failed, continuing in degraded mode: {e}")
        try:
            data_dir = get_data_dir()
            usage = shutil.disk_usage(data_dir)
            logger.error(
                f"Disk usage for {data_dir}: "
                f"total={usage.total / 1e9:.1f}GB used={usage.used / 1e9:.1f}GB "
                f"free={usage.free / 1e9:.1f}GB"
            )
            # Walking every file under the data dir is slow enough to trip the
            # platform health check on its own, so keep it off the event loop.
            sizes = await asyncio.to_thread(_collect_data_dir_entry_sizes, data_dir)
            for size, name in sorted(sizes, reverse=True)[:15]:
                logger.error(f"  {size / 1e9:>8.2f}GB  {name}")
        except Exception as diag_err:
            logger.error(f"Could not read disk usage for diagnostics: {diag_err}")
    rotate_usage_log_if_oversized()
    logger.info(f"Usage telemetry log file: {get_usage_log_path()}")

    if is_multiuser_mode():
        try:
            if await db.has_setting("semantic_scholar_api_key"):
                await db.delete_setting("semantic_scholar_api_key")
                logger.info("Removed server-side Semantic Scholar API key in multi-user mode")
            if await db.has_setting("google_books_api_key"):
                await db.delete_setting("google_books_api_key")
                logger.info("Removed server-side Google Books API key in multi-user mode")
            if await db.has_setting("springer_nature_api_key"):
                await db.delete_setting("springer_nature_api_key")
                logger.info("Removed server-side Springer Nature API key in multi-user mode")
        except Exception as e:
            logger.warning(f"Failed to clear Semantic Scholar key in multi-user mode: {e}")

    try:
        concurrency_setting = await db.get_setting("max_concurrent_checks")
        if concurrency_setting and concurrency_setting.isdigit():
            max_concurrent = int(concurrency_setting)
        else:
            max_concurrent = None
            if concurrency_setting:
                logger.warning("Removing corrupt concurrency setting, using the defaults")
                await db.delete_setting("max_concurrent_checks")
        await init_limiter(max_concurrent)
        logger.info(f"Initialized concurrency limiter, chosen max={max_concurrent}")
    except Exception as e:
        logger.warning(f"Failed to load concurrency setting, using default: {e}")
        await init_limiter()

    # Reconcile orphaned in_progress checks left behind by a previous process
    # (a run_check task that died — or the server restarted — between the last
    # reference and the terminal 'completed' write, so the row stayed
    # 'in_progress' forever and a polling FE never unstuck). At startup nothing
    # is genuinely running yet, but pass the (empty) live map's ids anyway so
    # this path is identical to the on-demand one. Each row is finalized to a
    # status computed from its stored references (completed, or error if zero).
    try:
        active_ids = {meta.get("check_id") for meta in active_checks.values()
                      if meta.get("check_id") is not None}
        reconciled = await db.reconcile_stale_in_progress(active_check_ids=active_ids)
        if reconciled:
            logger.info(f"Reconciled {reconciled} orphaned in-progress checks on startup")
    except Exception as e:
        logger.error(f"Failed to reconcile stale checks: {e}")

    try:
        stored_delay = await db.get_setting("ss_rate_limit_delay")
        if stored_delay:
            from refchecker.utils.semantic_scholar_rate_limiter import SemanticScholarRateLimiter
            SemanticScholarRateLimiter.get_instance().set_delay(float(stored_delay))
            logger.info(f"Initialized Semantic Scholar rate limiter with delay={stored_delay}s")
    except Exception as e:
        logger.warning(f"Failed to load SS rate limit setting, using default: {e}")

    # Database availability observations are shared by every user and kept
    # for 24 hours, also across restarts.
    try:
        from refchecker.utils.provider_health import configure_persistence
        await asyncio.to_thread(configure_persistence, get_data_dir() / "provider_health.json")
    except Exception as e:
        logger.warning(f"Database availability observations will not survive a restart: {e}")
    logger.info("Database initialized")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _run_startup_tasks()

    # Hydrate stored API keys into the process env so optional checkers
    # (currently just Paperclip) auto-activate on the next check after
    # a sidecar restart, without forcing the user to re-paste keys.
    if not is_multiuser_mode():
        try:
            stored_paperclip = await db.get_setting("paperclip_api_key")
            if stored_paperclip and _mirror_provider_key_to_env("paperclip", stored_paperclip):
                logger.info("Paperclip API key restored from settings; secondary tier active")
        except Exception as e:
            logger.debug(f"Could not hydrate Paperclip key: {e}")
        try:
            # An address saved in the settings wins over the one in .env, so a
            # change made in the UI survives a restart.
            from . import contact_email as _contact_email
            _contact_email.apply(await db.get_setting("contact_email"))
            stored_open_library_delay = await db.get_setting("open_library_rate_limit_delay")
            if stored_open_library_delay:
                os.environ["REFCHECKER_OPEN_LIBRARY_RATE_LIMIT_DELAY"] = stored_open_library_delay
        except Exception as e:
            logger.debug(f"Could not hydrate Open Library settings: {e}")
        try:
            stored_google_books_key = await db.get_setting("google_books_api_key")
            if stored_google_books_key:
                _mirror_provider_key_to_env("google_books", stored_google_books_key)
            stored_google_books_delay = await db.get_setting("google_books_rate_limit_delay")
            if stored_google_books_delay:
                os.environ["REFCHECKER_GOOGLE_BOOKS_RATE_LIMIT_DELAY"] = stored_google_books_delay
            stored_google_books_magazines = await db.get_setting("google_books_include_magazines")
            if stored_google_books_magazines is not None:
                os.environ["REFCHECKER_GOOGLE_BOOKS_INCLUDE_MAGAZINES"] = stored_google_books_magazines
        except Exception as e:
            logger.debug(f"Could not hydrate Google Books settings: {e}")
        try:
            stored_dblp_delay = await db.get_setting("dblp_rate_limit_delay")
            if stored_dblp_delay:
                os.environ["REFCHECKER_DBLP_RATE_LIMIT_DELAY"] = stored_dblp_delay
        except Exception as e:
            logger.debug(f"Could not hydrate DBLP settings: {e}")
        try:
            stored_springer_key = await db.get_setting("springer_nature_api_key")
            if stored_springer_key:
                _mirror_provider_key_to_env("springer_nature", stored_springer_key)
        except Exception as e:
            logger.debug(f"Could not hydrate Springer Nature settings: {e}")

    # In multiuser mode, pre-start GROBID so users without LLM keys can extract refs
    if is_multiuser_mode():
        try:
            from refchecker.utils.grobid import ensure_grobid_running
            grobid_ok = await asyncio.to_thread(ensure_grobid_running)
            if grobid_ok:
                logger.info("GROBID is available for users without LLM keys")
            else:
                logger.warning("GROBID not available — users without LLM keys will not be able to extract PDF references")
        except Exception as e:
            logger.warning(f"Failed to start GROBID: {e}")

    if db_degraded:
        # The refreshes download multi-GB snapshots onto the same disk the
        # degraded DB lives on; running them now can consume the very space
        # an operator (or the startup sweep) just freed for recovery.
        logger.warning("Skipping background database refreshes: DB is degraded")
        refresh_loop_task = None
    else:
        refresh_loop_task = asyncio.create_task(
            _database_refresh_loop(), name="db-refresh-loop"
        )
    app.state.database_refresh_loop_task = refresh_loop_task
    try:
        yield
    finally:
        if refresh_loop_task is not None and not refresh_loop_task.done():
            refresh_loop_task.cancel()
            await asyncio.gather(refresh_loop_task, return_exceptions=True)
        try:
            from refchecker.authenticated_browser import get_authenticated_browser_manager
            await asyncio.to_thread(get_authenticated_browser_manager().close_all)
        except Exception as e:
            logger.debug("Authenticated browser shutdown skipped: %s", e)


app = FastAPI(title="SourceVerifier Web UI API", version=__version__, lifespan=lifespan)

# Static files directory for bundled frontend
STATIC_DIR = Path(__file__).parent / "static"

# Configure CORS — include SITE_URL origin plus standard dev origins
_SITE_URL = os.environ.get("SITE_URL", "")
_cors_origins = [
    "http://localhost:5173", "http://127.0.0.1:5173",
    "http://localhost:5174", "http://localhost:5175",
    "http://127.0.0.1:5174", "http://127.0.0.1:5175",
    "http://localhost:8000", "http://127.0.0.1:8000",
]
if _SITE_URL and _SITE_URL not in _cors_origins:
    _cors_origins.append(_SITE_URL)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["ETag"],
)

# Track active check sessions
active_checks = {}
# Background per-reference database searches use the same WebSocket transport,
# but a separate registry so their terminal events never mutate whole-check
# lifecycle state.
active_reference_searches: Dict[str, Dict[str, Any]] = {}
# A reference search rewrites the check's result set when it completes. Keep
# this strictly serial per user until result persistence is row-atomic.
# Verification updates still replace a check's result document, so run one
# operation per user at a time. Extra requests are persisted *queued* jobs,
# rather than browser requests that wait behind the worker and eventually hit
# a client timeout.
MAX_REFERENCE_SEARCHES_PER_USER = 1
MAX_REFERENCE_JOBS_PER_USER = int(os.environ.get("MAX_REFERENCE_JOBS_PER_USER", "20"))
MAX_REFERENCE_SEARCHES_GLOBAL = int(os.environ.get("MAX_REFERENCE_SEARCHES_GLOBAL", "3"))
# Optional operator safety ceiling; unset by default. Provider-level request
# timeouts/retries remain the protection against a stalled dependency.
REFERENCE_SEARCH_DEADLINE_SECONDS = (
    int(os.environ["REFERENCE_SEARCH_DEADLINE_SECONDS"])
    if os.environ.get("REFERENCE_SEARCH_DEADLINE_SECONDS") else None
)
_reference_search_lanes: Dict[int, asyncio.Semaphore] = {}
_reference_search_global_lane = asyncio.Semaphore(MAX_REFERENCE_SEARCHES_GLOBAL)

# Per-user concurrent check tracking
_user_active_checks: Dict[int, int] = {}
_user_active_checks_lock = asyncio.Lock()
MAX_CHECKS_PER_USER = int(os.environ.get("MAX_CHECKS_PER_USER", "3"))


async def _acquire_user_check_slot(user_id: int) -> bool:
    if user_id is None or user_id == 0:
        return True  # opt-out sentinel: single-user mode (None) or unauthenticated recheck (0)
    async with _user_active_checks_lock:
        current = _user_active_checks.get(user_id, 0)
        if current >= MAX_CHECKS_PER_USER:
            return False
        _user_active_checks[user_id] = current + 1
        return True


async def _release_user_check_slot(user_id: int) -> None:
    if user_id is None or user_id == 0:
        return  # opt-out sentinel: single-user mode (None) or unauthenticated recheck (0)
    async with _user_active_checks_lock:
        current = _user_active_checks.get(user_id, 0)
        _user_active_checks[user_id] = max(0, current - 1)


def _session_id_for_check(check_id: int) -> Optional[str]:
    """Helper to find the session_id for an in-progress check."""
    for session_id, meta in active_checks.items():
        if meta.get("check_id") == check_id:
            return session_id
    return None


async def _log_usage_event_safe(
    event_type: str,
    *,
    current_user: Optional[UserInfo] = None,
    user_id: Optional[int] = None,
    provider: Optional[str] = None,
    email_domain: Optional[str] = None,
    connection=None,
    check_id: Optional[int] = None,
    session_id: Optional[str] = None,
    batch_id: Optional[str] = None,
    source_type: Optional[str] = None,
    source_value: Optional[str] = None,
    paper_title: Optional[str] = None,
    paper_key: Optional[str] = None,
    source_host: Optional[str] = None,
    status_code: Optional[int] = None,
    reason_code: Optional[str] = None,
    payload: Optional[dict] = None,
) -> None:
    """Best-effort wrapper around the structured usage event logger."""
    if source_type == "text":
        paper_title = PASTED_TEXT_TITLE  # never log pasted content (B12)
    try:
        request_metadata = get_request_metadata(connection)
        identity = infer_paper_identity(source_value, paper_title=paper_title, source_type=source_type)
        resolved_user_id = user_id
        resolved_provider = provider
        resolved_email_domain = email_domain

        if current_user is not None:
            if resolved_user_id is None:
                resolved_user_id = get_user_id_filter(current_user)
            if resolved_provider is None:
                resolved_provider = current_user.provider
            if resolved_email_domain is None:
                resolved_email_domain = extract_email_domain(current_user.email)

        await append_usage_event({
            "event_type": event_type,
            "occurred_at": utcnow_sqlite(),
            "user_id": resolved_user_id,
            "check_id": check_id,
            "session_id": session_id,
            "batch_id": batch_id,
            "provider": resolved_provider,
            "source_type": source_type,
            "source_host": source_host or identity.get("source_host"),
            "paper_title": paper_title,
            "paper_identifier_type": identity.get("paper_identifier_type"),
            "paper_identifier_value": identity.get("paper_identifier_value"),
            "paper_key": paper_key or identity.get("paper_key"),
            "request_id": request_metadata.get("request_id"),
            "email_domain": resolved_email_domain,
            "client_ip_hash": request_metadata.get("client_ip_hash"),
            "user_agent_hash": request_metadata.get("user_agent_hash"),
            "status_code": status_code,
            "reason_code": reason_code,
            "payload": payload or {},
        })
    except Exception as exc:
        logger.warning("Failed to write usage event %s: %s", event_type, exc)


async def _get_owned_check_or_404(check_id: int, current_user: UserInfo) -> dict:
    """Return a check only if it belongs to the current user in multi-user mode."""
    user_id = get_user_id_filter(current_user)
    check = await db.get_check_by_id(check_id, user_id=user_id)
    if not check:
        raise HTTPException(status_code=404, detail="Check not found")
    return check


async def _get_accessible_check_or_404(check_id: int, current_user: UserInfo) -> dict:
    """Return a check if the requester owns it OR it is shared with a team the
    requester belongs to (R26) — the single-check counterpart of
    ``_get_accessible_batch_or_404``.

    Used by the *read* endpoints so a team member can open a check shared with
    them (e.g. from TeamMenu's "Shared checks" list) instead of getting a 404.
    Mutating endpoints stay owner-scoped via ``_get_owned_check_or_404`` /
    ``get_user_id_filter``. A non-owner non-member gets the same opaque 404 an
    unknown check returns. In single-user mode (``user_id`` None) there is no
    scoping, so this is equivalent to the owned variant."""
    user_id = get_user_id_filter(current_user)
    team_ids = await db.get_user_team_ids(current_user.id) if user_id is not None else []
    check = await db.get_check_by_id(check_id, user_id=user_id, team_ids=team_ids)
    if not check:
        raise HTTPException(status_code=404, detail="Check not found")
    return check


async def _get_owned_batch_or_404(batch_id: str, current_user: UserInfo) -> tuple[dict, list[dict]]:
    """Return a batch summary and checks only if they belong to the current user.

    Used by the *mutating* batch endpoints (cancel/delete) where only the owner
    may act. Read endpoints use ``_get_accessible_batch_or_404`` (R26)."""
    user_id = get_user_id_filter(current_user)
    summary = await db.get_batch_summary(batch_id, user_id=user_id)
    if not summary:
        raise HTTPException(status_code=404, detail="Batch not found")
    checks = await db.get_batch_checks(batch_id, user_id=user_id)
    return summary, checks


async def _get_accessible_batch_or_404(batch_id: str, current_user: UserInfo) -> tuple[dict, list[dict]]:
    """Return a batch summary and checks if the requester is the owner OR a
    member of the team the batch is shared with (R26).

    In single-user mode (``user_id`` is None) there is no scoping, so this is
    equivalent to the owned variant. A non-owner non-member gets 404 — the same
    opaque response an unknown batch returns, so sharing isn't enumerable."""
    user_id = get_user_id_filter(current_user)
    team_ids = await db.get_user_team_ids(current_user.id) if user_id is not None else []
    summary = await db.get_batch_summary_accessible(batch_id, user_id=user_id, team_ids=team_ids)
    if not summary:
        raise HTTPException(status_code=404, detail="Batch not found")
    checks = await db.get_batch_checks_accessible(batch_id, user_id=user_id, team_ids=team_ids)
    return summary, checks


@app.get("/")
async def root():
    """Serve frontend if available, otherwise return API health check"""
    # If static frontend is bundled, serve it
    index_path = STATIC_DIR / "index.html"
    if index_path.exists():
        return FileResponse(
            str(index_path),
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )
    # Otherwise return API health check
    return {"status": "ok", "message": "SourceVerifier Web UI API"}


@app.get("/api/health")
async def health():
    """Health check endpoint"""
    return {"status": "healthy"}


@app.get("/api/version")
async def version():
    """Return server/CLI version from refchecker package and the commit it runs from."""
    return {"version": __version__, "commit": await asyncio.to_thread(git_commit)}


@app.post("/api/databases/health")
async def database_health(
    data: DatabaseHealthRequest,
    response: Response,
    current_user: UserInfo = Depends(require_user),
):
    """Check real provider lookups from the server with the effective scan configuration."""
    from refchecker.utils.provider_health import (
        STORED_OBSERVATION_TTL_SECONDS,
        check_configured_providers,
    )

    configuration = {
        "semantic_scholar_api_key": await _resolve_semantic_scholar_api_key(data.semantic_scholar_api_key),
        "google_books_api_key": await _resolve_google_books_api_key(data.google_books_api_key),
        "paperclip_api_key": await _resolve_paperclip_api_key(data.paperclip_api_key),
        "springer_nature_api_key": await _resolve_springer_nature_api_key(data.springer_nature_api_key),
        "contact_email": os.environ.get("REFCHECKER_CONTACT_EMAIL") or None,
        "db_paths": await _get_database_health_paths(),
        # Springer Nature stores its request budget under the checker cache path.
        "cache_dir": await _get_configured_cache_dir(),
    }
    try:
        providers = await asyncio.to_thread(
            # Every user shares the stored observations for the same connection;
            # they are reused for 24 hours unless "Check again" forces a probe.
            check_configured_providers, configuration, force=data.force,
            max_age=STORED_OBSERVATION_TTL_SECONDS,
        )
    except Exception:
        logger.warning("Database availability check could not complete", exc_info=True)
        raise HTTPException(status_code=503, detail="Database availability could not be checked. Try again shortly.")
    observations = []
    for provider in providers:
        if provider.get("enabled") and provider.get("checked_at"):
            try:
                observed = datetime.fromisoformat(provider["checked_at"].replace("Z", "+00:00"))
                if observed.tzinfo is None:
                    observed = observed.replace(tzinfo=timezone.utc)
                observations.append(observed)
            except (TypeError, ValueError):
                pass
    checked_at = min(observations) if observations else datetime.now(timezone.utc)
    response.headers.update(_private_artifact_headers())
    return {
        "providers": providers,
        "checked_at": checked_at.isoformat(),
        "expires_at": (checked_at + timedelta(seconds=STORED_OBSERVATION_TTL_SECONDS)).isoformat(),
        "cache_ttl_seconds": STORED_OBSERVATION_TTL_SECONDS,
    }


# ---------------------------------------------------------------------------
# Auth endpoints
# ---------------------------------------------------------------------------

_EXCHANGE_FNS = {
    "google": (get_google_auth_url, exchange_google_code),
    "github": (get_github_auth_url, exchange_github_code),
    "microsoft": (get_microsoft_auth_url, exchange_microsoft_code),
}


@app.get("/api/auth/providers")
async def auth_providers():
    """Return which OAuth providers are configured."""
    return {"providers": get_available_providers(), "multiuser": is_multiuser_mode()}


def _auth_config_path() -> Path:
    return get_data_dir() / "auth_config.env"


def _read_auth_config_file() -> Dict[str, str]:
    cfg: Dict[str, str] = {}
    p = _auth_config_path()
    try:
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    cfg[k.strip()] = v.strip()
    except Exception as e:  # noqa: BLE001
        logger.debug("auth_config read failed: %s", e)
    return cfg


@app.get("/api/auth/config")
async def get_auth_config(current_user: UserInfo = Depends(require_user)):
    """In-app multi-user / OAuth config STATE (presence only — never the secret
    values). Powers Settings -> 'Enable accounts & Teams' so it can show what's
    configured and whether a restart is pending."""
    cfg = _read_auth_config_file()

    def has(k: str) -> bool:
        return bool(cfg.get(k) or os.environ.get(k))

    want_multiuser = cfg.get("REFCHECKER_MULTIUSER", "").lower() in ("1", "true", "yes")
    return {
        "multiuser_active": is_multiuser_mode(),          # this running process
        "multiuser_configured": want_multiuser,            # what's saved for next start
        # R27: set_auth_config hot-reloads, so the running process matches the
        # saved config — no restart needed when these already agree.
        "needs_restart": want_multiuser != is_multiuser_mode(),
        "providers": {
            "google": has("GOOGLE_CLIENT_ID") and has("GOOGLE_CLIENT_SECRET"),
            "github": has("GITHUB_CLIENT_ID") and has("GITHUB_CLIENT_SECRET"),
            "microsoft": has("MS_CLIENT_ID") and has("MS_CLIENT_SECRET"),
        },
    }


class _AuthConfigRequest(BaseModel):
    """Multi-user + OAuth credentials saved from Settings. Secrets omitted (None)
    are KEPT as-is so the UI never has to re-echo them."""
    multiuser: bool = False
    google_client_id: Optional[str] = None
    google_client_secret: Optional[str] = None
    github_client_id: Optional[str] = None
    github_client_secret: Optional[str] = None
    ms_client_id: Optional[str] = None
    ms_client_secret: Optional[str] = None


@app.put("/api/auth/config")
async def set_auth_config(payload: _AuthConfigRequest, current_user: UserInfo = Depends(require_user)):
    """Persist the multi-user + OAuth config to a private app-data file that the
    sidecar loads on its next start (server_entry.py). The desktop app then
    relaunches to apply. Real-data only: nothing is invented; omitted secrets are
    preserved. In multi-user mode this is restricted to admins."""
    if is_multiuser_mode() and not getattr(current_user, "is_admin", False):
        raise HTTPException(status_code=403, detail="Admin only in multi-user mode")

    existing = _read_auth_config_file()

    def setk(k: str, v):
        if v is not None and str(v).strip():
            existing[k] = str(v).strip()

    existing["REFCHECKER_MULTIUSER"] = "true" if payload.multiuser else "false"
    setk("GOOGLE_CLIENT_ID", payload.google_client_id)
    setk("GOOGLE_CLIENT_SECRET", payload.google_client_secret)
    setk("GITHUB_CLIENT_ID", payload.github_client_id)
    setk("GITHUB_CLIENT_SECRET", payload.github_client_secret)
    setk("MS_CLIENT_ID", payload.ms_client_id)
    setk("MS_CLIENT_SECRET", payload.ms_client_secret)

    has_provider = any([
        existing.get("GOOGLE_CLIENT_ID") and existing.get("GOOGLE_CLIENT_SECRET"),
        existing.get("GITHUB_CLIENT_ID") and existing.get("GITHUB_CLIENT_SECRET"),
        existing.get("MS_CLIENT_ID") and existing.get("MS_CLIENT_SECRET"),
    ])
    if payload.multiuser and not has_provider:
        raise HTTPException(status_code=400, detail="Enabling accounts needs at least one provider's client id + secret")

    lines = [
        "# SourceVerifier multi-user / OAuth config — written by Settings -> Enable accounts & Teams.",
        "# Loaded by the app's backend at startup. Delete this file to revert to single-user.",
        "",
    ] + [f"{k}={v}" for k, v in existing.items()]
    p = _auth_config_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            os.chmod(p, 0o600)  # restrict (best-effort)
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Could not save config: {e}")

    # R27: hot-reload the saved config into the running process so accounts /
    # providers take effect without a backend restart. /api/auth/providers and
    # the presence gate read live values, so they reflect the change at once.
    try:
        reload_auth_config(existing)
    except Exception as e:  # noqa: BLE001
        logger.warning("auth hot-reload failed (will apply on next restart): %s", e)

    return {
        "saved": True,
        "multiuser": payload.multiuser,
        "has_provider": bool(has_provider),
        "multiuser_active": is_multiuser_mode(),
        "providers": get_available_providers(),
        # No restart needed now — kept for FE back-compat; it can drop its
        # "please restart" banner since the change is already live.
        "restart_required": False,
    }


@app.get("/api/auth/login/{provider}")
async def auth_login(provider: str, request: Request):
    """Redirect to the OAuth authorization URL for the given provider."""
    entry = _EXCHANGE_FNS.get(provider)
    if not entry:
        await _log_usage_event_safe(
            "auth.login_failed",
            connection=request,
            provider=provider,
            status_code=404,
            reason_code="unknown_provider",
        )
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    url_fn, _ = entry
    await _log_usage_event_safe(
        "auth.login_started",
        connection=request,
        provider=provider,
        payload={"multiuser": is_multiuser_mode()},
    )
    return RedirectResponse(url=url_fn(request))


@app.get("/api/auth/callback/{provider}")
async def auth_callback(
    provider: str,
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    """Handle OAuth callback: exchange code, set cookie, redirect to SITE_URL."""
    site = SITE_URL or "/"
    entry = _EXCHANGE_FNS.get(provider)
    if not entry:
        await _log_usage_event_safe(
            "auth.login_failed",
            connection=request,
            provider=provider,
            status_code=404,
            reason_code="unknown_provider",
        )
        return RedirectResponse(url=f"{site}?auth_error=unknown_provider")

    if error or not code or not state:
        await _log_usage_event_safe(
            "auth.login_failed",
            connection=request,
            provider=provider,
            status_code=400,
            reason_code=error or "missing_code",
        )
        return RedirectResponse(url=f"{site}?auth_error={error or 'missing_code'}")
    if not _validate_oauth_state(state, provider):
        await _log_usage_event_safe(
            "auth.login_failed",
            connection=request,
            provider=provider,
            status_code=400,
            reason_code="invalid_state",
        )
        return RedirectResponse(url=f"{site}?auth_error=invalid_state")

    _, exchange_fn = entry
    user_data = await exchange_fn(code, request)
    if not user_data:
        await _log_usage_event_safe(
            "auth.login_failed",
            connection=request,
            provider=provider,
            status_code=502,
            reason_code="exchange_failed",
        )
        return RedirectResponse(url=f"{site}?auth_error=exchange_failed")

    user_id = await db.create_or_update_user(**user_data)
    await _log_usage_event_safe(
        "auth.login_succeeded",
        connection=request,
        user_id=user_id,
        provider=user_data.get("provider") or provider,
        email_domain=extract_email_domain(user_data.get("email")),
        status_code=200,
        payload={"is_admin": bool((await db.get_user_by_id(user_id) or {}).get("is_admin"))},
    )
    token = create_access_token(user_id, user_data.get("email"), user_data.get("name"))
    response = RedirectResponse(url=site)
    set_auth_cookie(response, token)
    return response


@app.get("/api/auth/me")
async def auth_me(current_user: UserInfo = Depends(require_user)):
    """Return the currently authenticated user."""
    return {
        "user": {
            "id": current_user.id,
            "email": current_user.email,
            "name": current_user.name,
            "avatar_url": current_user.avatar_url,
            "provider": current_user.provider,
            "is_admin": current_user.is_admin,
        }
    }


# ---------------------------------------------------------------------------
# Teams (issue #66): create a team, list my teams, add/list members.
# All require_user; mutations are owner-gated.
# ---------------------------------------------------------------------------

async def _get_team_for_member_or_404(team_id: int, current_user: UserInfo) -> dict:
    """Fetch a team the current user belongs to, or raise 404."""
    team = await db.get_team(team_id)
    if not team or not await db.is_team_member(team_id, current_user.id):
        raise HTTPException(status_code=404, detail="Team not found")
    return team


@app.post("/api/teams")
async def create_team(
    payload: TeamCreate,
    current_user: UserInfo = Depends(require_user),
):
    """Create a team owned by the current user (who is also added as a member)."""
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Team name is required")
    team = await db.create_team(name, current_user.id)
    await db.log_team_activity(
        team["id"], current_user.id, getattr(current_user, "email", None),
        "created_team", detail=name,
    )
    return {"team": team}


@app.get("/api/teams")
async def list_teams(current_user: UserInfo = Depends(require_user)):
    """List teams the current user owns or belongs to."""
    return {"teams": await db.get_teams_for_user(current_user.id)}


@app.get("/api/teams/{team_id}/members")
async def list_team_members(
    team_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """List members of a team the current user belongs to."""
    await _get_team_for_member_or_404(team_id, current_user)
    return {"members": await db.get_team_members(team_id)}


@app.get("/api/teams/{team_id}/activity")
async def list_team_activity(
    team_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """Team activity/audit log — who created the team, added or removed which
    member, and who left. Visible to any member of the team."""
    await _get_team_for_member_or_404(team_id, current_user)
    return {"activity": await db.get_team_activity(team_id, limit=100)}


@app.get("/api/teams/{team_id}/checks")
async def list_team_checks(
    team_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """List checks shared with a team. Visible to any member of the team (R26).

    Gated through ``_get_team_for_member_or_404`` so a non-member gets the same
    opaque 404 a non-existent team returns."""
    await _get_team_for_member_or_404(team_id, current_user)
    return {"checks": apply_display_titles(await db.get_team_checks(team_id))}


@app.post("/api/checks/{check_id}/share")
async def share_check_with_team(
    check_id: int,
    payload: CheckShareRequest,
    current_user: UserInfo = Depends(require_user),
):
    """Share (or unshare) a single check with a team (R26).

    Only the check's owner may share it, and only with a team they belong to.
    ``team_id`` of 0/None clears the share."""
    user_id = get_user_id_filter(current_user)
    # Owner-scoped fetch: a non-owner gets the same 404 an unknown check returns.
    check = await db.get_check_by_id(check_id, user_id=user_id)
    if not check:
        raise HTTPException(status_code=404, detail="Check not found")

    new_team_id: Optional[int] = payload.team_id if payload.team_id else None
    if new_team_id is not None:
        if user_id is None or not await db.is_team_member(new_team_id, current_user.id):
            raise HTTPException(status_code=403, detail="You are not a member of that team")

    await db.set_check_team(check_id, new_team_id)
    return {"shared": new_team_id is not None, "team_id": new_team_id, "check_id": check_id}


@app.post("/api/teams/{team_id}/members")
async def add_team_member(
    team_id: int,
    payload: TeamMemberAdd,
    current_user: UserInfo = Depends(require_user),
):
    """Add a member by email or user id. Only the team owner may add members."""
    team = await db.get_team(team_id)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    if team["owner_user_id"] != current_user.id:
        raise HTTPException(status_code=403, detail="Only the team owner can add members")

    target = None
    if payload.user_id is not None:
        target = await db.get_user_by_id(payload.user_id)
    elif payload.email:
        target = await db.get_user_by_email(payload.email)
    else:
        raise HTTPException(status_code=400, detail="Provide an email or user_id")

    if not target:
        raise HTTPException(status_code=404, detail="No user found for that email or id")

    role = (payload.role or "member").strip() or "member"
    added = await db.add_team_member(team_id, target["id"], role)
    if added:
        await db.log_team_activity(
            team_id, current_user.id, getattr(current_user, "email", None),
            "added_member", target_user_id=target["id"],
            target_email=target.get("email"), detail=role,
        )
    return {"added": added, "members": await db.get_team_members(team_id)}


@app.delete("/api/teams/{team_id}/members/{user_id}")
async def remove_team_member(
    team_id: int,
    user_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """Remove a member from a team. Only the team owner may remove members, and
    the owner cannot remove themselves this way (they must transfer or delete the
    team / use the leave endpoint, which also forbids it)."""
    team = await db.get_team(team_id)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    if team["owner_user_id"] != current_user.id:
        raise HTTPException(status_code=403, detail="Only the team owner can remove members")
    if user_id == team["owner_user_id"]:
        raise HTTPException(status_code=400, detail="The team owner cannot be removed")

    target = await db.get_user_by_id(user_id)
    removed = await db.remove_team_member(team_id, user_id)
    if not removed:
        raise HTTPException(status_code=404, detail="That user is not a member of this team")
    await db.log_team_activity(
        team_id, current_user.id, getattr(current_user, "email", None),
        "removed_member", target_user_id=user_id,
        target_email=(target or {}).get("email"),
    )
    return {"removed": True, "members": await db.get_team_members(team_id)}


@app.post("/api/teams/{team_id}/leave")
async def leave_team(
    team_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """Leave a team you belong to. The owner may not leave while other members
    remain (they would orphan the team); a sole-owner can leave to empty it."""
    team = await db.get_team(team_id)
    if not team or not await db.is_team_member(team_id, current_user.id):
        raise HTTPException(status_code=404, detail="Team not found")
    if team["owner_user_id"] == current_user.id and await db.count_team_members(team_id) > 1:
        raise HTTPException(
            status_code=400,
            detail="The owner cannot leave a team that still has other members",
        )

    removed = await db.remove_team_member(team_id, current_user.id)
    if removed:
        await db.log_team_activity(
            team_id, current_user.id, getattr(current_user, "email", None),
            "left_team", target_user_id=current_user.id,
            target_email=getattr(current_user, "email", None),
        )
    return {"left": removed}


@app.post("/api/auth/logout")
async def auth_logout(
    request: Request = None,
    current_user: UserInfo = Depends(require_user),
):
    """Clear the auth cookie and log out."""
    from fastapi.responses import JSONResponse
    await _log_usage_event_safe(
        "auth.logout",
        current_user=current_user,
        connection=request,
        status_code=200,
    )
    response = JSONResponse(content={"ok": True})
    clear_auth_cookie(response)
    return response


class _AuthenticatedSourceRequest(BaseModel):
    url: str


def _authenticated_browser_profile_for_user(current_user: UserInfo) -> str:
    """Return an isolated browser profile key or reject remote/multi-user use."""
    if is_multiuser_mode() or current_user.id != 0:
        raise HTTPException(
            status_code=403,
            detail="Authenticated browser sessions are available only in local single-user mode.",
        )
    return "local"


@app.get("/api/authenticated-sources/session")
async def authenticated_source_status(current_user: UserInfo = Depends(require_user)):
    profile_key = _authenticated_browser_profile_for_user(current_user)
    from refchecker.authenticated_browser import get_authenticated_browser_manager
    state = await asyncio.to_thread(get_authenticated_browser_manager().status, profile_key)
    requested = state.get("requested_url") or ""
    return {
        "active": bool(state.get("active")),
        "domain": (urlparse(requested).hostname or "").lower() if requested else None,
    }


@app.post("/api/authenticated-sources/session")
async def begin_authenticated_source_session(
    body: _AuthenticatedSourceRequest,
    current_user: UserInfo = Depends(require_user),
):
    """Open a visible local browser so the user can complete site login."""
    profile_key = _authenticated_browser_profile_for_user(current_user)
    try:
        safe_url = await asyncio.to_thread(validate_remote_fetch_url, body.url)
        from refchecker.authenticated_browser import get_authenticated_browser_manager
        await asyncio.to_thread(
            get_authenticated_browser_manager().open_login,
            profile_key,
            safe_url,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Could not open authenticated browser: %s", exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "active": True,
        "domain": (urlparse(safe_url).hostname or "").lower(),
        "message": "Complete sign-in in the browser window, then return to SourceVerifier.",
    }


@app.post("/api/authenticated-sources/session/complete")
async def complete_authenticated_source_session(
    body: _AuthenticatedSourceRequest,
    current_user: UserInfo = Depends(require_user),
):
    """Confirm that the original source now resolves beyond its login screen."""
    profile_key = _authenticated_browser_profile_for_user(current_user)
    try:
        safe_url = await asyncio.to_thread(validate_remote_fetch_url, body.url)
        from bs4 import BeautifulSoup
        from refchecker.authenticated_browser import get_authenticated_browser_manager
        from refchecker.checkers.webpage_checker import detect_authentication_interstitial
        page = await asyncio.to_thread(
            get_authenticated_browser_manager().fetch,
            profile_key,
            safe_url,
        )
        # Validate the post-login destination as well as the requested URL.
        await asyncio.to_thread(validate_remote_fetch_url, page.url)
        reason = detect_authentication_interstitial(
            BeautifulSoup(page.content, "html.parser"), page.url
        )
        if reason:
            raise HTTPException(
                status_code=409,
                detail="The source is still showing its sign-in page. Complete login and try again.",
            )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Authenticated browser access check failed: %s", exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "authenticated": True,
        "domain": (urlparse(safe_url).hostname or "").lower(),
    }


@app.delete("/api/authenticated-sources/session")
async def close_authenticated_source_session(current_user: UserInfo = Depends(require_user)):
    profile_key = _authenticated_browser_profile_for_user(current_user)
    from refchecker.authenticated_browser import get_authenticated_browser_manager
    closed = await asyncio.to_thread(get_authenticated_browser_manager().close, profile_key)
    return {"closed": closed}


@app.websocket("/api/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    """WebSocket endpoint for real-time updates"""
    # In single-user mode (no OAuth providers), skip auth check
    if get_available_providers():
        token = websocket.cookies.get("rc_auth")
        if not token:
            await _log_usage_event_safe(
                "auth.websocket_denied",
                connection=websocket,
                session_id=session_id,
                status_code=4001,
                reason_code="missing_token",
            )
            await websocket.close(code=4001, reason="Unauthorized")
            return
        token_data = decode_access_token(token)
        if not token_data:
            await _log_usage_event_safe(
                "auth.websocket_denied",
                connection=websocket,
                session_id=session_id,
                status_code=4001,
                reason_code="invalid_token",
            )
            await websocket.close(code=4001, reason="Invalid token")
            return
        active = active_checks.get(session_id) or active_reference_searches.get(session_id)
        if not active:
            # Session no longer exists (already completed/cancelled) — close
            # silently without logging a usage event to avoid log spam from
            # stale frontend reconnection attempts.
            await websocket.close(code=4003, reason="Session not found")
            return
        if active.get("user_id") != token_data.user_id:
            await _log_usage_event_safe(
                "auth.websocket_denied",
                connection=websocket,
                user_id=token_data.user_id,
                session_id=session_id,
                status_code=4001,
                reason_code="wrong_user",
            )
            await websocket.close(code=4001, reason="Unauthorized")
            return
    def scan_snapshot():
        active = active_checks.get(session_id)
        if not active or active["cancel_event"].is_set() or not active.get("scan_rows"):
            return None
        return {"check_id": active["check_id"], "references": list(active["scan_rows"].values())}

    await manager.connect(websocket, session_id, scan_snapshot=scan_snapshot)
    try:
        # Keep connection alive and handle incoming messages
        while True:
            data = await websocket.receive_text()
            # Echo back or handle commands if needed
            logger.debug(f"Received WebSocket message: {data}")
    except WebSocketDisconnect:
        manager.disconnect(websocket, session_id)
        logger.info(f"WebSocket disconnected: {session_id}")


async def _can_access_presence_room(room_id: str, user_id: int) -> bool:
    """Whether ``user_id`` may join a presence room (R26).

    ``batch-{id}`` rooms are gated on owner-or-team-member access to that batch.
    Any other room id keeps the prior authenticated-only behaviour (the caller
    has already validated the JWT)."""
    if not room_id.startswith("batch-"):
        return True
    batch_id = room_id[len("batch-"):]
    if not batch_id:
        return True
    try:
        team_ids = await db.get_user_team_ids(user_id)
        summary = await db.get_batch_summary_accessible(
            batch_id, user_id=user_id, team_ids=team_ids
        )
        return summary is not None
    except Exception as e:  # noqa: BLE001
        logger.warning("presence room access check failed for %s: %s", room_id, e)
        return False


def _keep_scan_result(accumulated_results: list, row: dict) -> None:
    """Add a result of the running scan to the rows it saves.

    A reference checked again before the scan completes (its source had not
    answered) replaces its earlier result in place.
    """
    for position, kept in enumerate(accumulated_results):
        if kept.get("ref_uid") == row["ref_uid"]:
            accumulated_results[position] = row
            return
    accumulated_results.append(row)


async def _broadcast_check_event_to_batch_room(check_id: int, event_type: str, data: dict) -> None:
    """Mirror a per-check realtime event (reference_result / summary_update) to
    the batch's presence room so every team member viewing it gets it live (R26).

    Best-effort + cheap: skips the DB lookup entirely when nobody is present in
    any batch room, and never raises into the check pipeline."""
    if event_type not in ("reference_result", "summary_update"):
        return
    try:
        info = await db.get_check_batch_team(check_id)
        if not info:
            return
        batch_id = info.get("batch_id")
        if not batch_id:
            return
        room_id = f"batch-{batch_id}"
        if not presence.has_room(room_id):
            return
        await presence.broadcast_to_room(room_id, event_type, {**data, "check_id": check_id})
    except Exception as e:  # noqa: BLE001
        logger.debug("batch-room broadcast failed for check %s: %s", check_id, e)


@app.websocket("/api/ws/presence/{room_id}")
async def presence_endpoint(websocket: WebSocket, room_id: str):
    """Realtime presence for a shared room (batch/check id) — issue #67.

    Authenticated users who open the same ``room_id`` see each other via
    presence_join / presence_leave / presence_state messages. Presence requires
    a real identity, so it only works when OAuth is configured (multi-user mode);
    in single-user mode there is no "team" to show, so we close the socket.
    """
    if not get_available_providers():
        await websocket.close(code=4003, reason="Presence requires multi-user mode")
        return

    token = websocket.cookies.get("rc_auth")
    if not token:
        await websocket.close(code=4001, reason="Unauthorized")
        return
    token_data = decode_access_token(token)
    if not token_data:
        await websocket.close(code=4001, reason="Invalid token")
        return

    # Gate batch rooms on accessible-batch membership (R26): a user may only
    # join a `batch-{id}` room if they own that batch or belong to the team it
    # is shared with. Non-batch rooms (e.g. a bare check id) keep the prior
    # authenticated-only behaviour.
    if not await _can_access_presence_room(room_id, token_data.user_id):
        await websocket.close(code=4003, reason="Not authorized for this room")
        return

    user = {
        "user_id": token_data.user_id,
        "name": token_data.name,
        "email": token_data.email,
    }
    await websocket.accept()
    await presence.join(websocket, room_id, user)
    try:
        # Keep the connection open; presence is driven by connect/disconnect.
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await presence.leave(websocket, room_id)


async def _validate_upload_folder(target_folder_id: Optional[int], user_id: Optional[int]) -> None:
    if target_folder_id is None:
        return
    # Also enforce the bound for direct callers of the route (outside FastAPI).
    if type(target_folder_id) is not int or not 1 <= target_folder_id <= check_folders.MAX_SQLITE_ID:
        raise HTTPException(422, "Invalid target folder ID")
    async with aiosqlite.connect(db.db_path) as connection:
        try:
            await check_folders.get_owned_folder(connection, user_id, target_folder_id)
        except check_folders.FolderNotFound as exc:
            raise HTTPException(404, "Folder not found") from exc


@app.post("/api/check")
async def start_check(
    source_type: str = Form(...),
    source_value: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    source_text: Optional[str] = Form(None),
    llm_config_id: Optional[LLMConfigId] = Form(None),
    llm_provider: str = Form("anthropic"),
    llm_model: Optional[str] = Form(None),
    use_llm: bool = Form(True),
    api_key: Optional[str] = Form(None),
    semantic_scholar_api_key: Optional[str] = Form(None),
    google_books_api_key: Optional[str] = Form(None),
    paperclip_api_key: Optional[str] = Form(None),
    springer_nature_api_key: Optional[str] = Form(None),
    current_user: UserInfo = Depends(require_user),
    http_request: Request = None,
    target_folder_id: Optional[int] = Form(None, gt=0, le=check_folders.MAX_SQLITE_ID),
    reference_files: Annotated[list[UploadFile], File()] = [],
    reference_skip: Annotated[Optional[str], Form()] = None,
):
    """
    Start a new reference check

    Args:
        source_type: 'url' or 'file'
        source_value: URL or ArXiv ID (for url type)
        file: Uploaded file (for file type)
        api_key: API key from client (sent per-request, never stored)
        semantic_scholar_api_key: SS API key from client, or stored key in single-user mode
        llm_config_id: ID of the LLM config to use (for provider/model/endpoint)
        llm_provider: LLM provider to use
        llm_model: Specific model to use
        use_llm: Whether to use LLM for extraction
        reference_files: Sources that the document cites, single files or ZIP archives.
            They are stored with the check; the scan does not use them.
        reference_skip: Entries of these archives to leave out, see check_attachments.parse_skip

    Returns:
        Session ID for tracking progress via WebSocket
    """
    slot_acquired = False
    received = None
    try:
        try:
            skip = check_attachments.parse_skip(reference_skip)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        source_value = _form_default_value(source_value)
        file = _form_default_value(file)
        user_id = get_user_id_filter(current_user)
        target_folder_id = _form_default_value(target_folder_id)
        # A file is read only from this upload: a path named in the request would
        # let the caller read any file of the server through the check.
        if source_type not in ("url", "file", "text"):
            raise HTTPException(status_code=400, detail="Unsupported source type")
        if target_folder_id is not None and (source_type != "file" or not file):
            raise HTTPException(422, "A target folder requires a file upload")
        if source_type == "file" and not file:
            raise HTTPException(status_code=400, detail="No file uploaded")
        await _validate_upload_folder(target_folder_id, user_id)
        source_text = _form_default_value(source_text)
        llm_config_id = _form_default_value(llm_config_id)
        llm_provider = _form_default_value(llm_provider)
        llm_model = _form_default_value(llm_model)
        use_llm = _form_default_value(use_llm)
        api_key = _form_default_value(api_key)
        paperclip_api_key = await _resolve_paperclip_api_key(
            _form_default_value(paperclip_api_key)
        )
        semantic_scholar_api_key = await _resolve_semantic_scholar_api_key(
            _form_default_value(semantic_scholar_api_key)
        )
        google_books_api_key = _form_default_value(google_books_api_key)
        springer_nature_api_key = _form_default_value(springer_nature_api_key)

        # Generate session ID
        session_id = str(uuid.uuid4())
        check_started_at = utcnow_sqlite()

        # API keys from form (browser storage) take precedence over stored keys.
        logger.info(f"API key from form: {'present' if api_key else 'MISSING'}, use_llm={use_llm}, provider={llm_provider}")
        (
            llm_provider,
            llm_model,
            effective_api_key,
            endpoint,
            llm_reasoning_effort,
            llm_max_tokens,
            llm_context_length,
            llm_timeout_seconds,
        ) = await _resolve_llm_config_for_request(
            user_id=user_id,
            use_llm=use_llm,
            llm_config_id=llm_config_id,
            llm_provider=llm_provider,
            llm_model=llm_model,
            api_key=api_key,
        )
        logger.info(
            "Effective extraction LLM resolved: %s/%s key=%s; SS=%s",
            llm_provider,
            llm_model,
            'present' if effective_api_key else 'MISSING',
            'present' if semantic_scholar_api_key else 'MISSING',
        )

        # Handle file upload or pasted text
        paper_source = source_value
        paper_title = "Processing..."  # Placeholder title until we parse the paper
        original_filename = None  # Only set for file uploads
        input_bytes = None
        if source_type == "file" and file:
            # Save uploaded file to user-isolated uploads directory
            uploads_dir = get_uploads_dir() / str(user_id)
            uploads_dir.mkdir(parents=True, exist_ok=True)
            # Use check-specific naming to avoid conflicts
            safe_filename = file.filename.replace("/", "_").replace("\\", "_")
            file_path = uploads_dir / f"{session_id}_{safe_filename}"
            input_bytes = await _save_upload_file(file, file_path, MAX_UPLOAD_FILE_BYTES)
            if input_bytes == 0:
                # Nothing to extract: refuse instead of reporting "no references".
                file_path.unlink(missing_ok=True)
                raise HTTPException(status_code=422, detail="The file is empty.")
            paper_source = str(file_path)
            paper_title = file.filename
            original_filename = file.filename  # Store original filename

            # Office/markup formats: convert to plain text in-place so the
            # downstream pipeline (which only knows pdf / tex / bib / txt)
            # sees something it can parse. The original upload stays on
            # disk under its real name for history; processing reads the
            # generated .txt alongside it.
            if file_path.suffix.lower() in _TEXT_CONVERTIBLE_SUFFIXES:
                try:
                    converted = await _run_upload_worker(
                        _maybe_convert_to_text, file_path,
                        cleanup_paths=(file_path, file_path.with_suffix(file_path.suffix + ".txt")),
                    )
                except DocumentXmlBudgetExceeded as exc:
                    file_path.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail=str(exc)) from exc
                if converted is not None:
                    paper_source = str(converted)
        elif source_type == "text":
            if not source_text:
                raise HTTPException(status_code=400, detail="No text provided")
            # Normalize line endings - remove all \r to prevent double carriage returns
            # Browser may send \r\n, and Windows file writing can add extra \r
            normalized_text = source_text.replace('\r\n', '\n').replace('\r', '\n')
            # Save pasted text to a file for later retrieval and thumbnail generation
            text_dir = paste_dir()
            text_dir.mkdir(parents=True, exist_ok=True)
            text_file_path = text_dir / f"pasted_{session_id}.txt"
            with open(text_file_path, "w", encoding="utf-8", newline='\n') as f:
                f.write(normalized_text)
            paper_source = str(text_file_path)
            paper_title = derive_pasted_text_title(normalized_text)
            input_bytes = len(normalized_text.encode("utf-8"))
        elif source_type == "url":
            raw_source = (source_value or "").strip()
            parsed_source = urlparse(raw_source)
            scheme = (parsed_source.scheme or "").lower()
            if scheme in ("http", "https"):
                # Genuine remote URL — enforce SSRF protections before the
                # core fetches it.
                try:
                    validate_remote_fetch_url(raw_source)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            elif is_local_path(raw_source) or scheme and extract_arxiv_id_from_url(raw_source) is None:
                # A non-empty, non-HTTP(S) URL scheme that isn't a recognized
                # arXiv identifier. urlparse reads "arXiv:2303.18223" as
                # scheme="arxiv", so bare/prefixed arXiv IDs must be allowed
                # through to the core resolver (which the CLI/bulk paths also
                # accept). Genuine unsupported schemes (file:, ftp:, gopher:, …)
                # are still refused to preserve SSRF/LFI protection.
                raise HTTPException(status_code=400, detail="Only HTTP(S) URLs are supported")
            paper_title = source_value
            input_bytes = len((source_value or "").encode("utf-8"))

        if not paper_source:
            raise HTTPException(status_code=400, detail="No source provided")

        source_identity = infer_paper_identity(
            source_value if source_type == "url" else None,
            paper_title=PASTED_TEXT_TITLE if source_type == "text" else paper_title,
            source_type=source_type,
        )

        if reference_files:
            received = await check_attachments.receive(reference_files, skip, get_attachments_dir(), check_attachments.MAX_FILES or math.inf)

        # Rate limiting: enforce per-user concurrent check limit
        if not await _acquire_user_check_slot(user_id):
            await _log_usage_event_safe(
                "check.rate_limited",
                current_user=current_user,
                connection=http_request,
                session_id=session_id,
                source_type=source_type,
                source_value=source_value if source_type == "url" else None,
                source_host=source_identity.get("source_host"),
                status_code=429,
                reason_code="max_concurrent_checks_reached",
                payload={
                    "max_checks_per_user": MAX_CHECKS_PER_USER,
                    "use_llm": use_llm,
                },
            )
            raise HTTPException(
                status_code=429,
                detail=f"Maximum concurrent checks ({MAX_CHECKS_PER_USER}) reached"
            )
        slot_acquired = True

        # Create history entry immediately (in_progress status)
        check_id = await db.create_pending_check(
            paper_title=paper_title,
            paper_source=paper_source,
            source_type=source_type,
            llm_provider=llm_provider if use_llm else None,
            llm_model=llm_model if use_llm else None,
            llm_config_id=await _used_llm_config_id(user_id, llm_config_id, llm_provider, llm_model) if use_llm else None,
            original_filename=original_filename,
            user_id=user_id,
            started_at=check_started_at,
            input_bytes=input_bytes,
            source_host=source_identity.get("source_host"),
            paper_identifier_type=source_identity.get("paper_identifier_type"),
            paper_identifier_value=source_identity.get("paper_identifier_value"),
            paper_key=source_identity.get("paper_key"),
            batch_size=1,
            pending_folder_id=target_folder_id,
        )
        logger.info(f"Created pending check with ID {check_id}")
        attached = await _attach_to_new_check(check_id, received) if received else None

        await _log_usage_event_safe(
            "check.started",
            current_user=current_user,
            connection=http_request,
            check_id=check_id,
            session_id=session_id,
            source_type=source_type,
            source_value=source_value if source_type == "url" else None,
            paper_title=paper_title,
            source_host=source_identity.get("source_host"),
            paper_key=source_identity.get("paper_key"),
            status_code=202,
            payload={
                "use_llm": use_llm,
                "llm_provider": llm_provider if use_llm else None,
                "llm_model": llm_model if use_llm else None,
                "input_bytes": input_bytes,
                "semantic_scholar_key_present": bool(semantic_scholar_api_key),
                "paperclip_key_present": bool(paperclip_api_key),
                "original_filename_ext": Path(original_filename).suffix.lower() if original_filename else None,
            },
        )

        # Start check in background
        cancel_event = asyncio.Event()
        task = asyncio.create_task(
            run_check(
                session_id, check_id, paper_source, source_type,
                llm_provider, llm_model, effective_api_key, endpoint,
                use_llm, cancel_event, user_id,
                semantic_scholar_api_key=semantic_scholar_api_key,
                google_books_api_key=google_books_api_key,
                reasoning_effort=llm_reasoning_effort,
                max_tokens=llm_max_tokens,
                context_length=llm_context_length,
                timeout_seconds=llm_timeout_seconds,
                paperclip_api_key=paperclip_api_key,
                springer_nature_api_key=springer_nature_api_key,
                folder_upload=target_folder_id is not None,
            )
        )
        slot_acquired = False  # ownership transferred to run_check's finally block
        active_checks[session_id] = {"task": task, "cancel_event": cancel_event, "check_id": check_id, "user_id": user_id}
        if target_folder_id is not None:
            active_checks[session_id]["folder_upload"] = True

        return {
            "session_id": session_id,
            "check_id": check_id,
            "message": "Check started",
            "source": paper_source,
            **({"attachments": attached} if attached else {}),
        }

    except HTTPException:
        if slot_acquired:
            await _release_user_check_slot(user_id)
        raise
    except Exception as e:
        if slot_acquired:
            await _release_user_check_slot(user_id)
        logger.error(f"Error starting check: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if received:
            received.discard()


async def _attach_to_new_check(check_id: int, received: check_attachments.Received) -> dict:
    """The check starts in any case; files that could not be stored are reported."""
    try:
        return await check_attachments.attach(db.db_path, check_id, received)
    except Exception as exc:
        logger.error("Could not store the reference files of check %s: %s", check_id, exc, exc_info=True)
        for staged in received.staged:
            received.refuse(staged.filename, "The file could not be stored. Add it again in the check.", staged.archive)
        return {"added": 0, "rejected": received.rejected}


async def _copy_attachments(from_check: int, to_check: int) -> None:
    try:
        await check_attachments.copy(db.db_path, from_check, to_check)
    except Exception as exc:
        logger.error("Could not take the reference files of check %s over: %s", from_check, exc, exc_info=True)


async def _delete_unused_attachments() -> None:
    try:
        await check_attachments.remove_unused_files(db.db_path, get_attachments_dir())
    except Exception as exc:
        logger.warning("Could not delete unused reference files: %s", exc)


# A re-check takes over the file of its original, which must not be deleted in between.
# A lock works in one event loop only, and an app can be started again in another.
_source_files_locks: Dict[asyncio.AbstractEventLoop, asyncio.Lock] = {}


def _with_source_files(handler):
    @functools.wraps(handler)
    async def locked(*args, **kwargs):
        loop = asyncio.get_running_loop()
        if loop not in _source_files_locks:
            for closed in [other for other in _source_files_locks if other.is_closed()]:
                del _source_files_locks[closed]
            _source_files_locks[loop] = asyncio.Lock()
        lock = _source_files_locks[loop]
        await lock.acquire()
        # A cancelled request cannot stop a thread that already works on the files.
        task = loop.create_task(handler(*args, **kwargs))
        task.add_done_callback(lambda _: lock.release())
        return await asyncio.shield(task)
    return locked


@_with_source_files
async def _convert_document(check_id: int, source: str) -> Optional[str]:
    if not await db.get_check_by_id(check_id):
        return None  # It was deleted, and so was its document.
    try:
        converted = await asyncio.to_thread(_maybe_convert_to_text, Path(source))
    except DocumentXmlBudgetExceeded as exc:
        raise (UnreadableFileError if isinstance(exc, UnsupportedCompression) else DocumentTooLargeError)(str(exc)) from exc
    return str(converted) if converted else None


@_with_source_files
async def _keep_paper_text(check_id: int, path: str, text: str) -> None:
    if await db.get_check_by_id(check_id):  # Else it was deleted while its text was extracted.
        await asyncio.to_thread(_write_cached_paper_text, path, text)


async def _delete_check_files(deleted: List[Dict[str, Any]]) -> None:
    """The checks are gone in any case; a file that could not be deleted stays."""
    try:
        cache_dir, protected = Path(await _get_configured_cache_dir()), await _get_protected_cache_paths()
        # Another profile can share a cache elsewhere, and its checks have the same numbers.
        own_cache = cache_dir.resolve().is_relative_to(get_data_dir().resolve())
        made_from_them, used = await check_sources.delete_unused(db.db_path, deleted, protected, own_cache)
        if made_from_them:  # An empty layout would mean the whole cache.
            await asyncio.to_thread(_clear_cache_directory, cache_dir, [*protected, *used], made_from_them)
    except Exception as exc:  # Its text would name the file.
        logger.warning("Could not delete all files of deleted checks: %s", type(exc).__name__)


async def run_check(
    session_id: str,
    check_id: int,
    paper_source: str,
    source_type: str,
    llm_provider: str,
    llm_model: Optional[str],
    api_key: Optional[str],
    endpoint: Optional[str],
    use_llm: bool,
    cancel_event: asyncio.Event,
    user_id: int = 0,
    semantic_scholar_api_key: Optional[str] = None,
    google_books_api_key: Optional[str] = None,
    paperclip_api_key: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    max_tokens: Optional[int] = None,
    context_length: Optional[int] = None,
    timeout_seconds: Optional[int] = None,
    springer_nature_api_key: Optional[str] = None,
    *, folder_upload: bool = False,
):
    """
    Run reference check in background and emit progress updates

    Args:
        session_id: Unique session ID
        check_id: Database ID for this check
        paper_source: Paper URL, ArXiv ID, or file path
        source_type: 'url' or 'file'
        llm_provider: LLM provider
        llm_model: Specific model
        api_key: API key for the LLM provider
        use_llm: Whether to use LLM
        semantic_scholar_api_key: Semantic Scholar API key from browser storage or the single-user database
    """
    provider = email_domain = None
    start_monotonic = time.perf_counter()
    # Preserve the scan's backend output (and, with REFCHECKER_DEBUG_DIR, the
    # document, UI report and metadata) beyond terminal scrollback.
    scan_run = ScanRun.start(check_id, paper_source, source_type)
    run_status = "error"
    cache_dir = None
    error_event = None
    active_scan = active_checks.get(session_id, {})
    in_batch.set(bool(active_scan.get("batch_id")))
    extraction_ms = None  # until the reference list was read; the rest of duration_ms is checking
    try:
        active_scan["started"] = True
        if cancel_event.is_set():
            raise asyncio.CancelledError
        user_row = await db.get_user_by_id(user_id) if user_id else None
        if user_row:
            provider = user_row.get("provider")
            email_domain = extract_email_domain(user_row.get("email"))
        if cancel_event.is_set():
            raise asyncio.CancelledError
        semantic_scholar_api_key = await _resolve_semantic_scholar_api_key(semantic_scholar_api_key)
        google_books_api_key = await _resolve_google_books_api_key(google_books_api_key)
        paperclip_api_key = await _resolve_paperclip_api_key(paperclip_api_key)
        springer_nature_api_key = await _resolve_springer_nature_api_key(springer_nature_api_key)
        # Resolve local checker database paths from environment/settings
        db_paths = await _get_configured_database_paths()
        db_path = db_paths.get("s2")
        health_db_paths = await _get_database_health_paths()

        # Resolve cache directory from environment or settings
        cache_dir = await _get_configured_cache_dir()
        extraction_mode = (
            await db.get_setting("extraction_mode")
            or os.environ.get("REFCHECKER_EXTRACTION_MODE")
            or "cascade"
        )

        # Wait for WebSocket to connect (give client time to establish connection)
        logger.info(f"Waiting for WebSocket connection for session {session_id}...")
        for _ in range(30):  # Wait up to 3 seconds
            if folder_upload and cancel_event.is_set():
                raise asyncio.CancelledError
            if session_id in manager.active_connections:
                logger.info(f"WebSocket connected for session {session_id}")
                break
            await asyncio.sleep(0.1)
        else:
            logger.warning(f"WebSocket not connected after 3s for session {session_id}, proceeding anyway")

        # Track accumulated results for incremental saving
        accumulated_results = []
        scan_rows = {}  # Live UI projection; unfinished rows are stored separately on cancellation.
        active_scan.update(scan_rows=scan_rows, accumulated_results=accumulated_results)
        progress_lock = active_scan.setdefault("progress_lock", asyncio.Lock())
        last_save_count = 0  # Track when we last saved to reduce lock contention
        completion_event = None

        # Create progress callback that also saves to DB
        async def progress_callback(event_type: str, data: dict):
            nonlocal last_save_count, completion_event, error_event, extraction_ms
            if cancel_event.is_set():
                if event_type == "reference_database_progress":
                    return
                raise asyncio.CancelledError
            if event_type == "completed":
                completion_event = {**data, "check_id": check_id}
                return
            if event_type == "error":
                if error_event is None:
                    error_event = {**data, "message": without_key(str(data.get("message", "")), api_key), "check_id": check_id}
                return  # run_check emits after persisting the terminal status.
            if event_type == "reference_database_progress" and session_id not in manager.active_connections:
                return  # Live-only: do not displace legacy result/terminal replay frames.
            if event_type in {"started", "extracting"} and data.get("message"):
                active_scan["status_message"] = data["message"]  # Restored on reload (QA B30).
            if event_type == "provider_health":
                try:
                    await db.update_check_provider_health(check_id, data.get("providers") or [])
                except Exception:
                    logger.warning("Could not save database availability for check %s", check_id, exc_info=True)
            if event_type == "references_extracted" and data.get("incomplete_extraction"):
                try:  # now, so that a cancelled check keeps it; the final results carry it again
                    await db.update_check_incomplete_extraction(check_id, data["incomplete_extraction"])
                except Exception:
                    logger.warning("Could not save the lost LLM blocks of check %s", check_id, exc_info=True)
            if event_type in {"references_extracted", "checking_reference", "reference_result"}:
                async with progress_lock:
                    if cancel_event.is_set():
                        raise asyncio.CancelledError
                    uid = data.get("ref_uid")
                    if event_type == "references_extracted":
                        extraction_ms = int((time.perf_counter() - start_monotonic) * 1000)
                        scan_rows.update((row["ref_uid"], {**row, "status": "pending"})
                                         for row in data.get("references", []) if row.get("ref_uid"))
                    elif event_type == "checking_reference" and uid in scan_rows:
                        scan_rows[uid] = {**scan_rows[uid], "status": "checking"}
                    elif event_type == "reference_result":
                        # Normal scans already assigned durable UIDs in document order.
                        if not uid:
                            data = ensure_reference_uids([*accumulated_results, data])[-1]
                        _keep_scan_result(accumulated_results, data)
                        scan_rows[data["ref_uid"]] = data

            # Always include check_id so the frontend can reliably route messages
            data_with_id = {**data, "check_id": check_id}
            await manager.send_message(session_id, event_type, data_with_id)

            # R26: also fan live per-ref / summary updates out to the batch's
            # presence room so team members collaborating on the same batch see
            # them, not just the owner's session. No-op unless someone's present.
            await _broadcast_check_event_to_batch_room(check_id, event_type, data)

            # Save progress to DB every 3 references to reduce lock contention
            if event_type == "summary_update":
                current_count = len(accumulated_results)
                # Save every 3 references, or on first result
                if current_count - last_save_count >= 3 or (current_count == 1 and last_save_count == 0):
                    try:
                        await db.update_check_progress(
                            check_id=check_id,
                            total_refs=data.get("total_refs", 0),
                            errors_count=data.get("errors_count", 0),
                            warnings_count=data.get("warnings_count", 0),
                            suggestions_count=data.get("suggestions_count", 0),
                            unverified_count=data.get("unverified_count", 0),
                            refs_with_errors=data.get("refs_with_errors", 0),
                            refs_with_warnings_only=data.get("refs_with_warnings_only", 0),
                            refs_with_suggestions_only=data.get("refs_with_suggestions_only", 0),
                            refs_verified=data.get("refs_verified", 0),
                            results=accumulated_results
                        )
                        last_save_count = current_count
                    except Exception as e:
                        logger.warning(f"Failed to save progress: {e}")

        # Create title update callback
        async def title_update_callback(check_id: int, paper_title: str):
            await db.update_check_title(check_id, paper_title)
            logger.info(f"Updated paper title for check {check_id}: {paper_title}")

        # Serialize writing and registering the file with deletion. A DELETE
        # must not cancel the save between those two steps and miss the file.
        @_with_source_files
        async def bibliography_source_callback(check_id: int, content: str, arxiv_id: str):
            try:
                if not await db.get_check_by_id(check_id):
                    return  # Deleted before this scan could be stopped.
                # Save the bibliography content to a file
                bib_dir = get_uploads_dir() / "bibliography"
                bib_dir.mkdir(parents=True, exist_ok=True)
                bib_path = bib_dir / f"{check_id}_{arxiv_id}_bibliography.txt"
                with open(bib_path, "w", encoding="utf-8") as f:
                    f.write(content)
                # Update the database with the path
                await db.update_check_bibliography_source(check_id, str(bib_path))
                logger.info(f"Saved bibliography source for check {check_id}: {bib_path}")
            except Exception as e:
                logger.warning(f"Failed to save bibliography source: {e}")

        # Create checker with progress callback
        checker = ProgressRefChecker(
            llm_provider=llm_provider,
            llm_model=llm_model,
            api_key=api_key,
            endpoint=endpoint,
            reasoning_effort=reasoning_effort,
            max_tokens=max_tokens,
            context_length=context_length,
            timeout_seconds=timeout_seconds,
            use_llm=use_llm,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
            check_id=check_id,
            title_update_callback=title_update_callback,
            bibliography_source_callback=bibliography_source_callback,
            semantic_scholar_api_key=semantic_scholar_api_key,
            google_books_api_key=google_books_api_key,
            db_path=db_path,
            db_paths=db_paths,
            health_db_paths=health_db_paths,
            cache_dir=cache_dir,
            paperclip_api_key=paperclip_api_key,
            springer_nature_api_key=springer_nature_api_key,
            extraction_mode=extraction_mode,
        )

        scan_run.set_config(
            llm_provider=llm_provider,
            llm_model=llm_model,
            llm_endpoint=_redact_debug_url(endpoint),
            llm_temperature=getattr(getattr(checker, "llm", None), "temperature", None),
            use_llm=use_llm,
            reasoning_effort=reasoning_effort,
            max_tokens=max_tokens,
            context_length=context_length,
            timeout_seconds=timeout_seconds,
            extraction_mode=extraction_mode,
            cache_enabled=bool(cache_dir),
            local_databases=sorted(name for name, path in (db_paths or {}).items() if path),
            api_keys_present={
                "llm": bool(api_key),
                "semantic_scholar": bool(semantic_scholar_api_key),
                "google_books": bool(google_books_api_key),
                "paperclip": bool(paperclip_api_key),
                "springer_nature": bool(springer_nature_api_key),
            },
        )

        # Run the check
        active_scan["discard_database_progress"] = getattr(checker, "discard_database_progress", None)
        if source_type == "file" and Path(paper_source).suffix.lower() in _TEXT_CONVERTIBLE_SUFFIXES:
            # A batch stores its documents as uploaded, a single upload is already converted.
            paper_source = await _convert_document(check_id, paper_source) or paper_source
        result = await checker.check_paper(paper_source, source_type)
        if folder_upload and cancel_event.is_set():
            raise asyncio.CancelledError
        if "provider_health" in result:
            try:
                await db.update_check_provider_health(check_id, result["provider_health"])
            except Exception:
                logger.warning("Could not save final database availability for check %s", check_id, exc_info=True)

        # For file uploads, don't overwrite the original filename with "Unknown Paper"
        # The correct title was already set in the database when the check was created
        result_title = result["paper_title"]
        if source_type == "file" and result_title == "Unknown Paper":
            result_title = None  # Don't update title
        elif source_type == "text":
            result_title = None  # derived title was stored at creation (B12)
        
        # Update the existing check entry with results
        completed_at = utcnow_sqlite()
        duration_ms = int((time.perf_counter() - start_monotonic) * 1000)
        issue_type_counts = build_issue_type_counts(result["references"])
        paper_identity = infer_paper_identity(
            result.get("paper_source") or paper_source,
            paper_title=PASTED_TEXT_TITLE if source_type == "text" else result.get("paper_title"),
            source_type=source_type,
        )
        cache_hit = result.get("extraction_method") == "cache"
        bibliography_source_kind = (
            result.get("bibliography_source_kind")
            or infer_bibliography_source_kind(result.get("extraction_method"))
        )
        active_scan["terminalizing"] = True
        results_saved = await db.update_check_results(
            check_id=check_id,
            paper_title=result_title,
            total_refs=result["summary"]["total_refs"],
            errors_count=result["summary"]["errors_count"],
            warnings_count=result["summary"]["warnings_count"],
            suggestions_count=result["summary"].get("suggestions_count", 0),
            unverified_count=result["summary"]["unverified_count"],
            refs_with_errors=result["summary"].get("refs_with_errors", 0),
            refs_with_warnings_only=result["summary"].get("refs_with_warnings_only", 0),
            refs_with_suggestions_only=result["summary"].get("refs_with_suggestions_only", 0),
            refs_verified=result["summary"].get("refs_verified", 0),
            results=result["references"],
            citation_order=result.get("citation_order"),
            incomplete_extraction=result.get("incomplete_extraction"),
            status='completed',
            extraction_method=result.get("extraction_method"),
            completed_at=completed_at,
            duration_ms=duration_ms,
            paper_identifier_type=paper_identity.get("paper_identifier_type"),
            paper_identifier_value=paper_identity.get("paper_identifier_value"),
            paper_key=paper_identity.get("paper_key"),
            issue_type_counts=issue_type_counts,
            cache_hit=cache_hit,
            bibliography_source_kind=bibliography_source_kind,
            complete_folder_upload=folder_upload,
        )
        if not results_saved:
            # Cancellation or orphan reconciliation may have won the terminal write.
            terminal = await db.get_check_by_id(check_id)
            run_status = terminal["status"] if terminal else "cancelled"
            if run_status == "cancelled":
                raise asyncio.CancelledError
            return
        run_status = "completed"
        if completion_event is not None:
            await manager.send_message(session_id, "completed", completion_event)

        if retraction_dois(result["references"]):
            schedule_retraction_screening(db, check_id)

        await _log_usage_event_safe(
            "check.completed",
            user_id=user_id,
            provider=provider,
            email_domain=email_domain,
            check_id=check_id,
            session_id=session_id,
            source_type=source_type,
            source_value=paper_source if source_type == "url" else None,
            paper_title=result.get("paper_title"),
            paper_key=paper_identity.get("paper_key"),
            source_host=paper_identity.get("source_host"),
            status_code=200,
            payload={
                "duration_ms": duration_ms,
                "extraction_ms": extraction_ms,
                "max_concurrent_checks": get_default_max_concurrent(),
                "total_refs": result["summary"]["total_refs"],
                "errors_count": result["summary"]["errors_count"],
                "warnings_count": result["summary"]["warnings_count"],
                "suggestions_count": result["summary"].get("suggestions_count", 0),
                "unverified_count": result["summary"]["unverified_count"],
                "refs_with_errors": result["summary"].get("refs_with_errors", 0),
                "refs_with_warnings_only": result["summary"].get("refs_with_warnings_only", 0),
                "refs_verified": result["summary"].get("refs_verified", 0),
                "extraction_method": result.get("extraction_method"),
                "bibliography_source_kind": bibliography_source_kind,
                "cache_hit": cache_hit,
                "issue_type_counts": issue_type_counts,
            },
        )

        # Generate thumbnail for file uploads
        if source_type == "file":
            try:
                # Generate and cache thumbnail
                if paper_source.lower().endswith('.pdf'):
                    thumbnail_path = await generate_pdf_thumbnail_async(
                        paper_source,
                        source_identifier=paper_source,
                        cache_dir=cache_dir,
                    )
                else:
                    thumbnail_path = await get_text_thumbnail_async(
                        check_id,
                        "",
                        paper_source,
                        source_identifier=paper_source,
                        cache_dir=cache_dir,
                    )
                if thumbnail_path:
                    await db.update_check_thumbnail(check_id, thumbnail_path)
                    logger.info(f"Generated thumbnail for check {check_id}: {thumbnail_path}")
            except Exception as thumb_error:
                logger.warning(f"Failed to generate thumbnail for check {check_id}: {thumb_error}")
            
            # Note: We keep uploaded files for later access via /api/file/{check_id}
        run_status = "completed"

    except asyncio.CancelledError:
        active_scan["terminalizing"] = True
        run_status = "cancelled"
        logger.info(f"Check cancelled: {session_id}")
        completed_at = utcnow_sqlite()
        duration_ms = int((time.perf_counter() - start_monotonic) * 1000)
        status_saved = await db.update_check_status(
            check_id,
            'cancelled',
            cancel_reason='user_requested',
            completed_at=completed_at,
            duration_ms=duration_ms,
            only_in_progress=True,
        )
        if not status_saved:
            # A cancel endpoint may already have saved the cancellation. Never emit
            # a conflicting terminal event if completion or reconciliation won.
            row = await db.get_check_by_id(check_id)
            run_status = row["status"] if row else "cancelled"
            if run_status != "cancelled" or not row:
                return
        await _log_usage_event_safe(
            "check.cancelled",
            user_id=user_id,
            provider=provider,
            email_domain=email_domain,
            check_id=check_id,
            session_id=session_id,
            source_type=source_type,
            source_value=paper_source if source_type == "url" else None,
            status_code=499,
            reason_code="user_requested",
            payload={"duration_ms": duration_ms},
        )
        await manager.send_message(session_id, "cancelled", {"message": "Check cancelled", "check_id": check_id})
    except Exception as e:
        active_scan["terminalizing"] = True
        reason = without_key(str(e), api_key)
        # A traceback would repeat the original message.
        logger.error("Error in run_check: %s", reason, exc_info=reason == str(e))
        completed_at = utcnow_sqlite()
        duration_ms = int((time.perf_counter() - start_monotonic) * 1000)
        failure_class = classify_failure(e)
        status_saved = await db.update_check_status(
            check_id,
            'error',
            failure_class=failure_class,
            completed_at=completed_at,
            duration_ms=duration_ms,
            only_in_progress=True,
        )
        if not status_saved:
            row = await db.get_check_by_id(check_id)
            run_status = row["status"] if row else "error"
            if run_status == "cancelled":
                await manager.send_message(session_id, "cancelled", {"message": "Check cancelled", "check_id": check_id})
            return
        await _log_usage_event_safe(
            "check.failed",
            user_id=user_id,
            provider=provider,
            email_domain=email_domain,
            check_id=check_id,
            session_id=session_id,
            source_type=source_type,
            source_value=paper_source if source_type == "url" else None,
            status_code=500,
            reason_code=failure_class,
            payload={
                "duration_ms": duration_ms,
                "failure_class": failure_class,
                "exception": type(e).__name__,
            },
        )
        await manager.send_message(session_id, "error", error_event or {
            "message": f"Check failed: {reason}",
            "details": type(e).__name__,
            "check_id": check_id
        })
    finally:
        # 8-worker pool added in R04) so each check does not leak daemon threads.
        # Best-effort + idempotent; runs after all progress/result emission, and
        # `checker` may be unbound if construction failed early, so look it up
        # defensively rather than assuming it exists.
        _checker = locals().get('checker')
        if _checker is not None:
            try:
                _checker.close()
            except Exception:
                pass
        active_checks.pop(session_id, None)
        try:
            await _release_user_check_slot(user_id)
        finally:
            await scan_run.finish(
                run_status,
                render_html=lambda: _render_debug_html(check_id),
                cache_dir=cache_dir,
                load_check=lambda: db.get_check_by_id(check_id),
            )


def _redact_debug_url(value: Optional[str]) -> Optional[str]:
    from .debug_artifacts import redact_url
    return redact_url(value) if value else value


async def _render_debug_html(check_id: int) -> str:
    """Render the stored check like /api/export/{id}/html for debug artifacts.

    Internal use only (no request user): the run's own check is read unscoped."""
    check = await db.get_check_by_id(check_id)
    if not check:
        raise LookupError(f"check {check_id} not found")
    from backend.export import render_export
    # Off the event loop: large reports must not stall other checks' traffic.
    html_str, _, _ = await asyncio.to_thread(render_export, check, "html")
    return html_str


@app.middleware("http")
async def prevent_folder_response_caching(request: Request, call_next):
    response = await call_next(request)
    path = request.scope.get("route")
    route_path = getattr(path, "path", request.url.path)
    if route_path == "/api/folders" or route_path.startswith("/api/folders/"):
        headers = _private_artifact_headers()
        response.headers.add_vary_header(headers.pop("Vary"))
        response.headers.update(headers)
    return response


# Added last, so it runs before every other middleware and all handlers.
app.add_middleware(
    RequestOriginMiddleware,
    allowed_origins=_cors_origins,
    allowed_hosts=os.environ.get("REFCHECKER_ALLOWED_HOSTS", ""),
)

app.include_router(folder_router(lambda: db))
app.include_router(attachment_router(lambda: db, lambda: get_attachments_dir()))


@app.get("/api/history")
async def get_history(
    limit: int = 50,
    current_user: UserInfo = Depends(require_user),
):
    """Get check history (filtered by the authenticated user when auth is enabled)"""
    try:
        user_id = get_user_id_filter(current_user)
        history = await db.get_history(limit, user_id=user_id)

        enriched = []
        for item in history:
            item["paper_title"] = display_pasted_text_title(item)
            if item.get("status") == "in_progress":
                session_id = _session_id_for_check(item["id"])
                if session_id:
                    item["session_id"] = session_id
            enriched.append(item)

        return enriched  # Return array directly
    except Exception as e:
        logger.error(f"Error getting history: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/history/{check_id}")
async def get_check_detail(
    check_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """Get detailed results for a specific check.

    Read access is team-aware (R26): the owner, or any member of the team the
    check is shared with, can open it. This is what makes TeamMenu's "Shared
    checks" list openable for members instead of 404."""
    try:
        check = await _get_accessible_check_or_404(check_id, current_user)

        if check.get("status") == "in_progress":
            session_id = _session_id_for_check(check_id)
            if session_id:
                # A genuinely running check — hand the FE its live session so
                # it can keep streaming. NEVER reconcile this one.
                check["session_id"] = session_id
                if message := active_checks[session_id].get("status_message"):
                    check["status_message"] = message
            else:
                # Orphaned: in_progress but not in the live active_checks map.
                # If it's also stale (refs done, or last activity too old),
                # finalize it now so the polling FE unsticks on this very GET
                # instead of looping forever. The active-ids guard (re-checked
                # inside finalize_stale_check) keeps a check that started
                # running between these two lines untouched.
                active_ids = {m.get("check_id") for m in active_checks.values()
                              if m.get("check_id") is not None}
                try:
                    stale = await db.find_stale_in_progress_checks(active_check_ids=active_ids)
                    if any(int(r["id"]) == check_id for r in stale):
                        finalized = await db.finalize_stale_check(check_id)
                        if finalized:
                            logger.info(
                                "Reconciled orphaned in-progress check %s on read (-> %s)",
                                check_id, finalized,
                            )
                            check = await _get_accessible_check_or_404(check_id, current_user)
                except Exception as e:  # noqa: BLE001 — read must still return
                    logger.warning("On-demand reconcile failed for check %s: %s", check_id, e)
        check.pop("retraction_lookup", None)
        owner_filter = get_user_id_filter(current_user)
        if owner_filter is not None and check.get("user_id") != owner_filter:
            # Undo snapshots serve Restore, which is owner-only; team readers
            # get the same counters but not the removed rows.
            check.pop("removed_references", None)
        check["paper_title"] = display_pasted_text_title(check)
        return check
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting check detail: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/export/{check_id}/html")
async def export_check_html(check_id: int, download: bool = True,
                            current_user: UserInfo = Depends(require_user)):
    """Download or display a self-contained HTML report for an accessible check."""
    try:
        check = await _get_accessible_check_or_404(check_id, current_user)
        from backend.export import serialize_check_to_html
        html_str = serialize_check_to_html(check)
        headers = {}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{_report_filename(_export_title(check, check_id), "html")}"'
        return HTMLResponse(content=html_str, headers=headers)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error exporting check html: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not export this check as HTML.")


@app.get("/api/check/{check_id}/health")
async def get_check_health(check_id: int, current_user: UserInfo = Depends(require_user)):
    """Citation-health score for a check (same formula as the in-app badge)."""
    try:
        # Team-aware read (R26): the health badge must work in the shared-check
        # detail view for a team member, not just the owner.
        check = await _get_accessible_check_or_404(check_id, current_user)
        from backend import export as _export
        m = _export._model(check, corrections=False)
        return {"check_id": check_id, **m["health"], "stats": m["stats"]}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error computing health for {check_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/check/{check_id}/retractions")
async def get_check_retractions(
    check_id: int, current_user: UserInfo = Depends(require_user), wait: bool = True,
):
    """Read retraction results and resume unfinished screening for saved checks."""
    try:
        check = await _get_accessible_check_or_404(check_id, current_user)
        result = retraction_report(check.get("results") or [], check.get("retraction_lookup") or {})
        if result["pending"] and check.get("status") in {"completed", "cancelled"}:
            task = schedule_retraction_screening(db, check_id)
            if wait:
                await asyncio.shield(task)
                check = await _get_accessible_check_or_404(check_id, current_user)
                result = retraction_report(check.get("results") or [], check.get("retraction_lookup") or {})
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error checking retractions for {check_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


async def _extract_paper_text_for_check(
    check_id: int,
    check: Dict[str, Any],
    *,
    fresh_from_document: bool = False,
) -> str:
    """Best-effort extracted body text for a check (cache-first), for analyses
    that need the full paper body. Mirrors get_paper_text's retrieval.

    ``fresh_from_document`` deliberately bypasses the extracted-text cache. It
    is used by the per-reference Re-verify action, where the user's intent is
    to parse the source document again rather than reuse a prior extraction.
    """
    if not fresh_from_document:
        try:
            cache_dir = await _get_configured_cache_dir()
            if cache_dir:
                p = os.path.join(str(cache_dir), "paper_text", f"{check_id}.txt")
                if os.path.exists(p) and os.path.getsize(p) > 0:
                    cached = await asyncio.to_thread(_read_cached_paper_text, p)
                    if cached and cached.strip():
                        return cached
        except Exception as _e:
            logger.debug("citation-integrity cache read skipped: %s", _e)
    source_type = check.get("source_type", "") or ""
    paper_source = check.get("paper_source", "") or ""
    from backend.refchecker_wrapper import _extract_pdf_text_cli_style
    text = ""
    if source_type == "file" and paper_source:
        if paper_source.lower().endswith(".pdf") and os.path.exists(paper_source):
            text = await asyncio.to_thread(_extract_pdf_text_cli_style, paper_source, None)
        else:
            readable_path = await asyncio.to_thread(_resolve_readable_text_source_path, paper_source)
            if readable_path:
                text = await asyncio.to_thread(_read_source_text_file, readable_path)
    if not (text or "").strip() and source_type == "text" and paper_source:
        if os.path.exists(paper_source):
            if paper_source.lower().endswith(".pdf"):
                text = await asyncio.to_thread(_extract_pdf_text_cli_style, paper_source, None)
            else:
                readable_path = await asyncio.to_thread(_resolve_readable_text_source_path, paper_source)
                if readable_path:
                    text = await asyncio.to_thread(_read_source_text_file, readable_path)
        elif len(paper_source) > 200:
            # Short text sources are paths/identifiers; long values are the
            # originally pasted document body stored directly in the record.
            text = paper_source
    if not (text or "").strip() and paper_source:
        try:
            from refchecker.utils.cache_utils import get_cached_artifact_path
            cache_dir = await _get_configured_cache_dir()
            if cache_dir:
                for artifact in ("paper_body.pdf", "paper.pdf"):
                    pp = get_cached_artifact_path(str(cache_dir), paper_source, artifact)
                    if pp and os.path.exists(pp) and os.path.getsize(pp) > 0:
                        text = await asyncio.to_thread(_extract_pdf_text_cli_style, pp, None)
                        break
        except Exception as _e:
            logger.debug("citation-integrity pdf lookup failed: %s", _e)
    return text or ""


async def _source_pdf_path_for_check(check: Dict[str, Any]) -> Optional[str]:
    """Return the original/cached PDF path for a stored check when available."""
    paper_source = check.get("paper_source", "") or ""
    if (
        check.get("source_type") != "url"  # a link never names a file of the server
        and paper_source and os.path.exists(paper_source) and paper_source.lower().endswith(".pdf")
    ):
        return paper_source
    if not paper_source:
        return None
    try:
        from refchecker.utils.cache_utils import get_cached_artifact_path

        cache_dir = await _get_configured_cache_dir()
        if cache_dir:
            for artifact in ("paper.pdf", "paper_body.pdf"):
                path = get_cached_artifact_path(str(cache_dir), paper_source, artifact)
                if path and os.path.exists(path) and os.path.getsize(path) > 0:
                    return path
    except Exception as exc:
        logger.debug("source PDF lookup failed: %s", exc)
    return None


@app.get("/api/check/{check_id}/citation-integrity")
async def get_citation_integrity(check_id: int, current_user: UserInfo = Depends(require_user)):
    """Inline-citation numbering integrity (gaps / out-of-order / duplicates /
    undefined / uncited), scheme-aware. Abstains when the scheme is unclear."""
    try:
        check = await _get_accessible_check_or_404(check_id, current_user)
        if check.get("citation_order") is not None:
            return check["citation_order"]
        check = await _get_owned_check_or_404(check_id, current_user)
        text = await _extract_paper_text_for_check(check_id, check)
        from backend import export as _export
        from refchecker.core.inline_citation_checker import audit_citation_numbering
        refs = _export._as_list(check.get("results")) or _export._as_list(check.get("references"))
        return await asyncio.to_thread(audit_citation_numbering, text, refs)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error checking citation integrity for {check_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


async def _recompute_citation_order(check_id: int, check: dict, references: list) -> dict:
    from backend.refchecker_wrapper import _audit_converted_citations, _audit_docx_citations, _converted_original
    from refchecker.core.inline_citation_checker import audit_citation_numbering

    source = check.get("paper_source") or ""
    if check.get("source_type") == "file" and source.lower().endswith((".docx", ".docx.txt")):
        docx = Path(source)
        if docx.suffix.lower() == ".txt":
            docx = docx.with_suffix("")
        # A plain-text conversion can lose superscript markers; don't replace a
        # saved Word verdict with one from lossy text if the source is missing.
        return await asyncio.to_thread(_audit_docx_citations, docx, references)
    text = await _extract_paper_text_for_check(check_id, check)
    if check.get("source_type") == "file" and (original := _converted_original(source)):
        return await asyncio.to_thread(_audit_converted_citations, original, text, references)
    return await asyncio.to_thread(audit_citation_numbering, text, references)


@app.post("/api/check/{check_id}/citation-integrity")
async def recheck_citation_integrity(check_id: int, current_user: UserInfo = Depends(require_user)):
    """Recalculate citation numbering in place without re-verifying any references."""
    check = await _get_owned_check_or_404(check_id, current_user)
    try:
        db._require_terminal_bibliography(check)
    except CheckRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    unchecked = check.get("unchecked_references") or []
    report = await _recompute_citation_order(check_id, check, [*(check.get("results") or []), *unchecked])
    if not report["has_text"]:
        raise HTTPException(
            status_code=409,
            detail="The document text is unavailable for re-checking citation numbering. The saved report was not changed.",
        )

    try:
        saved = await db.save_check_citation_order(
            check_id, report, user_id=get_user_id_filter(current_user),
            expected_results_json=check.get("results_json"), expected_unchecked=unchecked,
        )
    except CheckRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not saved:
        raise HTTPException(status_code=409, detail="The reference list changed. Refresh and try again.")
    return report


# --------------------------------------------------------------------------- #
# EPIC-D: grounded Chat-with-PDF + Summarize                                   #
# --------------------------------------------------------------------------- #
# Grounding is REAL DATA ONLY: the extracted paper body (source='pdf'), or an
# Abstract section sliced from that body as a fallback (source='abstract'). If
# neither exists (source='none') the feature is disabled honestly — no LLM call.

# Below this many chars of body text we treat the available text as an abstract
# rather than a full paper (e.g. a .bbl/.bib source where only the abstract was
# captured, or a very short note). The summarize/chat answer is then explicitly
# flagged "from abstract only" in the UI.
_CHAT_PDF_BODY_MIN_CHARS = 2500


def _slice_abstract(text: str) -> str:
    """Best-effort: return the Abstract section of a paper body, or ''.

    Real-data only — slices the existing extracted text between an 'Abstract'
    heading and the next section heading (Introduction / Keywords / 1 ...). No
    fabrication; returns '' when no abstract block is recognizable.
    """
    if not text:
        return ""
    # NOTE: the leading (?im) applies to the WHOLE alternation, so a second
    # inline (?i) mid-pattern is redundant AND illegal on Python 3.11+
    # ("global flags not at the start of the expression"). Keep only the leading flags.
    m = re.search(r'(?im)^\s*abstract\s*[:.\-]?\s*$|\babstract\b\s*[:.\-]', text)
    if not m:
        return ""
    tail = text[m.end():]
    stop = re.search(
        r'(?im)^\s*(?:\d+\s*[.\)]?\s*)?(introduction|keywords|index terms|'
        r'1\s+introduction|background|related work)\b',
        tail,
    )
    abstract = tail[: stop.start()] if stop else tail[:2000]
    return abstract.strip()


async def _resolve_chat_grounding(check_id: int, check: Dict[str, Any]) -> tuple[str, str]:
    """Resolve (grounding_text, source) for chat/summarize. Real data only.

    source is one of: 'pdf' (full body), 'abstract' (only an abstract is
    available), 'none' (nothing to ground on — caller disables the feature).
    """
    text = (await _extract_paper_text_for_check(check_id, check)) or ""
    text = text.strip()
    if len(text) >= _CHAT_PDF_BODY_MIN_CHARS:
        return text, "pdf"
    abstract = _slice_abstract(text)
    if abstract:
        return abstract, "abstract"
    if text:
        # Short body that is not a recognizable abstract block — still real
        # extracted text; treat it as an abstract-grade snippet, honestly.
        return text, "abstract"
    return "", "none"


class _ArticleSummaryRequest(BaseModel):
    llm_config_id: Optional[LLMConfigId] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None


class _ArticleChatRequest(_ArticleSummaryRequest):
    messages: List[Dict[str, str]] = []


async def _resolve_article_assistant(req: _ArticleSummaryRequest, user_id: int):
    """Resolve the Chat & Summarize provider via the shared LLM config path."""
    (
        provider,
        model,
        api_key,
        endpoint,
        reasoning_effort,
        max_tokens,
        _context_length,
        timeout_seconds,
    ) = await _resolve_llm_config_for_request(
        user_id=user_id,
        use_llm=True,
        llm_config_id=req.llm_config_id,
        llm_provider=req.provider,
        llm_model=req.model,
        api_key=req.api_key,
    )
    if not provider:
        raise HTTPException(status_code=400, detail="No LLM configured for Chat & Summarize.")
    from backend.article_chat import ArticleAssistant
    return ArticleAssistant(
        provider=provider, api_key=api_key, endpoint=endpoint, model=model,
        reasoning_effort=reasoning_effort, max_tokens=max_tokens, timeout_seconds=timeout_seconds,
    )


async def _ask_article_assistant(assistant, ask, *args) -> dict:
    try:
        return await asyncio.to_thread(ask, *args)
    except Exception as exc:  # Without a traceback, which would repeat the original message.
        message = without_key(str(exc), assistant.api_key)
        logger.error("Article assistant failed: %s: %s", type(exc).__name__, message)
        raise HTTPException(status_code=500, detail=message) from None


@app.post("/api/check/{check_id}/summarize")
async def summarize_article(
    check_id: int,
    req: _ArticleSummaryRequest = Body(default=_ArticleSummaryRequest()),
    current_user: UserInfo = Depends(require_user),
):
    """Grounded one-shot summary of the article, from its own text only.

    Honest by construction: when no paper text is available (source='none')
    the feature is disabled and no LLM is called."""
    try:
        check = await _get_owned_check_or_404(check_id, current_user)
        grounding, source = await _resolve_chat_grounding(check_id, check)
        if source == "none":
            return {"summary": None, "source": "none",
                    "detail": "No article text is available to summarize."}
        assistant = await _resolve_article_assistant(req, get_user_id_filter(current_user))
        if not assistant.available:
            raise HTTPException(status_code=400, detail="LLM provider unavailable (missing API key?).")
        return await _ask_article_assistant(assistant, assistant.summarize, grounding, source)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error summarizing check {check_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/check/{check_id}/chat")
async def chat_article(
    check_id: int,
    req: _ArticleChatRequest,
    current_user: UserInfo = Depends(require_user),
):
    """Grounded chat over the article: answers ONLY from the document text.

    The system prompt is prompt-injection-safe (document text is untrusted
    data) and abstains ("the article does not state this") rather than guess.
    When no paper text is available (source='none') the feature is disabled."""
    try:
        check = await _get_owned_check_or_404(check_id, current_user)
        grounding, source = await _resolve_chat_grounding(check_id, check)
        if source == "none":
            return {"answer": None, "source": "none",
                    "detail": "No article text is available to chat about."}
        if not req.messages:
            raise HTTPException(status_code=400, detail="No message provided.")
        assistant = await _resolve_article_assistant(req, get_user_id_filter(current_user))
        if not assistant.available:
            raise HTTPException(status_code=400, detail="LLM provider unavailable (missing API key?).")
        return await _ask_article_assistant(assistant, assistant.chat, req.messages, grounding, source)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in article chat for {check_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# --------------------------------------------------------------------------- #
# R43: per-reference chat grounded in the reference's own fetched full text.   #
# --------------------------------------------------------------------------- #
# When a user opens Chat & Summarize for a CITED reference (not the host
# paper), we try to fetch that reference's open-access PDF (arXiv → OpenAlex
# best_oa_location / Unpaywall) and extract its real body text so chat can
# answer from the document. HONESTY: only real fetched text is returned; on any
# miss the FE keeps the existing TL;DR-only disclaimer verbatim — nothing is
# fabricated. Retrieval is cached per identity (DOI/arXiv/title), soft-fails,
# and is concurrency-bounded inside the retrieval module.


class _ReferenceFulltextRequest(BaseModel):
    # The minimal real identity of the cited reference, as the FE already holds
    # it on each ReferenceCard: doi / arxiv_id / title (+ optional enrichment so
    # an already-resolved oa_pdf_url can short-circuit the network).
    doi: Optional[str] = None
    arxiv_id: Optional[str] = None
    title: Optional[str] = None
    verified_doi: Optional[str] = None
    enrichment: Optional[Dict[str, Any]] = None


@app.post("/api/check/{check_id}/reference-fulltext")
async def get_reference_fulltext(
    check_id: int,
    req: _ReferenceFulltextRequest = Body(default=_ReferenceFulltextRequest()),
    current_user: UserInfo = Depends(require_user),
):
    """Retrieve a cited reference's REAL open-access full text for grounded chat.

    Returns ``{source: 'pdf', grounding: <full_text>}`` when an OA PDF was
    fetched + extracted, else ``{source: 'tldr', grounding: None}`` so the FE
    keeps the existing TL;DR-only disclaimer. Never fabricates: on any miss it
    returns the TL;DR fallback. The check ownership gate is reused so this
    endpoint can't be used to fetch arbitrary PDFs anonymously.
    """
    try:
        await _get_owned_check_or_404(check_id, current_user)
        from refchecker.utils.reference_fulltext import get_reference_fulltext as _get_ft
        reference = {
            "doi": req.doi,
            "verified_doi": req.verified_doi,
            "arxiv_id": req.arxiv_id,
            "title": req.title,
            "enrichment": req.enrichment or {},
        }
        text, source = await asyncio.to_thread(_get_ft, reference)
        if source == "pdf" and text:
            return {"source": "pdf", "grounding": text}
        # Honest fallback — no full text resolved; FE keeps the TL;DR disclaimer.
        return {"source": "tldr", "grounding": None}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving reference full text for {check_id}: {e}", exc_info=True)
        # Soft-fail to the TL;DR fallback rather than surfacing a 500 — the chat
        # still works grounded in the reference metadata.
        return {"source": "tldr", "grounding": None}


def _export_title(check: Dict[str, Any], check_id: int) -> str:
    # Same read-time label as the history (B12b): legacy "Pasted Text" rows get the derived title.
    return display_pasted_text_title(check) or check.get("custom_label") or f"sourceverifier-{check_id}"


def _safe_download_stem(name: Optional[str], fallback: str) -> str:
    # ASCII-only, max 80 chars, never a leading/trailing "." or "-" (same rule as folder_routes).
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name or "")[:80].strip(".-") or fallback


def _report_filename(title: Optional[str], ext: str) -> str:
    # B26: a report must never carry the uploaded manuscript's name ("paper.docx"
    # exported as Word was "paper.docx" again). Drop the upload's extension and
    # mark every format as a report; mirrors reportDownloadName in the WebUI.
    name = title or ""
    if name.lower().endswith(_SINGLE_UPLOAD_SUFFIXES):
        name = name.rsplit(".", 1)[0]
    stem = _safe_download_stem(name, "")
    return f"{stem}-SourceVerifier-report.{ext}" if stem else f"SourceVerifier-report.{ext}"


def _parse_summary_param(summary: Optional[str]) -> Optional[Dict[str, Any]]:
    """Decode the FE's canonical ``buildReferenceSummary`` result from a query
    param (URL-encoded JSON). R48: when the FE passes this through, the export's
    headline counts + citation health are rendered IDENTICAL to the in-app
    Summary badge / report card. Returns None for absent/garbage input so the
    server-side computation is used as the fallback — never a 500."""
    if not summary:
        return None
    try:
        data = json.loads(summary)
        return data if isinstance(data, dict) else None
    except Exception:
        logger.debug("export: ignoring unparseable summary param")
        return None


@app.get("/api/export/capabilities")
async def get_export_capabilities(current_user: UserInfo = Depends(require_user)):
    """Report which optional export engines this server can use."""
    from backend.export import export_capabilities

    return export_capabilities()


@app.get("/api/export/{check_id}/file")
async def export_check_file(check_id: int, fmt: str = "html", corrections: bool = False,
                            download: bool = True,
                            summary: Optional[str] = None,
                            current_user: UserInfo = Depends(require_user),
                            review_lists: Optional[str] = None):
    """Multi-format export of one check: html | md | pdf | docx.

    Query params drive the share-dialog controls:
      * fmt          — output format.
      * corrections  — include the stored corrected-reference suggestions.
      * review_lists — comma-separated list IDs for a custom-list report.
      * download     — attach a Content-Disposition filename.
      * summary      — (R48) URL-encoded JSON of the FE's canonical
                       buildReferenceSummary so the exported counts + citation
                       health match the in-app Summary badge / report card
                       exactly; falls back to server-side counts when absent.
    """
    try:
        # Team-aware read (R26): a team member can export a shared check, matching
        # the batch export path and the shared-check detail view (renders only the
        # already-shared references/verdicts).
        check = await _get_accessible_check_or_404(check_id, current_user)
        from backend import export as _export
        canonical_summary = _parse_summary_param(summary)
        try:
            content, media_type, ext = _export.render_export(
                check, fmt, corrections=corrections,
                summary=canonical_summary, review_lists=review_lists)
        except _export.PdfEngineUnavailableError as e:
            raise HTTPException(status_code=501, detail=str(e))
        except _export.PdfPageLimitError as e:
            raise HTTPException(status_code=422, detail=str(e))
        headers = {}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{_report_filename(_export_title(check, check_id), ext)}"'
        return Response(content=content, media_type=media_type, headers=headers)
    except HTTPException:
        raise
    except Exception as e:
        # Don't leak the raw exception string to the client — log it server-side
        # and return a stable, generic detail with the format that failed.
        logger.error(f"Error exporting check {check_id} as {fmt}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Could not export this check as {fmt}.")


@app.get("/api/export/batch/{batch_id}/file")
async def export_batch_file(batch_id: str, fmt: str = "html", corrections: bool = False,
                            download: bool = True,
                            current_user: UserInfo = Depends(require_user),
                            review_lists: Optional[str] = None):
    """Multi-format batch report: one-page overview + each paper separately."""
    try:
        # Access already gated by team membership here, so per-check fetches
        # are batch-scoped (not re-scoped to the requester) — a team member
        # exporting an owner's shared batch needs the owner's check rows (R26).
        summary, rows = await _get_accessible_batch_or_404(batch_id, current_user)
        checks: list[dict] = []
        for row in rows:
            cid = row.get("id") or row.get("check_id")
            if cid is None:
                continue
            full = await db.get_check_by_id(int(cid), user_id=None)
            if full:
                checks.append(full)
        if not checks:
            raise HTTPException(status_code=404, detail="No completed checks in this batch")
        label = summary.get("batch_label") or f"Batch {batch_id[:8]}"
        from backend import export as _export
        try:
            content, media_type, ext = _export.render_batch_export(
                checks, fmt, corrections=corrections, label=label, review_lists=review_lists)
        except _export.PdfEngineUnavailableError as e:
            raise HTTPException(status_code=501, detail=str(e))
        except _export.PdfPageLimitError as e:
            raise HTTPException(status_code=422, detail=str(e))
        headers = {}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{_report_filename(label, ext)}"'
        return Response(content=content, media_type=media_type, headers=headers)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error exporting batch {batch_id} as {fmt}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not export this batch report.")


@app.get("/api/thumbnail/{check_id}")
async def get_thumbnail(check_id: int, current_user: UserInfo = Depends(require_user)):
    """
    Get or generate a thumbnail for a check.
    
    Returns the thumbnail image file if available, or generates one on-demand.
    For ArXiv papers, downloads the PDF and generates a thumbnail of the first page.
    For uploaded PDFs, generates a thumbnail from the file.
    For pasted text, returns a placeholder thumbnail.
    """
    try:
        check = await _get_owned_check_or_404(check_id, current_user)

        cache_dir = await _get_configured_cache_dir()

        # Generate thumbnail based on source type
        paper_source = check.get('paper_source', '')
        source_type = check.get('source_type', 'url')
        
        # Convert OpenReview forum URLs to PDF URLs
        if 'openreview.net/forum' in (paper_source or '').lower():
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(paper_source)
            params = parse_qs(parsed.query)
            or_id = params.get('id', [None])[0]
            if or_id:
                paper_source = f"https://openreview.net/pdf?id={or_id}"

        # Try to extract ArXiv ID
        import re
        arxiv_id_pattern = r'(\d{4}\.\d{4,5})(v\d+)?'
        arxiv_match = re.search(arxiv_id_pattern, paper_source)
        
        # Check if this is a direct PDF URL (not ArXiv)
        is_direct_pdf_url = (
            source_type == 'url' and
            (paper_source.lower().endswith('.pdf') or 'openreview.net/pdf' in paper_source.lower()) and 
            'arxiv.org' not in paper_source.lower()
        )
        force_pdf_thumbnail_regen = False
        remember_thumbnail = True
        # Non-PDF uploads and pasted text are rendered by get_text_thumbnail below.
        is_text_source = not is_direct_pdf_url and not arxiv_match and (
            source_type == 'text'
            or (source_type == 'file' and not paper_source.lower().endswith('.pdf'))
        )
        stale_text_thumbnail = None
        refresh_text_thumbnail = False
        readable_path = None
        text_preview = paper_source if (
            is_text_source and source_type == 'text' and len(paper_source) > 200 and not os.path.exists(paper_source)
        ) else ""

        # Check if we already have a cached thumbnail path
        thumbnail_path = check.get('thumbnail_path')
        if thumbnail_path and os.path.exists(thumbnail_path):
            if is_direct_pdf_url and is_probably_placeholder_thumbnail(thumbnail_path):
                logger.info(f"Regenerating placeholder PDF thumbnail for check {check_id}: {thumbnail_path}")
                force_pdf_thumbnail_regen = True
            elif is_text_source and is_blank_text_thumbnail(thumbnail_path):
                logger.info(f"Regenerating blank text thumbnail for check {check_id}: {thumbnail_path}")
                stale_text_thumbnail = thumbnail_path
            elif is_text_source and not has_current_text_card_font(thumbnail_path):
                if source_type == 'file':
                    readable_path = await asyncio.to_thread(_resolve_readable_text_source_path, paper_source)
                local_text = readable_path if source_type == 'file' else paper_source
                if text_preview or (local_text and os.path.isfile(local_text)):
                    stale_text_thumbnail = thumbnail_path
                    refresh_text_thumbnail = True
            if not force_pdf_thumbnail_regen and not stale_text_thumbnail:
                return FileResponse(
                    thumbnail_path,
                    media_type="image/png",
                    headers=_private_artifact_headers(),
                )

        # Stale thumbnail path — clear it from DB so we regenerate cleanly
        if thumbnail_path and not stale_text_thumbnail:
            logger.info(f"Thumbnail file missing for check {check_id}, regenerating: {thumbnail_path}")
            await db.update_check_thumbnail(check_id, "")
        
        if is_direct_pdf_url:
            # Generate thumbnail from direct PDF URL
            logger.info(f"Generating thumbnail from PDF URL: {paper_source}")
            from backend.refchecker_wrapper import download_pdf

            pdf_path = get_pdf_storage_path(paper_source, cache_dir=cache_dir)
            
            # Download PDF if not already cached (or if cached file is empty/corrupt)
            if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
                try:
                    await asyncio.to_thread(download_pdf, paper_source, pdf_path)
                except Exception as e:
                    logger.error(f"Failed to download PDF for thumbnail: {e}")
                    thumbnail_path = await get_text_thumbnail_async(
                        check_id,
                        "PDF",
                        source_identifier=f"{paper_source}#pdf-placeholder",
                        cache_dir=cache_dir,
                    )
                    pdf_path = None
            
            if pdf_path and os.path.exists(pdf_path):
                thumbnail_path = await generate_pdf_thumbnail_async(
                    pdf_path,
                    source_identifier=paper_source,
                    cache_dir=cache_dir,
                    force=force_pdf_thumbnail_regen,
                )
            else:
                thumbnail_path = await get_text_thumbnail_async(
                    check_id,
                    "PDF",
                    source_identifier=f"{paper_source}#pdf-placeholder",
                    cache_dir=cache_dir,
                )
        elif arxiv_match:
            # Generate thumbnail from ArXiv paper
            arxiv_id = arxiv_match.group(1)
            logger.info(f"Generating thumbnail for ArXiv paper: {arxiv_id}")
            thumbnail_path = await generate_arxiv_thumbnail_async(arxiv_id, check_id, cache_dir=cache_dir)
            if not thumbnail_path:
                thumbnail_path = await get_text_thumbnail_async(
                    check_id,
                    f"ArXiv: {arxiv_id}",
                    source_identifier=f"{paper_source}#pdf-placeholder",
                    cache_dir=cache_dir,
                )
                # With the PDF at hand, the page can probably be drawn next time.
                remember_thumbnail = not os.path.exists(get_pdf_storage_path(f"arxiv_{arxiv_id}", cache_dir=cache_dir))
        elif source_type == 'file' and paper_source.lower().endswith('.pdf'):
            # Generate thumbnail from uploaded PDF
            if os.path.exists(paper_source):
                logger.info(f"Generating thumbnail from PDF: {paper_source}")
                thumbnail_path = await generate_pdf_thumbnail_async(
                    paper_source,
                    source_identifier=paper_source,
                    cache_dir=cache_dir,
                )
            else:
                # PDF file no longer exists, use placeholder
                thumbnail_path = await get_text_thumbnail_async(
                    check_id,
                    "PDF",
                    source_identifier=paper_source,
                    cache_dir=cache_dir,
                )
        elif source_type == 'file':
            # For non-PDF file uploads, generate thumbnail with file content
            logger.info(f"Generating text content thumbnail for uploaded file check {check_id}")
            if not readable_path:
                readable_path = await asyncio.to_thread(_resolve_readable_text_source_path, paper_source)
            if readable_path and os.path.exists(readable_path):
                thumbnail_path = await get_text_thumbnail_async(
                    check_id,
                    "",
                    readable_path,
                    source_identifier=readable_path,
                    cache_dir=cache_dir,
                    require_text=refresh_text_thumbnail,
                )
            elif not refresh_text_thumbnail:
                thumbnail_path = await get_text_thumbnail_async(
                    check_id,
                    "Uploaded file",
                    source_identifier=f"check_{check_id}_file",
                    cache_dir=cache_dir,
                )
        elif source_type == 'text':
            # Generate thumbnail with actual text content for pasted text
            logger.info(f"Generating text content thumbnail for check {check_id}")
            thumbnail_path = await get_text_thumbnail_async(
                check_id,
                text_preview,
                paper_source,
                source_identifier=paper_source,
                cache_dir=cache_dir,
                require_text=refresh_text_thumbnail,
            )
            # Without the text this is a placeholder.
            remember_thumbnail = bool(text_preview) or os.path.isfile(paper_source)
        else:
            # Default placeholder for other sources
            thumbnail_path = await get_text_thumbnail_async(
                check_id,
                source_type,
                source_identifier=f"check_{check_id}_{source_type}",
                cache_dir=cache_dir,
            )

        if stale_text_thumbnail and not (thumbnail_path and os.path.exists(thumbnail_path)):
            thumbnail_path = stale_text_thumbnail
        
        if thumbnail_path and os.path.exists(thumbnail_path):
            # Cache the thumbnail path in the database
            if remember_thumbnail:
                await db.update_check_thumbnail(check_id, thumbnail_path)
            
            return FileResponse(
                thumbnail_path,
                media_type="image/png",
                headers=_private_artifact_headers(),
            )
        else:
            raise HTTPException(status_code=404, detail="Could not generate thumbnail")
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting thumbnail: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/preview/{check_id}")
async def get_preview(check_id: int, current_user: UserInfo = Depends(require_user)):
    """
    Get or generate a high-resolution preview for a check.
    
    Returns a larger preview image suitable for overlay display.
    For ArXiv papers, downloads the PDF and generates a preview of the first page.
    For uploaded PDFs, generates a preview from the file.
    """
    try:
        check = await _get_owned_check_or_404(check_id, current_user)
        
        cache_dir = await _get_configured_cache_dir()

        # Generate preview based on source type
        paper_source = check.get('paper_source', '')
        source_type = check.get('source_type', 'url')
        
        # Convert OpenReview forum URLs to PDF URLs
        if 'openreview.net/forum' in (paper_source or '').lower():
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(paper_source)
            params = parse_qs(parsed.query)
            or_id = params.get('id', [None])[0]
            if or_id:
                paper_source = f"https://openreview.net/pdf?id={or_id}"

        # Try to extract ArXiv ID
        import re
        arxiv_id_pattern = r'(\d{4}\.\d{4,5})(v\d+)?'
        arxiv_match = re.search(arxiv_id_pattern, paper_source)
        
        # Check if this is a direct PDF URL (not ArXiv)
        is_direct_pdf_url = (
            source_type == 'url' and
            (paper_source.lower().endswith('.pdf') or 'openreview.net/pdf' in paper_source.lower()) and 
            'arxiv.org' not in paper_source.lower()
        )
        
        preview_path = None
        
        if is_direct_pdf_url:
            # Generate preview from direct PDF URL
            logger.info(f"Generating preview from PDF URL: {paper_source}")
            from backend.refchecker_wrapper import download_pdf

            pdf_path = get_pdf_storage_path(paper_source, cache_dir=cache_dir)
            
            # Download PDF if not already cached (or if cached file is empty/corrupt)
            if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
                try:
                    await asyncio.to_thread(download_pdf, paper_source, pdf_path)
                except Exception as e:
                    logger.error(f"Failed to download PDF for preview: {e}")
                    pdf_path = None
            
            if pdf_path and os.path.exists(pdf_path):
                preview_path = await generate_pdf_preview_async(
                    pdf_path,
                    source_identifier=paper_source,
                    cache_dir=cache_dir,
                )
        elif arxiv_match:
            # Generate preview from ArXiv paper
            arxiv_id = arxiv_match.group(1)
            logger.info(f"Generating preview for ArXiv paper: {arxiv_id}")
            preview_path = await generate_arxiv_preview_async(arxiv_id, check_id, cache_dir=cache_dir)
        elif source_type == 'file' and paper_source.lower().endswith('.pdf'):
            # Generate preview from uploaded PDF
            if os.path.exists(paper_source):
                logger.info(f"Generating preview from PDF: {paper_source}")
                preview_path = await generate_pdf_preview_async(
                    paper_source,
                    source_identifier=paper_source,
                    cache_dir=cache_dir,
                )
        
        if preview_path and os.path.exists(preview_path):
            return FileResponse(
                preview_path,
                media_type="image/png",
                headers=_private_artifact_headers(),
            )
        
        # For text sources, generate a high-resolution text preview for overlay display
        if source_type == 'text':
            logger.info(f"Generating text preview for check {check_id}")
            text_preview = paper_source if (paper_source and not os.path.exists(paper_source) and len(paper_source) > 200) else ""
            preview_path = await get_text_preview_async(
                check_id,
                text_preview,
                paper_source,
                source_identifier=paper_source,
                cache_dir=cache_dir,
            )
            if preview_path and os.path.exists(preview_path):
                return FileResponse(
                    preview_path,
                    media_type="image/png",
                    headers=_private_artifact_headers(),
                )
        
        # For non-PDF file uploads, also generate a text preview
        if source_type == 'file' and not paper_source.lower().endswith('.pdf'):
            logger.info(f"Generating text preview for uploaded file check {check_id}")
            readable_path = await asyncio.to_thread(_resolve_readable_text_source_path, paper_source)
            if readable_path and os.path.exists(readable_path):
                preview_path = await get_text_preview_async(
                    check_id,
                    "",
                    readable_path,
                    source_identifier=readable_path,
                    cache_dir=cache_dir,
                )
            else:
                preview_path = await get_text_preview_async(
                    check_id,
                    "Uploaded file",
                    source_identifier=f"check_{check_id}_file",
                    cache_dir=cache_dir,
                )
            if preview_path and os.path.exists(preview_path):
                return FileResponse(
                    preview_path,
                    media_type="image/png",
                    headers=_private_artifact_headers(),
                )
        
        raise HTTPException(status_code=404, detail="Could not generate preview")
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting preview: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


async def _resolve_pdf_path_for_check(check: Dict[str, Any], cache_dir: str) -> Optional[str]:
    """Resolve a check record to a local PDF path on disk.

    Mirrors the same source-type cascade /api/preview uses (direct PDF
    URL → arXiv abstract URL → uploaded file) so the new per-page
    endpoints don't drift from the single-page preview's resolution
    logic. Returns None when the source can't be rendered as a PDF
    (text checks, non-PDF uploads, missing files).
    """
    paper_source = check.get("paper_source") or ""
    source_type = check.get("source_type") or "url"
    if "openreview.net/forum" in paper_source.lower():
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(paper_source)
        params = parse_qs(parsed.query)
        or_id = params.get("id", [None])[0]
        if or_id:
            paper_source = f"https://openreview.net/pdf?id={or_id}"
    import re as _re
    arxiv_match = _re.search(r"(\d{4}\.\d{4,5})(v\d+)?", paper_source)
    is_direct_pdf_url = (
        source_type == "url"
        and (paper_source.lower().endswith(".pdf") or "openreview.net/pdf" in paper_source.lower())
        and "arxiv.org" not in paper_source.lower()
    )
    if is_direct_pdf_url:
        from backend.refchecker_wrapper import download_pdf
        pdf_path = get_pdf_storage_path(paper_source, cache_dir=cache_dir)
        if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
            try:
                await asyncio.to_thread(download_pdf, paper_source, pdf_path)
            except Exception as e:
                logger.debug(f"download_pdf failed for page render: {e}")
                return None
        return pdf_path if os.path.exists(pdf_path) else None
    if arxiv_match:
        # Use the same cache-key + download helper that
        # `generate_arxiv_preview` uses (`source_identifier="arxiv_<id>"`
        # + `_download_arxiv_pdf`). Otherwise opening this overlay on an
        # arXiv check after the single-page preview has already cached
        # the PDF triggers a wasted second download keyed by a different
        # source_identifier, and the existing first-page cache wouldn't
        # be reused by the per-page renderer either.
        from .thumbnail import _download_arxiv_pdf
        arxiv_id = arxiv_match.group(1)
        source_identifier = f"arxiv_{arxiv_id}"
        pdf_path = get_pdf_storage_path(source_identifier, cache_dir=cache_dir)
        if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
            ok = await asyncio.to_thread(_download_arxiv_pdf, arxiv_id, pdf_path)
            if not ok:
                return None
        return pdf_path if os.path.exists(pdf_path) else None
    if source_type == "file" and paper_source.lower().endswith(".pdf"):
        return paper_source if os.path.exists(paper_source) else None
    return None


@app.get("/api/preview/{check_id}/page-count")
async def get_preview_page_count(check_id: int, current_user: UserInfo = Depends(require_user)):
    """Number of pages in the paper backing this check. Powers the
    multi-page scrollable preview overlay so the frontend knows how many
    page slots to render. Returns 0 for non-PDF sources (text/HTML/etc),
    which the frontend treats as "fall back to single preview"."""
    check = await _get_owned_check_or_404(check_id, current_user)
    cache_dir = await _get_configured_cache_dir()
    pdf_path = await _resolve_pdf_path_for_check(check, cache_dir)
    if not pdf_path:
        return {"count": 0}
    count = await get_pdf_page_count_async(pdf_path)
    return {"count": count}


@app.get("/api/preview/{check_id}/page/{page_index}")
async def get_preview_page(
    check_id: int,
    page_index: int,
    current_user: UserInfo = Depends(require_user),
):
    """Render and return a single PDF page as a PNG. Pages are cached
    per-source so the overlay scroll feels instant after the first
    fetch. `page_index` is 0-based."""
    if page_index < 0 or page_index > 9999:
        raise HTTPException(status_code=400, detail="page_index out of range")
    check = await _get_owned_check_or_404(check_id, current_user)
    cache_dir = await _get_configured_cache_dir()
    pdf_path = await _resolve_pdf_path_for_check(check, cache_dir)
    if not pdf_path:
        raise HTTPException(status_code=404, detail="No PDF source for this check")
    page_path = await generate_pdf_page_preview_async(
        pdf_path, page_index, source_identifier=pdf_path, cache_dir=cache_dir,
    )
    if not page_path or not os.path.exists(page_path):
        raise HTTPException(status_code=404, detail="Page not available")
    return FileResponse(
        page_path,
        media_type="image/png",
        headers=_private_artifact_headers(),
    )


class _LocateTarget(BaseModel):
    text: str
    span_index: Optional[int] = None
    span_type: Optional[str] = "citation"
    band: Optional[str] = None
    reason: Optional[str] = None
    model_score: Optional[float] = None


class _LocateRequest(BaseModel):
    targets: List[_LocateTarget] = []


@app.post("/api/preview/{check_id}/locate")
async def locate_preview_spans(
    check_id: int,
    req: _LocateRequest,
    current_user: UserInfo = Depends(require_user),
):
    """Locate citation-context sentences
    inside this check's source PDF and return their page + normalized rects so
    the frontend can highlight them ON the native page image. Returns
    found=False per target that can't be located (never a fabricated position)."""
    check = await _get_owned_check_or_404(check_id, current_user)
    cache_dir = await _get_configured_cache_dir()
    pdf_path = await _resolve_pdf_path_for_check(check, cache_dir)
    if not pdf_path:
        return {"available": False, "results": []}
    targets = [t.model_dump() for t in (req.targets or [])]
    if not targets:
        return {"available": True, "results": []}
    from backend.thumbnail import locate_text_spans_in_pdf
    results = await asyncio.to_thread(locate_text_spans_in_pdf, pdf_path, targets)
    return {"available": True, "results": results}


def _correction_targets_for_check(check: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Locate the original source for supported, visibly changed correction patches."""
    from backend import export as _export
    refs = _export._as_list(check.get("results")) or _export._as_list(check.get("references"))
    targets: List[Dict[str, Any]] = []
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        cited, corrected = _export._correction_lines(ref)
        if not corrected:
            continue
        if not cited or cited.strip() == corrected.strip():
            # No baseline to strike, or an identical "correction" — skip (no
            # fabricated annotation).
            continue
        # Locate the cited TITLE in the PDF (the most reliably present anchor),
        # but carry the full corrected line as the inserted note.
        anchor = (ref.get("title") or cited).strip()
        if len(anchor) < 8:
            anchor = cited
        targets.append({
            "text": anchor,
            "ref_id": ref.get("index") or ref.get("ref_num"),
            "cited": cited,
            "corrected": corrected,
        })
    return targets


def _annotate_pdf_corrections(pdf_path, targets, marker_shifts, cache_dir, check_id):
    """R19: render the tracked was→should-be changes as REAL PDF annotations.

    For each correction target, locate the cited text via
    ``locate_text_spans_in_pdf`` (the same locator the highlight path uses),
    strike it out and attach a text note carrying the verified corrected line. For inline
    renumber, each ``marker_shifts`` row's OLD marker (e.g. ``[9]``) is located on
    its page and annotated with its NEW form (e.g. ``[10]``).

    Never fabricates a position: a target/marker that can't be located is simply
    skipped. Returns the annotated PDF path, or None when nothing was annotated."""
    try:
        from backend.pdf_annotations import CorrectionMarks
        from backend.pdf_text import PdfPages
        from backend.thumbnail import locate_text_spans_in_pdf
        marks = CorrectionMarks(pdf_path)
        added = 0
        located = locate_text_spans_in_pdf(pdf_path, targets) if targets else []
        for target, place in zip(targets, located):
            if not place.get("found"):
                continue
            for rect in place["rects"]:
                marks.strike_out(place["page"], rect)
                added += 1
            # Attach the corrected line as a sticky text note anchored at the
            # end of the struck text (the should-be side of the change).
            corrected = (target.get("corrected") or "").strip()
            if corrected and place["rects"]:
                marks.note(place["page"], place["rects"][0], "SourceVerifier correction", f"Should be: {corrected}")
        # Inline renumber: annotate each OLD marker with its NEW form.
        pages = PdfPages(pdf_path) if marker_shifts else []
        for sm in (marker_shifts or []):
            if not isinstance(sm, dict):
                continue
            old_m = (sm.get("marker") or "").strip()
            new_m = (sm.get("new_marker") or "").strip()
            if not old_m or not new_m or old_m == new_m:
                continue
            for number, page in enumerate(pages):
                if not page.readable:  # The first occurrence may be there.
                    break
                hits = page.search(old_m)
                if hits:  # annotate the first occurrence only (the marker's offset)
                    marks.strike_out(number, hits[0])
                    marks.note(number, hits[0], "SourceVerifier renumber", f"Renumber: {old_m} -> {new_m}")
                    added += 1
                    break
        if not added:
            return None
        out_dir = os.path.join(cache_dir or os.path.dirname(pdf_path), "annotated")
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, f"{check_id}-corrections.pdf")
        marks.save(out_path)
        return out_path
    except Exception as e:
        logger.warning("PDF correction annotation failed: %s", e)
        return None

@app.get("/api/preview/{check_id}/corrections-annotated-pdf")
async def get_corrections_annotated_pdf(
    check_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """R19 (G2): return the source PDF with the tracked was→should-be corrections
    rendered as REAL PDF annotations — each corrected reference's cited text is
    struck through and a note carries the verified corrected line; inline
    renumber markers are annotated with their new number.

    Returns a clean 404 when the source isn't a PDF or there are no real
    corrections to render (never a blank/fabricated artifact)."""
    check = await _get_owned_check_or_404(check_id, current_user)
    cache_dir = await _get_configured_cache_dir()
    pdf_path = await _resolve_pdf_path_for_check(check, cache_dir)
    if not pdf_path:
        raise HTTPException(status_code=404, detail="No PDF source for this check")
    targets = _correction_targets_for_check(check)

    # Inline-renumber markers to annotate (only when the renumber preview did not
    # abstain). Best-effort: a failure here must not block the strikeout path.
    marker_shifts: List[Dict[str, Any]] = []
    try:
        text = await _extract_paper_text_for_check(check_id, check)
        if text:
            from refchecker.core.inline_citation_checker import renumber_preview
            from backend import export as _export
            refs = _export._as_list(check.get("results")) or _export._as_list(check.get("references"))
            report = await asyncio.to_thread(renumber_preview, text, refs, None)
            if isinstance(report, dict) and not report.get("abstained"):
                marker_shifts = report.get("shifted_markers") or []
    except Exception as e:
        logger.debug("renumber preview for corrections-annotated-pdf failed: %s", e)

    if not targets and not marker_shifts:
        raise HTTPException(status_code=404, detail="No corrections to annotate")

    out_path = await asyncio.to_thread(
        _annotate_pdf_corrections, pdf_path, targets, marker_shifts, str(cache_dir or ""), check_id)
    if not out_path or not os.path.exists(out_path):
        # Nothing could be located on the page -> honest 404, not a 500.
        raise HTTPException(status_code=404, detail="No corrections could be located in the PDF")
    safe = _safe_download_stem(_export_title(check, check_id), f"sourceverifier-{check_id}")
    return FileResponse(out_path, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{safe}-corrections.pdf"'})


@app.get("/api/text/{check_id}")
async def get_pasted_text(check_id: int, current_user: UserInfo = Depends(require_user)):
    """
    Get the pasted text content for a check.
    
    Returns the text file content as plain text for viewing.
    """
    try:
        check = await _get_owned_check_or_404(check_id, current_user)
        
        source_type = check.get('source_type', '')
        paper_source = check.get('paper_source', '')
        
        if source_type != 'text':
            raise HTTPException(status_code=400, detail="This check is not from pasted text")
        
        # paper_source should now be a file path
        if os.path.exists(paper_source):
            return FileResponse(
                paper_source,
                media_type="text/plain; charset=utf-8",
                filename="pasted_bibliography.txt",
                headers=_private_artifact_headers({
                    "Content-Type": "text/plain; charset=utf-8",
                }),
            )
        else:
            # Fallback: if paper_source is the actual text content (legacy)
            from fastapi.responses import PlainTextResponse
            return PlainTextResponse(
                paper_source,
                headers=_private_artifact_headers(),
            )
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting pasted text: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/file/{check_id}")
async def get_uploaded_file(check_id: int, current_user: UserInfo = Depends(require_user)):
    """
    Get the uploaded file content for a check.
    
    Returns the file for viewing/download.
    """
    try:
        check = await _get_owned_check_or_404(check_id, current_user)
        
        source_type = check.get('source_type', '')
        paper_source = check.get('paper_source', '')
        paper_title = check.get('paper_title', 'uploaded_file')
        
        if source_type != 'file':
            raise HTTPException(status_code=400, detail="This check is not from an uploaded file")
        
        if os.path.exists(paper_source):
            # Determine media type based on file extension
            media_type = "application/octet-stream"
            if paper_source.lower().endswith('.pdf'):
                media_type = "application/pdf"
            elif paper_source.lower().endswith('.txt'):
                media_type = "text/plain; charset=utf-8"
            elif paper_source.lower().endswith('.bib'):
                media_type = "text/plain; charset=utf-8"
            elif paper_source.lower().endswith('.tex'):
                media_type = "text/plain; charset=utf-8"
            
            return FileResponse(
                paper_source,
                media_type=media_type,
                filename=paper_title,
                headers=_private_artifact_headers(),
            )
        else:
            raise HTTPException(status_code=404, detail="File no longer exists")
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting uploaded file: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


def _read_cached_paper_text(path: str) -> str:
    """Read a previously-extracted paper-text blob (blocking; call via to_thread)."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as fh:
            return fh.read()
    except Exception:
        return ""


def _read_source_text_file(path: str) -> str:
    """Read local source text with lossy UTF-8 fallback for mixed encodings."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as fh:
            return fh.read()
    except Exception:
        return ""


def _write_cached_paper_text(path: str, text: str) -> None:
    """Atomically persist extracted paper text (blocking; call via to_thread)."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp"
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        # Best-effort cache — a write failure must never break the response.
        pass


def _publish_preview_pdf(render, source: str, pdf_path: str, title: Optional[str]) -> None:
    """Publish only a complete PDF; the render worker owns its temporary files."""
    text_dir = os.path.dirname(pdf_path)
    os.makedirs(text_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=text_dir) as work_dir:
        temp_pdf = os.path.join(work_dir, "preview.pdf")
        render(source, temp_pdf, title)
        if os.path.getsize(temp_pdf) == 0:
            raise ValueError("PDF conversion produced an empty file")
        os.replace(temp_pdf, pdf_path)


@app.get("/api/paper-pdf/{check_id}")
async def get_paper_pdf(check_id: int, current_user: UserInfo = Depends(require_user)):
    """Serve the original source PDF for a check (uploaded file or the PDF cached
    during the check), so the frontend can render it natively with PDF.js.

    Non-PDF sources can render their original text as a PDF. If no preview is
    available, the viewer falls back to the extracted-text view.
    """
    check = await _get_owned_check_or_404(check_id, current_user)
    source_type = check.get('source_type', '') or ''
    paper_source = check.get('paper_source', '') or ''

    pdf_path = None
    # 1) Uploaded local PDF.
    if (source_type == 'file' and paper_source
            and paper_source.lower().endswith('.pdf') and os.path.exists(paper_source)):
        pdf_path = paper_source
    # 2) URL / DOI input — reuse the PDF cached during the check (same artifacts
    #    the text extractor reads, so availability matches the text view).
    if not pdf_path and paper_source:
        try:
            from refchecker.utils.cache_utils import get_cached_artifact_path
            cache_dir = await _get_configured_cache_dir()
            if cache_dir:
                for artifact in ("paper_body.pdf", "paper.pdf"):
                    p = get_cached_artifact_path(str(cache_dir), paper_source, artifact)
                    if p and os.path.exists(p) and os.path.getsize(p) > 0:
                        pdf_path = p
                        break
        except Exception as _e:  # noqa: BLE001
            logger.debug("paper-pdf cache lookup failed: %s", _e)

    if pdf_path:
        return FileResponse(pdf_path, media_type="application/pdf", headers=_private_artifact_headers())

    # 2b) R02 — uploaded office/HTML document: convert the
    #     real document text to a self-contained PDF so the SAME native pdf.js
    #     viewer renders it (highlights + back-links included). Cached as
    #     {check_id}.gen.pdf. Honesty: only the document's own text is rendered.
    if (source_type == 'file' and paper_source and os.path.exists(paper_source)
            and paper_source.lower().endswith(('.docx', '.odt', '.html', '.htm'))):
        try:
            cache_dir = await _get_configured_cache_dir()
            if cache_dir:
                text_dir = os.path.join(str(cache_dir), "paper_text")
                gen_path = os.path.join(text_dir, f"{check_id}.gen.pdf")
                if os.path.exists(gen_path) and os.path.getsize(gen_path) > 0:
                    return FileResponse(gen_path, media_type="application/pdf", headers=_private_artifact_headers())
                from backend.pdf_convert import convert_to_pdf
                title = check.get('title') or check.get('paper_title') or None
                await asyncio.to_thread(_publish_preview_pdf, convert_to_pdf, paper_source, gen_path, title)
                return FileResponse(gen_path, media_type="application/pdf", headers=_private_artifact_headers())
        except DocumentXmlBudgetExceeded as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except Exception as _e:  # noqa: BLE001
            logger.debug("paper-pdf office/HTML conversion failed: %s", _e)
            # fall through to the extracted-text render below

    # 3) No original PDF (pasted text / .tex / .bib / .txt / .md) — render the
    #    extracted body text into a clean, self-contained PDF so the SAME native
    #    pdf.js viewer (with highlights + back-links) is used for every source.
    #    Cached as {check_id}.gen.pdf. Real-data only: the PDF is exactly the
    #    extracted text. Any failure falls through to 404 → the text view.
    try:
        cache_dir = await _get_configured_cache_dir()
        if cache_dir:
            text_dir = os.path.join(str(cache_dir), "paper_text")
            gen_path = os.path.join(text_dir, f"{check_id}.gen.pdf")
            if os.path.exists(gen_path) and os.path.getsize(gen_path) > 0:
                return FileResponse(gen_path, media_type="application/pdf", headers=_private_artifact_headers())
            # Prefer the already-cached extracted text; else extract on demand.
            text = ""
            txt_path = os.path.join(text_dir, f"{check_id}.txt")
            if os.path.exists(txt_path) and os.path.getsize(txt_path) > 0:
                text = await asyncio.to_thread(_read_cached_paper_text, txt_path)
            if not (text or "").strip():
                text = await _extract_paper_text_for_check(check_id, check)
            if (text or "").strip():
                from backend.pdf_convert import text_to_pdf
                # Legacy "Pasted Text" rows get the derived label (B12b). PDFs
                # already cached as {check_id}.gen.pdf keep their old heading.
                title = check.get('title') or display_pasted_text_title(check) or None
                await asyncio.to_thread(_publish_preview_pdf, text_to_pdf, text, gen_path, title)
                return FileResponse(gen_path, media_type="application/pdf", headers=_private_artifact_headers())
    except Exception as _e:  # noqa: BLE001
        logger.debug("paper-pdf text→PDF conversion failed: %s", _e)

    raise HTTPException(status_code=404, detail="No source PDF available for this check")


@app.get("/api/paper-text/{check_id}")
async def get_paper_text(check_id: int, current_user: UserInfo = Depends(require_user)):
    """Return the extracted body text of a check's source document.

    Powers the "view in document" highlighter: the frontend renders this text
    and marks requested citation contexts in place.
    Works for uploaded PDFs/text files AND URL/DOI inputs (via the PDF cached
    during the check). Never throws on a missing source — returns available=False.
    """
    try:
        check = await _get_owned_check_or_404(check_id, current_user)
        source_type = check.get('source_type', '') or ''
        paper_source = check.get('paper_source', '') or ''
        text = ""
        fmt = "text"

        # ── Per-check extracted-text cache ────────────────────────────────
        # PDF text extraction is CPU-bound (5-30s on a big paper) and was
        # re-run on EVERY "View doc" / "View flagged" open — the source of
        # the "extracting document text…" lag. The extracted body never
        # changes for a given check, so memoise it to disk keyed by
        # check_id. First open pays the extraction cost; every later open
        # is an instant file read.
        _text_cache_path = None
        try:
            _cache_dir = await _get_configured_cache_dir()
            if _cache_dir:
                _text_cache_dir = os.path.join(str(_cache_dir), "paper_text")
                _text_cache_path = os.path.join(_text_cache_dir, f"{check_id}.txt")
                if os.path.exists(_text_cache_path) and os.path.getsize(_text_cache_path) > 0:
                    cached = await asyncio.to_thread(_read_cached_paper_text, _text_cache_path)
                    if cached and cached.strip():
                        MAX = 600_000
                        return {
                            "text": cached[:MAX],
                            "format": "cached",
                            "word_count": len(cached.split()),
                            "truncated": len(cached) > MAX,
                            "available": True,
                        }
        except Exception as _e:
            logger.debug("paper-text cache read skipped: %s", _e)

        from backend.refchecker_wrapper import _extract_pdf_text_cli_style

        # 1) Uploaded local file (pdf / txt / bib / tex).
        if source_type == 'file' and paper_source:
            if paper_source.lower().endswith('.pdf') and os.path.exists(paper_source):
                text = await asyncio.to_thread(_extract_pdf_text_cli_style, paper_source, None)
                fmt = "pdf"
            else:
                readable_path = await asyncio.to_thread(_resolve_readable_text_source_path, paper_source)
                if readable_path:
                    text = await asyncio.to_thread(_read_source_text_file, readable_path)

        # 1b) Pasted text / .bib / .bbl / .tex (source_type == 'text'). The body
        #     is saved to a temp file (read it) — or, for an inline paste, IS the
        #     stored string. Without this the DocumentViewer fell through to the
        #     cached-PDF lookup below (no PDF exists for a structured/text
        #     source) and showed "the original document text isn't available".
        if not (text or "").strip() and source_type == 'text' and paper_source:
            if os.path.exists(paper_source):
                if paper_source.lower().endswith('.pdf'):
                    text = await asyncio.to_thread(_extract_pdf_text_cli_style, paper_source, None)
                    fmt = "pdf"
                else:
                    readable_path = await asyncio.to_thread(_resolve_readable_text_source_path, paper_source)
                    if readable_path:
                        text = await asyncio.to_thread(_read_source_text_file, readable_path)
            elif len(paper_source) > 200:
                # The pasted content was stored inline rather than as a file path.
                text = paper_source

        # 2) URL / DOI input — reuse the PDF cached during the check.
        if not (text or "").strip() and paper_source:
            try:
                from refchecker.utils.cache_utils import get_cached_artifact_path
                cache_dir = await _get_configured_cache_dir()
                if cache_dir:
                    for artifact in ("paper_body.pdf", "paper.pdf"):
                        p = get_cached_artifact_path(str(cache_dir), paper_source, artifact)
                        if p and os.path.exists(p) and os.path.getsize(p) > 0:
                            text = await asyncio.to_thread(_extract_pdf_text_cli_style, p, None)
                            fmt = "pdf"
                            break
            except Exception as _e:
                logger.debug("paper-text cache lookup failed: %s", _e)

        text = text or ""
        # Persist the freshly-extracted text so the next open is instant.
        if text.strip() and _text_cache_path:
            try:
                await _keep_paper_text(check_id, _text_cache_path, text)
            except Exception as _e:
                logger.debug("paper-text cache write skipped: %s", _e)
        MAX = 600_000  # cap so a whole book can't bloat the response
        return {
            "text": text[:MAX],
            "format": fmt,
            "word_count": len(text.split()),
            "truncated": len(text) > MAX,
            "available": bool(text.strip()),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting paper text: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/bibliography/{check_id}")
async def get_bibliography_source(check_id: int, current_user: UserInfo = Depends(require_user)):
    """
    Get the bibliography source content (bbl/bib file) for a check.
    
    Returns the bibliography file content as plain text for viewing.
    This is the actual source file used to extract references (from ArXiv source or pasted text).
    """
    try:
        check = await _get_owned_check_or_404(check_id, current_user)
        
        bibliography_source_path = check.get('bibliography_source_path', '')
        extraction_method = check.get('extraction_method', '')
        source_type = check.get('source_type', '')
        paper_source = check.get('paper_source', '')
        
        # First check if we have a saved bibliography source file
        if bibliography_source_path and os.path.exists(bibliography_source_path):
            return FileResponse(
                bibliography_source_path,
                media_type="text/plain; charset=utf-8",
                filename=f"bibliography_{check_id}.{extraction_method or 'txt'}",
                headers=_private_artifact_headers({
                    "Content-Type": "text/plain; charset=utf-8",
                }),
            )
        
        # Fall back to pasted text source if source_type is 'text' and it's bbl/bib
        if source_type == 'text' and extraction_method in ['bbl', 'bib'] and os.path.exists(paper_source):
            return FileResponse(
                paper_source,
                media_type="text/plain; charset=utf-8",
                filename=f"bibliography_{check_id}.{extraction_method}",
                headers=_private_artifact_headers({
                    "Content-Type": "text/plain; charset=utf-8",
                }),
            )
        
        raise HTTPException(status_code=404, detail="Bibliography source not available for this check")
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting bibliography source: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


async def _recheck_settings(
    check: Dict[str, Any], user_id: Optional[int], keys: RecheckRequest,
) -> tuple[Optional[LLMConfigId], Dict[str, Any]]:
    """The profile and the options of run_check that repeat the first run of a saved check."""
    profile_id, (
        provider, model, api_key, endpoint, reasoning_effort, max_tokens, context_length, timeout_seconds,
    ) = await _llm_settings_of_saved_check(check, user_id, keys.llm_config_id, keys.api_key)
    return profile_id, {
        "llm_provider": provider,
        "llm_model": model,
        "api_key": api_key,
        "endpoint": endpoint,
        "use_llm": bool(provider),
        "reasoning_effort": reasoning_effort,
        "max_tokens": max_tokens,
        "context_length": context_length,
        "timeout_seconds": timeout_seconds,
        "semantic_scholar_api_key": await _resolve_semantic_scholar_api_key(keys.semantic_scholar_api_key),
        "google_books_api_key": await _resolve_google_books_api_key(keys.google_books_api_key),
        "paperclip_api_key": await _resolve_paperclip_api_key(keys.paperclip_api_key),
        "springer_nature_api_key": await _resolve_springer_nature_api_key(keys.springer_nature_api_key),
    }


def _lost_source_problem(source: str, source_type: str) -> Optional[str]:
    """Why the stored upload or paste of a check cannot be read again, or None."""
    if source_type not in ("file", "text") or (os.path.isfile(source) and os.path.getsize(source) > 0):
        return None
    if source_type == "text":
        # Very old checks hold the pasted text itself instead of a path.
        is_path = os.path.isabs(source) or os.path.basename(source).startswith("pasted_")
        if source.strip() and ("\n" in source or not is_path):
            return None
        return "The pasted text of this check is no longer stored. Paste the text again in a new check."
    return "The uploaded file of this check is no longer stored. Upload the file again in a new check."


@app.post("/api/recheck/{check_id}")
@_with_source_files
async def recheck(
    check_id: int,
    current_user: UserInfo = Depends(require_user),
    http_request: Request = None,
    keys: Optional[RecheckRequest] = None,
):
    """Re-run a previous check"""
    slot_acquired = False
    try:
        # Get original check
        original = await _get_owned_check_or_404(check_id, current_user)
        user_id = get_user_id_filter(current_user)

        # Generate new session ID
        session_id = str(uuid.uuid4())

        # Determine source type
        source = original["paper_source"]
        source_type = original.get("source_type") or (
            "url" if source.startswith("http") or "arxiv" in source.lower() else "file"
        )
        
        if problem := _lost_source_problem(source, source_type):
            raise HTTPException(status_code=409, detail=problem)
        profile_id, settings = await _recheck_settings(original, user_id, keys or RecheckRequest())

        if not await _acquire_user_check_slot(user_id):
            await _log_usage_event_safe(
                "check.rate_limited",
                current_user=current_user,
                connection=http_request,
                source_type=source_type,
                source_value=source if source_type == "url" else None,
                paper_title=original.get("paper_title"),
                paper_key=original.get("paper_key"),
                source_host=original.get("source_host"),
                status_code=429,
                reason_code="max_concurrent_checks_reached",
                payload={
                    "recheck_of": check_id,
                    "max_checks_per_user": MAX_CHECKS_PER_USER,
                },
            )
            raise HTTPException(
                status_code=429,
                detail=f"Maximum concurrent checks ({MAX_CHECKS_PER_USER}) reached"
            )
        slot_acquired = True
        
        # Create history entry immediately
        new_check_id = await db.create_pending_check(
            paper_title=original.get("paper_title", "Re-checking..."),
            paper_source=source,
            source_type=source_type,
            llm_provider=settings["llm_provider"],
            llm_model=settings["llm_model"],
            llm_config_id=profile_id,
            original_filename=original.get("original_filename"),
            user_id=user_id,
            started_at=utcnow_sqlite(),
            input_bytes=original.get("input_bytes"),
            source_host=original.get("source_host"),
            paper_identifier_type=original.get("paper_identifier_type"),
            paper_identifier_value=original.get("paper_identifier_value"),
            paper_key=original.get("paper_key"),
            batch_size=1,
        )
        await _copy_attachments(check_id, new_check_id)

        await _log_usage_event_safe(
            "check.started",
            current_user=current_user,
            connection=http_request,
            check_id=new_check_id,
            session_id=session_id,
            source_type=source_type,
            source_value=source if source_type == "url" else None,
            paper_title=original.get("paper_title"),
            paper_key=original.get("paper_key"),
            source_host=original.get("source_host"),
            status_code=202,
            payload={
                "recheck_of": check_id,
                "use_llm": settings["use_llm"],
                "llm_provider": settings["llm_provider"],
                "llm_model": settings["llm_model"],
            },
        )

        # Start check in background
        cancel_event = asyncio.Event()
        task = asyncio.create_task(
            run_check(
                session_id,
                new_check_id,
                source,
                source_type,
                cancel_event=cancel_event,
                user_id=user_id,
                **settings,
            )
        )
        slot_acquired = False
        active_checks[session_id] = {"task": task, "cancel_event": cancel_event, "check_id": new_check_id, "user_id": user_id}

        return {
            "session_id": session_id,
            "check_id": new_check_id,
            "message": "Re-check started",
            "original_id": check_id
        }

    except HTTPException:
        if slot_acquired:
            await _release_user_check_slot(user_id)
        raise
    except Exception as e:
        if slot_acquired:
            await _release_user_check_slot(user_id)
        logger.error(f"Error rechecking: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


def _stop_cancelled_scan(active):
    """Signal cancellation without interrupting setup or terminal IO."""
    active["cancel_event"].set()
    if discard := active.get("discard_database_progress"):
        discard()
    if active.get("started") and not active.get("folder_upload") and not active.get("terminalizing"):
        active["task"].cancel()


async def _cancel_active_scan(active) -> bool:
    """Cancel one running scan with its partial snapshot; False if it is no longer in progress.

    Freezes new result frames until SQLite picks the terminal winner and, if
    we win, saves the complete partial snapshot before the worker is stopped.
    """
    async with active.setdefault("progress_lock", asyncio.Lock()):
        scan_rows = active.get("scan_rows")
        snapshot = None
        if scan_rows:
            finished = active["accumulated_results"]
            checked_uids = {row["ref_uid"] for row in finished}
            unchecked = [{**row, "status": "pending"} for uid, row in scan_rows.items() if uid not in checked_uids]
            snapshot = (finished, unchecked)
        if not await db.update_check_status(
            active["check_id"], "cancelled", cancel_reason="user_requested",
            completed_at=utcnow_sqlite(), only_in_progress=True, cancelled_snapshot=snapshot,
        ):
            return False
        _stop_cancelled_scan(active)
    return True


@app.post("/api/cancel/{session_id}")
async def cancel_check(
    session_id: str,
    current_user: UserInfo = Depends(require_user),
    http_request: Request = None,
):
    """Cancel an active check"""
    active = active_checks.get(session_id)
    if not active:
        raise HTTPException(status_code=404, detail="Active check not found")
    user_id = get_user_id_filter(current_user)
    folder_upload = active.get("folder_upload", False)
    if (folder_upload or user_id is not None) and active.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail="Active check not found")
    if not await _cancel_active_scan(active):
        return {"message": "Check already finished", "cancelled": False}
    await _log_usage_event_safe(
        "check.cancel_requested",
        current_user=current_user,
        connection=http_request,
        check_id=active.get("check_id"),
        session_id=session_id,
        batch_id=active.get("batch_id"),
        status_code=202,
        reason_code="user_requested",
    )
    return {"message": "Cancellation requested", "cancelled": True}


# ============ Batch Operations ============

_BATCH_DNS_WORKERS = 8
_BATCH_DNS_TIMEOUT = 5.0
_BATCH_DNS_EXECUTOR = ThreadPoolExecutor(max_workers=_BATCH_DNS_WORKERS, thread_name_prefix="batch-dns")
_BATCH_REMOTE_HOST_ERROR = "The host is not publicly reachable"


async def _remote_source_problems(urls: List[str], skip=frozenset()) -> List[Dict[str, Any]]:
    """Validate each HTTP(S) authority and resolve each distinct host once."""
    hosts: dict[str, list[int]] = {}
    problems: dict[int, str] = {}
    for index, url in enumerate(urls):
        entry = url.strip()
        if index in skip or not entry:
            continue
        try:
            if urlparse(entry).scheme not in {"http", "https"}:
                continue
            host, _port = remote_fetch_endpoint(entry)
        except ValueError as exc:
            logger.info("Batch remote source rejected at index %d: %s", index, exc)
            problems[index] = _BATCH_REMOTE_HOST_ERROR
        else:
            hosts.setdefault(host, []).append(index)

    if hosts:
        loop = asyncio.get_running_loop()
        slots = asyncio.Semaphore(_BATCH_DNS_WORKERS)
        completed = set()

        async def resolve(host: str, indices: list[int]) -> None:
            async with slots:
                try:
                    await loop.run_in_executor(_BATCH_DNS_EXECUTOR, validate_remote_fetch_url, urls[indices[0]].strip())
                except ValueError as exc:
                    logger.info("Batch DNS preflight rejected host %s: %s", host, exc)
                    problems.update(dict.fromkeys(indices, _BATCH_REMOTE_HOST_ERROR))
                completed.add(host)

        try:
            async with asyncio.timeout(_BATCH_DNS_TIMEOUT):
                await asyncio.gather(*(resolve(host, indices) for host, indices in hosts.items()))
        except TimeoutError:
            unresolved = hosts.keys() - completed
            logger.info("Batch DNS preflight timed out with %d unresolved hosts", len(unresolved))
            for host in unresolved:
                problems.update(dict.fromkeys(hosts[host], _BATCH_REMOTE_HOST_ERROR))

    return [{"index": index, "value": urls[index], "reason": problems[index]} for index in sorted(problems)]


@app.post("/api/check/batch")
async def start_batch_check(
    request: BatchUrlsRequest,
    current_user: UserInfo = Depends(require_user),
    http_request: Request = None,
):
    """
    Start a batch of reference checks from a list of URLs/ArXiv IDs.
    
    Returns batch_id and list of individual check sessions.
    """
    try:
        if not request.urls or len(request.urls) == 0:
            raise HTTPException(status_code=400, detail="No URLs provided")

        # Module-level cap (defaults to 1000 in v0.7.42; env-overridable).
        if len(request.urls) > MAX_BATCH_SIZE:
            raise HTTPException(
                status_code=400, 
                detail=f"Batch size exceeds maximum of {MAX_BATCH_SIZE} papers"
            )

        # Refuse the whole batch before creating checks: an entry that is no
        # URL or arXiv ID can only end as an error check.
        invalid = [
            {"index": index, "value": url, "reason": reason}
            for index, url in enumerate(request.urls)
            if url.strip() and (reason := paper_source_problem(url))
        ]
        syntax_rejected = {item["index"] for item in invalid}
        invalid += await _remote_source_problems(request.urls, skip=syntax_rejected)
        invalid.sort(key=lambda item: item["index"])
        if invalid:
            raise HTTPException(
                status_code=422,
                detail={"message": "Some entries are not URLs or arXiv IDs", "invalid": invalid},
            )

        # Generate unique batch ID
        batch_id = str(uuid.uuid4())
        batch_label = request.batch_label or f"Batch of {len(request.urls)} papers"
        started_at = utcnow_sqlite()
        
        user_id = get_user_id_filter(current_user)
        semantic_scholar_api_key = await _resolve_semantic_scholar_api_key(
            request.semantic_scholar_api_key
        )
        paperclip_api_key = await _resolve_paperclip_api_key(request.paperclip_api_key)

        (
            llm_provider,
            llm_model,
            effective_api_key,
            endpoint,
            llm_reasoning_effort,
            llm_max_tokens,
            llm_context_length,
            llm_timeout_seconds,
        ) = await _resolve_llm_config_for_request(
            user_id=user_id,
            use_llm=request.use_llm,
            llm_config_id=request.llm_config_id,
            llm_provider=request.llm_provider,
            llm_model=request.llm_model,
            api_key=request.api_key,
        )
        profile_id = await _used_llm_config_id(
            user_id, request.llm_config_id, llm_provider, llm_model,
        ) if request.use_llm else None
        valid_urls = [u.strip() for u in request.urls if u.strip()]

        # Pre-acquire one slot per URL to enforce per-user rate limit atomically
        slots_needed = len(valid_urls)
        slots_acquired = 0
        for _ in range(slots_needed):
            if not await _acquire_user_check_slot(user_id):
                # Release slots already acquired
                for _ in range(slots_acquired):
                    await _release_user_check_slot(user_id)
                await _log_usage_event_safe(
                    "batch.rate_limited",
                    current_user=current_user,
                    connection=http_request,
                    batch_id=batch_id,
                    source_type="url",
                    status_code=429,
                    reason_code="max_concurrent_checks_reached",
                    payload={
                        "requested_batch_size": slots_needed,
                        "max_checks_per_user": MAX_CHECKS_PER_USER,
                    },
                )
                raise HTTPException(
                    status_code=429,
                    detail=f"Maximum concurrent checks ({MAX_CHECKS_PER_USER}) reached"
                )
            slots_acquired += 1

        await _log_usage_event_safe(
            "batch.started",
            current_user=current_user,
            connection=http_request,
            batch_id=batch_id,
            source_type="url",
            status_code=202,
            payload={
                "batch_size": len(valid_urls),
                "use_llm": request.use_llm,
                "llm_provider": llm_provider if request.use_llm else None,
                "llm_model": llm_model if request.use_llm else None,
                "semantic_scholar_key_present": bool(semantic_scholar_api_key),
                "paperclip_key_present": bool(paperclip_api_key),
            },
        )

        checks = []
        
        for url in valid_urls:
            session_id = str(uuid.uuid4())
            source_identity = infer_paper_identity(url, source_type='url')
            
            # Create pending check entry with batch info
            check_id = await db.create_pending_check(
                paper_title=url,  # Will be updated during processing
                paper_source=url,
                source_type='url',
                llm_provider=llm_provider if request.use_llm else None,
                llm_model=llm_model if request.use_llm else None,
                llm_config_id=profile_id,
                batch_id=batch_id,
                batch_label=batch_label,
                user_id=user_id,
                started_at=started_at,
                input_bytes=len(url.encode("utf-8")),
                source_host=source_identity.get("source_host"),
                paper_identifier_type=source_identity.get("paper_identifier_type"),
                paper_identifier_value=source_identity.get("paper_identifier_value"),
                paper_key=source_identity.get("paper_key"),
                batch_size=len(valid_urls),
            )

            await _log_usage_event_safe(
                "check.started",
                current_user=current_user,
                connection=http_request,
                check_id=check_id,
                session_id=session_id,
                batch_id=batch_id,
                source_type="url",
                source_value=url,
                paper_title=url,
                paper_key=source_identity.get("paper_key"),
                source_host=source_identity.get("source_host"),
                status_code=202,
                payload={
                    "batch_size": len(valid_urls),
                    "use_llm": request.use_llm,
                    "llm_provider": llm_provider if request.use_llm else None,
                    "llm_model": llm_model if request.use_llm else None,
                },
            )
            
            # Start check in background (run_check's finally will release the slot)
            cancel_event = asyncio.Event()
            task = asyncio.create_task(
                run_check(
                    session_id, check_id, url, 'url',
                    llm_provider, llm_model, effective_api_key, endpoint,
                    request.use_llm, cancel_event, user_id,
                    semantic_scholar_api_key=semantic_scholar_api_key,
                    google_books_api_key=request.google_books_api_key,
                    springer_nature_api_key=request.springer_nature_api_key,
                    reasoning_effort=llm_reasoning_effort,
                    max_tokens=llm_max_tokens,
                    context_length=llm_context_length,
                    timeout_seconds=llm_timeout_seconds,
                    paperclip_api_key=paperclip_api_key,
                )
            )
            active_checks[session_id] = {
                "task": task,
                "cancel_event": cancel_event,
                "check_id": check_id,
                "batch_id": batch_id,
                "user_id": user_id,
            }

            checks.append({
                "session_id": session_id,
                "check_id": check_id,
                "source": url
            })
        
        logger.info(f"Started batch {batch_id} with {len(checks)} papers")
        
        return {
            "batch_id": batch_id,
            "batch_label": batch_label,
            "total_papers": len(checks),
            "checks": checks
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error starting batch check: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/check/batch/files")
async def start_batch_check_files(
    files: list[UploadFile] = File(...),
    batch_label: Optional[str] = Form(None),
    llm_config_id: Optional[LLMConfigId] = Form(None),
    llm_provider: str = Form("anthropic"),
    llm_model: Optional[str] = Form(None),
    use_llm: bool = Form(True),
    api_key: Optional[str] = Form(None),
    semantic_scholar_api_key: Optional[str] = Form(None),
    google_books_api_key: Optional[str] = Form(None),
    paperclip_api_key: Optional[str] = Form(None),
    springer_nature_api_key: Optional[str] = Form(None),
    current_user: UserInfo = Depends(require_user),
    http_request: Request = None,
    target_folder_id: Optional[int] = Form(None, gt=0, le=check_folders.MAX_SQLITE_ID),
):
    """
    Start a batch of reference checks from uploaded files.
    
    Accepts multiple files or a single ZIP file containing documents.
    Empty (0-byte) files are not started: they are listed in
    ``skipped_files`` and the other files start normally. A batch whose
    files are all empty is refused with 422 "The files are empty.".
    """
    try:
        batch_label = _form_default_value(batch_label)
        llm_config_id = _form_default_value(llm_config_id)
        llm_provider = _form_default_value(llm_provider)
        llm_model = _form_default_value(llm_model)
        use_llm = _form_default_value(use_llm)
        api_key = _form_default_value(api_key)
        semantic_scholar_api_key = _form_default_value(semantic_scholar_api_key)
        google_books_api_key = _form_default_value(google_books_api_key)
        paperclip_api_key = _form_default_value(paperclip_api_key)
        springer_nature_api_key = _form_default_value(springer_nature_api_key)

        if not files or len(files) == 0:
            raise HTTPException(status_code=400, detail="No files provided")

        # MAX_BATCH_SIZE is the module-level constant (defaults to 1000
        # in v0.7.42; env-overridable).

        # Generate unique batch ID
        batch_id = str(uuid.uuid4())
        started_at = utcnow_sqlite()

        user_id = get_user_id_filter(current_user)
        target_folder_id = _form_default_value(target_folder_id)
        await _validate_upload_folder(target_folder_id, user_id)
        uploads_dir = get_uploads_dir() / str(user_id)
        uploads_dir.mkdir(parents=True, exist_ok=True)
        
        files_to_process = []
        created_paths: list[Path] = []
        # Empty files are skipped one by one (and reported) so they do not
        # sink a batch that also holds valid files; only an all-empty batch
        # is refused with 422.
        skipped_files: list[dict[str, str]] = []
        
        # Check if single ZIP file
        if len(files) == 1 and files[0].filename.lower().endswith('.zip'):
            zip_name = files[0].filename.replace("/", "_").replace("\\", "_")
            zip_path = uploads_dir / f"{batch_id}_{zip_name}"
            await _save_upload_file(files[0], zip_path, MAX_BATCH_ARCHIVE_BYTES)
            created_paths.append(zip_path)
            files_to_process, skipped_files = await _run_upload_worker(
                _extract_zip_batch_files, zip_path, uploads_dir, batch_id, MAX_BATCH_SIZE,
                cleanup_paths=(zip_path,),
                produced_paths=lambda result: (Path(item['path']) for item in result[0]),
            )
            created_paths.extend(Path(file_info['path']) for file_info in files_to_process)
            zip_path.unlink(missing_ok=True)
            created_paths.remove(zip_path)
        else:
            # Process individual files
            total_uploaded_bytes = 0
            for file in files[:MAX_BATCH_SIZE]:
                safe_filename = file.filename.replace("/", "_").replace("\\", "_")
                file_path = uploads_dir / f"{batch_id}_{len(files_to_process) + 1}_{safe_filename}"
                uploaded_bytes = await _save_upload_file(file, file_path, MAX_UPLOAD_FILE_BYTES)
                if uploaded_bytes == 0:
                    file_path.unlink(missing_ok=True)
                    skipped_files.append({"filename": file.filename, "reason": "The file is empty."})
                    continue
                total_uploaded_bytes += uploaded_bytes
                if total_uploaded_bytes > MAX_BATCH_UPLOAD_TOTAL_BYTES:
                    if file_path.exists():
                        file_path.unlink()
                    raise HTTPException(
                        status_code=413,
                        detail=f"Batch upload exceeds maximum total size of {MAX_BATCH_UPLOAD_TOTAL_BYTES // (1024 * 1024)} MB",
                    )
                created_paths.append(file_path)
                
                files_to_process.append({
                    'path': str(file_path),
                    'filename': file.filename
                })
        
        if not files_to_process and skipped_files:
            raise HTTPException(status_code=422, detail="The files are empty.")
        if not files_to_process:
            raise HTTPException(status_code=400, detail="No valid files found")

        semantic_scholar_api_key = await _resolve_semantic_scholar_api_key(
            semantic_scholar_api_key
        )
        paperclip_api_key = await _resolve_paperclip_api_key(paperclip_api_key)

        (
            llm_provider,
            llm_model,
            effective_api_key,
            endpoint,
            llm_reasoning_effort,
            llm_max_tokens,
            llm_context_length,
            llm_timeout_seconds,
        ) = await _resolve_llm_config_for_request(
            user_id=user_id,
            use_llm=use_llm,
            llm_config_id=llm_config_id,
            llm_provider=llm_provider,
            llm_model=llm_model,
            api_key=api_key,
        )
        
        profile_id = await _used_llm_config_id(user_id, llm_config_id, llm_provider, llm_model) if use_llm else None
        label = batch_label or f"Batch of {len(files_to_process)} files"

        # Pre-acquire one slot per file to enforce per-user rate limit atomically
        slots_needed = len(files_to_process)
        slots_acquired = 0
        for _ in range(slots_needed):
            if not await _acquire_user_check_slot(user_id):
                for _ in range(slots_acquired):
                    await _release_user_check_slot(user_id)
                await _log_usage_event_safe(
                    "batch.rate_limited",
                    current_user=current_user,
                    connection=http_request,
                    batch_id=batch_id,
                    source_type="file",
                    status_code=429,
                    reason_code="max_concurrent_checks_reached",
                    payload={
                        "requested_batch_size": slots_needed,
                        "max_checks_per_user": MAX_CHECKS_PER_USER,
                    },
                )
                raise HTTPException(
                    status_code=429,
                    detail=f"Maximum concurrent checks ({MAX_CHECKS_PER_USER}) reached"
                )
            slots_acquired += 1

        await _log_usage_event_safe(
            "batch.started",
            current_user=current_user,
            connection=http_request,
            batch_id=batch_id,
            source_type="file",
            status_code=202,
            payload={
                "batch_size": len(files_to_process),
                "use_llm": use_llm,
                "llm_provider": llm_provider if use_llm else None,
                "llm_model": llm_model if use_llm else None,
                "semantic_scholar_key_present": bool(semantic_scholar_api_key),
                "paperclip_key_present": bool(paperclip_api_key),
                "uploaded_bytes": sum(Path(item['path']).stat().st_size for item in files_to_process if Path(item['path']).exists()),
            },
        )
        
        checks = []
        for file_info in files_to_process:
            session_id = str(uuid.uuid4())
            file_size = Path(file_info['path']).stat().st_size if Path(file_info['path']).exists() else None
            
            check_id = await db.create_pending_check(
                paper_title=file_info['filename'],
                paper_source=file_info['path'],
                source_type='file',
                llm_provider=llm_provider if use_llm else None,
                llm_model=llm_model if use_llm else None,
                llm_config_id=profile_id,
                batch_id=batch_id,
                batch_label=label,
                original_filename=file_info['filename'],
                user_id=user_id,
                started_at=started_at,
                input_bytes=file_size,
                batch_size=len(files_to_process),
                pending_folder_id=target_folder_id,
            )

            await _log_usage_event_safe(
                "check.started",
                current_user=current_user,
                connection=http_request,
                check_id=check_id,
                session_id=session_id,
                batch_id=batch_id,
                source_type="file",
                paper_title=file_info['filename'],
                status_code=202,
                payload={
                    "batch_size": len(files_to_process),
                    "use_llm": use_llm,
                    "llm_provider": llm_provider if use_llm else None,
                    "llm_model": llm_model if use_llm else None,
                    "semantic_scholar_key_present": bool(semantic_scholar_api_key),
                    "input_bytes": file_size,
                    "original_filename_ext": Path(file_info['filename']).suffix.lower(),
                },
            )
            
            cancel_event = asyncio.Event()
            task = asyncio.create_task(
                run_check(
                    session_id, check_id, file_info['path'], 'file',
                    llm_provider, llm_model, effective_api_key, endpoint,
                    use_llm, cancel_event, user_id,
                    semantic_scholar_api_key=semantic_scholar_api_key,
                    google_books_api_key=google_books_api_key,
                    springer_nature_api_key=springer_nature_api_key,
                    reasoning_effort=llm_reasoning_effort,
                    max_tokens=llm_max_tokens,
                    context_length=llm_context_length,
                    timeout_seconds=llm_timeout_seconds,
                    paperclip_api_key=paperclip_api_key,
                    folder_upload=target_folder_id is not None,
                )
            )
            active_checks[session_id] = {
                "task": task,
                "cancel_event": cancel_event,
                "check_id": check_id,
                "batch_id": batch_id,
                "user_id": user_id,
            }
            if target_folder_id is not None:
                active_checks[session_id]["folder_upload"] = True

            checks.append({
                "session_id": session_id,
                "check_id": check_id,
                "source": file_info['filename']
            })
        
        logger.info(f"Started file batch {batch_id} with {len(checks)} files")
        
        return {
            "batch_id": batch_id,
            "batch_label": label,
            "total_papers": len(checks),
            "checks": checks,
            "skipped_files": skipped_files,
        }
    
    except HTTPException:
        for path in locals().get('created_paths', []):
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
        raise
    except Exception as e:
        for path in locals().get('created_paths', []):
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
        logger.error(f"Error starting batch file check: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/batch/{batch_id}")
async def get_batch(batch_id: str, current_user: UserInfo = Depends(require_user)):
    """Get batch summary and all checks in the batch"""
    try:
        summary, checks = await _get_accessible_batch_or_404(batch_id, current_user)
        
        # Add session_id for in-progress checks
        for check in checks:
            if check.get("status") == "in_progress":
                session_id = _session_id_for_check(check["id"])
                if session_id:
                    check["session_id"] = session_id
        
        return {
            **summary,
            "checks": checks
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting batch: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/cancel/batch/{batch_id}")
async def cancel_batch(
    batch_id: str,
    current_user: UserInfo = Depends(require_user),
    http_request: Request = None,
):
    """Cancel all active checks in a batch.

    v0.7.51: DB flip FIRST, then task.cancel() — previously the task
    cancellation could race the DB update. A child task might finish
    its current await between the cancel_event being set and the DB
    update, write its own status='completed' row, and end up
    NOT-cancelled. Reversing the order means any subsequent DB write
    from a still-running task hits a row that's already 'cancelled',
    so the task's status update becomes a no-op.
    """
    try:
        user_id = get_user_id_filter(current_user)
        await _get_owned_batch_or_404(batch_id, current_user)
        # Running children first, each like cancel_check: under its
        # progress_lock the DB flip stores the partial snapshot, so no result
        # frame slips in between and the checked rows survive.
        children = [meta for meta in list(active_checks.values()) if meta.get("batch_id") == batch_id]
        stopped = set()
        for meta in children:
            if await _cancel_active_scan(meta):
                stopped.add(meta["check_id"])
        # Then flip the rest — covers queued/pending children that haven't
        # yet acquired a concurrency slot, and stops any running task's
        # next status write from racing past us.
        cancelled_ids = await db.cancel_batch(batch_id, user_id=user_id, return_ids=True)
        for meta in list(active_checks.values()):
            if meta.get("batch_id") == batch_id and meta.get("check_id") in cancelled_ids:
                _stop_cancelled_scan(meta)
                stopped.add(meta["check_id"])
        cancelled_ids |= stopped
        db_cancelled = len(cancelled_ids)
        cancelled_sessions = len(stopped)
        
        logger.info(f"Cancelled batch {batch_id}: {cancelled_sessions} active, {db_cancelled} in DB")
        await _log_usage_event_safe(
            "batch.cancel_requested",
            current_user=current_user,
            connection=http_request,
            batch_id=batch_id,
            status_code=202,
            reason_code="user_requested",
            payload={
                "cancelled_active": cancelled_sessions,
                "cancelled_pending": db_cancelled,
            },
        )
        
        return {
            "message": "Batch cancellation requested",
            "batch_id": batch_id,
            "cancelled_active": cancelled_sessions,
            "cancelled_pending": db_cancelled
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error cancelling batch: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/batch/{batch_id}")
@_with_source_files
async def delete_batch(batch_id: str, current_user: UserInfo = Depends(require_user)):
    """Delete all checks in a batch"""
    try:
        user_id = get_user_id_filter(current_user)
        await _get_owned_batch_or_404(batch_id, current_user)
        # First cancel any active checks
        for session_id, meta in list(active_checks.items()):
            if meta.get("batch_id") == batch_id and (user_id is None or meta.get("user_id") == user_id):
                meta["cancel_event"].set()
                meta["task"].cancel()
                active_checks.pop(session_id, None)
        
        # Delete from database
        deleted = await db.delete_batch(batch_id, user_id=user_id)
        deleted_count = len(deleted)
        
        if deleted_count == 0:
            raise HTTPException(status_code=404, detail="Batch not found")
        
        logger.info(f"Deleted batch {batch_id}: {deleted_count} checks")
        await _delete_unused_attachments()
        await _delete_check_files(deleted)
        
        return {
            "message": "Batch deleted successfully",
            "batch_id": batch_id,
            "deleted_count": deleted_count
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting batch: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.patch("/api/batch/{batch_id}")
async def update_batch_label(batch_id: str, update: BatchLabelUpdate, current_user: UserInfo = Depends(require_user)):
    """Update a batch's label and/or share it with a team (R26).

    Only the owner may mutate a batch, so this stays on the owner-scoped DB
    helpers. ``team_id`` semantics: ``None`` leaves the share unchanged; ``0``
    unshares; a positive id shares the whole batch with that team (the caller
    must be a member of it)."""
    try:
        user_id = get_user_id_filter(current_user)
        touched = False

        if update.batch_label is not None:
            label_ok = await db.update_batch_label(batch_id, update.batch_label, user_id=user_id)
            if not label_ok:
                raise HTTPException(status_code=404, detail="Batch not found")
            touched = True

        if update.team_id is not None:
            # Owner must belong to the team they're sharing with. user_id is None
            # in single-user mode, where there are no teams to share to.
            new_team_id: Optional[int] = update.team_id if update.team_id else None
            if new_team_id is not None:
                if user_id is None or not await db.is_team_member(new_team_id, current_user.id):
                    raise HTTPException(status_code=403, detail="You are not a member of that team")
            shared = await db.set_batch_team(batch_id, new_team_id, user_id=user_id)
            if shared == 0:
                raise HTTPException(status_code=404, detail="Batch not found")
            touched = True

        if not touched:
            raise HTTPException(status_code=400, detail="Nothing to update")

        # Keep the historical message so existing callers/tests stay green.
        return {"message": "Batch label updated successfully"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating batch: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/recheck/batch/{batch_id}")
@_with_source_files
async def recheck_batch(
    batch_id: str,
    current_user: UserInfo = Depends(require_user),
    keys: Optional[RecheckRequest] = None,
):
    """Re-run all checks in a batch"""
    user_id = get_user_id_filter(current_user)
    slots_acquired = 0
    try:
        # Get original batch checks
        original_checks = await db.get_batch_checks(batch_id, user_id=user_id)
        if not original_checks:
            raise HTTPException(status_code=404, detail="Batch not found")

        # Validate every source and profile before creating any new checks.
        runs = []
        keys = keys or RecheckRequest()
        for original in original_checks:
            source_type = original.get("source_type") or "url"
            if problem := _lost_source_problem(original["paper_source"], source_type):
                name = original.get("original_filename") or original.get("paper_title")
                raise HTTPException(status_code=409, detail=f"{name}: {problem}")
            runs.append((original, source_type, *await _recheck_settings(original, user_id, keys)))

        for _ in runs:
            if not await _acquire_user_check_slot(user_id):
                raise HTTPException(429, f"Maximum concurrent checks ({MAX_CHECKS_PER_USER}) reached")
            slots_acquired += 1

        # Create new batch
        new_batch_id = str(uuid.uuid4())
        original_label = original_checks[0].get("batch_label", "Re-checked batch")
        new_label = f"Re-check: {original_label}"
        
        checks = []
        for original, source_type, profile_id, settings in runs:
            session_id = str(uuid.uuid4())
            source = original["paper_source"]

            check_id = await db.create_pending_check(
                paper_title=original.get("paper_title", "Re-checking..."),
                paper_source=source,
                source_type=source_type,
                llm_provider=settings["llm_provider"],
                llm_model=settings["llm_model"],
                llm_config_id=profile_id,
                batch_id=new_batch_id,
                batch_label=new_label,
                original_filename=original.get("original_filename"),
                user_id=user_id,
            )
            await _copy_attachments(original["id"], check_id)

            cancel_event = asyncio.Event()
            task = asyncio.create_task(
                run_check(
                    session_id, check_id, source, source_type,
                    cancel_event=cancel_event, user_id=user_id, **settings,
                )
            )
            slots_acquired -= 1  # run_check releases its own slot
            active_checks[session_id] = {
                "task": task,
                "cancel_event": cancel_event,
                "check_id": check_id,
                "batch_id": new_batch_id,
                "user_id": user_id,
            }
            
            checks.append({
                "session_id": session_id,
                "check_id": check_id,
                "original_id": original["id"],
                "source": source
            })
        
        logger.info(f"Re-started batch {batch_id} as {new_batch_id} with {len(checks)} papers")
        
        return {
            "batch_id": new_batch_id,
            "batch_label": new_label,
            "original_batch_id": batch_id,
            "total_papers": len(checks),
            "checks": checks
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error rechecking batch: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        for _ in range(slots_acquired):
            await _release_user_check_slot(user_id)


# ============ End Batch Operations ============


@app.delete("/api/history/{check_id}")
@_with_source_files
async def delete_check(
    check_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """Delete a check from history"""
    try:
        user_id = get_user_id_filter(current_user)
        # First stop a running scan, which would store its bibliography after the deletion.
        for meta in list(active_checks.values()):
            if meta.get("check_id") == check_id and (user_id is None or meta.get("user_id") == user_id):
                _stop_cancelled_scan(meta)
        deleted = await db.delete_check(check_id, user_id=user_id)
        if deleted:
            await _delete_unused_attachments()
            await _delete_check_files(deleted)
            return {"message": "Check deleted successfully"}
        else:
            raise HTTPException(status_code=404, detail="Check not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting check: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.patch("/api/history/{check_id}")
async def update_check_label(
    check_id: int,
    update: CheckLabelUpdate,
    current_user: UserInfo = Depends(require_user),
):
    """Update the custom label for a check"""
    try:
        user_id = get_user_id_filter(current_user)
        success = await db.update_check_label(check_id, update.custom_label, user_id=user_id)
        if success:
            return {"message": "Label updated successfully"}
        else:
            raise HTTPException(status_code=404, detail="Check not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating label: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# LLM Configuration endpoints

@app.get("/api/llm-configs")
async def get_llm_configs(current_user: UserInfo = Depends(require_user)):
    """Get all LLM configurations (API keys are not returned)"""
    try:
        user_id = get_user_id_filter(current_user)
        configs = await db.get_llm_configs(user_id=user_id)
        return _merge_env_llm_configs(configs)
    except Exception as e:
        logger.error(f"Error getting LLM configs: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/llm-configs")
async def create_llm_config(
    config: LLMConfigCreate,
    current_user: UserInfo = Depends(require_user),
):
    """Create a new LLM configuration"""
    try:
        user_id = get_user_id_filter(current_user)
        _ensure_allowed_web_llm_provider(config.provider)
        # In single-user mode, store the API key in the database
        store_key = config.api_key if not is_multiuser_mode() else None
        if not store_key:
            store_key = await _reuse_provider_key_for_new_config(
                provider=config.provider,
                user_id=user_id,
            )
        is_local_provider = _normalize_llm_provider_name(config.provider) in {"vllm", "lmstudio"}
        if not is_multiuser_mode() and (store_key or is_local_provider):
            await _validate_llm_connection_or_raise(
                provider=config.provider,
                model=config.model,
                api_key=store_key,
                endpoint=config.endpoint,
                reasoning_effort=config.reasoning_effort,
                max_tokens=config.max_tokens,
                context_length=config.context_length,
                timeout_seconds=config.timeout_seconds,
            )
        config_id = await db.create_llm_config(
            name=config.name,
            provider=config.provider,
            model=config.model,
            endpoint=config.endpoint,
            reasoning_effort=config.reasoning_effort,
            max_tokens=config.max_tokens,
            context_length=config.context_length,
            timeout_seconds=config.timeout_seconds,
            api_key=store_key,
            user_id=user_id,
        )
        created = {
            "id": config_id,
            "name": config.name,
            "provider": config.provider,
            "model": config.model,
            "endpoint": config.endpoint,
            "reasoning_effort": config.reasoning_effort,
            "max_tokens": config.max_tokens,
            "context_length": config.context_length,
            "timeout_seconds": config.timeout_seconds,
            "is_default": False,
            "has_key": bool(store_key),
        }
        return _merge_env_llm_configs([created])[0]
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating LLM config: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.put("/api/llm-configs/{config_id}")
async def update_llm_config(
    config_id: int,
    config: LLMConfigUpdate,
    current_user: UserInfo = Depends(require_user),
):
    """Update an existing LLM configuration"""
    try:
        user_id = get_user_id_filter(current_user)
        if config.provider is not None:
            _ensure_allowed_web_llm_provider(config.provider)
        existing_config = await db.get_llm_config_by_id(config_id, user_id=user_id)
        if not existing_config:
            raise HTTPException(status_code=404, detail="Config not found")

        # In single-user mode, store the API key in the database
        store_key = config.api_key if not is_multiuser_mode() else None
        validation_provider = config.provider or existing_config.get('provider')
        validation_model = config.model if config.model is not None else existing_config.get('model')
        validation_endpoint = config.endpoint if config.endpoint is not None else existing_config.get('endpoint')
        validation_reasoning_effort = (
            config.reasoning_effort
            if config.reasoning_effort is not None
            else existing_config.get('reasoning_effort')
        )
        max_tokens_supplied = "max_tokens" in config.model_fields_set
        context_length_supplied = "context_length" in config.model_fields_set
        timeout_seconds_supplied = "timeout_seconds" in config.model_fields_set
        validation_max_tokens = (
            config.max_tokens
            if max_tokens_supplied
            else existing_config.get('max_tokens')
        )
        validation_context_length = (
            config.context_length
            if context_length_supplied
            else existing_config.get('context_length')
        )
        validation_timeout_seconds = (
            config.timeout_seconds
            if timeout_seconds_supplied
            else existing_config.get('timeout_seconds')
        )
        validation_key = store_key or existing_config.get('api_key')
        provider_changed = config.provider is not None and config.provider != existing_config.get('provider')
        model_changed = config.model is not None and config.model != existing_config.get('model')
        endpoint_changed = config.endpoint is not None and config.endpoint != existing_config.get('endpoint')
        reasoning_changed = (
            config.reasoning_effort is not None
            and config.reasoning_effort != existing_config.get('reasoning_effort')
        )
        max_tokens_changed = (
            max_tokens_supplied
            and config.max_tokens != existing_config.get('max_tokens')
        )
        context_length_changed = (
            context_length_supplied
            and config.context_length != existing_config.get('context_length')
        )
        timeout_seconds_changed = (
            timeout_seconds_supplied
            and config.timeout_seconds != existing_config.get('timeout_seconds')
        )
        key_changed = bool(store_key)
        is_local_provider = _normalize_llm_provider_name(validation_provider) in {"vllm", "lmstudio"}
        should_validate = (
            not is_multiuser_mode()
            and (validation_key or is_local_provider)
            and (
                provider_changed
                or model_changed
                or endpoint_changed
                or reasoning_changed
                or max_tokens_changed
                or context_length_changed
                or timeout_seconds_changed
                or key_changed
            )
        )
        if should_validate:
            await _validate_llm_connection_or_raise(
                provider=validation_provider,
                model=validation_model,
                api_key=validation_key,
                endpoint=validation_endpoint,
                reasoning_effort=validation_reasoning_effort,
                max_tokens=validation_max_tokens,
                context_length=validation_context_length,
                timeout_seconds=validation_timeout_seconds,
            )
        success = await db.update_llm_config(
            config_id=config_id,
            name=config.name,
            provider=config.provider,
            model=config.model,
            endpoint=config.endpoint,
            reasoning_effort=config.reasoning_effort,
            max_tokens=config.max_tokens,
            context_length=config.context_length,
            timeout_seconds=config.timeout_seconds,
            clear_max_tokens=max_tokens_supplied and config.max_tokens is None,
            clear_context_length=context_length_supplied and config.context_length is None,
            clear_timeout_seconds=timeout_seconds_supplied and config.timeout_seconds is None,
            api_key=store_key,
            user_id=user_id,
        )
        if success:
            # Get updated config
            updated = await db.get_llm_configs(user_id=user_id)
            updated_config = next((c for c in _merge_env_llm_configs(updated) if c["id"] == config_id), None)
            return updated_config or {"id": config_id, "message": "Updated"}
        else:
            raise HTTPException(status_code=404, detail="Config not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating LLM config: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/llm-configs/{config_id}")
async def delete_llm_config(
    config_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """Delete an LLM configuration"""
    try:
        user_id = get_user_id_filter(current_user)
        success = await db.delete_llm_config(config_id, user_id=user_id)
        if success:
            return {"message": "Config deleted successfully"}
        else:
            raise HTTPException(status_code=404, detail="Config not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting LLM config: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/llm-configs/{config_id}/set-default")
async def set_default_llm_config(
    config_id: LLMConfigId,
    current_user: UserInfo = Depends(require_user),
):
    """Set an LLM configuration as the default"""
    try:
        if _is_env_llm_config_id(config_id):
            if _env_llm_config_from_id(config_id):
                return {"message": "Environment config selected"}
            raise HTTPException(status_code=404, detail="Config not found")
        user_id = get_user_id_filter(current_user)
        success = await db.set_default_llm_config(int(config_id), user_id=user_id)
        if success:
            return {"message": "Default config set successfully"}
        else:
            raise HTTPException(status_code=404, detail="Config not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error setting default config: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/llm-configs/validate")
async def validate_llm_config(
    config: LLMConfigValidate,
    current_user: UserInfo = Depends(require_user),
):
    """
    Validate an LLM configuration by making a test API call.
    Returns success or error message.
    """
    _ensure_allowed_web_llm_provider(config.provider)
    _refuse_server_key_for_user_endpoint(config.provider, config.model, config.endpoint, config.api_key)

    # Map providers to their required packages
    PROVIDER_PACKAGES = {
        "anthropic": ("anthropic", "pip install anthropic"),
        "openai": ("openai", "pip install openai"),
        "google": ("google.genai", "pip install google-genai"),
        "gemini": ("google.genai", "pip install google-genai"),
    }
    
    # Check if required package is installed for this provider
    provider_lower = config.provider.lower()
    if provider_lower in PROVIDER_PACKAGES:
        module_name, install_cmd = PROVIDER_PACKAGES[provider_lower]
        try:
            __import__(module_name.split('.')[0])
        except ImportError:
            raise HTTPException(
                status_code=400, 
                detail=f"The '{config.provider}' provider requires the '{module_name.split('.')[0]}' package. "
                       f"Please install it with: {install_cmd}"
            )
    
    try:
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
        from refchecker.llm.base import create_llm_provider
        
        # Build config
        llm_config = {}
        if config.model:
            llm_config['model'] = config.model
        if config.api_key:
            llm_config['api_key'] = config.api_key
        if config.endpoint:
            llm_config['endpoint'] = config.endpoint
        if config.reasoning_effort:
            llm_config['reasoning_effort'] = config.reasoning_effort
        if config.max_tokens:
            llm_config['max_tokens'] = config.max_tokens
        if config.context_length:
            llm_config['context_length'] = config.context_length
        if config.timeout_seconds:
            llm_config['timeout_seconds'] = config.timeout_seconds
        
        # Try to create provider
        provider = create_llm_provider(config.provider, llm_config)
        if not provider:
            raise HTTPException(status_code=400, detail=f"Failed to create {config.provider} provider")
        
        # Check if provider is available (has required client initialized)
        if hasattr(provider, 'is_available') and not provider.is_available():
            # Provider was created but client failed to initialize
            if provider_lower in PROVIDER_PACKAGES:
                _, install_cmd = PROVIDER_PACKAGES[provider_lower]
                raise HTTPException(
                    status_code=400,
                    detail=f"Provider '{config.provider}' is not available. "
                           f"Make sure the required package is installed: {install_cmd}"
                )
            raise HTTPException(status_code=400, detail=f"Provider '{config.provider}' is not available")
        
        # Make a simple test call using _call_llm
        test_response = provider._call_llm("Respond with only the word 'ok'.")
        
        # If we get here without an exception, the API key and model are valid.
        # Some models return empty text for trivial prompts (e.g. when a
        # system prompt tells them to extract references), so we treat
        # empty-but-no-error as success.
        return {"valid": True, "message": "Connection successful"}
            
    except HTTPException:
        raise
    except Exception as e:
        from refchecker.config.settings import resolve_api_key

        error_msg = str(e)
        error_lower = error_msg.lower()
        shown = without_key(error_msg, config.api_key, resolve_api_key(config.provider))
        logger.error(f"LLM validation failed: {shown}")

        # 429 / quota / rate-limit errors mean the key IS valid but the
        # account has a billing or rate issue.  Return success with a warning
        # so the user can still save the config.
        # NOTE: match "rate limit" / "rate-limit" instead of bare "rate" to
        # avoid false positives (e.g. "generateContent" contains "rate").
        if "429" in error_msg or "quota" in error_lower or "exceeded" in error_lower or "rate limit" in error_lower or "rate-limit" in error_lower or "rate_limit" in error_lower or "billing" in error_lower:
            warning = "API key is valid, but the account has a quota or rate-limit issue. Check your plan and billing details."
            logger.info(f"LLM validation passed with warning: {warning}")
            return {"valid": True, "message": "Connection validated (with warning)", "warning": warning}
        elif _is_invalid_model_error(e):
            raise HTTPException(status_code=400, detail=f"Invalid model name. The model '{config.model}' was not found.")
        elif "401" in error_msg or "unauthorized" in error_lower or "invalid" in error_lower and "api" in error_lower and "key" in error_lower:
            raise HTTPException(status_code=400, detail="Invalid API key")
        elif "'NoneType'" in error_msg:
            # This usually means the provider library isn't installed
            if provider_lower in PROVIDER_PACKAGES:
                _, install_cmd = PROVIDER_PACKAGES[provider_lower]
                raise HTTPException(
                    status_code=400,
                    detail=f"The '{config.provider}' provider requires additional packages. "
                           f"Please install with: {install_cmd}"
                )
            raise HTTPException(status_code=400, detail=f"Provider initialization failed. Check that required packages are installed.")
        else:
            raise HTTPException(status_code=400, detail=f"Validation failed: {shown}")


# Semantic Scholar API Key endpoints

class SemanticScholarKeyUpdate(BaseModel):
    api_key: str


class SemanticScholarKeyValidate(BaseModel):
    api_key: str


class GoogleBooksKeyUpdate(BaseModel):
    api_key: str


class GoogleBooksKeyValidate(BaseModel):
    api_key: str


class SpringerNatureKeyUpdate(BaseModel):
    api_key: str


class SpringerNatureKeyValidate(BaseModel):
    api_key: str


# Single source of truth for the metadata-provider API keys: which environment
# variables supply them, where single-user mode stores them, and how their
# status is described. The resolvers (used during checks) and the status
# endpoints (used by Settings -> API Keys) both read this table, so the UI
# always reports the key that a check would actually use.
_PROVIDER_KEY_SPECS: Dict[str, Dict[str, Any]] = {
    "semantic_scholar": {
        "env_vars": ("SEMANTIC_SCHOLAR_API_KEY",),
        "db_key": "semantic_scholar_api_key",
        "env_message_multiuser": "Semantic Scholar API key provided by the server environment and used for all sessions",
        "missing_storage_multiuser": "browser-only",
        "missing_message_multiuser": "Semantic Scholar API keys are encrypted in the browser cache and are not stored on the server",
        "env_message": "Semantic Scholar API key provided by the server environment",
        "database_message": "Semantic Scholar API keys are encrypted in the local SourceVerifier database",
    },
    "google_books": {
        "env_vars": ("GOOGLE_BOOKS_API_KEY",),
        "db_key": "google_books_api_key",
        "env_message_multiuser": "Google Books API key provided by the server environment and used for all sessions",
        "missing_storage_multiuser": "browser-only",
        "missing_message_multiuser": "Google Books API keys are encrypted in the browser cache and are not stored on the server",
        "env_message": "Google Books API key provided by the server environment",
        "database_message": "Google Books API keys are encrypted in the local SourceVerifier database",
    },
    "springer_nature": {
        "env_vars": ("SPRINGER_NATURE_API_KEY", "SPRINGER_API_KEY"),
        "db_key": "springer_nature_api_key",
        "env_message_multiuser": "Springer Nature API key provided by the server environment",
        "missing_storage_multiuser": "environment-only",
        "missing_message_multiuser": "A server administrator must configure SPRINGER_NATURE_API_KEY",
        "env_message": "Springer Nature API key provided by the server environment",
        "database_message": "Springer Nature API key is encrypted in the local SourceVerifier database",
    },
    "paperclip": {
        "env_vars": ("PAPERCLIP_API_KEY",),
        "db_key": "paperclip_api_key",
        "env_message_multiuser": "Paperclip API key provided by the server environment and used for all sessions",
        "missing_storage_multiuser": "browser-only",
        "missing_message_multiuser": "Paperclip API keys are stored in the browser cache only",
        "env_message": "Paperclip API key provided by the server environment",
        "database_message": (
            "Paperclip API key saved encrypted in the local SourceVerifier database. "
            "The next check automatically enables the Paperclip secondary tier."
        ),
    },
}


# Env vars this process set itself to mirror a single-user database key (so
# checkers that read os.environ pick it up). Maps env var -> mirrored value.
# These are database keys, not deployment-provided environment keys.
_MIRRORED_PROVIDER_ENV: Dict[str, str] = {}


def _provider_env_api_key(provider: str) -> Optional[str]:
    """Return the provider key from the process environment, if any."""
    for env_var in _PROVIDER_KEY_SPECS[provider]["env_vars"]:
        value = os.getenv(env_var)
        if value:
            return value
    return None


def _external_provider_env_api_key(provider: str) -> Optional[str]:
    """Return the key the deployment put in the environment (env_file, shell),
    ignoring values this process mirrored from the database."""
    for env_var in _PROVIDER_KEY_SPECS[provider]["env_vars"]:
        value = os.getenv(env_var)
        if value and _MIRRORED_PROVIDER_ENV.get(env_var) != value:
            return value
    return None


def _mirror_provider_key_to_env(provider: str, api_key: str) -> bool:
    """Expose a single-user database key via os.environ for the checkers.

    A deployment-provided environment key takes precedence (as in
    :func:`_resolve_provider_api_key`) and is never overwritten."""
    if _external_provider_env_api_key(provider):
        return False
    env_var = _PROVIDER_KEY_SPECS[provider]["env_vars"][0]
    os.environ[env_var] = api_key
    _MIRRORED_PROVIDER_ENV[env_var] = api_key
    return True


def _clear_mirrored_provider_key(provider: str) -> None:
    """Undo :func:`_mirror_provider_key_to_env`, leaving deployment keys intact."""
    env_var = _PROVIDER_KEY_SPECS[provider]["env_vars"][0]
    mirrored = _MIRRORED_PROVIDER_ENV.pop(env_var, None)
    if mirrored is not None and os.environ.get(env_var) == mirrored:
        os.environ.pop(env_var, None)


async def _resolve_provider_api_key(provider: str, api_key: Optional[str]) -> Optional[str]:
    """Use a per-request browser key first, then env, then the single-user stored key.

    Like the env-provided LLM keys, a server environment key serves every
    session in multi-user mode; the database is only consulted in single-user mode."""
    if api_key:
        return api_key
    env_api_key = _provider_env_api_key(provider)
    if env_api_key:
        return env_api_key
    if is_multiuser_mode():
        return None
    return await db.get_setting(_PROVIDER_KEY_SPECS[provider]["db_key"])


async def _provider_key_status(provider: str) -> Dict[str, Any]:
    """Describe the server-side key a check would use, mirroring
    :func:`_resolve_provider_api_key` (env before database)."""
    spec = _PROVIDER_KEY_SPECS[provider]
    has_env_key = _external_provider_env_api_key(provider) is not None
    if is_multiuser_mode():
        if has_env_key:
            return {"has_key": True, "storage": "environment", "message": spec["env_message_multiuser"]}
        return {
            "has_key": False,
            "storage": spec["missing_storage_multiuser"],
            "message": spec["missing_message_multiuser"],
        }
    if has_env_key:
        return {"has_key": True, "storage": "environment", "message": spec["env_message"]}
    return {
        "has_key": await db.has_setting(spec["db_key"]),
        "storage": "database",
        "message": spec["database_message"],
    }


async def _resolve_semantic_scholar_api_key(api_key: Optional[str]) -> Optional[str]:
    return await _resolve_provider_api_key("semantic_scholar", api_key)


async def _resolve_google_books_api_key(api_key: Optional[str]) -> Optional[str]:
    return await _resolve_provider_api_key("google_books", api_key)


async def _resolve_paperclip_api_key(api_key: Optional[str]) -> Optional[str]:
    return await _resolve_provider_api_key("paperclip", api_key)


async def _resolve_springer_nature_api_key(api_key: Optional[str]) -> Optional[str]:
    return await _resolve_provider_api_key("springer_nature", api_key)


@app.post("/api/settings/semantic-scholar/validate")
async def validate_semantic_scholar_key(
    data: SemanticScholarKeyValidate,
    current_user: UserInfo = Depends(require_user),
):
    """
    Validate a Semantic Scholar API key by making a test API call.
    Returns success or error message.
    """
    import httpx
    
    try:
        if not data.api_key or not data.api_key.strip():
            raise HTTPException(status_code=400, detail="API key cannot be empty")
        
        api_key = data.api_key.strip()
        
        # Test the API key by making a simple search query
        # Using the paper search endpoint with a minimal query
        url = "https://api.semanticscholar.org/graph/v1/paper/search"
        headers = {
            "Accept": "application/json",
            "x-api-key": api_key
        }
        params = {
            "query": "test",
            "limit": 1,
            "fields": "title"
        }
        
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(url, headers=headers, params=params)
        
        if response.status_code == 200:
            return {"valid": True, "message": "API key is valid"}
        elif response.status_code == 401:
            raise HTTPException(status_code=400, detail="Invalid API key")
        elif response.status_code == 403:
            # S2 fronts its API with AWS API Gateway, which answers 403
            # ForbiddenException for a key that is syntactically fine but not
            # currently active on a usage plan. In practice that means the key
            # was revoked (S2 prunes unused keys), regenerated, or has not
            # finished activating yet — NOT that the user mistyped it. Saying
            # "Invalid API key" here sends people off hunting for a typo that
            # isn't there, so be explicit about what to check instead.
            raise HTTPException(
                status_code=400,
                detail=(
                    "Semantic Scholar rejected this key (HTTP 403). The key format looks "
                    "fine, so it is most likely not active: newly issued keys can take up "
                    "to a day to start working, and S2 revokes keys that go unused or that "
                    "have been regenerated. Verify the current key on your S2 account page, "
                    "or request a new one at semanticscholar.org/product/api. SourceVerifier "
                    "works without this key — it just runs slower."
                ),
            )
        elif response.status_code == 429:
            # Rate limited but key is valid
            return {"valid": True, "message": "API key is valid (rate limited)"}
        else:
            raise HTTPException(
                status_code=400, 
                detail=f"API validation failed with status {response.status_code}"
            )
            
    except HTTPException:
        raise
    except httpx.TimeoutException:
        raise HTTPException(status_code=400, detail="Connection timed out. Please try again.")
    except httpx.RequestError as e:
        logger.error(f"Semantic Scholar validation request error: {e}")
        raise HTTPException(status_code=400, detail=f"Connection error: {str(e)}")
    except Exception as e:
        logger.error(f"Semantic Scholar validation failed: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail=f"Validation failed: {str(e)}")


@app.get("/api/settings/semantic-scholar")
async def get_semantic_scholar_key_status(current_user: UserInfo = Depends(require_user)):
    """Return Semantic Scholar API key storage status for the current mode."""
    return await _provider_key_status("semantic_scholar")


@app.put("/api/settings/semantic-scholar")
async def set_semantic_scholar_key(
    data: SemanticScholarKeyUpdate,
    current_user: UserInfo = Depends(require_user),
):
    """Store the Semantic Scholar key in single-user mode only."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Semantic Scholar API keys are encrypted in the browser cache and are not stored on the server",
        )
    api_key = (data.api_key or "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="API key cannot be empty")
    await db.set_setting("semantic_scholar_api_key", api_key)
    return {
        "has_key": True,
        "storage": "database",
        "message": "Semantic Scholar API key saved encrypted in the local SourceVerifier database",
    }


@app.delete("/api/settings/semantic-scholar")
async def delete_semantic_scholar_key(current_user: UserInfo = Depends(require_user)):
    """Delete the single-user stored Semantic Scholar key."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Semantic Scholar API keys are encrypted in the browser cache and are not stored on the server",
        )
    await db.delete_setting("semantic_scholar_api_key")
    return {
        "has_key": False,
        "storage": "database",
        "message": "Semantic Scholar API key removed from the local SourceVerifier database",
    }


@app.post("/api/settings/google-books/validate")
async def validate_google_books_key(
    data: GoogleBooksKeyValidate,
    current_user: UserInfo = Depends(require_user),
):
    """Validate a Google Books key with a one-result public volume query."""
    import httpx

    api_key = (data.api_key or "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="API key cannot be empty")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                "https://www.googleapis.com/books/v1/volumes",
                headers={"Accept": "application/json", "x-goog-api-key": api_key},
                params={"q": "isbn:9780140328721", "printType": "books", "maxResults": 1},
            )
        if response.status_code == 200:
            return {"valid": True, "message": "Google Books API key is valid"}
        detail = ""
        try:
            error = response.json().get("error") or {}
            detail = str(error.get("message") or "")
        except (ValueError, AttributeError):
            pass
        lowered = detail.lower()
        if response.status_code == 429 or (
            response.status_code == 403
            and any(word in lowered for word in ("quota", "rate limit", "daily limit"))
        ):
            return {
                "valid": True,
                "message": "Google Books accepted the key, but its quota is currently exhausted",
                "warning": detail or "Quota or rate limit exceeded",
            }
        if response.status_code in (400, 401, 403):
            raise HTTPException(
                status_code=400,
                detail=detail or "Google Books rejected this key. Check its API and application restrictions.",
            )
        raise HTTPException(
            status_code=400,
            detail=f"Google Books validation failed with status {response.status_code}",
        )
    except HTTPException:
        raise
    except httpx.TimeoutException:
        raise HTTPException(status_code=400, detail="Connection timed out. Please try again.")
    except httpx.RequestError:
        # httpx exception text can contain the full prepared URL, including
        # the query-parameter API key required by Springer Nature.
        raise HTTPException(
            status_code=400,
            detail="Connection error while contacting Springer Nature",
        )


@app.get("/api/settings/google-books")
async def get_google_books_key_status(current_user: UserInfo = Depends(require_user)):
    """Return Google Books API key storage status for the current mode."""
    return await _provider_key_status("google_books")


@app.put("/api/settings/google-books")
async def set_google_books_key(
    data: GoogleBooksKeyUpdate,
    current_user: UserInfo = Depends(require_user),
):
    """Store and activate the Google Books key in single-user mode."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Google Books API keys are encrypted in the browser cache and are not stored on the server",
        )
    api_key = (data.api_key or "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="API key cannot be empty")
    await db.set_setting("google_books_api_key", api_key)
    _mirror_provider_key_to_env("google_books", api_key)
    return {
        "has_key": True,
        "storage": "database",
        "message": "Google Books API key saved and active for the next check",
    }


@app.delete("/api/settings/google-books")
async def delete_google_books_key(current_user: UserInfo = Depends(require_user)):
    """Delete the single-user stored Google Books key."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Google Books API keys are encrypted in the browser cache and are not stored on the server",
        )
    await db.delete_setting("google_books_api_key")
    _clear_mirrored_provider_key("google_books")
    return {
        "has_key": False,
        "storage": "database",
        "message": "Google Books API key removed from the local SourceVerifier database",
    }


@app.post("/api/settings/springer-nature/validate")
async def validate_springer_nature_key(
    data: SpringerNatureKeyValidate,
    current_user: UserInfo = Depends(require_user),
):
    """Validate a Springer Nature key against Meta API v2."""
    import httpx

    api_key = (data.api_key or "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="API key cannot be empty")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                "https://api.springernature.com/meta/v2/json",
                headers={"Accept": "application/json"},
                params={
                    "api_key": api_key,
                    # DOI is available on the Basic plan.  The title/name
                    # contains constraints are Premium-only and caused valid
                    # free keys to receive a misleading 403 during validation.
                    "q": "doi:10.1007/978-3-030-58259-3_6",
                    "s": 1,
                    "p": 1,
                },
            )
        if response.status_code != 200:
            # Log only the upstream status and provider error category. Never
            # log the request URL, query parameters, response body, or key.
            provider_error = None
            try:
                payload = response.json()
                error_value = payload.get("error") if isinstance(payload, dict) else None
                if isinstance(error_value, dict):
                    provider_error = error_value.get("error")
                elif isinstance(error_value, str):
                    provider_error = error_value
                provider_error = provider_error or (
                    payload.get("code") if isinstance(payload, dict) else None
                )
            except (TypeError, ValueError):
                provider_error = None
            logger.warning(
                "Springer Nature key validation failed: upstream_status=%d provider_error=%r",
                response.status_code,
                provider_error,
            )
        if response.status_code == 200:
            return {"valid": True, "message": "Springer Nature API key is valid"}
        if response.status_code == 429:
            return {
                "valid": True,
                "message": "Springer Nature accepted the key, but its request limit is currently exhausted",
            }
        if response.status_code == 401:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Springer Nature returned 401: the key is invalid or has no active subscription. "
                    "In API Management, activate the Meta API and copy the plain API key—not the "
                    "API metric or a key/metric combination."
                ),
            )
        if response.status_code == 403:
            # Authentication succeeded. A Basic key can legitimately receive
            # 403 when a record is outside its content rights; the checker will
            # skip that lookup and continue with the other databases.
            return {
                "valid": True,
                "message": (
                    "Springer Nature accepted the key. The validation record is outside this "
                    "plan's content rights, so some Springer lookups may be unavailable."
                ),
            }
        if response.status_code == 400:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Springer Nature returned 400 for the Meta API validation request. Confirm that the Meta API "
                    "is active for this key; if it is, contact supportapi@springernature.com."
                ),
            )
        raise HTTPException(
            status_code=400,
            detail=f"Springer Nature validation failed with status {response.status_code}",
        )
    except HTTPException:
        raise
    except httpx.TimeoutException:
        raise HTTPException(status_code=400, detail="Connection timed out. Please try again.")
    except httpx.RequestError as exc:
        raise HTTPException(status_code=400, detail=f"Connection error: {exc}")


@app.get("/api/settings/springer-nature")
async def get_springer_nature_key_status(current_user: UserInfo = Depends(require_user)):
    """Return Springer Nature API key storage status."""
    return await _provider_key_status("springer_nature")


@app.put("/api/settings/springer-nature")
async def set_springer_nature_key(
    data: SpringerNatureKeyUpdate,
    current_user: UserInfo = Depends(require_user),
):
    """Store and activate a Springer Nature key in single-user mode."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Configure SPRINGER_NATURE_API_KEY in the server environment",
        )
    api_key = (data.api_key or "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="API key cannot be empty")
    await db.set_setting("springer_nature_api_key", api_key)
    _mirror_provider_key_to_env("springer_nature", api_key)
    return {
        "has_key": True,
        "storage": "database",
        "message": "Springer Nature API key saved and active for the next check",
    }


@app.delete("/api/settings/springer-nature")
async def delete_springer_nature_key(current_user: UserInfo = Depends(require_user)):
    """Delete the single-user Springer Nature key."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Configure SPRINGER_NATURE_API_KEY in the server environment",
        )
    await db.delete_setting("springer_nature_api_key")
    _clear_mirrored_provider_key("springer_nature")
    return {
        "has_key": False,
        "storage": "database",
        "message": "Springer Nature API key removed from the local SourceVerifier database",
    }


class PaperclipKeyUpdate(BaseModel):
    api_key: str


def _validate_contact_email(value: str) -> str:
    """Validate the address sent to public metadata providers in User-Agent."""
    from email.utils import parseaddr

    email = (value or "").strip()
    _display_name, parsed = parseaddr(email)
    if not email or parsed != email:
        raise HTTPException(status_code=400, detail="Enter a valid contact email address")
    local, _, domain = email.rpartition("@")
    if not local or not domain or "." not in domain:
        raise HTTPException(status_code=400, detail="Enter a valid contact email address")
    return email


@app.get("/api/settings/contact-email")
async def get_contact_email(current_user: UserInfo = Depends(require_user)):
    """Return the public contact address used to identify SourceVerifier requests."""
    env_email = os.getenv("REFCHECKER_CONTACT_EMAIL")
    if is_multiuser_mode():
        return {
            "contact_email": env_email or "",
            "storage": "environment" if env_email else "environment-only",
            "message": "Contact email is configured by the server in multi-user mode",
        }
    from . import contact_email as _contact_email
    email, storage = _contact_email.describe(await db.get_setting("contact_email"))
    return {
        "contact_email": email,
        "storage": storage,
        "message": "Identifies SourceVerifier to Crossref, OpenAlex, Open Library and other public metadata APIs",
    }


@app.put("/api/settings/contact-email")
async def set_contact_email(
    data: Dict[str, Any],
    current_user: UserInfo = Depends(require_user),
):
    """Store a single-user contact email and apply it to the next check."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Contact email is configured by the server in multi-user mode",
        )
    email = _validate_contact_email(str(data.get("contact_email") or ""))
    await db.set_setting("contact_email", email)
    # Every checker is created per check and reads this value.
    from . import contact_email as _contact_email
    _contact_email.apply(email)
    return {"contact_email": email, "storage": "database", "message": "Contact email saved and active for the next check"}


@app.delete("/api/settings/contact-email")
async def delete_contact_email(current_user: UserInfo = Depends(require_user)):
    """Remove a single-user contact email."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Contact email is configured by the server in multi-user mode",
        )
    await db.delete_setting("contact_email")
    # Falls back to the address from the environment (.env), when there is one.
    from . import contact_email as _contact_email
    email, storage = _contact_email.apply(None)
    return {
        "contact_email": email, "storage": storage,
        "message": "Saved contact email removed; using the one from the environment" if email else "Contact email removed",
    }


@app.get("/api/settings/paperclip")
async def get_paperclip_key_status(current_user: UserInfo = Depends(require_user)):
    """Return Paperclip API key storage status."""
    return await _provider_key_status("paperclip")


@app.put("/api/settings/paperclip")
async def set_paperclip_key(
    data: PaperclipKeyUpdate,
    current_user: UserInfo = Depends(require_user),
):
    """Store the Paperclip key and surface it as PAPERCLIP_API_KEY so
    EnhancedHybridReferenceChecker auto-activates the tier."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Paperclip API keys are stored in the browser cache only",
        )
    api_key = (data.api_key or "").strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="API key cannot be empty")
    await db.set_setting("paperclip_api_key", api_key)
    # Propagate to the running process's env so the next check picks it
    # up without restarting the sidecar.
    _mirror_provider_key_to_env("paperclip", api_key)
    return {
        "has_key": True,
        "storage": "database",
        "message": "Paperclip API key saved and activated for the next check",
    }


@app.delete("/api/settings/paperclip")
async def delete_paperclip_key(current_user: UserInfo = Depends(require_user)):
    """Remove the stored Paperclip key and clear the env var."""
    if is_multiuser_mode():
        raise HTTPException(
            status_code=410,
            detail="Paperclip API keys are stored in the browser cache only",
        )
    await db.delete_setting("paperclip_api_key")
    _clear_mirrored_provider_key("paperclip")
    return {
        "has_key": False,
        "storage": "database",
        "message": "Paperclip API key removed; the secondary tier is now disabled",
    }


# General Settings endpoints

class SettingUpdate(BaseModel):
    value: str


class UserPreferencesUpdate(BaseModel):
    citation_format: Optional[str] = None
    citation_style_options: Optional[Dict[str, Any]] = None


CITATION_FORMATS = {
    "bibtex",
    "plaintext",
    "apa",
    "mla",
    "chicago",
    "ieee",
    "vancouver",
    "bibitem",
}


async def _get_user_preferences_payload(user_id: int) -> Dict[str, Any]:
    citation_format = await db.get_user_preference(user_id, "citation_format")
    raw_style_options = await db.get_user_preference(user_id, "citation_style_options")
    style_options: Dict[str, Any] = {}
    if raw_style_options:
        try:
            parsed = json.loads(raw_style_options)
            if isinstance(parsed, dict):
                style_options = parsed
        except Exception:
            style_options = {}

    return {
        "citation_format": citation_format or "plaintext",
        "citation_style_options": style_options,
        "has_citation_format": citation_format is not None,
    }


@app.get("/api/user/preferences")
async def get_user_preferences(current_user: UserInfo = Depends(require_user)):
    """Get user-scoped UI preferences."""
    return await _get_user_preferences_payload(current_user.id)


@app.put("/api/user/preferences")
async def update_user_preferences(
    update: UserPreferencesUpdate,
    current_user: UserInfo = Depends(require_user),
):
    """Update user-scoped UI preferences."""
    if update.citation_format is not None:
        citation_format = update.citation_format.strip()
        if not (
            citation_format in CITATION_FORMATS
            or citation_format.startswith("custom:")
        ):
            raise HTTPException(status_code=400, detail="Unknown citation format")
        await db.set_user_preference(current_user.id, "citation_format", citation_format)

    if update.citation_style_options is not None:
        await db.set_user_preference(
            current_user.id,
            "citation_style_options",
            json.dumps(update.citation_style_options),
        )

    return await _get_user_preferences_payload(current_user.id)


@app.get("/api/settings")
async def get_all_settings(current_user: UserInfo = Depends(require_user)):
    """Get all application settings"""
    try:
        # Define all settings with their defaults and metadata
        settings_config = {
            "max_concurrent_checks": {
                "default": str(DEFAULT_MAX_CONCURRENT),
                "type": "number",
                "label": "Max Concurrent Checks",
                "description": "Maximum number of references of one document to check simultaneously. "
                               f"Until changed, documents of a batch use {BATCH_MAX_CONCURRENT}.",
                "min": 1,
                "max": 20,
                "section": "Performance"
            },
            "extraction_mode": {
                "default": "cascade",
                "type": "select",
                "label": "Reference Extraction",
                "description": "Cascade: try regex/BibTeX/GROBID first and only fall back to LLM for messy or unrecognized entries (uses fewer tokens). LLM-only: send every reference to the LLM unconditionally.",
                "options": ["cascade", "llm-only"],
                "section": "Performance"
            },
            "ss_rate_limit_delay": {
                "value": float(await db.get_setting("ss_rate_limit_delay") or 1.1),
                "default": 1.1,
                "type": "number",
                "label": "Semantic Scholar Rate Limit (seconds)",
                "description": "Minimum delay between Semantic Scholar API requests. "
                               "Must be ≥ 1.0 s (API policy). Default: 1.1 s.",
                "section": "API Keys",
                "min": 1.0,
                "max": 10.0,
                "step": 0.1,
            },
            "open_library_rate_limit_delay": {
                "value": float(await db.get_setting("open_library_rate_limit_delay") or 1.0),
                "default": 1.0,
                "type": "number",
                "label": "Open Library Rate Limit (seconds)",
                "description": "Minimum delay between Open Library API requests. Set at least 0.34 s when an API contact email is configured; otherwise SourceVerifier enforces 1.0 s.",
                "section": "API Keys",
                "min": 0.34,
                "max": 10.0,
                "step": 0.01,
            },
            "google_books_rate_limit_delay": {
                "value": float(await db.get_setting("google_books_rate_limit_delay") or 1.0),
                "default": 1.0,
                "type": "number",
                "label": "Google Books Rate Limit (seconds)",
                "description": "Minimum delay between final-resort Google Books requests. Google does not publish one fixed Books API rate limit; check the quota attached to your Cloud project.",
                "section": "API Keys",
                "min": 0.0,
                "max": 10.0,
                "step": 0.1,
            },
            "dblp_rate_limit_delay": {
                "value": min(DBLPReferenceChecker.MAX_REQUEST_INTERVAL, max(DBLPReferenceChecker.DEFAULT_REQUEST_INTERVAL,
                    float(await db.get_setting("dblp_rate_limit_delay") or DBLPReferenceChecker.DEFAULT_REQUEST_INTERVAL))),
                "default": DBLPReferenceChecker.DEFAULT_REQUEST_INTERVAL,
                "type": "number",
                "label": "DBLP Rate Limit (seconds)",
                "description": "Minimum delay between DBLP requests, shared by all checks. The public SPARQL service requires at least 10 seconds.",
                "section": "API Keys",
                "min": DBLPReferenceChecker.DEFAULT_REQUEST_INTERVAL,
                "max": DBLPReferenceChecker.MAX_REQUEST_INTERVAL,
                "step": 0.1,
            },
            "google_books_include_magazines": {
                "value": str(await db.get_setting("google_books_include_magazines") or "true").lower() == "true",
                "default": True,
                "type": "boolean",
                "label": "Google Books Magazine Fallback",
                "description": "Allow explicit magazine citations to use Google Books as the final fallback. Ordinary journal articles are excluded.",
                "section": "API Keys",
            }
        }

        # db_path and cache_dir are only available in single-user mode (server-local resources)
        if not is_multiuser_mode():
            settings_config["db_path"] = {
                "default": "",
                "type": "text",
                "label": "Local Database Directory",
                "description": "Directory containing local databases such as semantic_scholar.db, openalex.db, crossref.db, dblp.db, and acl_anthology.db",
                "section": "Database"
            }
            settings_config["cache_dir"] = {
                "default": "",
                "type": "text",
                "label": "Cache Directory",
                "description": "Directory for caching PDFs, extracted bibliographies, and LLM responses to speed up repeated checks",
                "section": "Database"
            }
        
        # Get current values from database
        settings = {}
        for key, config in settings_config.items():
            if key == "db_path":
                value = (
                    os.environ.get("REFCHECKER_DATABASE_DIRECTORY")
                    or os.environ.get("REFCHECKER_DB_PATH")
                    or await db.get_setting(key)
                )
            elif key == "cache_dir":
                value = os.environ.get("REFCHECKER_CACHE_DIR") or await db.get_setting(key)
            else:
                value = await db.get_setting(key)
            settings[key] = {
                "value": value if value is not None else config["default"],
                "default": config["default"],
                "type": config["type"],
                "label": config["label"],
                "description": config["description"],
                "section": config["section"]
            }
            # Include extra metadata for number types
            if config["type"] == "number":
                settings[key]["min"] = config.get("min")
                settings[key]["max"] = config.get("max")
                settings[key]["step"] = config.get("step")
            if key == "db_path":
                resolved_db_path = await _get_configured_semantic_scholar_db_path()
                settings[key]["current_snapshot"] = _read_semantic_scholar_db_snapshot(resolved_db_path)
        
        return settings
    except Exception as e:
        logger.error(f"Error getting settings: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.put("/api/settings/{setting_key}")
async def update_setting(
    setting_key: str,
    update: SettingUpdate,
    current_user: UserInfo = Depends(require_user),
):
    """Update a specific setting"""
    try:
        _require_admin(current_user)
        # Validate the setting key
        valid_keys = {
            "max_concurrent_checks",
            "db_path",
            "cache_dir",
            "extraction_mode",
            "ss_rate_limit_delay",
            "open_library_rate_limit_delay",
            "google_books_rate_limit_delay",
            "dblp_rate_limit_delay",
            "google_books_include_magazines",
        }
        if setting_key not in valid_keys:
            raise HTTPException(status_code=400, detail=f"Unknown setting: {setting_key}")

        if setting_key == "ss_rate_limit_delay":
            try:
                delay = float(update.value)
            except ValueError:
                raise HTTPException(status_code=400, detail="ss_rate_limit_delay must be a number")
            if delay < 1.0:
                raise HTTPException(status_code=400, detail="ss_rate_limit_delay must be >= 1.0 seconds")
            await db.set_setting("ss_rate_limit_delay", str(delay))
            # Update the live singleton immediately — no restart needed
            from refchecker.utils.semantic_scholar_rate_limiter import SemanticScholarRateLimiter
            SemanticScholarRateLimiter.get_instance().set_delay(delay)
            return {"key": setting_key, "value": delay, "message": "Setting updated"}

        if setting_key == "open_library_rate_limit_delay":
            try:
                delay = float(update.value)
            except ValueError:
                raise HTTPException(status_code=400, detail="open_library_rate_limit_delay must be a number")
            if delay < 0.34:
                raise HTTPException(status_code=400, detail="open_library_rate_limit_delay must be at least 0.34 seconds")
            await db.set_setting("open_library_rate_limit_delay", str(delay))
            os.environ["REFCHECKER_OPEN_LIBRARY_RATE_LIMIT_DELAY"] = str(delay)
            return {"key": setting_key, "value": delay, "message": "Setting updated"}

        if setting_key == "google_books_rate_limit_delay":
            try:
                delay = float(update.value)
            except ValueError:
                raise HTTPException(status_code=400, detail="google_books_rate_limit_delay must be a number")
            if delay < 0.0 or delay > 10.0:
                raise HTTPException(
                    status_code=400,
                    detail="google_books_rate_limit_delay must be between 0 and 10 seconds",
                )
            await db.set_setting("google_books_rate_limit_delay", str(delay))
            os.environ["REFCHECKER_GOOGLE_BOOKS_RATE_LIMIT_DELAY"] = str(delay)
            return {"key": setting_key, "value": delay, "message": "Setting updated"}

        if setting_key == "dblp_rate_limit_delay":
            try:
                delay = float(update.value)
            except ValueError:
                raise HTTPException(status_code=400, detail="dblp_rate_limit_delay must be a number")
            if not DBLPReferenceChecker.DEFAULT_REQUEST_INTERVAL <= delay <= DBLPReferenceChecker.MAX_REQUEST_INTERVAL:
                raise HTTPException(
                    status_code=400,
                    detail="dblp_rate_limit_delay must be between 10 and 60 seconds",
                )
            await db.set_setting("dblp_rate_limit_delay", str(delay))
            os.environ["REFCHECKER_DBLP_RATE_LIMIT_DELAY"] = str(delay)
            return {"key": setting_key, "value": delay, "message": "Setting updated"}

        if setting_key == "google_books_include_magazines":
            value = str(update.value).strip().lower()
            if value not in {"true", "false"}:
                raise HTTPException(
                    status_code=400,
                    detail="google_books_include_magazines must be true or false",
                )
            await db.set_setting(setting_key, value)
            os.environ["REFCHECKER_GOOGLE_BOOKS_INCLUDE_MAGAZINES"] = value
            return {"key": setting_key, "value": value == "true", "message": "Setting updated"}
        
        # Apply setting-specific validation
        if setting_key == "max_concurrent_checks":
            try:
                value = int(update.value)
                if value < 1:
                    value = 1
                if value > 50:
                    value = 50
                
                # Update the default limit for new sessions
                await set_default_max_concurrent(value)
                logger.info(f"Updated per-session concurrency limit to {value}")
                
                # Store the validated value
                await db.set_setting(setting_key, str(value))
                
                return {"key": setting_key, "value": str(value), "message": "Setting updated"}
            except ValueError:
                raise HTTPException(status_code=400, detail="max_concurrent_checks must be a number")

        if setting_key == "extraction_mode":
            mode = (update.value or "").strip().lower()
            if mode not in ("cascade", "llm-only"):
                raise HTTPException(status_code=400, detail="extraction_mode must be 'cascade' or 'llm-only'")
            await db.set_setting(setting_key, mode)
            os.environ["REFCHECKER_EXTRACTION_MODE"] = mode
            logger.info(f"Updated extraction_mode -> {mode}")
            return {"key": setting_key, "value": mode, "message": "Setting updated"}

        if setting_key == "db_path":
            path = update.value.strip()
            if not path:
                await db.set_setting(setting_key, "")
                logger.info("Cleared db_path setting")
                return {
                    "key": setting_key,
                    "value": "",
                    "message": "Local database configuration cleared",
                    "current_snapshot": None,
                }

            path_obj = Path(path).expanduser()
            if path_obj.is_dir():
                summary = _summarize_local_database_directory(path_obj)
                detected_names = [
                    DATABASE_LABELS.get(db_name, db_name)
                    for db_name in summary["db_paths"]
                ]
                warning_messages = [
                    f"{DATABASE_LABELS.get(db_name, db_name)}: {warning}"
                    for db_name, db_summary in summary["validated"].items()
                    for warning in db_summary["warnings"]
                ]

                await db.set_setting(setting_key, str(path_obj))
                logger.info(
                    "Updated db_path to local database directory: %s (%d detected DBs)",
                    path_obj,
                    len(detected_names),
                )

                if detected_names:
                    msg = f"Local database directory configured: {', '.join(detected_names)}"
                else:
                    msg = "Local database directory configured. No recognized database files found yet"
                if warning_messages:
                    msg += f" (⚠ {'; '.join(warning_messages)})"

                s2_path = summary["db_paths"].get("s2")
                current_snapshot = _read_semantic_scholar_db_snapshot(Path(s2_path)) if s2_path else None
                return {
                    "key": setting_key,
                    "value": str(path_obj),
                    "message": msg,
                    "current_snapshot": current_snapshot,
                }

            if not path_obj.is_file():
                raise HTTPException(status_code=400, detail=f"Path not found: {path}")

            db_summary = _validate_local_reference_database_file(path_obj)
            await db.set_setting(setting_key, str(path_obj))
            logger.info(f"Updated db_path to database file: {path_obj} ({db_summary['row_count']:,} papers)")
            msg = f"Database file validated: {db_summary['row_count']:,} papers, {len(db_summary['columns'])} columns"
            if db_summary["warnings"]:
                msg += f" (⚠ {'; '.join(db_summary['warnings'])})"
            return {
                "key": setting_key,
                "value": str(path_obj),
                "message": msg,
                "papers": db_summary["row_count"],
                "current_snapshot": _read_semantic_scholar_db_snapshot(path_obj),
            }
        
        if setting_key == "cache_dir":
            path = update.value.strip()
            if not path:
                await db.set_setting(setting_key, "")
                logger.info("Cleared cache_dir setting")
                return {"key": setting_key, "value": "", "message": "Cache disabled"}
            # A folder already in use may be saved again, even if it holds other files.
            in_use = {
                os.path.normcase(os.path.realpath(os.path.expanduser(folder)))
                for folder in (
                    os.environ.get("REFCHECKER_CACHE_DIR"),
                    await db.get_setting(setting_key),
                    str(get_data_dir() / "cache"),
                )
                if folder
            }
            # Create the directory if it doesn't exist
            try:
                path = str(Path(path).expanduser())
                has_other_files = (
                    os.path.isdir(path)
                    and os.path.normcase(os.path.realpath(path)) not in in_use
                    and (await asyncio.to_thread(scan_cache_dir, path))[2]
                )
                if not has_other_files:
                    os.makedirs(path, exist_ok=True)
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Cannot create cache directory: {e}")
            if has_other_files:
                raise HTTPException(
                    status_code=400,
                    detail="This folder contains other files. Choose an empty folder.",
                )
            if not os.access(path, os.W_OK):
                raise HTTPException(status_code=400, detail=f"Cache directory is not writable: {path}")
            await db.set_setting(setting_key, path)
            logger.info(f"Updated cache_dir to: {path}")
            return {"key": setting_key, "value": path, "message": "Cache directory configured"}

        # For other settings, just store the value
        await db.set_setting(setting_key, update.value)
        return {"key": setting_key, "value": update.value, "message": "Setting updated"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating setting: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# Debug/Admin endpoints

@app.get("/api/admin/analytics/summary")
async def get_admin_analytics_summary(
    days: int = 30,
    current_user: UserInfo = Depends(require_user),
):
    """Return an admin-only analytics summary for recent usage."""
    _require_admin(current_user)
    try:
        return await get_usage_summary(days=days)
    except Exception as e:
        logger.error(f"Error getting analytics summary: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/admin/analytics/events")
async def get_admin_usage_events(
    limit: int = 100,
    event_type: Optional[str] = None,
    current_user: UserInfo = Depends(require_user),
):
    """Return recent raw usage events for admin inspection."""
    _require_admin(current_user)
    try:
        return await get_usage_events(limit=limit, event_type=event_type)
    except Exception as e:
        logger.error(f"Error getting analytics events: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/admin/analytics/events/download")
async def download_usage_events(current_user: UserInfo = Depends(require_user)):
    """Download the raw usage-events JSONL file."""
    _require_admin(current_user)
    log_path = get_usage_log_path()
    if not log_path.is_file():
        raise HTTPException(status_code=404, detail="Usage log file not found")
    return FileResponse(
        str(log_path),
        media_type="application/x-ndjson",
        filename=log_path.name,
    )


@app.get("/api/admin/activity")
async def get_admin_activity(
    limit: int = 200,
    current_user: UserInfo = Depends(require_user),
):
    """Return anonymised user + check activity for admin inspection.

    Each row contains:
    - user_id, provider, email_domain, is_admin, created_at
    - check id, paper_title, paper_source, source_type, status,
      started_at, completed_at, duration_ms, total_refs, errors_count,
      llm_provider, llm_model, extraction_method, cache_hit
    """
    _require_admin(current_user)
    try:
        async with aiosqlite.connect(db.db_path) as conn:
            await conn.execute("PRAGMA busy_timeout=5000")
            conn.row_factory = aiosqlite.Row

            # Users summary (anonymised: no name/email/avatar, only domain)
            users = []
            async with conn.execute(
                "SELECT id, provider, email, is_admin, created_at FROM users ORDER BY id"
            ) as cursor:
                async for row in cursor:
                    r = dict(row)
                    email = r.pop("email", None)
                    r["email_domain"] = email.split("@", 1)[1] if email and "@" in email else None
                    users.append(r)

            # Recent checks (no results_json to keep response small)
            checks = []
            async with conn.execute(
                """SELECT id, user_id, paper_title, paper_source, source_type,
                          status, started_at, completed_at, duration_ms,
                          total_refs, errors_count, warnings_count,
                          suggestions_count, unverified_count,
                          refs_with_warnings_only, refs_verified,
                          llm_provider, llm_model, extraction_method,
                          cache_hit, original_filename
                   FROM check_history
                   ORDER BY id DESC
                   LIMIT ?""",
                (limit,),
            ) as cursor:
                async for row in cursor:
                    checks.append(dict(row))

        return {"users": users, "checks": checks}
    except Exception as e:
        logger.error(f"Error getting admin activity: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/admin/insights/overview")
async def get_admin_insights_overview(
    days: int = 30,
    current_user: UserInfo = Depends(require_user),
):
    """Fleet-wide usage totals, a daily series, and headline breakdowns.

    `days=0` means all time.
    """
    _require_admin(current_user)
    try:
        return await admin_insights.get_overview(db.db_path, days=days)
    except Exception as e:
        logger.error(f"Error building admin overview: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/admin/insights/users")
async def get_admin_insights_users(
    days: int = 0,
    limit: int = 100,
    active_only: bool = False,
    current_user: UserInfo = Depends(require_user),
):
    """Per-user activity rollup, busiest first."""
    _require_admin(current_user)
    try:
        return await admin_insights.get_users(
            db.db_path, days=days, limit=limit, active_only=active_only
        )
    except Exception as e:
        logger.error(f"Error building admin user rollup: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/admin/insights/papers")
async def get_admin_insights_papers(
    days: int = 0,
    limit: int = 100,
    current_user: UserInfo = Depends(require_user),
):
    """Every paper checked, most recently checked first, with its latest stats."""
    _require_admin(current_user)
    try:
        return await admin_insights.get_papers(db.db_path, days=days, limit=limit)
    except Exception as e:
        logger.error(f"Error building admin paper rollup: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/admin/insights/users/{user_id}/sessions")
async def get_admin_insights_user_sessions(
    user_id: int,
    days: int = 0,
    gap_minutes: int = admin_insights.DEFAULT_SESSION_GAP_MINUTES,
    current_user: UserInfo = Depends(require_user),
):
    """One user's checks grouped into sessions (sittings), newest first."""
    _require_admin(current_user)
    try:
        return await admin_insights.get_user_sessions(
            db.db_path, user_id=user_id, days=days, gap_minutes=gap_minutes
        )
    except Exception as e:
        logger.error(f"Error building admin session view: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/admin/insights/checks/{check_id}")
async def get_admin_insights_check(
    check_id: int,
    current_user: UserInfo = Depends(require_user),
):
    """A single check with its per-reference results, regardless of owner."""
    _require_admin(current_user)
    try:
        detail = await admin_insights.get_check_detail(db.db_path, check_id)
    except Exception as e:
        logger.error(f"Error loading admin check detail: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    if detail is None:
        raise HTTPException(status_code=404, detail="Check not found")
    return detail


@app.delete("/api/admin/cache")
async def clear_verification_cache(current_user: UserInfo = Depends(require_user)):
    """Clear the verification cache"""
    _require_admin(current_user)
    try:
        count = await db.clear_verification_cache()
        logger.info(f"Cleared {count} entries from verification cache")
        return {"message": f"Cleared {count} cached verification results", "count": count}
    except Exception as e:
        logger.error(f"Error clearing cache: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/admin/cache-files")
async def clear_cached_files(current_user: UserInfo = Depends(require_user)):
    """Clear AI and reference caches without deleting user data or API keys."""
    _require_admin(current_user)
    try:
        cache_dir = Path(await _get_configured_cache_dir())
        disk_count = await asyncio.to_thread(
            _clear_cache_directory,
            cache_dir,
            await _get_protected_cache_paths(),
        )
        database_counts = await db.clear_reference_caches()
        logger.info(
            "Cleared cached files: %d disk files, %d verification results, %d saved references",
            disk_count,
            database_counts["verification_count"],
            database_counts["reference_count"],
        )
        return {
            "message": "Cached AI and reference data cleared. API keys and check history were kept.",
            "disk_count": disk_count,
            **database_counts,
        }
    except Exception as e:
        logger.error(f"Error clearing cached files: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Local database downloader — user-triggered build of S2/DBLP/OpenAlex
# databases via the existing local_database_updater script. Used by the
# desktop app's settings panel to onboard users who want offline checks
# without dropping to the CLI.
# ---------------------------------------------------------------------------

class _DBDownloadTask:
    __slots__ = ("task", "started_at", "finished_at", "status", "error", "log_path")

    def __init__(self, task: asyncio.Task, log_path: Path):
        self.task = task
        self.started_at = time.time()
        self.finished_at: Optional[float] = None
        self.status: str = "running"  # running | success | failed | cancelled
        self.error: Optional[str] = None
        self.log_path = log_path


_DB_DOWNLOAD_TASKS: Dict[str, _DBDownloadTask] = {}
_DB_DOWNLOAD_SUPPORTED = ("s2", "dblp", "openalex")


class _DBDownloadRequest(BaseModel):
    databases: list[str]
    directory: Optional[str] = None
    openalex_min_year: Optional[int] = None


def _resolve_download_directory(directory: Optional[str]) -> Path:
    """Pick the target directory for downloaded DBs. Persists to settings."""
    candidate: Optional[Path] = None
    if directory:
        candidate = Path(directory).expanduser()
    else:
        configured = os.environ.get("REFCHECKER_DATABASE_DIRECTORY")
        if configured:
            candidate = Path(configured).expanduser()
        else:
            candidate = get_data_dir() / "databases"
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


async def _start_db_download(db_name: str, db_path: Path, openalex_min_year: Optional[int]) -> None:
    """Wrap _run_database_refresh_subprocess with state tracking."""
    prior = _DB_DOWNLOAD_TASKS.get(db_name)
    if prior and prior.status == "running":
        return  # idempotent: don't start a second copy
    if db_name == "openalex" and openalex_min_year:
        os.environ["REFCHECKER_OPENALEX_MIN_YEAR"] = str(openalex_min_year)

    log_path = get_logs_dir() / f"database-refresh-{db_name}.log"
    task = asyncio.create_task(
        _run_database_refresh_subprocess(db_name, db_path),
        name=f"db-download-{db_name}",
    )
    state = _DBDownloadTask(task=task, log_path=log_path)
    _DB_DOWNLOAD_TASKS[db_name] = state

    def _on_done(t: asyncio.Task) -> None:
        state.finished_at = time.time()
        if t.cancelled():
            state.status = "cancelled"
        elif t.exception() is not None:
            state.status = "failed"
            state.error = str(t.exception())
        elif t.result() is not None:
            state.status = "failed"
            state.error = f"The database update failed ({t.result()}); see the log for the reason."
        else:
            state.status = "success"

    task.add_done_callback(_on_done)


def _read_log_tail(path: Path, lines: int = 25) -> str:
    if not path.is_file():
        return ""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-lines:])


def _find_ref_index(refs: list, ref_id: str) -> Optional[int]:
    """Resolve a ref_id from the URL to a position in ``refs``.

    Accepts (in order): durable ``ref_uid`` match, explicit ``id`` match,
    1-based ``index`` match, or 0-based positional index. This is forgiving because different UI
    paths send different identifiers (manual-added refs have an id like
    'manual-...', extracted refs use index, and 'just clicked the 3rd row'
    sends the array position).
    """
    if not refs:
        return None
    ref_id = str(ref_id)
    if ref_id.startswith("uid:"):
        wanted = ref_id[4:]
        for i, r in enumerate(refs):
            if str(r.get("ref_uid") or "") == wanted:
                return i
        return None
    if ref_id.startswith("id:"):
        wanted = ref_id[3:]
        for i, r in enumerate(refs):
            rid = r.get("id")
            if rid is not None and str(rid) == wanted:
                return i
        return None
    if ref_id.startswith("index:"):
        wanted = ref_id[6:]
        matches = [
            i for i, r in enumerate(refs)
            if r.get("index") is not None and str(r.get("index")) == wanted
        ]
        return matches[0] if len(matches) == 1 else None
    if ref_id.startswith("pos:"):
        try:
            pos = int(ref_id[4:])
            if 0 <= pos < len(refs):
                return pos
        except (TypeError, ValueError):
            pass
        return None
    # Legacy fallback for older callers that still send an untyped value.
    # 1) explicit id match
    for i, r in enumerate(refs):
        rid = r.get("id")
        if rid is not None and str(rid) == ref_id:
            return i
    # 2) 1-based index match
    for i, r in enumerate(refs):
        idx = r.get("index")
        if idx is not None and str(idx) == ref_id:
            return i
    # 3) array position fallback
    try:
        pos = int(ref_id)
        if 0 <= pos < len(refs):
            return pos
    except (TypeError, ValueError):
        pass
    return None


def _normalize_ref_title_for_match(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).strip().casefold()


def _find_ref_index_precise(
    refs: list,
    ref_id: str,
    expected_id: Optional[Any] = None,
    expected_index: Optional[Any] = None,
    expected_title: Optional[str] = None,
) -> Optional[int]:
    """Resolve reference index with optional disambiguation hints.

    We first try the route ref_id (legacy behavior), then validate it against
    any expected hints from the caller. If mismatched, we re-select using
    hint-based scoring so the clicked UI row is targeted deterministically.
    """
    base_idx = _find_ref_index(refs, ref_id)
    # A durable UID identifies the row even when its displayed number changed.
    if str(ref_id).startswith("uid:"):
        return base_idx
    wanted_id = None if expected_id is None else str(expected_id)
    wanted_index = None if expected_index is None else str(expected_index)
    wanted_title = _normalize_ref_title_for_match(expected_title)

    def _matches_hints(i: int) -> bool:
        row = refs[i] if 0 <= i < len(refs) else {}
        if wanted_id is not None and str(row.get("id")) != wanted_id:
            return False
        if wanted_index is not None and str(row.get("index")) != wanted_index:
            return False
        if wanted_title and _normalize_ref_title_for_match(row.get("title")) != wanted_title:
            return False
        return True

    # If we have no hints, preserve original behavior.
    if wanted_id is None and wanted_index is None and not wanted_title:
        return base_idx

    route_has_exact_row_identity = str(ref_id).startswith(("uid:", "id:", "pos:"))
    if base_idx is not None and _matches_hints(base_idx) and route_has_exact_row_identity:
        return base_idx

    # Title from the clicked UI row is usually the strongest disambiguator.
    # Prefer a unique exact title match over potentially shifted index hints.
    if wanted_title:
        title_hits = [
            i for i, row in enumerate(refs or [])
            if _normalize_ref_title_for_match(row.get("title")) == wanted_title
        ]
        if len(title_hits) == 1:
            chosen = title_hits[0]
            if base_idx is not None and base_idx != chosen:
                logger.info(
                    "Precise ref targeting remapped via title: route_ref_id=%r base_idx=%s -> title_idx=%s",
                    ref_id,
                    base_idx,
                    chosen,
                )
            return chosen

    scored: List[Tuple[int, int]] = []
    for i, row in enumerate(refs or []):
        score = 0
        if wanted_id is not None and str(row.get("id")) == wanted_id:
            score += 100
        if wanted_index is not None and str(row.get("index")) == wanted_index:
            score += 50
        if wanted_title and _normalize_ref_title_for_match(row.get("title")) == wanted_title:
            score += 10
        if score > 0:
            scored.append((score, i))

    if not scored:
        return base_idx

    scored.sort(key=lambda item: item[0], reverse=True)
    top_score, top_idx = scored[0]
    top_count = sum(1 for s, _ in scored if s == top_score)
    if top_count == 1:
        if base_idx is not None and base_idx != top_idx:
            logger.info(
                "Precise ref targeting remapped verify target: route_ref_id=%r base_idx=%s -> hinted_idx=%s",
                ref_id,
                base_idx,
                top_idx,
            )
        return top_idx

    # Ambiguous hints must fail closed. Returning the legacy first match here
    # is precisely how duplicate citation numbers mutated a neighboring card.
    logger.warning(
        "Precise ref targeting was ambiguous for route_ref_id=%r (top_score=%s, candidates=%s)",
        ref_id,
        top_score,
        top_count,
    )
    return None


class _AddReferenceRequest(BaseModel):
    title: Optional[str] = None
    authors: Optional[list] = None
    year: Optional[int] = None
    venue: Optional[str] = None
    doi: Optional[str] = None
    arxiv_id: Optional[str] = None
    cited_url: Optional[str] = None
    # Optional position for legacy manual inserts; Undo uses the restore route.
    insert_at_index: Optional[int] = None


async def _resolve_doi_via_crossref(doi: str) -> Optional[Dict[str, Any]]:
    """Hit CrossRef for a DOI and return a normalized metadata dict.

    Used by the "Add by DOI" flow: the user types a single DOI and the
    backend fills in title/authors/year/venue so they don't have to. Best
    effort — we return None on any failure so the caller can fall back to
    inserting just the DOI and letting Verify pick up the rest.
    """
    doi = (doi or "").strip()
    if not doi:
        return None
    # Accept https://doi.org/..., http://dx.doi.org/..., and bare 10.* —
    # strip the prefix. Also strip ?query / #fragment / trailing whitespace
    # so the user pasting `https://doi.org/10.1038/foo#section` still works.
    if doi.lower().startswith("http"):
        if "doi.org/" in doi:
            doi = doi.split("doi.org/", 1)[1]
        else:
            return None
    doi = doi.split("?", 1)[0].split("#", 1)[0].strip()
    if not doi.lower().startswith("10."):
        return None
    try:
        import httpx
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(
                f"https://api.crossref.org/works/{doi}",
                headers={
                    # Polite-pool: identify ourselves so CrossRef can throttle
                    # us by user rather than IP.
                    "User-Agent": "SourceVerifier/desktop (https://github.com/ArioMoniri/refchecker)",
                },
            )
            r.raise_for_status()
            data = (r.json() or {}).get("message") or {}
    except Exception as e:
        logger.debug(f"CrossRef DOI lookup failed for {doi}: {e}")
        return None
    titles = data.get("title") or []
    title = titles[0] if isinstance(titles, list) and titles else None
    authors = []
    for a in (data.get("author") or []):
        full = " ".join(p for p in (a.get("given"), a.get("family")) if p) or a.get("name")
        if full:
            authors.append(full)
    year = None
    for k in ("published-print", "published-online", "published", "issued", "created"):
        parts = ((data.get(k) or {}).get("date-parts") or [[]])[0]
        if parts and isinstance(parts[0], int):
            year = parts[0]
            break
    venue = None
    cts = data.get("container-title") or []
    if isinstance(cts, list) and cts:
        venue = cts[0]
    return {
        "doi": doi,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "cited_url": f"https://doi.org/{doi}",
        "source": "crossref",
    }


@app.get("/api/doi/resolve")
async def resolve_doi(
    doi: str,
    current_user: UserInfo = Depends(require_user),
):
    """Resolve a DOI to title/authors/year/venue via CrossRef. Powers the
    'Add by DOI' one-field input on the References tab so the user can
    add a citation by pasting just the DOI."""
    meta = await _resolve_doi_via_crossref(doi)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Could not resolve DOI: {doi}")
    return meta


def _clean_doi_for_lookup(doi: str) -> str:
    """Strip common DOI URL/prefix forms so what's left is the bare DOI
    (`10.x/y/z`)."""
    s = (doi or '').strip()
    for prefix in ('https://doi.org/', 'http://doi.org/', 'https://dx.doi.org/',
                   'http://dx.doi.org/', 'doi:'):
        if s.lower().startswith(prefix.lower()):
            s = s[len(prefix):]
            break
    return s.strip()


@app.get("/api/oclc-lookup")
async def lookup_oclc(
    doi: str,
    current_user: UserInfo = Depends(require_user),
):
    """Best-effort DOI -> OCLC via Wikidata SPARQL.

    Wikidata stores DOI as P356 and OCLC control number as P243. When
    a work is in Wikidata with both properties (mostly books and
    well-known journal articles), we can offer the user a direct
    `worldcat.org/oclc/{number}` link instead of the search URL. Hit
    rate is low (Wikidata's article-level coverage is patchy), so
    this endpoint is called LAZILY by the UI — only when the user
    interacts with the WorldCat link in the Links drawer.

    Cached aggressively because (a) Wikidata responses are slow
    (1–3 s) and (b) the same DOI gets clicked many times across
    sessions. No auth required by Wikidata; we set a polite
    User-Agent.
    """
    import httpx
    from refchecker.utils.cache_utils import cached_api_response, cache_api_response

    clean = _clean_doi_for_lookup(doi)
    if not clean or '/' not in clean:
        return {"oclc": None, "doi": doi, "source": "wikidata"}

    # Strict DOI shape: 10.{registrant}/{suffix}. Reject anything else
    # before building the SPARQL — defence-in-depth against query
    # injection on top of the escaping below. Real DOIs never contain
    # double quotes, backslashes, or control characters.
    import re as _re
    if not _re.match(r'^10\.\d{4,9}/[^\s"\\\x00-\x1f]+$', clean):
        return {"oclc": None, "doi": doi, "source": "wikidata", "error": "doi_shape"}

    cache_key = clean.lower()
    cached = cached_api_response(None, 'wikidata', 'doi_to_oclc', cache_key)
    if cached is not None:
        return cached

    # Wikidata stores most DOIs in uppercase but a few in lowercase —
    # try both via UNION so we never miss on case alone.
    def _esc_literal(s: str) -> str:
        # SPARQL string-literal escaping: backslash and quote. Newlines
        # are also illegal but the shape regex above already excludes
        # them.
        return s.replace('\\', '\\\\').replace('"', '\\"')
    upper_lit = _esc_literal(clean.upper())
    lower_lit = _esc_literal(clean.lower())
    query = (
        'SELECT ?oclc WHERE { '
        f'{{ ?work wdt:P356 "{upper_lit}" }} UNION '
        f'{{ ?work wdt:P356 "{lower_lit}" }} '
        '?work wdt:P243 ?oclc. } LIMIT 1'
    )
    # Wikimedia's UA policy requires a contact method, not just a repo
    # URL — keep an email reachable.
    headers = {
        'Accept': 'application/sparql-results+json',
        'User-Agent': (
            'SourceVerifier/0.1.0 '
            '(https://github.com/ariomoniri/refchecker; moniriario@gmail.com)'
        ),
    }
    result: Dict[str, Any] = {"oclc": None, "doi": clean, "source": "wikidata"}
    is_authoritative = False  # True only when Wikidata gave us a clean 200
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.get(
                'https://query.wikidata.org/sparql',
                params={'query': query},
                headers=headers,
            )
        if response.status_code == 200:
            is_authoritative = True
            data = response.json()
            bindings = data.get('results', {}).get('bindings', [])
            if bindings:
                oclc_value = (bindings[0].get('oclc') or {}).get('value')
                if oclc_value:
                    # Wikidata returns OCLC as a bare integer string;
                    # strip any accidental whitespace and validate it's
                    # all digits before surfacing.
                    oclc_clean = ''.join(ch for ch in str(oclc_value) if ch.isdigit())
                    if oclc_clean:
                        result["oclc"] = oclc_clean
                        result["worldcat_url"] = f"https://www.worldcat.org/oclc/{oclc_clean}"
        else:
            logger.debug(f"Wikidata SPARQL returned {response.status_code} for DOI {clean}")
    except Exception as e:
        logger.debug(f"Wikidata OCLC lookup failed for {clean}: {e}")

    # Only cache RESPONSES — not transient failures (timeout / 5xx /
    # network error). Locking those in would keep the user stuck with
    # "no OCLC found" forever for a DOI Wikidata actually knows about.
    if is_authoritative:
        cache_api_response(None, 'wikidata', 'doi_to_oclc', cache_key, result)
    return result


@app.post("/api/history/{check_id}/references")
async def add_reference_to_check(
    check_id: int,
    payload: _AddReferenceRequest,
    current_user: UserInfo = Depends(require_user),
):
    """Append a new reference to an existing check. Status starts as
    'pending'; the frontend can show it greyed out and the user can
    trigger a re-verify or rerun the check to validate it for real.

    When the payload contains a DOI but no title (the "Add by DOI" flow),
    we resolve via CrossRef so the row shows up with real metadata
    instead of an empty placeholder."""
    user_id = get_user_id_filter(current_user)
    refs = await db.get_check_references(check_id, user_id=user_id)
    if refs is None:
        raise HTTPException(status_code=404, detail="Check not found")

    # R17 (G3) — reject duplicates before inserting. Normalize the incoming
    # identity using the shared DOI normalizer and lowercased arXiv ID and title and compare it against every
    # existing reference's cited AND verified identity. A match returns 409
    # so the UI can say "already reference [N]" instead of silently creating
    # a duplicate row that pollutes the renumbering map and the export list.
    from backend.retraction import normalize_doi as _normalize_doi

    def _norm_arxiv(v: Any) -> Optional[str]:
        s = (str(v).strip().lower() if v else "")
        # Strip a leading "arxiv:" scheme and any version suffix (v1/v2…)
        # so "arXiv:2106.01345v2" and "2106.01345" compare equal.
        if s.startswith("arxiv:"):
            s = s[len("arxiv:"):]
        s = re.sub(r"v\d+$", "", s)
        return s or None

    def _norm_title(v: Any) -> Optional[str]:
        # Collapse whitespace + lowercase so trivial spacing/case differences
        # don't slip a duplicate through.
        s = " ".join(str(v).split()).strip().lower() if v else ""
        return s or None

    incoming_doi = _normalize_doi(payload.doi)
    incoming_arxiv = _norm_arxiv(payload.arxiv_id)
    incoming_title = _norm_title(payload.title)
    if incoming_doi or incoming_arxiv or incoming_title:
        for r in refs:
            if not isinstance(r, dict):
                continue
            existing_doi = _normalize_doi(r.get("doi") or r.get("verified_doi"))
            existing_arxiv = _norm_arxiv(r.get("arxiv_id") or r.get("verified_arxiv_id"))
            existing_title = _norm_title(r.get("title") or r.get("verified_title"))
            is_dup = (
                (incoming_doi and existing_doi and incoming_doi == existing_doi)
                or (incoming_arxiv and existing_arxiv and incoming_arxiv == existing_arxiv)
                or (incoming_title and existing_title and incoming_title == existing_title)
            )
            if is_dup:
                # Return the duplicate envelope at the top level (not wrapped
                # in `detail`) so the FE can read `data.duplicate` /
                # `data.existing_index` directly and render "already reference
                # [N]". A bare HTTPException would bury it under `detail`.
                from fastapi.responses import JSONResponse
                return JSONResponse(
                    status_code=409,
                    content={
                        "duplicate": True,
                        "existing_index": r.get("index"),
                        "message": f"Already reference [{r.get('index')}] in this check.",
                    },
                )

    title = payload.title
    authors = payload.authors
    year = payload.year
    venue = payload.venue
    cited_url = payload.cited_url
    doi_value = payload.doi
    # If the user gave us a DOI without other metadata, fill it in. Best
    # effort: if CrossRef is down we still insert the DOI as a pending
    # reference that can be re-verified once the network is back.
    if doi_value and not (title or (authors and len(authors) > 0)):
        meta = await _resolve_doi_via_crossref(doi_value)
        if meta:
            title = title or meta.get("title")
            authors = authors or meta.get("authors")
            year = year or meta.get("year")
            venue = venue or meta.get("venue")
            cited_url = cited_url or meta.get("cited_url")
            doi_value = meta.get("doi") or doi_value

    new_ref = {
        "id": f"manual-{int(time.time() * 1000)}",
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": doi_value,
        "arxiv_id": payload.arxiv_id,
        "cited_url": cited_url,
        "status": "pending",
        "errors": [],
        "warnings": [],
        "suggestions": [{"message": "Added manually — re-run the check or click Verify to validate.", "error_type": "manual"}],
    }
    # Snapshot the existing printed indices BEFORE any renumber, so we can
    # return a real before/after renumber map (drives the "document changes"
    # preview in the UI — no PDF is mutated; this is the list-level diff only).
    before_index = {r.get("id"): r.get("index") for r in refs if r.get("id") is not None}
    try:
        inserted = await db.insert_check_reference(
            check_id, new_ref, user_id=user_id, expected_uids=[r.get("ref_uid") for r in refs],
            insert_at_index=payload.insert_at_index,
        )
    except CheckRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if inserted is None:
        raise HTTPException(status_code=409, detail="The reference list changed. Refresh and try again.")
    refs, position = inserted
    new_ref = refs[position]
    # Additive renumber map: which existing references changed printed index.
    renumbering = []
    for r in refs:
        rid = r.get("id")
        if rid is None or rid == new_ref["id"]:
            continue
        old = before_index.get(rid)
        if old is not None and old != r.get("index"):
            renumbering.append({
                "id": rid,
                "title": (str(r.get("title") or "")[:80]),
                "old_index": old,
                "new_index": r.get("index"),
            })
    return {
        "reference": new_ref,
        "total_refs": len(refs),
        "inserted_index": new_ref["index"],
        "renumbering": renumbering,
    }


@app.delete("/api/history/{check_id}/references/{ref_id}")
async def remove_reference_from_check(
    check_id: int,
    ref_id: str,
    current_user: UserInfo = Depends(require_user),
):
    """Remove one active reference, retaining its original row for Undo."""
    user_id = get_user_id_filter(current_user)
    try:
        snapshot, available = await db.remove_check_reference(check_id, user_id, lambda refs: _find_ref_index(refs, ref_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"removed": True, "total_refs": available, "removed_reference": snapshot}


@app.post("/api/history/{check_id}/references/{ref_id}/restore")
async def restore_reference_to_check(check_id: int, ref_id: str, current_user: UserInfo = Depends(require_user)):
    """Undo by saved UID only; the client cannot supply reference metadata."""
    if not ref_id.startswith("uid:"):
        raise HTTPException(status_code=404, detail="Removed reference not found in check")
    try:
        reference, position, available = await db.restore_check_reference(check_id, get_user_id_filter(current_user), ref_id[4:])
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"reference": reference, "position": position, "total_refs": available}


class _ReferenceListNameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)


def _reference_list_name(body: _ReferenceListNameRequest) -> str:
    name = " ".join(body.name.split())
    if not name:
        raise HTTPException(status_code=422, detail="Enter a reference list name.")
    if name.casefold() in {"references", "corrections", "unverified"}:
        raise HTTPException(status_code=422, detail="Choose a name distinct from References, Corrections, and Unverified.")
    return name


async def _update_reference_lists(check_id, current_user, *, list_id=None, name=None):
    try:
        return await db.update_reference_lists(
            check_id, get_user_id_filter(current_user), list_id=list_id, name=name,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/history/{check_id}/reference-lists", status_code=201)
async def create_reference_list(
    check_id: int, body: _ReferenceListNameRequest, current_user: UserInfo = Depends(require_user),
):
    return await _update_reference_lists(check_id, current_user, name=_reference_list_name(body))


@app.patch("/api/history/{check_id}/reference-lists/{list_id}")
async def rename_reference_list(
    check_id: int, list_id: str, body: _ReferenceListNameRequest, current_user: UserInfo = Depends(require_user),
):
    return await _update_reference_lists(check_id, current_user, list_id=list_id, name=_reference_list_name(body))


@app.delete("/api/history/{check_id}/reference-lists/{list_id}")
async def delete_reference_list(
    check_id: int, list_id: str, current_user: UserInfo = Depends(require_user),
):
    return await _update_reference_lists(check_id, current_user, list_id=list_id)


_CHECK_RUNNING_DETAIL = 'Wait for the check to finish, then try again.'


def _refuse_edit_of_running_check(outcome: str) -> None:
    """Map the single-row write's refusal of an unfinished check to 409."""
    if outcome == 'check_running':
        raise HTTPException(status_code=409, detail=_CHECK_RUNNING_DETAIL)


_USER_VERDICT_BLOCKS_CORRECTION_DETAIL = 'You kept this reference as cited. Undo that decision before applying a correction.'


def _refuse_correction_of_user_verdict(body, reference) -> None:
    """Answer 409 when a correction is applied to a row the user kept as cited.

    The verdict holds the checker's suggestion in ``user_verdict.original``, so the
    request would apply nothing, re-verify the row and thereby discard the user's
    decision. Re-verify without ``apply_correction`` stays the deliberate way to
    supersede a verdict (backend/user_verdict.py).
    """
    if body and body.apply_correction and reference.get('user_verdict'):
        raise HTTPException(status_code=409, detail=_USER_VERDICT_BLOCKS_CORRECTION_DETAIL)


class _ReferenceReviewListRequest(BaseModel):
    destination: str = Field(min_length=1, max_length=64)


@app.patch("/api/history/{check_id}/references/{ref_id}/review-list")
async def move_reference_to_review_list(
    check_id: int, ref_id: str, body: _ReferenceReviewListRequest,
    current_user: UserInfo = Depends(require_user),
):
    """File a citation by its saved row identity without starting verification."""
    user_id = get_user_id_filter(current_user)
    refs = await db.get_check_references(check_id, user_id=user_id)
    if refs is None:
        raise HTTPException(status_code=404, detail="Check not found")
    idx = _find_ref_index(refs, ref_id)
    if idx is None:
        raise HTTPException(status_code=404, detail="Reference not found in check")
    target = refs[idx]
    if body.destination == "unverified":
        updated = mark_reference_unverified(target)
    else:
        updated = {**target, "review_list": body.destination, "review_revision": str(uuid.uuid4())}
    decision = await db.replace_check_reference_if_unchanged(check_id, target, updated, user_id=user_id)
    if decision == "list_not_found":
        raise HTTPException(status_code=404, detail="Reference list not found.")
    _refuse_edit_of_running_check(decision)
    if decision != "saved":
        raise HTTPException(status_code=409, detail="The reference changed. Reload the check and try the move again.")
    return {"reference": updated}


class _VerifySingleRequest(SourceKeysRequest):
    # Document re-extraction is normally performed by the central batch action.
    reextract_from_document: bool = False
    # When true, merge ``corrected_reference`` fields into the stored ref
    # before re-verifying. The Corrections-tab "Apply fix" button hits
    # this path so the verifier runs against the FIXED metadata (and the
    # ref typically flips to verified, which moves the health badge).
    apply_correction: bool = False
    # Explicit field overrides applied BEFORE re-verification. Used by
    # the Corrections-tab "↺ Restore" button to roll a previously-
    # applied fix back to the original cited values — the FE snapshots
    # the ref before calling apply_correction and replays those fields
    # here. Keys recognised: title, authors, year, venue, doi, arxiv_id,
    # cited_url.
    overrides: Optional[Dict[str, Any]] = None
    # A user-authored metadata change. Unlike correction restores, this keeps a
    # durable snapshot of the originally extracted fields so the edit can be
    # undone after a refresh or from another browser.
    manual_edit: bool = False
    # Restore the durable snapshot created by ``manual_edit`` and verify those
    # extracted fields again. No browser-side snapshot is required.
    restore_extracted: bool = False
    # When true, skip the global identity cache and force a fresh verifier
    # run across the full configured database/API stack.
    force_all_databases: bool = False
    # Use the local, user-controlled browser session for cited web pages.
    # This is deliberately separate from force_all_databases: authenticated
    # retry should verify the cited page directly and must bypass shared cache.
    use_authenticated_browser: bool = False
    # Hint fields from the UI row the user clicked. Used to disambiguate
    # refs when legacy route ids collide.
    expected_id: Optional[Any] = None
    expected_index: Optional[int] = None
    expected_title: Optional[str] = None


class _ReferenceSearchRequest(BaseModel):
    expected_id: Optional[Any] = None
    expected_index: Optional[int] = None
    expected_title: Optional[str] = None
    semantic_scholar_api_key: Optional[str] = None
    google_books_api_key: Optional[str] = None
    paperclip_api_key: Optional[str] = None


def _reference_search_lane(owner_id: Optional[int]) -> asyncio.Semaphore:
    """Return the in-process worker lane for one user's reference jobs."""
    owner_key = -1 if owner_id is None else int(owner_id)
    lane = _reference_search_lanes.get(owner_key)
    if lane is None:
        lane = asyncio.Semaphore(MAX_REFERENCE_SEARCHES_PER_USER)
        _reference_search_lanes[owner_key] = lane
    return lane


async def _run_queued_reference_search_job(**kwargs: Any) -> None:
    """Hold a queued operation until its user's serialized worker is free."""
    async with _reference_search_global_lane:
        async with _reference_search_lane(kwargs.get("owner_id")):
            await _run_reference_search_job(**kwargs)


async def _create_document_reextractor(check_id, settings, **kwargs):
    """The reader of a saved document, with the options of :func:`_recheck_settings`."""
    from backend.refchecker_wrapper import ProgressRefChecker

    mode = await db.get_setting('extraction_mode') or os.environ.get('REFCHECKER_EXTRACTION_MODE') or 'cascade'
    return await asyncio.to_thread(
        ProgressRefChecker, extraction_mode=mode, check_id=check_id, **settings, **kwargs,
    )


def _open_reference_positions(refs):
    """Rows "Re-check open references" works on: automated error/unverified rows.

    A row the user verified after "Keep original" carries status ``verified``
    and is therefore not reopened; one marked unverified stays open.
    """
    return [i for i, ref in enumerate(refs)
            if not ref.get('review_list') and ref.get('status') in {'error', 'unverified'}]


async def _run_reference_reextraction_job(
    *, operation_id, session_id, check_id, current_user, cancel_event, settings=None,
):
    """Read one source document, re-extract its error/unverified rows and check its unchecked ones."""
    owner_id = get_user_id_filter(current_user)
    settings = settings or {}
    source_keys = {name: settings.get(name) for name in SourceKeysRequest.model_fields}
    progress = {
        'operation_type': 'reextract-errors', 'status': 'queued', 'sequence': 0,
        'completed': 0, 'updated': 0, 'unchanged': 0, 'checked': 0, 'total': 0, 'failures': [],
        'message': 'Waiting to re-extract error and unverified references…',
    }
    reference_key = 'check:reextract-errors'

    async def emit(message_type='reference_reextract_progress', **payload):
        progress['sequence'] += 1
        await db.update_reference_search_operation(operation_id, progress=progress)
        await manager.send_message(session_id, message_type, {
            'operation_id': operation_id, 'session_id': session_id, 'check_id': check_id,
            'reference_key': reference_key, **progress, **payload,
        })

    def check_cancelled():
        if cancel_event.is_set():
            from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled
            raise VerificationCancelled('Reference re-extraction cancelled')

    async def extraction_progress(_stage, data):
        progress['message'] = data.get('message', progress['message'])
        await emit()

    try:
        async with _reference_search_global_lane:
            async with _reference_search_lane(owner_id):
                check_cancelled()
                check = await db.get_check_by_id(check_id, user_id=owner_id)
                refs = await db.get_check_references(check_id, user_id=owner_id)
                if check is None or refs is None:
                    raise ValueError('Check not found')
                # A cancelled check keeps the rows its scan never reached apart
                # from its results. They are open too, and continue here.
                rows = [*refs, *(check.get('unchecked_references') or [])]
                targets = [(i, dict(rows[i])) for i in (*_open_reference_positions(refs), *range(len(refs), len(rows)))]
                source_numbers = [ref.get('entry_number') or ref.get('index') for ref in rows]
                progress.update(status='running', total=len(targets), message='Reading the original document…')
                await db.update_reference_search_operation(operation_id, status='running', progress=progress)
                await emit()
                if targets:
                    extractor = await _create_document_reextractor(
                        check_id, settings, cancel_event=cancel_event,
                        progress_callback=extraction_progress,
                    )
                    pdf_path = await _source_pdf_path_for_check(check)
                    if pdf_path:
                        paper_text = await asyncio.to_thread(extractor._extract_pdf_text, pdf_path)
                    else:
                        paper_text = await _extract_paper_text_for_check(check_id, check, fresh_from_document=True)
                    if not paper_text.strip():
                        raise ValueError('The original document is unavailable for re-extraction.')
                    check_cancelled()
                    fresh_refs, extraction_failures = await extractor._extract_references_for_reverification(
                        paper_text, [source_numbers[position] for position, _ in targets],
                        **({'pdf_path': pdf_path} if pdf_path else {}),
                    )
                    failure_by_index = {failure['index']: failure['message'] for failure in extraction_failures}
                    for position, target in targets:
                        check_cancelled()
                        number = source_numbers[position]
                        progress['message'] = f'Comparing re-extracted reference {progress["completed"] + 1}/{len(targets)}…'
                        await emit()
                        try:
                            if number in failure_by_index:
                                raise ValueError(failure_by_index[number])
                            # Source numbering disambiguates duplicate titles.
                            numbered = [ref for ref in fresh_refs if ref.get('entry_number') == number]
                            # A unique source citation number also anchors a row
                            # whose title or identifiers were extracted differently.
                            anchored = (
                                number is not None and target.get('entry_number') == number
                                and len(numbered) == 1 and source_numbers.count(number) == 1
                            )
                            candidates = numbered if anchored else fresh_refs
                            # The saved rows are grouped by check state, not
                            # source order; never use their position to break a tie.
                            match = 0 if anchored else find_reextracted_reference_index(candidates, target)
                            if match is None:
                                raise ValueError('The source entry could not be matched safely.')
                            unchecked = position >= len(refs)
                            read = db.get_unchecked_references if unchecked else db.get_check_references
                            current_refs = await read(check_id, user_id=owner_id)
                            uid = target['ref_uid']
                            current = next((ref for ref in current_refs or [] if ref.get('ref_uid') == uid), None)
                            if current is None or _reference_search_fingerprint(current) != _reference_search_fingerprint(target):
                                raise ValueError('The reference changed while re-extraction was running.')
                            fresh_reference = candidates[match]
                            if unchecked:
                                # The first check is the ordinary one of the scan.
                                progress['message'] = f'Checking reference [{number}] for the first time…'
                                await emit()
                                result = await _verify_single_reference_impl(
                                    check_id, f'uid:{uid}', _VerifySingleRequest(**source_keys), current_user,
                                    source_reference=fresh_reference, cancel_event=cancel_event,
                                    expected_reference=current, unchecked=True,
                                )
                                progress['checked'] += 1
                                await emit(reference=result['reference'], updated_reference_key=f'uid:{uid}')
                            elif cited_metadata_changed(citation_verification_input(target), fresh_reference):
                                progress['message'] = f'Searching all databases for changed reference [{number}]…'
                                await emit()
                                result = await _verify_single_reference_impl(
                                    check_id, f'uid:{uid}', _VerifySingleRequest(force_all_databases=True, **source_keys),
                                    current_user, source_reference=fresh_reference, cancel_event=cancel_event,
                                    expected_reference=current,
                                )
                                progress['updated'] += 1
                                await emit(reference=result['reference'], updated_reference_key=f'uid:{uid}')
                            else:
                                evidence = {
                                    field: fresh_reference[field]
                                    for field in REFERENCE_SOURCE_FIELDS if field in fresh_reference
                                }
                                if any(current.get(field) != value for field, value in evidence.items()):
                                    updated = {**current, **evidence}
                                    decision = await db.replace_check_reference_if_unchanged(
                                        check_id, current, updated, user_id=owner_id,
                                    )
                                    _refuse_edit_of_running_check(decision)
                                    if decision != 'saved':
                                        raise ValueError('The reference changed while re-extraction was running.')
                                    await emit(reference=updated, updated_reference_key=f'uid:{uid}')
                                progress['unchanged'] += 1
                        except Exception as exc:
                            if exc.__class__.__name__ == 'VerificationCancelled':
                                raise
                            progress['failures'].append({'index': number, 'message': getattr(exc, 'detail', str(exc))})
                        check_cancelled()
                        progress['completed'] += 1
                        await emit()
                progress['status'] = 'completed'
                progress['message'] = (
                    f'Re-extracted {progress["total"]} references. '
                    f'Searched all databases for {progress["updated"]} changed references; '
                    f'{progress["unchanged"]} unchanged.'
                )
                if progress['checked']:
                    progress['message'] += f' Checked {progress["checked"]} references for the first time.'
                if progress['failures']:
                    progress['message'] += f' {len(progress["failures"])} references need review.'
                await emit('reference_reextract_completed')
                await db.update_reference_search_operation(operation_id, status='completed', progress=progress, terminal=True)
    except Exception as exc:
        cancelled = exc.__class__.__name__ == 'VerificationCancelled'
        if not cancelled:
            logger.exception('Reference re-extraction failed: check_id=%s', check_id)
        progress.update(status='cancelled' if cancelled else 'error', message=getattr(exc, 'detail', str(exc)))
        await emit('reference_reextract_completed')
        await db.update_reference_search_operation(
            operation_id, status=progress['status'], progress=progress,
            error_code='cancelled' if cancelled else 'reextract_failed',
            error_message=progress['message'], terminal=True,
        )
    finally:
        active_reference_searches.pop(session_id, None)


@app.get('/api/history/{check_id}/reextract-errors')
async def get_reference_reextractions(check_id: int, current_user: UserInfo = Depends(require_user)):
    owner_id = get_user_id_filter(current_user)
    if await db.get_check_by_id(check_id, user_id=owner_id) is None:
        raise HTTPException(status_code=404, detail='Check not found')
    operations = await db.list_reference_search_operations_for_check(
        check_id, 'check:reextract-errors', user_id=owner_id,
    )
    return {'operations': operations}


@app.post('/api/history/{check_id}/reextract-errors', status_code=202)
async def start_reference_reextraction(
    check_id: int,
    current_user: UserInfo = Depends(require_user),
    keys: Optional[RecheckRequest] = None,
):
    owner_id = get_user_id_filter(current_user)
    check = await db.get_check_by_id(check_id, user_id=owner_id)
    if check is None:
        raise HTTPException(status_code=404, detail='Check not found')
    if check['status'] not in db.FINISHED_CHECK_STATUSES:
        raise HTTPException(status_code=409, detail=_CHECK_RUNNING_DETAIL)
    reference_key = 'check:reextract-errors'
    for op in await db.list_active_reference_search_operations(owner_id):
        if op['check_id'] == check_id and op['reference_key'] == reference_key:
            if op['session_id'] in active_reference_searches:
                return {**op, 'operation_type': 'reextract-errors'}
            await db.update_reference_search_operation(
                op['operation_id'], status='error', error_code='server_restarted',
                error_message='The server restarted before re-extraction completed.', terminal=True,
            )
    # Refuse here what the job could only end with as an error.
    if not (
        await _source_pdf_path_for_check(check)
        or (await _extract_paper_text_for_check(check_id, check, fresh_from_document=True)).strip()
    ):
        raise HTTPException(status_code=409, detail=(
            _lost_source_problem(check.get('paper_source') or '', check.get('source_type') or '')
            or 'The original document of this check is no longer available. Start a new check.'
        ))
    _, settings = await _recheck_settings(check, owner_id, keys or RecheckRequest())
    operation_id, session_id = str(uuid.uuid4()), f'reference-reextract-{uuid.uuid4()}'
    cancel_event = threading.Event()
    # SQLite serializes duplicate starts. Register before its insert is visible
    # so another start or the active-job listing cannot mistake it for an orphan.
    registration = active_reference_searches[session_id] = {
        'cancel_event': cancel_event, 'check_id': check_id,
        'user_id': owner_id, 'operation_id': operation_id,
    }
    try:
        operation, created = await db.create_reference_search_operation(
            operation_id, session_id, check_id, reference_key, user_id=owner_id,
            max_active_per_user=MAX_REFERENCE_JOBS_PER_USER,
        )
        if created:
            await db.update_reference_search_operation(operation_id, progress={'operation_type': 'reextract-errors'})
            registration['task'] = asyncio.create_task(_run_reference_reextraction_job(
                operation_id=operation_id, session_id=session_id, check_id=check_id,
                current_user=current_user, cancel_event=cancel_event, settings=settings,
            ))
        return {**operation, 'operation_type': 'reextract-errors'}
    except ReferenceSearchLimitReached:
        raise HTTPException(status_code=429, detail='Too many queued reference operations')
    finally:
        if 'task' not in registration:
            active_reference_searches.pop(session_id, None)


async def _run_single_reference_verify_job(
    *, operation_id: str, session_id: str, check_id: int, ref_id: str,
    reference_key: str, owner_id: Optional[int], body: _VerifySingleRequest,
    current_user: UserInfo, cancel_event: threading.Event,
) -> None:
    """Run the existing shared re-verifier as a persisted background operation."""
    started = time.perf_counter()
    progress: Dict[str, Any] = {
        "status": "queued", "sequence": 0, "sources": {},
        "operation_type": "verify",
    }

    async def emit(message_type: str, payload: Optional[Dict[str, Any]] = None) -> None:
        progress["sequence"] = int(progress.get("sequence") or 0) + 1
        await manager.send_message(session_id, message_type, {
            "operation_id": operation_id, "check_id": check_id,
            "reference_key": reference_key, "sequence": progress["sequence"],
            "operation_type": "verify", **(payload or {}),
        })

    try:
        async with _reference_search_global_lane:
            async with _reference_search_lane(owner_id):
                if cancel_event.is_set():
                    from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled
                    raise VerificationCancelled("Reference verification cancelled")
                progress["status"] = "running"
                await db.update_reference_search_operation(
                    operation_id, status="running", progress=progress,
                )
                await emit("reference_search_started", {"configured_sources": []})
                # This deliberately calls the established endpoint implementation:
                # re-extraction, cache handling, verifier choice, and result
                # projection remain identical to CLI/bulk/WebUI's prior path.
                result = await _verify_single_reference_impl(check_id, ref_id, body, current_user, cancel_event=cancel_event)
                if cancel_event.is_set():
                    from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled
                    raise VerificationCancelled("Reference verification cancelled")

        reference = result.get("reference") if isinstance(result, dict) else None
        if not isinstance(reference, dict):
            raise RuntimeError("The verification finished without an updated reference")
        progress["status"] = "completed"
        await db.update_reference_search_operation(
            operation_id, status="completed", progress=progress,
            reference=reference, terminal=True,
        )
        await emit("reference_search_completed", {
            "reference": reference,
            "sources": [],
            "duration_ms": round((time.perf_counter() - started) * 1000),
        })
    except Exception as exc:
        cancelled = exc.__class__.__name__ == "VerificationCancelled"
        if not cancelled:
            logger.exception("Background reference verification failed: operation_id=%s", operation_id)
        status = "cancelled" if cancelled else "error"
        message = "Reference verification cancelled" if cancelled else str(exc)
        progress["status"] = status
        await db.update_reference_search_operation(
            operation_id, status=status, progress=progress,
            error_code="cancelled" if cancelled else "verify_failed",
            error_message=message, terminal=True,
        )
        await emit("reference_search_cancelled" if cancelled else "reference_search_error", {
            "error_code": "cancelled" if cancelled else "verify_failed",
            "message": message, "sources": [],
        })
    finally:
        active_reference_searches.pop(session_id, None)


def _reference_search_fingerprint(reference: Dict[str, Any]) -> str:
    fields = {
        key: reference.get(key)
        for key in (*CITED_REFERENCE_FIELDS, *REFERENCE_SOURCE_FIELDS, "cited_metadata", "id", "index",
                    "raw", "type", "review_revision")
    }
    return json.dumps(fields, sort_keys=True, ensure_ascii=False, default=str)


async def _create_reference_search_checker(
    *,
    semantic_scholar_api_key: Optional[str],
    google_books_api_key: Optional[str],
    paperclip_api_key: Optional[str],
    springer_nature_api_key: Optional[str] = None,
    progress_callback: Callable[[Dict[str, Any]], None],
    cancel_event: threading.Event,
):
    """Build a Search-all checker with the normal WebUI local resources."""
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker

    db_paths = await _get_configured_database_paths()
    return EnhancedHybridReferenceChecker(
        semantic_scholar_api_key=semantic_scholar_api_key,
        google_books_api_key=google_books_api_key,
        paperclip_api_key=paperclip_api_key,
        springer_nature_api_key=springer_nature_api_key,
        db_path=db_paths.get("s2"),
        db_paths=db_paths,
        debug_mode=False,
        cache_dir=await _get_configured_cache_dir(),
        progress_callback=progress_callback,
        cancel_event=cancel_event,
    )


async def _run_reference_search_job(
    *, operation_id: str, session_id: str, check_id: int, ref_id: str,
    reference_key: str, owner_id: Optional[int], expected_id: Any,
    expected_index: Optional[int], expected_title: Optional[str],
    semantic_scholar_api_key: Optional[str], google_books_api_key: Optional[str],
    paperclip_api_key: Optional[str], cancel_event: threading.Event,
    expected_reference: Optional[Dict[str, Any]] = None,
) -> None:
    """Run one forced-all verification and stream display-safe source events."""
    started = time.perf_counter()
    progress: Dict[str, Any] = {
        "status": "running", "sequence": 0, "sources": {},
        "configured_sources": [], "operation_type": "search-all",
    }

    async def emit(message_type: str, payload: Optional[Dict[str, Any]] = None) -> None:
        progress["sequence"] = int(progress.get("sequence") or 0) + 1
        data = {
            "operation_id": operation_id,
            "check_id": check_id,
            "reference_key": reference_key,
            "sequence": progress["sequence"],
            **(payload or {}),
        }
        await manager.send_message(session_id, message_type, data)

    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def receive_checker_event(event: Dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, dict(event))

    async def forward_source_events() -> None:
        while True:
            event = await queue.get()
            if event is None:
                return
            database = str(event.get("database") or "unknown")
            progress["sources"][database] = event
            await db.update_reference_search_operation(
                operation_id, progress=progress,
            )
            await emit("reference_search_source", event)

    forwarder = asyncio.create_task(forward_source_events())
    try:
        refs = await db.get_check_references(check_id, user_id=owner_id)
        if refs is None:
            raise LookupError("Check not found")
        idx = _find_ref_index_precise(
            refs, ref_id, expected_id=expected_id,
            expected_index=expected_index, expected_title=expected_title,
        )
        if idx is None:
            raise LookupError("Reference not found")
        target = dict(refs[idx])
        if expected_reference is not None and target != expected_reference:
            raise RuntimeError("reference_changed")
        cited = citation_verification_input(target)

        from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled
        from refchecker.core.refchecker import ArxivReferenceChecker

        checker = await _create_reference_search_checker(
            semantic_scholar_api_key=semantic_scholar_api_key,
            google_books_api_key=google_books_api_key,
            paperclip_api_key=paperclip_api_key,
            progress_callback=receive_checker_event,
            cancel_event=cancel_event,
        )
        configured = [
            {"database": name, "label": checker._format_api_name(name)}
            for name in checker._configured_database_names()
        ]
        progress["configured_sources"] = configured
        await db.update_reference_search_operation(
            operation_id, status="running", progress=progress,
        )
        await emit("reference_search_started", {"configured_sources": configured})

        def run_verify():
            shared_checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
            shared_checker.non_arxiv_checker = checker
            errors, url, verified_data = shared_checker.verify_reference_standard(
                None, cited, force_all_databases=True,
            )
            return verified_data, errors, url

        try:
            verification = asyncio.to_thread(run_verify)
            if REFERENCE_SEARCH_DEADLINE_SECONDS is None:
                verified_data, findings, url = await verification
            else:
                verified_data, findings, url = await asyncio.wait_for(
                    verification, timeout=REFERENCE_SEARCH_DEADLINE_SECONDS,
                )
        except asyncio.TimeoutError as exc:
            cancel_event.set()
            raise TimeoutError("The all-database search exceeded its operator-configured deadline") from exc

        if cancel_event.is_set():
            raise VerificationCancelled("Reference search cancelled")

        if target.get("review_list") and not verified_data and any(
            finding.get("verification_reason") == "provider_failure" and finding.get("sources_negative") == 0
            for finding in findings or []
        ):
            raise RuntimeError("The databases were unavailable. The reference is still in its review list.")

        projection = project_verification_result(
            cited, verified_data, findings, url,
            index=target.get("index"), enrich_enabled=True,
        )
        updated = merge_fresh_verification(target, projection)
        updated.pop("review_list", None)

        saved = await db.replace_check_reference_if_unchanged(
            check_id, target, updated, user_id=owner_id,
        )
        if saved == 'reference_changed':
            raise RuntimeError("reference_changed")
        if saved == 'check_running':
            raise RuntimeError(_CHECK_RUNNING_DETAIL)
        if saved != 'saved':
            raise RuntimeError("Failed to persist verified reference")
        screen_changed_doi(db, check_id, target, updated)
        try:
            await db.upsert_verified_reference(updated, check_id=check_id)
        except Exception:
            pass

        await queue.put(None)
        await forwarder
        duration_ms = round((time.perf_counter() - started) * 1000)
        progress["status"] = "completed"
        await db.update_reference_search_operation(
            operation_id, status="completed", progress=progress,
            reference=updated, terminal=True,
        )
        await emit("reference_search_completed", {
            "reference": updated,
            "sources": list(progress["sources"].values()),
            "duration_ms": duration_ms,
        })
    except Exception as exc:
        cancelled = exc.__class__.__name__ == "VerificationCancelled"
        if not cancelled:
            logger.exception(
                "Reference Search-all job failed before completion: operation_id=%s check_id=%s reference_key=%s",
                operation_id,
                check_id,
                reference_key,
            )
        cancel_event.set()
        await queue.put(None)
        await asyncio.gather(forwarder, return_exceptions=True)
        error_code = (
            "cancelled" if cancelled else
            "deadline_exceeded" if isinstance(exc, TimeoutError) else
            "reference_changed" if str(exc) == "reference_changed" else
            "search_failed"
        )
        status = "cancelled" if cancelled else "error"
        safe_message = (
            "Reference search cancelled" if cancelled else
            "The reference changed while the search was running; no result was saved."
            if error_code == "reference_changed" else str(exc)
        )
        progress["status"] = status
        await db.update_reference_search_operation(
            operation_id, status=status, progress=progress,
            error_code=error_code, error_message=safe_message, terminal=True,
        )
        await emit(
            "reference_search_cancelled" if cancelled else "reference_search_error",
            {"error_code": error_code, "message": safe_message,
             "sources": list(progress["sources"].values())},
        )
    finally:
        active_reference_searches.pop(session_id, None)


# A check may have several concurrent reference requests, or one library removal, never both.
_checks_verifying_in_request: "Counter[int]" = Counter()
_checks_removing_from_library: set[int] = set()


async def _verifies_in_request(check_id: int, _user: UserInfo = Depends(require_user)):
    if check_id in _checks_removing_from_library:
        if await db.library_check_status(check_id, get_user_id_filter(_user), include_teams=False) is None:
            raise HTTPException(status_code=404, detail="Check not found")
        if check_id in _checks_removing_from_library:
            raise HTTPException(status_code=409, detail="Wait for the library removal to finish, then try again.")
    _checks_verifying_in_request[check_id] += 1
    try:
        yield
    finally:
        _checks_verifying_in_request[check_id] -= 1
        if not _checks_verifying_in_request[check_id]:
            del _checks_verifying_in_request[check_id]


@app.post("/api/history/{check_id}/references/{ref_id}/search-all", status_code=202,
          dependencies=[Depends(_verifies_in_request)])
async def start_reference_search(
    check_id: int, ref_id: str, body: _ReferenceSearchRequest,
    current_user: UserInfo = Depends(require_user),
):
    owner_id = get_user_id_filter(current_user)
    refs = await db.get_check_references(check_id, user_id=owner_id)
    if refs is None:
        raise HTTPException(status_code=404, detail="Check not found")
    idx = _find_ref_index_precise(
        refs, ref_id, expected_id=body.expected_id,
        expected_index=body.expected_index, expected_title=body.expected_title,
    )
    if idx is None:
        raise HTTPException(status_code=404, detail="Reference not found in check")
    # Citation numbers and array positions are mutable document metadata. Bind
    # the operation to the durable row UID so duplicate numbers and later list
    # edits cannot move its progress panel to a neighboring card.
    reference_key = f"uid:{refs[idx]['ref_uid']}"

    # An existing operation is recovered below and should not consume a new slot.
    existing_ops = await db.list_active_reference_search_operations(owner_id)
    existing = next(
        (op for op in existing_ops if op["check_id"] == check_id and op["reference_key"] == reference_key),
        None,
    )
    if existing and existing["session_id"] in active_reference_searches:
        return {
            "operation_id": existing["operation_id"], "session_id": existing["session_id"],
            "operation_type": existing.get("progress", {}).get("operation_type", "search-all"),
            "check_id": check_id, "reference_key": reference_key, "status": existing["status"],
        }
    if existing:
        # In-memory tasks do not survive a server restart. Retire the orphan so
        # a new click can start a real operation instead of recovering a ghost.
        await db.update_reference_search_operation(
            existing["operation_id"], status="error", error_code="server_restarted",
            error_message="The server restarted before the search completed.", terminal=True,
        )
    operation_id = str(uuid.uuid4())
    session_id = f"reference-search-{uuid.uuid4()}"
    try:
        operation, created = await db.create_reference_search_operation(
            operation_id, session_id, check_id, reference_key, user_id=owner_id,
            max_active_per_user=MAX_REFERENCE_JOBS_PER_USER,
        )
    except ReferenceSearchLimitReached:
        raise HTTPException(status_code=429, detail="Too many active reference searches")
    if not created:
        return {
            "operation_id": operation["operation_id"], "session_id": operation["session_id"],
            "operation_type": operation.get("progress", {}).get("operation_type", "search-all"),
            "check_id": check_id, "reference_key": reference_key, "status": operation["status"],
        }

    cancel_event = threading.Event()
    ss_key = await _resolve_semantic_scholar_api_key(body.semantic_scholar_api_key)
    books_key = await _resolve_google_books_api_key(body.google_books_api_key)
    paperclip_key = await _resolve_paperclip_api_key(body.paperclip_api_key)
    task = asyncio.create_task(_run_queued_reference_search_job(
        operation_id=operation_id, session_id=session_id, check_id=check_id,
        ref_id=reference_key, reference_key=reference_key, owner_id=owner_id,
        expected_id=body.expected_id, expected_index=body.expected_index,
        expected_title=body.expected_title, expected_reference=refs[idx],
        semantic_scholar_api_key=ss_key, google_books_api_key=books_key,
        paperclip_api_key=paperclip_key, cancel_event=cancel_event,
    ))
    active_reference_searches[session_id] = {
        "task": task, "cancel_event": cancel_event, "check_id": check_id,
        "user_id": owner_id, "operation_id": operation_id,
    }
    return {
        "operation_id": operation_id, "session_id": session_id, "operation_type": "search-all",
        "check_id": check_id, "reference_key": reference_key, "status": "queued",
    }


@app.post("/api/history/{check_id}/references/{ref_id}/verify-async", status_code=202,
          dependencies=[Depends(_verifies_in_request)])
async def start_single_reference_verification(
    check_id: int, ref_id: str, body: _VerifySingleRequest,
    current_user: UserInfo = Depends(require_user),
):
    """Accept verification; created is false if this request's body was not queued."""
    owner_id = get_user_id_filter(current_user)
    refs = await db.get_check_references(check_id, user_id=owner_id)
    if refs is None:
        raise HTTPException(status_code=404, detail="Check not found")
    idx = _find_ref_index_precise(
        refs, ref_id, expected_id=body.expected_id,
        expected_index=body.expected_index, expected_title=body.expected_title,
    )
    if idx is None:
        raise HTTPException(status_code=404, detail="Reference not found in check")
    # Refuse now instead of accepting a job that can only fail; the job checks again when it runs.
    _refuse_correction_of_user_verdict(body, refs[idx])
    reference_key = f"uid:{refs[idx]['ref_uid']}"

    existing_ops = await db.list_active_reference_search_operations(owner_id)
    existing = next(
        (op for op in existing_ops if op["check_id"] == check_id and op["reference_key"] == reference_key),
        None,
    )
    if existing and existing["session_id"] in active_reference_searches:
        return {
            "operation_id": existing["operation_id"], "session_id": existing["session_id"],
            "operation_type": existing.get("progress", {}).get("operation_type", "verify"),
            "check_id": check_id, "reference_key": reference_key, "status": existing["status"], "created": False,
        }
    if existing:
        await db.update_reference_search_operation(
            existing["operation_id"], status="error", error_code="server_restarted",
            error_message="The server restarted before the verification completed.", terminal=True,
        )

    operation_id = str(uuid.uuid4())
    session_id = f"reference-verify-{uuid.uuid4()}"
    try:
        operation, created = await db.create_reference_search_operation(
            operation_id, session_id, check_id, reference_key, user_id=owner_id,
            max_active_per_user=MAX_REFERENCE_JOBS_PER_USER,
        )
    except ReferenceSearchLimitReached:
        raise HTTPException(status_code=429, detail="Too many queued reference verifications")
    if not created:
        return {
            "operation_id": operation["operation_id"], "session_id": operation["session_id"],
            "operation_type": operation.get("progress", {}).get("operation_type", "verify"),
            "check_id": check_id, "reference_key": reference_key, "status": operation["status"], "created": False,
        }

    cancel_event = threading.Event()
    task = asyncio.create_task(_run_single_reference_verify_job(
        operation_id=operation_id, session_id=session_id, check_id=check_id,
        # A legacy position may have shifted by the time the worker starts.
        ref_id=reference_key, reference_key=reference_key, owner_id=owner_id,
        body=body, current_user=current_user, cancel_event=cancel_event,
    ))
    active_reference_searches[session_id] = {
        "task": task, "cancel_event": cancel_event, "check_id": check_id,
        "user_id": owner_id, "operation_id": operation_id,
    }
    return {
        "operation_id": operation_id, "session_id": session_id, "operation_type": "verify",
        "check_id": check_id, "reference_key": reference_key, "status": "queued", "created": True,
    }


@app.get("/api/reference-searches/active")
async def list_active_reference_searches(current_user: UserInfo = Depends(require_user)):
    operations = await db.list_active_reference_search_operations(get_user_id_filter(current_user))
    live = []
    for operation in operations:
        if operation["session_id"] in active_reference_searches:
            live.append(operation)
        else:
            await db.update_reference_search_operation(
                operation["operation_id"], status="error", error_code="server_restarted",
                error_message="The server restarted before the search completed.", terminal=True,
            )
    return {"operations": live}


@app.get("/api/reference-searches/{operation_id}")
async def get_reference_search(operation_id: str, current_user: UserInfo = Depends(require_user)):
    operation = await db.get_reference_search_operation(operation_id, get_user_id_filter(current_user))
    if not operation:
        raise HTTPException(status_code=404, detail="Reference search not found")
    return operation


@app.post("/api/reference-searches/{operation_id}/cancel", status_code=202)
async def cancel_reference_search(operation_id: str, current_user: UserInfo = Depends(require_user)):
    owner_id = get_user_id_filter(current_user)
    operation = await db.get_reference_search_operation(operation_id, owner_id)
    if not operation:
        raise HTTPException(status_code=404, detail="Reference search not found")
    if operation["status"] not in {"queued", "running", "cancelling"}:
        return {"status": operation["status"]}
    active = active_reference_searches.get(operation["session_id"])
    if active:
        active["cancel_event"].set()
        await db.update_reference_search_operation(operation_id, status="cancelling")
    return {"status": "cancellation_requested"}


class _WarningDecisionRequest(BaseModel):
    # Required for warning decisions; unused for the Keep-original verdicts.
    warning_type: Optional[str] = None
    decision: str
    expected_id: Optional[Any] = None
    expected_index: Optional[int] = None
    expected_title: Optional[str] = None
    cached_identity: Optional[str] = None


@app.get("/api/history/{check_id}/references/{ref_id}/citation-comparison")
async def get_citation_comparison(check_id: int, ref_id: str, current_user: UserInfo = Depends(require_user)):
    refs = await db.get_check_references(check_id, user_id=get_user_id_filter(current_user))
    if refs is None:
        raise HTTPException(status_code=404, detail="Check not found")
    idx = _find_ref_index_precise(refs, ref_id)
    if idx is None:
        raise HTTPException(status_code=404, detail="Reference not found")
    return [await db.citation_comparison(refs[idx], w) for w in refs[idx].get('warnings', [])
            if (w.get('warning_type') or w.get('error_type')) == 'cache_inconsistency']


_USER_VERDICT_DECISIONS = {'kept_verified': 'verified', 'kept_unverified': 'unverified', 'undo_kept': None}


async def _decide_user_verdict(check_id, ref_id, body, current_user):
    """Persist or undo the user's verdict, scoped like the other decisions."""
    if body.decision not in _USER_VERDICT_DECISIONS:
        raise HTTPException(status_code=400, detail='Unsupported decision')
    user_id = get_user_id_filter(current_user)
    refs = await db.get_check_references(check_id, user_id=user_id)
    if refs is None:
        raise HTTPException(status_code=404, detail='Check not found')
    idx = _find_ref_index_precise(
        refs, ref_id, expected_id=body.expected_id,
        expected_index=body.expected_index, expected_title=body.expected_title,
    )
    if idx is None:
        raise HTTPException(status_code=404, detail='Reference not found in check')
    verdict = _USER_VERDICT_DECISIONS[body.decision]
    original = refs[idx]
    if verdict and original.get('status') in {'pending', 'checking', 'unchecked', 'in_progress', 'queued', 'processing', 'started'}:
        raise HTTPException(status_code=409, detail='Wait for the reference check to finish, then try again.')
    try:
        updated = apply_user_verdict(original, verdict) if verdict else revert_user_verdict(original)
    except LookupError:
        raise HTTPException(status_code=409, detail='There is no decision to undo. Refresh and try again.')
    outcome = await db.replace_check_reference_if_unchanged(check_id, original, updated, user_id=user_id)
    if outcome == 'not_found':
        raise HTTPException(status_code=404, detail='Check not found')
    _refuse_edit_of_running_check(outcome)
    if outcome != 'saved':
        raise HTTPException(status_code=409, detail='The reference changed. Refresh and try again.')
    return {'decision': body.decision, 'reference': updated}


@app.post("/api/history/{check_id}/references/{ref_id}/warning-decision")
async def decide_reference_warning(
    check_id: int,
    ref_id: str,
    body: _WarningDecisionRequest,
    current_user: UserInfo = Depends(require_user),
):
    """Persist a user's decision on a verifier warning.

    Approval is handled by the existing apply-correction + reverify route.
    This endpoint records dismissal of a speculative candidate while keeping
    the warning in an audit list rather than silently losing it.

    ``kept_verified`` / ``kept_unverified`` record the user's verdict after
    "Keep original" and ``undo_kept`` reverts it (backend/user_verdict.py).
    """
    if body.decision in _USER_VERDICT_DECISIONS or body.decision.startswith('kept_'):
        return await _decide_user_verdict(check_id, ref_id, body, current_user)
    if not body.warning_type:
        raise HTTPException(status_code=400, detail='warning_type is required')
    if body.warning_type == 'cache_inconsistency':
        from refchecker.utils.citation_choices import choice_key, resolve_citation_warning
        await _get_owned_check_or_404(check_id, current_user)
        user_id = get_user_id_filter(current_user)
        refs = await db.get_check_references(check_id, user_id=user_id)
        idx = _find_ref_index_precise(refs, ref_id, expected_id=body.expected_id,
                                      expected_index=body.expected_index, expected_title=body.expected_title)
        if idx is None:
            raise HTTPException(status_code=404, detail='Reference not found')
        warning = next((w for w in refs[idx].get('warnings', [])
                        if (w.get('warning_type') or w.get('error_type')) == 'cache_inconsistency'
                        and w.get('cached_identity') == body.cached_identity), None)
        if warning is None:
            raise HTTPException(status_code=409, detail='Citation comparison changed. Refresh and try again.')
        comparison = await db.citation_comparison(refs[idx], warning)
        try:
            updated, choice = resolve_citation_warning(refs[idx], comparison, body.decision)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        outcome = await db.replace_check_reference_if_unchanged(
            check_id, refs[idx], updated, user_id=user_id,
            citation_choice=(current_user.id, choice_key(comparison['current_citation'], comparison['previous_citation']), choice),
        )
        _refuse_edit_of_running_check(outcome)
        if outcome != 'saved':
            raise HTTPException(status_code=409, detail='Reference changed. Refresh and try again.')
        return {'decision': body.decision, 'reference': updated}

    if body.decision != "dismissed":
        raise HTTPException(status_code=400, detail="Unsupported warning decision")

    user_id = get_user_id_filter(current_user)
    refs = await db.get_check_references(check_id, user_id=user_id)
    if refs is None:
        raise HTTPException(status_code=404, detail="Check not found")
    idx = _find_ref_index_precise(
        refs,
        ref_id,
        expected_id=body.expected_id,
        expected_index=body.expected_index,
        expected_title=body.expected_title,
    )
    if idx is None:
        raise HTTPException(status_code=404, detail="Reference not found in check")

    # Only this row is written back, compared against what was read here, so a
    # decision saved meanwhile on another reference is preserved.
    original = refs[idx]
    target = dict(original)
    kept = []
    dismissed = list(target.get("dismissed_warnings") or [])
    found = False
    for warning in target.get("warnings") or []:
        warning_type = warning.get("error_type") or warning.get("warning_type")
        if (
            not found
            and warning_type == body.warning_type
            and warning.get("requires_user_confirmation")
        ):
            dismissed.append({**warning, "user_decision": "dismissed"})
            found = True
        else:
            kept.append(warning)
    if not found:
        raise HTTPException(status_code=404, detail="Confirmation warning not found")

    target["warnings"] = kept
    target["dismissed_warnings"] = dismissed
    if body.warning_type == "possible_alternative":
        # Persist the semantic outcome, not merely the absence of a warning.
        # Clearing the active correction prevents a rejected candidate from
        # returning as a generic "Apply fix" after refresh; retain it only in
        # the audit field for diagnostics.
        target["match_decision"] = "kept_cited"
        candidate = target.get("corrected_reference")
        if candidate:
            target["dismissed_corrected_reference"] = candidate
        target["corrected_reference"] = None
    if target.get("errors"):
        target["status"] = "error"
    elif kept:
        target["status"] = "warning"
    elif body.warning_type == "possible_alternative":
        # Rejecting the fallback does not verify the originally cited work; it
        # means the checker has no accepted database match for it.
        target["status"] = "unverified"
    elif target.get("suggestions"):
        target["status"] = "suggestion"
    else:
        target["status"] = "verified"

    outcome = await db.replace_check_reference_if_unchanged(check_id, original, target, user_id=user_id)
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="Check not found")
    _refuse_edit_of_running_check(outcome)
    if outcome != "saved":
        raise HTTPException(status_code=409, detail="The reference changed. Refresh and try again.")
    return {"decision": "dismissed", "reference": target}


@app.post("/api/history/{check_id}/references/{ref_id}/verify", dependencies=[Depends(_verifies_in_request)])
async def verify_single_reference(
    check_id: int,
    ref_id: str,
    body: Optional[_VerifySingleRequest] = None,
    current_user: UserInfo = Depends(require_user),
):
    """Verify a stored reference, with optional explicit document re-extraction."""
    return await _verify_single_reference_impl(check_id, ref_id, body, current_user)


async def _verify_single_reference_impl(
    check_id, ref_id, body, current_user, *, source_reference=None, cancel_event=None, expected_reference=None,
    unchecked=False,
):
    """Shared single-row verification used by card and batch orchestration.

    ``unchecked`` selects a row the cancelled scan never reached; its first
    result moves it into the results of the check.
    """
    user_id = get_user_id_filter(current_user)
    read = db.get_unchecked_references if unchecked else db.get_check_references
    refs = await read(check_id, user_id=user_id)
    if refs is None:
        raise HTTPException(status_code=404, detail="Check not found")
    idx = _find_ref_index_precise(
        refs,
        ref_id,
        expected_id=(body.expected_id if body else None),
        expected_index=(body.expected_index if body else None),
        expected_title=(body.expected_title if body else None),
    )
    if idx is None:
        raise HTTPException(status_code=404, detail="Reference not found in check")
    original_reference = refs[idx]
    if expected_reference is not None and original_reference != expected_reference:
        raise HTTPException(status_code=409, detail="The reference changed before verification started.")
    _refuse_correction_of_user_verdict(body, original_reference)
    expected_uids = [r.get("ref_uid") for r in refs]
    target = citation_verification_input(original_reference)
    # This provenance belongs to the saved citation, not to the verifier.
    target.pop("correction_applied", None)
    original_citation = cited_metadata_snapshot(target)
    correction_applied = False
    correction_overwritten = False
    logger.info(
        "Per-ref verify target resolved: route_ref_id=%r idx=%s stored_index=%r title=%r",
        ref_id,
        idx,
        target.get("index"),
        target.get("title"),
    )

    if body and body.manual_edit and body.restore_extracted:
        raise HTTPException(
            status_code=422,
            detail="A reference cannot be edited and restored in the same request.",
        )

    if body and body.restore_extracted:
        try:
            restore_extracted_reference_metadata(target)
            correction_overwritten = True
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    if body and body.manual_edit:
        try:
            apply_manual_reference_edit(
                target,
                body.overrides or {},
                edited_by=getattr(current_user, "id", None),
            )
            correction_overwritten = original_citation != cited_metadata_snapshot(target)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    if body and body.apply_correction:
        findings = [*(target.get("errors") or []), *(target.get("warnings") or [])]
        corrected = build_correction_patch(
            target, findings, candidate=target.get("corrected_reference"),
        )
        if corrected:
            before_apply = cited_metadata_snapshot(target)
            target = apply_correction_patch(target, corrected)
            correction_applied = before_apply != cited_metadata_snapshot(target)
            # Drop the cached "errors / warnings" from the previous run so
            # the badge isn't penalised by stale issues that the fix resolved.
            target["errors"] = []
            target["warnings"] = []

    # Explicit overrides path (Restore button). Replays a FE-side
    # snapshot of the original cited fields, so an "Apply fix" can be
    # reverted. Runs AFTER apply_correction so that — if both were
    # somehow set on the same call — overrides win, matching the
    # caller's intent.
    if (
        body
        and not body.manual_edit
        and isinstance(getattr(body, 'overrides', None), dict)
        and body.overrides
    ):
        before_overrides = cited_metadata_snapshot(target)
        apply_reference_overrides(target, body.overrides, replace_components=True)
        if before_overrides != cited_metadata_snapshot(target):
            correction_overwritten = True
        # Reset the verify cache so the verifier runs fresh against the
        # restored metadata rather than replaying the last result.
        target["errors"] = []
        target["warnings"] = []

    # User-selected fields must be checked fresh. This also guarantees manual
    # edits and restores skip document re-extraction even if an older caller
    # omitted ``force_all_databases``.
    force_all_databases = bool(
        body and (body.force_all_databases or body.manual_edit or body.restore_extracted)
    )

    # Re-extract the selected entry from the source document for the ordinary
    # Re-verify button. Do this before looking in the identity cache: otherwise
    # a stale cached verification could mask newly extracted cited metadata.
    reextract_from_document = bool(body and body.reextract_from_document) and not force_all_databases and not (
        body and (
            body.apply_correction
            or bool(body.overrides)
            or body.use_authenticated_browser
        )
    )
    fresh_reference = source_reference
    if reextract_from_document:
        check = await db.get_check_by_id(check_id, user_id=user_id)
        if not check:
            raise HTTPException(status_code=404, detail="Check not found")

        try:
            _, settings = await _recheck_settings(check, user_id, RecheckRequest())
            extractor = await _create_document_reextractor(check_id, settings)
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception("Single-reference extractor initialization failed")
            raise HTTPException(
                status_code=500,
                detail=f"Could not initialize document extraction: {exc}",
            )

        # Prefer the exact PDF path and the same PDF-text + validated cascade
        # used by the initial check.  Non-PDF sources keep the common text path.
        pdf_path = await _source_pdf_path_for_check(check)
        if pdf_path:
            paper_text = await asyncio.to_thread(
                extractor._extract_pdf_text, pdf_path
            )
        else:
            paper_text = await _extract_paper_text_for_check(
                check_id, check, fresh_from_document=True
            )
        if not paper_text.strip():
            raise HTTPException(
                status_code=409,
                detail="The original document is unavailable, so this reference cannot be extracted again.",
            )

        try:
            selected_reference = await extractor._extract_reference(
                paper_text, target.get('entry_number') or target.get('index'),
                **({'pdf_path': pdf_path} if pdf_path else {}),
            )
            if selected_reference:
                extracted_references = [selected_reference]
            elif pdf_path:
                extracted_references, _ = await extractor._extract_references_from_pdf(
                    pdf_path,
                    paper_text,
                    failure_message="No parser could re-extract references from the original PDF.",
                )
            else:
                extracted_references = await extractor._extract_references(paper_text)
        except Exception as exc:
            logger.exception("Single-reference document re-extraction failed")
            raise HTTPException(
                status_code=500,
                detail=f"Could not extract references from the original document: {exc}",
            )

        # LLM extraction may omit or reorder citations. Match the selected row
        # by stable citation identity; never replace it merely because another
        # freshly extracted reference occupies the same array position.
        fresh_idx = find_reextracted_reference_index(
            extracted_references,
            target,
            preferred_index=idx,
        )
        if fresh_idx is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "This reference could not be matched safely after the document was "
                    "extracted again. The stored reference was left unchanged."
                ),
            )
        if fresh_idx != idx:
            logger.info(
                "Re-extracted reference remapped by identity: stored_idx=%s -> fresh_idx=%s title=%r",
                idx,
                fresh_idx,
                target.get("title"),
            )
        fresh_reference = extracted_references[fresh_idx]
    if fresh_reference is not None:
        before_extraction = cited_metadata_snapshot(target)
        for field in (*CITED_REFERENCE_FIELDS, *REFERENCE_SOURCE_FIELDS, "raw", "type"):
            if field in fresh_reference:
                target[field] = fresh_reference[field]
            else:
                target.pop(field, None)
        if before_extraction != cited_metadata_snapshot(target):
            correction_overwritten = True
        # These describe a previous verification, correction, or document
        # context and must not survive a new source extraction.
        for field in (
            "corrected_reference", "verified_title", "verified_authors",
            "verified_year", "verified_venue", "verified_doi",
            "verified_arxiv_id", "verified_url", "authoritative_urls",
            "matched_db", "enrichment", "citation_context", "errors", "warnings",
        ):
            target.pop(field, None)

    async def persist_verified_row(updated):
        # Both replay and fresh verification must derive the same per-check
        # marker. A provider outage is not a successful correction check.
        updated.pop("correction_applied", None)
        if not correction_overwritten:
            citation_changed = original_citation != cited_metadata_snapshot(citation_verification_input(updated))
            if citation_changed and correction_applied:
                provider_failure = any(
                    finding.get("verification_reason") == "provider_failure"
                    for finding in [*(updated.get("errors") or []), *(updated.get("warnings") or [])]
                )
                if not provider_failure:
                    updated["correction_applied"] = True
            elif not citation_changed and original_reference.get("correction_applied") is True:
                updated["correction_applied"] = True
        if cancel_event and cancel_event.is_set():
            from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled
            raise VerificationCancelled('Reference verification cancelled')
        save = db.save_first_reference_check if unchecked else db.replace_check_reference_if_unchanged
        decision = await save(check_id, original_reference, updated, user_id=user_id)
        _refuse_edit_of_running_check(decision)
        if decision != "saved":
            raise HTTPException(status_code=409, detail="The reference changed during verification; its newer data was preserved.")
        screen_changed_doi(db, check_id, original_reference, updated)

    # Try the global identity cache first unless caller explicitly forced a
    # fresh all-databases re-search.
    cached = None
    if (
        not force_all_databases
        and not reextract_from_document
        and body and (body.apply_correction or bool(body.overrides))
        and not (body and body.use_authenticated_browser)
    ):
        try:
            cached = await db.lookup_verified_reference(target)
        except Exception:
            cached = None

    def _cache_is_pre_split(cached_result: Dict[str, Any]) -> bool:
        """Entries written before the cited-vs-verified split overwrote
        cited title/authors/year/venue/doi/arxiv_id with verified values
        but never wrote any of the new ``verified_*`` siblings. Replaying
        them would reintroduce the "mixed up metadata" bug. Detect the
        old shape so we force a fresh verification instead of replaying
        a corrupted cache entry."""
        if not isinstance(cached_result, dict):
            return False
        # Newer entries always carry at least one verified_* sibling
        # when verified_data was non-empty; old entries never do.
        has_new_shape = any(
            cached_result.get(k) for k in (
                "verified_title", "verified_authors", "verified_year",
                "verified_venue", "verified_doi", "verified_arxiv_id",
            )
        )
        if has_new_shape:
            return False
        # If the entry has a status of verified/warning AND a matched_db
        # but no verified_* siblings, it's almost certainly old-shape.
        looks_verified = cached_result.get("status") in {"verified", "warning"} and bool(
            cached_result.get("matched_db") or cached_result.get("verified_url")
            or cached_result.get("authoritative_urls")
        )
        return looks_verified

    if (
        cached
        and isinstance(cached.get("result"), dict)
        and cached["result"]
        and not _cache_is_pre_split(cached["result"])
        and cached_verification_matches(target, cached["result"])
    ):
        updated = {**cached["result"], **project_cited_evidence(target)}
        updated["id"] = target.get("id")
        updated["index"] = target.get("index")
        updated["ref_uid"] = target.get("ref_uid")
        updated["from_cache"] = True
        for field in ("review_list", "review_revision"):
            if field in target:
                updated[field] = target[field]
        if updated.get("corrected_reference"):
            updated["corrected_reference"] = safe_correction_candidate(
                updated["corrected_reference"],
                [*(updated.get("errors") or []), *(updated.get("warnings") or [])],
            )
        await persist_verified_row(updated)
        return {"reference": updated, "from_cache": True}

    # Run a fresh verification against the hybrid checker.
    try:
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
        from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
        from refchecker.core.refchecker import ArxivReferenceChecker

        keys = body or SourceKeysRequest()
        ss_api_key = await _resolve_semantic_scholar_api_key(keys.semantic_scholar_api_key)
        # Later card-detail and year lookups of this request use the same key.
        from refchecker.utils.semantic_scholar_rate_limiter import set_semantic_scholar_key
        set_semantic_scholar_key(ss_api_key)
        checker = await _create_reference_search_checker(
            semantic_scholar_api_key=ss_api_key,
            google_books_api_key=await _resolve_google_books_api_key(keys.google_books_api_key),
            paperclip_api_key=await _resolve_paperclip_api_key(keys.paperclip_api_key),
            springer_nature_api_key=await _resolve_springer_nature_api_key(keys.springer_nature_api_key),
            progress_callback=None, cancel_event=cancel_event,
        )
        def _run_verify():
            from contextlib import nullcontext
            auth_scope = nullcontext()
            if body and body.use_authenticated_browser:
                # The endpoint is local-only; keep the profile key opaque to
                # the verifier and scoped to this worker invocation.
                from refchecker.authenticated_browser import authenticated_browser_profile
                auth_scope = authenticated_browser_profile(
                    _authenticated_browser_profile_for_user(current_user)
                )
            with auth_scope:
                shared_checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
                shared_checker.non_arxiv_checker = checker
                errors, url, verified_data = shared_checker.verify_reference_standard(
                    None,
                    target,
                    force_all_databases=force_all_databases,
                )
                return verified_data, errors, url

        verified_data, errors, url = await asyncio.to_thread(_run_verify)
    except Exception as e:
        logger.exception("Per-ref verify failed")
        raise HTTPException(status_code=500, detail=f"Verify failed: {e}")

    # Project the raw verifier tuple through the exact same display/result
    # builder as the initial scan.  A fresh all-databases search must replace
    # stale source labels, findings, URLs, enrichment, and correction state;
    # only stable citation/history fields survive the merge.
    projection = project_verification_result(
        dict(target),
        verified_data,
        errors,
        url,
        index=target.get("index"),
        enrich_enabled=True,
    )
    updated = merge_fresh_verification(target, projection)
    await persist_verified_row(updated)

    # Manual-edit provenance belongs to the current check; do not copy it to
    # the global identity cache.
    if not (
        body
        and (
            body.manual_edit
            or body.restore_extracted
            or body.use_authenticated_browser
        )
    ):
        try:
            await db.upsert_verified_reference(updated, check_id=check_id)
        except Exception:
            pass

    return {"reference": updated, "from_cache": False}

    # Assemble a verified result on top of the existing ref so the row
    # keeps its id/index but picks up the new status/errors/url.
    # Use the same classifier as the batch path (backend/reference_status.py):
    # this endpoint used to fold warning_type into error_type, which made
    # status="error" unreachable (a real author mismatch was shown as a mild
    # warning) while simultaneously putting warnings in `errors`, so the
    # status icon contradicted the row's own status.
    status, sanitized = classify_verification_result(dict(target), verified_data, errors, url)
    ref_errors, ref_warnings = split_errors_and_warnings(sanitized)

    updated = dict(target)
    updated["status"] = status
    updated["errors"] = ref_errors
    updated["warnings"] = ref_warnings
    updated["verified_url"] = url
    if verified_data:
        # Surface the canonical metadata in dedicated `verified_*` fields
        # rather than overwriting the cited title/authors/year. Mixing the
        # two on the same field (which is what the old code did) caused
        # the References tab to show inconsistent metadata: re-verified
        # rows showed the newer canonical metadata while never-re-verified
        # rows still showed the cited values, so the user saw "mixed up"
        # versions side-by-side.
        for src_key, dst_key in (
            ("title", "verified_title"),
            ("authors", "verified_authors"),
            ("year", "verified_year"),
            ("venue", "verified_venue"),
            ("doi", "verified_doi"),
            ("arxiv_id", "verified_arxiv_id"),
        ):
            if verified_data.get(src_key):
                updated[dst_key] = verified_data[src_key]
        updated["matched_db"] = verified_data.get("source") or updated.get("matched_db")
        updated["authoritative_urls"] = build_authoritative_urls(
            updated,
            verified_data,
            url,
            status=status,
            verified_via_webpage=bool(verified_data.get("web_metadata")),
        )
        # Display-ready enrichment payload — cited-by counts, reference
        # count, Field of Study, and author profiles.
        # Pulled by the References tab to render the metadata strip.
        try:
            from refchecker.utils.enrichment import backfill_enrichment, build_enrichment
            # Cross-source backfill (R21/R22) for the add-ref verify path:
            # backfill missing-only counts / abstract / tldr / funding by DOI
            # from OpenAlex / Crossref / S2 before projecting. Never overwrites
            # a real value, never fabricates, soft-fails, bounded.
            if isinstance(verified_data, dict):
                backfill_enrichment(verified_data, target)
            enrichment = build_enrichment(verified_data)
            if enrichment:
                updated["enrichment"] = enrichment
        except Exception as e:
            logger.debug("enrichment extraction failed: %s", e)

    refs[idx] = updated
    ok = await db.replace_check_references(check_id, refs, user_id=user_id, expected_uids=expected_uids)
    if not ok:
        raise HTTPException(status_code=409, detail="The reference list changed. Refresh and try again.")

    # Push the freshly-verified ref into the global identity cache so the
    # next check that touches it gets an instant hit.
    # Manual-edit provenance belongs to this check and user. Do not copy its
    # original snapshot into the global identity cache, where it could later be
    # replayed into an unrelated check.
    if not (body and (body.manual_edit or body.restore_extracted)):
        try:
            await db.upsert_verified_reference(updated, check_id=check_id)
        except Exception:
            pass

    return {"reference": updated, "from_cache": False}


@app.post("/api/history/{check_id}/references/{ref_id}/suggest-alternative")
async def suggest_alternative_reference(
    check_id: int,
    ref_id: str,
    current_user: UserInfo = Depends(require_user),
):
    """Find real papers that may match an unverified or incorrect citation."""
    user_id = get_user_id_filter(current_user)
    refs = await db.get_check_references(check_id, user_id=user_id)
    if refs is None:
        raise HTTPException(status_code=404, detail="Check not found")
    idx = _find_ref_index(refs, ref_id)
    if idx is None:
        raise HTTPException(status_code=404, detail="Reference not found in check")
    target = refs[idx]
    title = (target.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Reference has no title to search on")

    import httpx

    api_key = await _resolve_semantic_scholar_api_key(None)
    headers = {"x-api-key": api_key} if api_key else {}
    semantic_scholar_data: Dict[str, Any] = {"data": []}
    semantic_scholar_rate_limited = False
    semantic_scholar_error: Optional[str] = None

    async with httpx.AsyncClient(timeout=10.0) as client:
        for attempt in range(3):
            try:
                response = await client.get(
                    "https://api.semanticscholar.org/graph/v1/paper/search",
                    params={
                        "query": title,
                        "limit": 5,
                        "fields": "paperId,title,authors,year,externalIds,url",
                    },
                    headers=headers,
                )
                if response.status_code == 429:
                    semantic_scholar_rate_limited = True
                    try:
                        wait_seconds = float(response.headers.get("Retry-After", "1.5"))
                    except (TypeError, ValueError):
                        wait_seconds = 1.5
                    await asyncio.sleep(min(8.0, max(0.5, wait_seconds)) * (2 ** attempt))
                    continue
                if response.status_code >= 400:
                    semantic_scholar_error = (
                        f"Semantic Scholar search failed with HTTP {response.status_code}"
                    )
                    break
                payload = response.json()
                semantic_scholar_data = payload if isinstance(payload, dict) else {"data": []}
                semantic_scholar_error = None
                break
            except httpx.HTTPError as error:
                semantic_scholar_error = str(error)
                await asyncio.sleep(0.4 * (2 ** attempt))
    if semantic_scholar_error:
        logger.debug("Suggest-alternative Semantic Scholar search failed: %s", semantic_scholar_error)

    candidates: List[Dict[str, Any]] = []
    for paper in (semantic_scholar_data.get("data") or [])[:5]:
        external_ids = paper.get("externalIds") or {}
        candidates.append({
            "title": paper.get("title"),
            "authors": [
                author.get("name")
                for author in (paper.get("authors") or [])
                if author.get("name")
            ],
            "year": paper.get("year"),
            "doi": external_ids.get("DOI"),
            "arxiv_id": external_ids.get("ArXiv"),
            "url": paper.get("url"),
            "paperId": paper.get("paperId"),
            "source": "semantic_scholar",
        })

    # Crossref improves coverage in medicine and the humanities.
    if len(candidates) < 3:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    "https://api.crossref.org/works",
                    params={
                        "query.bibliographic": title,
                        "rows": 5,
                        "select": "DOI,title,author,issued,container-title",
                    },
                )
                if response.status_code == 200:
                    payload = response.json()
                    for item in (payload.get("message", {}).get("items") or [])[:5]:
                        candidate_title = (item.get("title") or [None])[0]
                        if not candidate_title:
                            continue
                        authors = []
                        for author in (item.get("author") or [])[:8]:
                            full_name = f"{author.get('given') or ''} {author.get('family') or ''}".strip()
                            if full_name:
                                authors.append(full_name)
                        date_parts = item.get("issued", {}).get("date-parts")
                        year = date_parts[0][0] if date_parts and date_parts[0] else None
                        doi = item.get("DOI")
                        candidates.append({
                            "title": candidate_title,
                            "authors": authors,
                            "year": year,
                            "doi": doi,
                            "arxiv_id": None,
                            "url": f"https://doi.org/{doi}" if doi else None,
                            "venue": (item.get("container-title") or [None])[0],
                            "source": "crossref",
                        })
        except Exception as error:
            logger.debug("Crossref suggest-alternative fallback failed: %s", error)

    # OpenAlex provides a broad final metadata fallback.
    if len(candidates) < 3:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    "https://api.openalex.org/works",
                    params={
                        "search": title,
                        "per-page": 5,
                        "select": "id,title,doi,publication_year,authorships",
                    },
                )
                if response.status_code == 200:
                    payload = response.json()
                    for work in (payload.get("results") or [])[:5]:
                        candidate_title = work.get("title")
                        if not candidate_title:
                            continue
                        candidates.append({
                            "title": candidate_title,
                            "authors": [
                                authorship.get("author", {}).get("display_name")
                                for authorship in (work.get("authorships") or [])
                                if authorship.get("author", {}).get("display_name")
                            ],
                            "year": work.get("publication_year"),
                            "doi": (work.get("doi") or "").replace("https://doi.org/", "") or None,
                            "arxiv_id": None,
                            "url": work.get("id"),
                            "source": "openalex",
                        })
        except Exception as error:
            logger.debug("OpenAlex suggest-alternative fallback failed: %s", error)

    # Crossref and OpenAlex commonly return the same work.
    from refchecker.utils.suggestion_ranking import merge_reference_suggestions
    candidates = merge_reference_suggestions(candidates)[:8]

    # Prefer candidates that cite works also cited by the checked paper.
    try:
        other_paper_ids: set[str] = set()
        for reference in refs:
            if reference is target:
                continue
            for url_entry in (reference.get("authoritative_urls") or []):
                match = re.search(
                    r"semanticscholar\.org/paper/([0-9a-f]+)",
                    url_entry.get("url") or "",
                    re.IGNORECASE,
                )
                if match:
                    other_paper_ids.add(match.group(1).lower())
        if other_paper_ids and candidates:
            async with httpx.AsyncClient(timeout=10.0) as client:
                for candidate in candidates:
                    paper_id = candidate.get("paperId")
                    if not paper_id:
                        candidate["overlap"] = 0
                        continue
                    try:
                        response = await client.get(
                            f"https://api.semanticscholar.org/graph/v1/paper/{paper_id}/references",
                            params={"fields": "citedPaper.paperId", "limit": 100},
                            headers=headers,
                        )
                        if response.status_code != 200:
                            candidate["overlap"] = 0
                            continue
                        cited_ids = {
                            (entry.get("citedPaper", {}) or {}).get("paperId", "").lower()
                            for entry in (response.json().get("data") or [])
                        }
                        candidate["overlap"] = len(cited_ids & other_paper_ids)
                    except Exception:
                        candidate["overlap"] = 0
            candidates.sort(key=lambda candidate: candidate.get("overlap", 0), reverse=True)
            if candidates and candidates[0].get("overlap", 0) > 0:
                candidates[0]["overlap_winner"] = True
    except Exception as error:
        logger.debug("Suggest-alternative overlap pass skipped: %s", error)

    llm_candidates: List[Dict[str, Any]] = []
    try:
        default_config = await db.get_default_llm_config(user_id=user_id)
        if default_config and default_config.get("provider"):
            from refchecker.llm.base import create_llm_provider

            _refuse_server_key_for_user_endpoint(
                *(default_config.get(key) for key in ("provider", "model", "endpoint", "api_key")),
            )
            llm_config = {
                key: default_config[key]
                for key in (
                    "model", "api_key", "endpoint", "reasoning_effort",
                    "max_tokens", "context_length", "timeout_seconds",
                )
                if default_config.get(key) not in (None, "")
            }
            provider = create_llm_provider(default_config["provider"], llm_config)
            if provider and (not hasattr(provider, "is_available") or provider.is_available()):
                authors = target.get("authors")
                authors_text = (
                    ", ".join(str(author) for author in authors[:10])
                    if isinstance(authors, list)
                    else str(authors or "")
                )
                prompt = (
                    "You are helping resolve an unverified or incorrect academic citation.\n"
                    "Given the possibly inaccurate reference below, identify up to 3 REAL papers "
                    "the author may have meant. Return a strict JSON array with fields: title, "
                    "authors (array of strings), year (integer), venue, doi (or null), "
                    "arxiv_id (or null), url (or null), and reason (one short sentence).\n"
                    "When known, provide a direct https URL to the work's publisher page, "
                    "institutional repository record, or original report/PDF. This is especially "
                    "useful for technical reports without a DOI. Do not invent or guess URLs "
                    "or identifiers; use null when unknown. A URL is a lead for subsequent "
                    "verification, not proof that the work exists.\n\n"
                    f"Title: {title}\nAuthors: {authors_text}\n"
                    f"Year: {target.get('year') or 'unknown'}\n"
                    f"Venue: {target.get('venue') or 'unknown'}\n\n"
                    "Respond with only the JSON array, without prose or Markdown."
                )

                try:
                    raw_response = await asyncio.to_thread(provider._call_llm, prompt)
                except Exception as error:
                    logger.debug("LLM suggest-alternative call failed: %s", error)
                    raw_response = None
                if raw_response:
                    match = re.search(r"\[.*\]", raw_response.strip(), re.DOTALL)
                    if match:
                        try:
                            parsed = json.loads(match.group(0))
                        except (TypeError, ValueError):
                            parsed = []
                        if isinstance(parsed, list):
                            for item in parsed[:3]:
                                if not isinstance(item, dict) or not item.get("title"):
                                    continue
                                doi = item.get("doi")
                                arxiv_id = item.get("arxiv_id")
                                source_url = item.get("url")
                                if isinstance(source_url, str):
                                    source_url = source_url.strip()
                                    try:
                                        from urllib.parse import urlsplit
                                        parsed_url = urlsplit(source_url)
                                        if (
                                            parsed_url.scheme not in {"http", "https"}
                                            or not parsed_url.hostname
                                            or parsed_url.username or parsed_url.password
                                            or any(char.isspace() for char in source_url)
                                        ):
                                            source_url = None
                                    except ValueError:
                                        source_url = None
                                else:
                                    source_url = None
                                llm_candidates.append({
                                    "title": item["title"],
                                    "authors": item.get("authors") or [],
                                    "year": item.get("year"),
                                    "venue": item.get("venue"),
                                    "doi": doi,
                                    "arxiv_id": arxiv_id,
                                    "url": (
                                        source_url or (f"https://doi.org/{doi}" if doi
                                        else f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id
                                        else None)
                                    ),
                                    "reason": item.get("reason"),
                                    "source": "llm",
                                })
    except Exception as error:
        logger.debug("LLM suggest-alternative augmentation skipped: %s", error)

    from refchecker.utils.suggestion_ranking import rank_reference_suggestions
    return {
        "reference_id": ref_id,
        "cited_title": title,
        "candidates": rank_reference_suggestions(target, llm_candidates + candidates),
        "rate_limited": semantic_scholar_rate_limited,
    }


class _InvestigateSuggestionRequest(BaseModel):
    title: str = Field(min_length=1, max_length=2000)
    authors: List[str] = Field(default_factory=list)
    year: Optional[int] = None
    venue: Optional[str] = None
    doi: Optional[str] = None
    arxiv_id: Optional[str] = None
    url: Optional[str] = None
    source: Optional[str] = None
    sources: List[str] = Field(default_factory=list)
    links: List[Dict[str, Any]] = Field(default_factory=list)
    observations: List[Dict[str, Any]] = Field(default_factory=list)


@app.post("/api/history/{check_id}/references/{ref_id}/investigate-suggestion", dependencies=[Depends(_verifies_in_request)])
async def investigate_reference_suggestion(
    check_id: int, ref_id: str, body: _InvestigateSuggestionRequest,
    current_user: UserInfo = Depends(require_user),
):
    """Investigate a candidate and save confirmations of unchanged cited metadata."""
    owner_id = get_user_id_filter(current_user)
    refs = await db.get_check_references(check_id, user_id=owner_id)
    if refs is None or _find_ref_index(refs, ref_id) is None:
        raise HTTPException(status_code=404, detail="Reference not found in check")
    target = dict(refs[_find_ref_index(refs, ref_id)])
    candidate = body.model_dump(exclude_none=True, exclude={'source', 'sources', 'links', 'observations'})
    if body.url:
        from urllib.parse import urlsplit
        try:
            parsed = urlsplit(body.url)
            valid = parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password
        except ValueError:
            valid = False
        if not valid:
            raise HTTPException(status_code=422, detail="Source link must be an HTTP or HTTPS URL")
    cancel_event = threading.Event()
    events = []
    async with _reference_search_global_lane:
        async with _reference_search_lane(owner_id):
            checker = await _create_reference_search_checker(
                semantic_scholar_api_key=await _resolve_semantic_scholar_api_key(None),
                google_books_api_key=await _resolve_google_books_api_key(None),
                paperclip_api_key=await _resolve_paperclip_api_key(None),
                progress_callback=events.append, cancel_event=cancel_event,
            )

            def run_verify():
                from refchecker.core.refchecker import ArxivReferenceChecker

                shared = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
                shared.non_arxiv_checker = checker
                return shared.verify_reference_standard(None, dict(candidate), force_all_databases=True)

            try:
                findings, url, verified_data = await asyncio.wait_for(
                    asyncio.to_thread(run_verify), timeout=REFERENCE_SEARCH_DEADLINE_SECONDS,
                )
            except asyncio.TimeoutError:
                raise HTTPException(status_code=504, detail="Suggestion investigation timed out")
            finally:
                cancel_event.set()
    from refchecker.utils.reference_evidence import compare_reference_evidence
    from copy import deepcopy
    retrieved_metadata = deepcopy(verified_data)
    citation = citation_verification_input(target)
    comparison = compare_reference_evidence(citation, retrieved_metadata)
    # Candidate-relative bibliographic discrepancies are replaced by findings
    # comparing the original citation directly with the retrieved record.
    bibliographic_fields = ('title', 'author', 'year', 'venue', 'doi', 'arxiv', 'pmid', 'isbn')
    original_findings = comparison['findings'] + [
        finding for finding in (findings or [])
        if not str(finding.get('error_type') or finding.get('warning_type') or '').lower().startswith(bibliographic_fields)
    ]
    projection = project_verification_result(candidate, verified_data, findings, url, enrich_enabled=True)
    original_projection = project_verification_result(citation, deepcopy(retrieved_metadata), original_findings, url, enrich_enabled=True)
    web_metadata = (verified_data or {}).get('web_metadata')
    accessibility_only = bool(web_metadata) and (
        web_metadata.get('access_blocked') or not web_metadata.get('page_title')
    )
    confirmed_original = (
        bool(verified_data)
        and original_projection.get('status') == 'verified'
        and not accessibility_only
        and comparison['confirmed']
    )
    saved = False
    cache_saved = False
    updated = None
    evidence = {
        'id': str(uuid.uuid4()),
        'retrieved_at': datetime.now(timezone.utc).isoformat(),
        'method': 'shared_verifier_all_databases',
        'original_citation': target,
        'selected_suggestion': body.model_dump(exclude_none=True),
        'source_url': url,
        'matched_database': (retrieved_metadata or {}).get('_matched_database'),
        'retrieved_metadata': retrieved_metadata,
        'database_events': events,
        'candidate_findings': findings or [],
        'comparison': comparison,
        'accepted_changes': [],
    }
    if confirmed_original:
        updated = merge_fresh_verification(target, original_projection)
        updated['verification_evidence'] = {
            key: evidence[key] for key in ('id', 'retrieved_at', 'method', 'source_url', 'matched_database', 'retrieved_metadata', 'comparison', 'accepted_changes')
        }
    decision = await db.commit_reference_investigation(check_id, target, updated, evidence, user_id=owner_id)
    _refuse_edit_of_running_check(decision)
    if decision == 'reference_changed':
        raise HTTPException(status_code=409, detail="The original reference changed during investigation; evidence was retained but the reference was not overwritten")
    if decision == 'not_found':
        raise HTTPException(status_code=404, detail="Check not found")
    saved = decision == 'saved'
    if saved:
        try:
            cache_saved = bool(await db.upsert_verified_reference(updated, check_id=check_id))
        except Exception:
            logger.exception("Could not cache confirmed suggestion for check %s", check_id)
    return {
        "reference": projection,
        "original_comparison": comparison,
        "evidence_id": evidence['id'],
        "retrieved_at": evidence['retrieved_at'],
        "updated_reference": updated,
        "sources": list({event['database']: event for event in events if event.get('database')}.values()),
        "saved": saved,
        "cache_saved": cache_saved,
        "save_reason": (
            "confirmed_original" if saved else
            "source_accessibility_only" if accessibility_only else
            "retrieved_metadata_differs" if any(field['status'] == 'different' for field in comparison['fields']) else
            "insufficient_evidence" if any(field['status'] == 'unknown' for field in comparison['fields']) else
            "not_confirmed"
        ),
    }


@app.get("/api/history/{check_id}/references/{ref_id}/investigations")
async def list_reference_investigations(
    check_id: int,
    ref_id: str,
    current_user: UserInfo = Depends(require_user),
):
    """Return the persisted investigation trail for one reference."""
    owner_id = get_user_id_filter(current_user)
    refs = await db.get_check_references(check_id, user_id=owner_id)
    index = _find_ref_index(refs or [], ref_id)
    if refs is None or index is None:
        raise HTTPException(status_code=404, detail="Reference not found in check")

    reference = refs[index]
    reference_uid = str(
        reference.get("ref_uid")
        or reference.get("id")
        or reference.get("index")
        or ""
    )
    return {
        "reference_id": ref_id,
        "investigations": await db.list_reference_investigations(
            check_id,
            reference_uid,
            user_id=owner_id,
        ),
    }


class _AuthorProfileRequest(BaseModel):
    author_id: Optional[str] = None      # Semantic Scholar author id
    openalex_id: Optional[str] = None    # OpenAlex author id (A…) — fallback for non-S2 authors


# Module-level TTL cache for S2 author profiles — the hover tooltip can fire
# many times for the same author across a bibliography; this keeps us well
# under S2's per-IP rate limit. {author_id: (fetched_monotonic, payload)}
_AUTHOR_PROFILE_CACHE: dict = {}
_AUTHOR_PROFILE_TTL = 6 * 60 * 60  # 6 hours


async def _noop_none() -> None:
    """An awaitable placeholder so ``gather`` can keep a fixed shape when only
    one of the two author ids is known."""
    return None


async def _fetch_s2_author(author_id: str) -> Optional[Dict[str, Any]]:
    """Semantic Scholar author record: the richest source (adds recent papers).

    Note S2 publishes no i10-index, which is why OpenAlex is consulted
    alongside it rather than only as a fallback. Soft-fails to None so one
    provider being down never sinks the other's data.
    """
    import httpx

    try:
        api_key = await _resolve_semantic_scholar_api_key(None)
        headers = {"x-api-key": api_key} if api_key else {}
        fields = "name,affiliations,paperCount,citationCount,hIndex,homepage,papers.title,papers.year"
        url = f"https://api.semanticscholar.org/graph/v1/author/{author_id}"
        async with httpx.AsyncClient() as client:
            r = await client.get(url, params={"fields": fields}, headers=headers, timeout=10.0)
        if r.status_code != 200:
            return None
        d = r.json() or {}
    except Exception as e:
        logger.debug("s2 author fetch failed for %s: %s", author_id, e)
        return None
    papers = [
        {"title": p.get("title"), "year": p.get("year")}
        for p in (d.get("papers") or [])
        if p.get("title")
    ]
    papers.sort(key=lambda p: (p.get("year") or 0), reverse=True)
    return {
        "available": True,
        "name": d.get("name"),
        "affiliations": d.get("affiliations") or [],
        "paperCount": d.get("paperCount"),
        "citationCount": d.get("citationCount"),
        "hIndex": d.get("hIndex"),
        "homepage": d.get("homepage"),
        "papers": papers[:5],
        "source": "semantic_scholar",
        "metricsSource": "semantic_scholar" if d.get("hIndex") is not None else None,
    }


async def _fetch_openalex_author(openalex_id: str) -> Optional[Dict[str, Any]]:
    """OpenAlex author record — the only free source here that publishes an
    i10-index (``summary_stats.i10_index``), alongside h-index.
    Soft-fails to None so a bad response never breaks the hover card."""
    import httpx

    try:
        vid = openalex_id if openalex_id.startswith("A") else str(openalex_id).rsplit("/", 1)[-1]
        async with httpx.AsyncClient() as client:
            r = await client.get(f"https://api.openalex.org/authors/{vid}", timeout=10.0)
        if r.status_code != 200:
            return None
        d = r.json() or {}
    except Exception as e:
        logger.debug("openalex author fetch failed for %s: %s", openalex_id, e)
        return None
    ss = d.get("summary_stats") or {}
    insts = [
        i.get("display_name")
        for i in (d.get("last_known_institutions") or [])
        if isinstance(i, dict) and i.get("display_name")
    ]
    if not insts:
        for aff in (d.get("affiliations") or [])[:2]:
            nm = ((aff or {}).get("institution") or {}).get("display_name")
            if nm:
                insts.append(nm)
    return {
        "available": True,
        "name": d.get("display_name"),
        "affiliations": insts,
        "paperCount": d.get("works_count"),
        "citationCount": d.get("cited_by_count"),
        "hIndex": ss.get("h_index"),
        "i10Index": ss.get("i10_index"),
        "homepage": None,
        "papers": [],
        "source": "openalex",
        "metricsSource": "openalex" if ss.get("h_index") is not None else None,
    }


def _merge_author_profiles(
    primary: Optional[Dict[str, Any]],
    openalex: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Combine the Semantic Scholar profile with OpenAlex's extra metrics.

    Semantic Scholar stays authoritative for everything it reports, so the
    numbers already on screen do not shift when OpenAlex is consulted. OpenAlex
    only fills gaps — most importantly the i10-index, which S2 does not publish.

    The two are computed over *different corpora*, so an h-index from one and an
    i10-index from the other are not strictly comparable. Rather than silently
    mixing them, each metric is labelled with the source it came from
    (``metricsSource`` / ``i10Source``) and the UI says so on hover.
    """
    if not primary:
        return openalex or {"available": False}
    if not openalex:
        return primary

    merged = dict(primary)
    if merged.get("i10Index") is None and openalex.get("i10Index") is not None:
        merged["i10Index"] = openalex["i10Index"]
    for key in ("hIndex", "paperCount", "citationCount", "homepage"):
        if merged.get(key) is None and openalex.get(key) is not None:
            merged[key] = openalex[key]
            merged["metricsSource"] = merged.get("metricsSource") or "openalex"
    if not merged.get("affiliations") and openalex.get("affiliations"):
        merged["affiliations"] = openalex["affiliations"]
    if merged.get("i10Index") is not None:
        merged["i10Source"] = "openalex"
    return merged


@app.post("/api/authors/profile")
async def author_profile(req: _AuthorProfileRequest, current_user: UserInfo = Depends(require_user)):
    """Fetch an enriched author profile for the hover card: affiliation,
    paper/citation counts, h-index, i10-index, homepage, and a few recent
    papers. Cached (6h TTL) and soft-failing — returns {available: False} on
    any error so the tooltip simply falls back to the basic identifiers.

    Semantic Scholar and OpenAlex are queried together when both ids are known:
    S2 has the richer record but publishes no i10-index, and OpenAlex is the
    only free source here that does. Neither is Google Scholar, which offers no
    API — see the ``i10Source`` note in :func:`_merge_author_profiles`.
    """
    import time as _time
    author_id = (req.author_id or "").strip()
    oa_id = (req.openalex_id or "").strip()
    # Both ids participate in the key: the same S2 author asked for with and
    # without an OpenAlex id yields different payloads (i10-index present or not).
    cache_key = f"{author_id}|{oa_id}"
    if not (author_id or oa_id):
        return {"available": False}
    # Serve from cache when fresh.
    cached = _AUTHOR_PROFILE_CACHE.get(cache_key)
    if cached and (_time.monotonic() - cached[0]) < _AUTHOR_PROFILE_TTL:
        return cached[1]

    payload = {"available": False}
    try:
        # Concurrent so adding the i10-index lookup does not double hover latency.
        primary, openalex = await asyncio.gather(
            _fetch_s2_author(author_id) if author_id else _noop_none(),
            _fetch_openalex_author(oa_id) if oa_id else _noop_none(),
            return_exceptions=True,
        )
        primary = primary if isinstance(primary, dict) else None
        openalex = openalex if isinstance(openalex, dict) else None
        payload = _merge_author_profiles(primary, openalex)
    except Exception as e:
        logger.debug("author_profile fetch failed for %s: %s", cache_key, e)
        payload = {"available": False}

    _AUTHOR_PROFILE_CACHE[cache_key] = (_time.monotonic(), payload)
    return payload


# --------------------------------------------------------------------------- #
# R10 (A3) — ID-less author resolution by name + paper title/year.             #
#                                                                              #
# When a reference's author carries NO author id (no s2_author_id / openalex   #
# id), the hover popover can't fetch a profile. This sibling endpoint resolves #
# a *single* high-confidence author id from a bare name PLUS the citing        #
# paper's title (and optional year) — and ONLY returns it when a strong        #
# corroboration signal exists: the candidate author actually appears on a work #
# whose title matches the supplied title. Otherwise it returns                 #
# {available: False, reason: 'no confident match'} — never a guess. This keeps #
# the "ABSTAIN beats a wrong badge" / no-fabrication contract: a wrong author  #
# profile is worse than none.                                                  #
# --------------------------------------------------------------------------- #

class _AuthorFindRequest(BaseModel):
    name: str                              # bare author name (no id)
    title: Optional[str] = None            # the citing paper's title (corroboration anchor)
    year: Optional[int] = None             # optional year, tightens the corroboration


# Separate, shorter-lived cache from the by-id profile cache: keyed on the
# (name, title, year) triple so the same ID-less author on the same paper isn't
# re-resolved across re-hovers.
_AUTHOR_FIND_CACHE: dict = {}
_AUTHOR_FIND_TTL = 6 * 60 * 60  # 6 hours


def _normalize_person_name(name: str) -> str:
    """Lowercase, strip diacritics + punctuation, collapse whitespace. Mirrors
    the FE AuthorsLine `norm()` so 'Bössuyt' / 'Bossuyt,' both reduce to one
    canonical token sequence for corroboration matching."""
    import unicodedata
    s = unicodedata.normalize("NFD", str(name or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.lower()
    s = re.sub(r"[^a-z0-9\-' ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _name_tokens(name: str) -> set:
    """Surname + given-name tokens (length >= 2; drops lone initials so 'J.' on
    one side and 'John' on the other don't spuriously block a match)."""
    return {t for t in _normalize_person_name(name).split(" ") if len(t) >= 2}


def _author_corroborated_on_work(query_name: str, authorship_names: list) -> Optional[str]:
    """Return the work-author display name that corroborates `query_name`, or
    None. A match requires the surname to be present AND the multi-letter token
    overlap to be non-empty — i.e. the cited name and the work's author name
    share their distinctive tokens. Real-data gated: no fuzzy/approximate
    surname guessing, only exact normalized-token containment."""
    q_tokens = _name_tokens(query_name)
    if not q_tokens:
        return None
    # The cited surname is (heuristically) the longest token — it must appear
    # in the work-author's tokens for a corroboration to count.
    q_surname = max(q_tokens, key=len)
    for an in authorship_names:
        a_tokens = _name_tokens(an)
        if not a_tokens:
            continue
        if q_surname in a_tokens and (q_tokens & a_tokens):
            return an
    return None


@app.post("/api/authors/find")
async def author_find(req: _AuthorFindRequest,
                      current_user: UserInfo = Depends(require_user)):
    """R10: resolve a SINGLE high-confidence author id for an ID-less author,
    corroborated by the citing paper's title.

    Strategy (OpenAlex, no fabrication):
      1. Require both a name and a title — without a corroboration anchor we
         refuse outright (return empty), because a name-only search across
         OpenAlex's 90M+ authors is an ambiguity machine.
      2. Find the work by title (`/works?filter=title.search:<title>`,
         optionally `,publication_year:<year>`). Pick the work whose title
         actually matches (normalized) the supplied title.
      3. In that work's authorships, find the single author whose name
         corroborates the supplied name (surname + token overlap). That
         author's OpenAlex id IS the high-confidence match — it's literally an
         author of the cited paper.
      4. Return that author's ids + metrics. If no work matches, or no/ambiguous
         (>1) author on the matching work corroborates the name, return
         {available: False, reason: 'no confident match'}.

    Soft-fails to {available: False} on any error. Cached (6h TTL).
    """
    import time as _time
    name = (req.name or "").strip()
    title = (req.title or "").strip()
    if not name or not title:
        # No corroboration anchor -> never guess.
        return {"available": False, "reason": "no confident match"}

    cache_key = f"{_normalize_person_name(name)}|{_normalize_person_name(title)}|{req.year or ''}"
    cached = _AUTHOR_FIND_CACHE.get(cache_key)
    if cached and (_time.monotonic() - cached[0]) < _AUTHOR_FIND_TTL:
        return cached[1]

    import httpx
    payload = {"available": False, "reason": "no confident match"}
    norm_title = _normalize_person_name(title)
    try:
        filt = f"title.search:{title}"
        if req.year:
            filt += f",publication_year:{int(req.year)}"
        works_fields = "id,title,publication_year,authorships"
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(
                "https://api.openalex.org/works",
                params={"filter": filt, "per_page": 5, "select": works_fields},
            )
        if r.status_code == 200:
            results = (r.json() or {}).get("results") or []
            # Keep only works whose title genuinely matches the supplied one
            # (exact normalized equality OR one fully contains the other) —
            # title.search is a loose ranker, so we re-check ourselves.
            def _title_matches(w):
                wt = _normalize_person_name(w.get("title") or "")
                if not wt:
                    return False
                return wt == norm_title or norm_title in wt or wt in norm_title

            matching_works = [w for w in results if _title_matches(w)]
            for w in matching_works:
                authorships = w.get("authorships") or []
                names = [((a or {}).get("author") or {}).get("display_name") or "" for a in authorships]
                # All work-authors whose name corroborates the cited name.
                corro = [
                    (a, nm) for (a, nm) in zip(authorships, names)
                    if nm and _author_corroborated_on_work(name, [nm])
                ]
                if len(corro) != 1:
                    # 0 -> this work doesn't list the cited author; >1 ->
                    # ambiguous (e.g. two same-surname authors). Either way,
                    # ABSTAIN on this work.
                    continue
                author_obj = (corro[0][0] or {}).get("author") or {}
                oa_author_id = author_obj.get("id") or ""
                short_id = oa_author_id.rsplit("/", 1)[-1] if oa_author_id else ""
                if not short_id.startswith("A"):
                    continue
                # Use the same OpenAlex metrics as the author profile endpoint.
                metrics = await _fetch_openalex_author_metrics(short_id)
                payload = {
                    "available": True,
                    "name": author_obj.get("display_name") or corro[0][1],
                    "openalex_id": short_id,
                    "matched_work_title": w.get("title"),
                    "matched_work_year": w.get("publication_year"),
                    "source": "openalex",
                    **metrics,
                }
                break
    except Exception as e:
        logger.debug("author_find failed for %s / %s: %s", name, title, e)
        payload = {"available": False, "reason": "no confident match"}

    _AUTHOR_FIND_CACHE[cache_key] = (_time.monotonic(), payload)
    return payload


async def _fetch_openalex_author_metrics(short_id: str) -> Dict[str, Any]:
    """Metric fields for a resolved OpenAlex author id, reusing the same
    extraction as the author-profile endpoint so both paths report identical
    numbers (including the i10-index). Returns {} on any failure so the caller
    still reports the (corroborated) id without metrics."""
    d = await _fetch_openalex_author(short_id)
    if not d:
        return {}
    return {
        "affiliations": d.get("affiliations") or [],
        "paperCount": d.get("paperCount"),
        "citationCount": d.get("citationCount"),
        "hIndex": d.get("hIndex"),
        "i10Index": d.get("i10Index"),
        "i10Source": "openalex" if d.get("i10Index") is not None else None,
        "metricsSource": d.get("metricsSource"),
        "homepage": None,
        "papers": [],
    }


@app.get("/api/references/seen")
async def list_seen_references(
    limit: int = 200,
    offset: int = 0,
    q: Optional[str] = None,
    status: Optional[Literal["verified", "unverified"]] = None,
    check_id: Optional[int] = None,
    current_user: UserInfo = Depends(require_user),
):
    """Page through the global identity-keyed reference cache.

    Powers the 'Seen References' tab: every reference SourceVerifier has ever
    verified, deduped by DOI / ArXiv / normalized title, with how many
    times it's been seen across checks. `q` does a substring match on
    title/authors/doi/venue/year when supplied. status narrows the page to verified or
    unverified rows; matched is the number of rows for the search and status,
    and counts gives the rows per status for the search. check_id narrows all
    of this to the rows of one check: `check` then says how many of them its
    removal would delete and keep, and `stays` marks the kept rows."""
    limit = max(1, min(1000, int(limit or 200)))
    offset = max(0, int(offset or 0))
    params = dict(limit=limit, offset=offset, q=q, status=status, user_id=get_user_id_filter(current_user))
    if check_id is None:
        page = await db.seen_references_page(**params)
    else:
        page = await library_check_removal.filtered_page(db, check_id, **params)
        if page is None:
            raise HTTPException(status_code=404, detail="Check not found")
    rows, total, counts = page["items"], page["total"], page["counts"]
    return {
        **({"check": page["check"]} if check_id is not None else {}),
        "total": total,
        "matched": counts[status or "all"],
        "counts": counts,
        "limit": limit,
        "offset": offset,
        "items": rows,
        # Expose where the cache lives so users can spot a path mismatch
        # between an old install's cache_dir and the new install.
        "db_path": str(getattr(db, "db_path", "")),
        "recent_growth": page["recent_growth"],
    }


@app.get("/api/references/seen/checks")
async def list_library_checks(current_user: UserInfo = Depends(require_user)):
    """The checks the library can be filtered by. Recent checks hold only the newest ones."""
    checks = await db.list_library_checks(get_user_id_filter(current_user))
    return {"checks": [
        {"id": check["id"], "title": check["custom_label"] or display_pasted_text_title(check), "timestamp": check["timestamp"]}
        for check in checks
    ]}


async def _require_seen_reference_delete_admin(
    current_user: UserInfo = Depends(require_user),
) -> None:
    # This identity cache is shared, not owned by the user of the last check
    # that saw an entry. Single-user mode already supplies a local admin.
    _require_admin(current_user)


@app.delete("/api/references/seen", dependencies=[Depends(_require_seen_reference_delete_admin)])
async def clear_seen_references():
    """Wipe the entire Seen References cache. Powers the 'Clear cache'
    button on the Seen Refs tab."""
    removed = await db.clear_verified_references()
    return {"removed": removed}


class _RemoveSeenReferenceRequest(BaseModel):
    # Optional: pass the full reference and let the server resolve the same
    # identity key the upsert path uses, so the FE can post the exact ref it
    # rendered.
    reference: Optional[Dict[str, Any]] = None


@app.delete(
    "/api/references/seen/{identity_key:path}",
    dependencies=[Depends(_require_seen_reference_delete_admin)],
)
async def remove_seen_reference(identity_key: str):
    """'Remove from Library' — drop a single reference from the global
    Seen-References cache by its identity key (DOI / arXiv / normalized
    title — the same key the add/upsert path computes). Counterpart to the
    whole-cache wipe above. Idempotent: returns {removed: False} when no
    matching row exists."""
    removed = await db.delete_verified_reference((identity_key or "").strip())
    return {"removed": removed}


@app.post("/api/references/seen/remove", dependencies=[Depends(_require_seen_reference_delete_admin)])
async def remove_seen_reference_by_body(req: _RemoveSeenReferenceRequest):
    """Body-based variant of the per-reference removal: accepts a full
    reference dict, resolves its stored identity key (including numbered
    legacy aliases), and deletes that one row.
    Returns {removed: bool}; removed=False when the ref yields no safe
    identity key or no matching row exists."""
    ref = req.reference if isinstance(req.reference, dict) else {}
    ident = db.reference_identity_key(ref)
    if not ident:
        return {"removed": False, "reason": "no identity key"}
    stored = await db.lookup_reference_identity(ref)
    if not stored:
        return {"removed": False, "identity_key": ident}
    ident = stored["identity_key"]
    removed = await db.delete_verified_reference(ident)
    return {"removed": removed, "identity_key": ident}


async def _require_idle_check(check_id: int, current_user: UserInfo) -> None:
    """Refuse while a scan or a recheck may still store references of this check in the library."""
    status = await db.library_check_status(check_id, get_user_id_filter(current_user))
    if status is None:
        raise HTTPException(status_code=404, detail="Check not found")
    # A scan stays registered until its last write; a recheck leaves the check "completed".
    rechecked = any(job.get("check_id") == check_id for job in active_reference_searches.values())
    if (status not in db.FINISHED_CHECK_STATUSES or rechecked or _checks_verifying_in_request[check_id]
            or _session_id_for_check(check_id) or check_id in _checks_removing_from_library):
        raise HTTPException(status_code=409, detail=_CHECK_RUNNING_DETAIL)


@app.get("/api/check/{check_id}/library-references", dependencies=[Depends(_require_seen_reference_delete_admin)])
async def preview_check_library_removal(check_id: int, response: Response, current_user: UserInfo = Depends(require_user)):
    """How many library rows the removal below would delete, and how many would stay."""
    await _require_idle_check(check_id, current_user)
    try:
        counts, token = await library_check_removal.confirmation(db, check_id, get_user_id_filter(current_user))
    except library_check_removal.CheckNotFound:
        raise HTTPException(status_code=404, detail="Check not found")
    except library_check_removal.CheckNotFinished:
        raise HTTPException(status_code=409, detail=_CHECK_RUNNING_DETAIL)
    response.headers["ETag"] = token
    response.headers["Cache-Control"] = "no-store"
    return counts


@app.delete("/api/check/{check_id}/library-references", dependencies=[Depends(_require_seen_reference_delete_admin)])
async def remove_check_from_library(check_id: int, current_user: UserInfo = Depends(require_user),
                                    if_match: Optional[str] = Header(default=None)):
    """Take the references of one check out of the shared library; the check stays as it is."""
    await _require_idle_check(check_id, current_user)
    if if_match is None:
        raise HTTPException(status_code=428, detail="Preview the removal before confirming it.")
    # No await between the idle check and the reservation. Starting reference
    # work checks the same reservation before registering its own work.
    _checks_removing_from_library.add(check_id)
    try:
        # The check may have changed since it was found idle, so the transaction looks at it again.
        return await library_check_removal.remove(
            db, check_id, expected_plan=if_match, user_id=get_user_id_filter(current_user))
    except library_check_removal.CheckNotFound:
        raise HTTPException(status_code=404, detail="Check not found")
    except library_check_removal.CheckNotFinished:
        raise HTTPException(status_code=409, detail=_CHECK_RUNNING_DETAIL)
    except library_check_removal.PlanChanged:
        raise HTTPException(status_code=412, detail="The library changed. Review the updated preview before confirming again.")
    finally:
        _checks_removing_from_library.discard(check_id)


class _VenueProfileRequest(BaseModel):
    venue_id: Optional[str] = None    # OpenAlex source id (S…)
    issn: Optional[str] = None
    venue_name: Optional[str] = None


_VENUE_PROFILE_CACHE: Dict[str, Dict[str, Any]] = {}


@app.post("/api/venues/profile")
async def get_venue_profile(req: _VenueProfileRequest,
                            current_user: UserInfo = Depends(require_user)):
    """Resolve a journal/venue to REAL metadata for the venue-name hover:
    publisher, ISSN, open-access/DOAJ status, homepage, and (when DOAJ lists it)
    an author-guidelines link. Source: OpenAlex /sources + DOAJ. Soft-fails to
    {available: false}; never fabricates metadata or guidelines."""
    cache_key = (req.venue_id or req.issn or req.venue_name or "").strip().lower()
    if cache_key and cache_key in _VENUE_PROFILE_CACHE:
        return _VENUE_PROFILE_CACHE[cache_key]
    import httpx
    try:
        src = None
        async with httpx.AsyncClient(timeout=10.0) as client:
            if req.venue_id:
                vid = req.venue_id if req.venue_id.startswith("S") else str(req.venue_id).rsplit("/", 1)[-1]
                r = await client.get(f"https://api.openalex.org/sources/{vid}")
                if r.status_code == 200:
                    src = r.json()
            if not src and req.issn:
                r = await client.get("https://api.openalex.org/sources",
                                     params={"filter": f"issn:{req.issn}", "per_page": 1})
                if r.status_code == 200:
                    res = (r.json() or {}).get("results") or []
                    src = res[0] if res else None
            if not src and req.venue_name:
                r = await client.get("https://api.openalex.org/sources",
                                     params={"search": req.venue_name, "per_page": 1})
                if r.status_code == 200:
                    res = (r.json() or {}).get("results") or []
                    src = res[0] if res else None
            if not isinstance(src, dict) or not src.get("display_name"):
                out = {"available": False}
                if cache_key:
                    _VENUE_PROFILE_CACHE[cache_key] = out
                return out

            issns = src.get("issn") or []
            if isinstance(issns, str):
                issns = [issns]
            out: Dict[str, Any] = {
                "available": True,
                "display_name": src.get("display_name"),
                "publisher": src.get("host_organization_name"),
                "issn_l": src.get("issn_l"),
                "issn": issns,
                "is_oa": src.get("is_oa"),
                "is_in_doaj": src.get("is_in_doaj"),
                "homepage_url": src.get("homepage_url"),
                "works_count": src.get("works_count"),
                "cited_by_count": src.get("cited_by_count"),
            }
            if isinstance(src.get("id"), str):
                out["openalex_id"] = str(src["id"]).rsplit("/", 1)[-1]
            if isinstance(src.get("apc_usd"), int):
                out["apc_usd"] = src["apc_usd"]

            # DOAJ author guidelines — only when an ISSN is known AND DOAJ lists it.
            issn_for_doaj = out.get("issn_l") or (issns[0] if issns else None)
            if issn_for_doaj:
                try:
                    dr = await client.get(f"https://doaj.org/api/search/journals/issn:{issn_for_doaj}")
                    if dr.status_code == 200:
                        results = (dr.json() or {}).get("results") or []
                        if results:
                            bj = (results[0] or {}).get("bibjson") or {}
                            ref = bj.get("ref") or {}
                            gl = ref.get("author_instructions")
                            if isinstance(gl, str) and gl.startswith("http"):
                                out["author_guidelines_url"] = gl
                            lic = bj.get("license")
                            if isinstance(lic, list) and lic and isinstance(lic[0], dict):
                                out["license"] = lic[0].get("type")
                except Exception as _de:
                    logger.debug("DOAJ lookup failed: %s", _de)

            if cache_key:
                _VENUE_PROFILE_CACHE[cache_key] = out
            return out
    except Exception as e:
        logger.debug("venue profile failed: %s", e)
        return {"available": False}


@app.post("/api/references/seen/backfill")
async def backfill_seen_references(current_user: UserInfo = Depends(require_user)):
    """Re-run the Seen-Refs backfill: walk every completed check_history
    row, upsert every reference into the global identity index. Idempotent
    — a check counts once per row in times_seen. Used to recover when the
    backstop silently dropped refs in earlier versions (the "120 plateau"
    bug), and as a diagnostic: the response reports how many NEW vs
    DUPLICATE rows landed, so the user can see whether their recent
    checks actually produce new identity keys."""
    result = await db.backfill_seen_references()
    return result


class _ListModelsRequest(BaseModel):
    provider: str
    api_key: Optional[str] = None
    endpoint: Optional[str] = None


_STATIC_MODEL_FALLBACK = {
    "openai": [
        "gpt-4.1", "gpt-4o", "gpt-4o-mini", "gpt-4-turbo", "o3", "o3-mini", "o1", "o1-mini",
    ],
    "anthropic": [
        "claude-sonnet-4-6", "claude-opus-4-6", "claude-haiku-4-5",
        "claude-3-7-sonnet-latest", "claude-3-5-sonnet-latest", "claude-3-5-haiku-latest",
    ],
    "google": [
        "gemini-3.1-flash-lite-preview", "gemini-2.5-pro", "gemini-2.5-flash",
        "gemini-2.0-flash", "gemini-1.5-pro", "gemini-1.5-flash",
    ],
    "azure": [
        "gpt-4.1", "gpt-4o", "gpt-4o-mini", "gpt-4-turbo",
    ],
    "vllm": [
        "meta-llama/Llama-3.3-70B-Instruct", "meta-llama/Llama-3.1-8B-Instruct",
        "mistralai/Mistral-7B-Instruct-v0.3", "Qwen/Qwen2.5-7B-Instruct",
    ],
    "lmstudio": [],
}


@app.post("/api/llm-configs/models")
async def list_llm_models(req: _ListModelsRequest, current_user: UserInfo = Depends(require_user)):
    """Return the model list available to the given provider+key combo.

    Tries the provider's live /models endpoint first (so users see whatever
    they have access to, e.g. fine-tunes or new model IDs that aren't in
    the codebase yet). Falls back to a curated static list when the live
    lookup fails or isn't supported — the UI exposes the same field as a
    free-text input too, so an unfamiliar model can always be typed in.
    """
    provider = (req.provider or "").lower().strip()
    if provider in ("gemini",):
        provider = "google"
    _ensure_allowed_web_llm_provider(provider)
    api_key = (req.api_key or "").strip() or None
    endpoint = (req.endpoint or "").strip() or None
    if not api_key or not endpoint:
        from refchecker.config.settings import resolve_api_key, resolve_endpoint

        api_key = api_key or resolve_api_key(provider)
        endpoint = endpoint or resolve_endpoint(provider)

    source = "fallback"
    models: list[str] = []
    model_details: dict[str, dict[str, Any]] = {}
    error: Optional[str] = None
    try:
        if provider == "openai" and api_key:
            import httpx
            r = await asyncio.to_thread(
                httpx.get, "https://api.openai.com/v1/models",
                headers={"Authorization": f"Bearer {api_key}"}, timeout=8.0,
            )
            if r.status_code == 200:
                models = sorted({m["id"] for m in r.json().get("data", []) if m.get("id")})
                source = "live"
        elif provider == "anthropic" and api_key:
            import httpx
            r = await asyncio.to_thread(
                httpx.get, "https://api.anthropic.com/v1/models",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"}, timeout=8.0,
            )
            if r.status_code == 200:
                models = sorted({m["id"] for m in r.json().get("data", []) if m.get("id")})
                source = "live"
        elif provider == "google" and api_key:
            import httpx
            r = await asyncio.to_thread(
                httpx.get, "https://generativelanguage.googleapis.com/v1beta/models",
                params={"key": api_key}, timeout=8.0,
            )
            if r.status_code == 200:
                seen = set()
                for m in r.json().get("models", []):
                    name = (m.get("name") or "").replace("models/", "")
                    if name and name not in seen:
                        seen.add(name)
                models = sorted(seen)
                source = "live"
        elif provider == "lmstudio" and endpoint:
            import httpx
            base_url = endpoint.rstrip("/")
            if base_url.endswith("/v1"):
                base_url = base_url[:-3].rstrip("/")
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            r = await asyncio.to_thread(
                httpx.get, f"{base_url}/api/v1/models", headers=headers, timeout=6.0
            )
            if r.status_code == 200:
                for model in r.json().get("models", []):
                    model_id = model.get("key")
                    if not model_id:
                        continue
                    loaded_instances = model.get("loaded_instances") or []
                    loaded_instance = loaded_instances[0] if loaded_instances else {}
                    loaded_config = loaded_instance.get("config") or {}
                    model_details[model_id] = {
                        "loaded": bool(loaded_instances),
                        "instance_id": loaded_instance.get("id"),
                        "context_length": loaded_config.get("context_length"),
                        "max_context_length": model.get("max_context_length"),
                    }
                models = sorted(model_details)
                source = "live"
        elif provider == "vllm" and endpoint:
            import httpx
            base_url = endpoint.rstrip("/")
            url = base_url + ("/models" if base_url.endswith("/v1") else "/v1/models")
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            r = await asyncio.to_thread(httpx.get, url, headers=headers, timeout=6.0)
            if r.status_code == 200:
                models = sorted({m["id"] for m in r.json().get("data", []) if m.get("id")})
                source = "live"
    except Exception as e:
        error = str(e)
        logger.info("Live model lookup failed for %s: %s", provider, e)

    if not models:
        models = list(_STATIC_MODEL_FALLBACK.get(provider, []))

    return {
        "provider": provider,
        "source": source,
        "models": models,
        "model_details": model_details,
        "error": error,
    }


class _AutoPathRequest(BaseModel):
    setting: str  # "cache_dir" | "db_path"


@app.post("/api/settings/auto-create-path")
async def auto_create_path_setting(req: _AutoPathRequest, current_user: UserInfo = Depends(require_user)):
    """One-click 'use the default location' for cache_dir / db_path.

    Picks the canonical path under the per-user data dir, creates the
    directory if it doesn't exist, persists it as the named setting, and
    returns the resolved path. Pairs with the 'Use default' button in the
    desktop app's Settings panel so the user doesn't have to know where
    Application Support / %APPDATA% / XDG_DATA_HOME live.
    """
    _require_admin(current_user)
    key = (req.setting or "").strip()
    if key not in ("cache_dir", "db_path"):
        raise HTTPException(status_code=400, detail="`setting` must be 'cache_dir' or 'db_path'")
    base = get_data_dir()
    target = base / ("cache" if key == "cache_dir" else "databases")
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Could not create {target}: {e}")
    try:
        await db.set_setting(key, str(target))
    except Exception as e:
        logger.exception("Failed to persist %s setting", key)
        raise HTTPException(status_code=500, detail=str(e))
    if key == "db_path":
        os.environ["REFCHECKER_DATABASE_DIRECTORY"] = str(target)
    return {"setting": key, "path": str(target)}


@app.post("/api/databases/download")
async def trigger_database_download(req: _DBDownloadRequest, current_user: UserInfo = Depends(require_user)):
    """Kick off background downloads for the requested local databases."""
    _require_admin(current_user)

    requested = [d for d in (req.databases or []) if d in _DB_DOWNLOAD_SUPPORTED]
    if not requested:
        raise HTTPException(status_code=400, detail=f"databases must be a non-empty subset of {_DB_DOWNLOAD_SUPPORTED}")

    target_dir = _resolve_download_directory(req.directory)
    # Persist the directory so check runs find the DBs after they're built.
    try:
        await db.set_setting("db_path", str(target_dir))
    except Exception:
        logger.warning("Could not persist db_path setting", exc_info=True)
    os.environ["REFCHECKER_DATABASE_DIRECTORY"] = str(target_dir)

    started: list[str] = []
    for db_name in requested:
        filename = DATABASE_FILE_ALIASES[db_name][0]
        await _start_db_download(db_name, target_dir / filename, req.openalex_min_year)
        started.append(db_name)

    return {
        "started": started,
        "directory": str(target_dir),
        "openalex_min_year": req.openalex_min_year,
    }


def _describe_data_disk(statuses: List[Dict[str, object]]) -> Optional[Dict[str, object]]:
    """Free space on the disk holding the local databases, plus refresh leftovers.

    A refresh killed part-way (a redeploy, or the process being restarted) leaves
    its staging directory behind; enough of those and the disk fills, at which
    point every later refresh fails too. Neither is visible without shell access.
    """
    directory = None
    for entry in statuses:
        path = entry.get("path")
        if path:
            directory = os.path.dirname(str(path)) or "."
            break
    if not directory or not os.path.isdir(directory):
        return None

    try:
        usage = shutil.disk_usage(directory)
    except OSError as e:
        logger.warning("Could not read disk usage for %s: %s", directory, e)
        return None

    staging = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name
                if not entry.is_dir(follow_symlinks=False):
                    continue
                if name.startswith("tmp") or name.startswith(_ORPHAN_SWEEP_PREFIX):
                    staging.append(name)
    except OSError as e:
        logger.warning("Could not scan %s for refresh staging dirs: %s", directory, e)

    return {
        "path": directory,
        "total_bytes": usage.total,
        "free_bytes": usage.free,
        "used_bytes": usage.used,
        "orphaned_staging_dirs": sorted(staging),
    }


@app.get("/api/databases/status")
async def get_local_database_status(current_user: UserInfo = Depends(require_user)):
    """Report whether the local reference DBs actually exist and are current.

    Answers "is this deployment really using the local Semantic Scholar DB, and
    is it being kept up to date?" — previously only inferable from server logs,
    and not visible at all in multi-user mode where the db_path setting is
    hidden. `active` is what a check run would actually use right now.
    """
    _require_admin(current_user)

    def _describe(db_name: str, path_str: Optional[str], exists: bool) -> Dict[str, object]:
        info: Dict[str, object] = {
            "database": db_name,
            "label": DATABASE_LABELS.get(db_name, db_name),
            "path": path_str,
            "exists": exists,
            "size_bytes": None,
            "modified_at": None,
            "snapshot": None,
            "last_refresh": _DB_REFRESH_STATE.get(db_name),
        }
        if not (exists and path_str):
            return info
        try:
            stat = os.stat(path_str)
            info["size_bytes"] = stat.st_size
            info["modified_at"] = stat.st_mtime
        except OSError as e:
            logger.warning("Could not stat local %s DB %s: %s", db_name, path_str, e)
        if db_name == "s2":
            info["snapshot"] = _read_semantic_scholar_db_snapshot(Path(path_str))
            # No snapshot recorded means the builder has not finished a pass,
            # so the file is a partial ingest and misses are not trustworthy.
            info["ingest_complete"] = info["snapshot"] is not None
            age_days = _snapshot_age_days(info["snapshot"])
            info["snapshot_age_days"] = age_days
            # S2 publishes weekly, so a snapshot older than a month means the
            # refreshes are not landing, regardless of what the logs claim.
            info["snapshot_stale"] = (
                age_days is not None and age_days > S2_SNAPSHOT_STALE_DAYS
            )
            # The datasets API answers 401 without a key, so a missing key means
            # every refresh fails on the first request no matter what else is
            # healthy. This is the single most common reason a snapshot rots.
            info["api_key_configured"] = bool(
                os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
            )
        return info

    active_paths = await _get_configured_database_paths()
    targets = [(db_name, path, True) for db_name, path in sorted(active_paths.items())]

    # Surface a configured-but-missing S2 DB explicitly — that is exactly the
    # state in which every check silently falls back to the remote S2 API.
    if "s2" not in active_paths:
        planned = await _get_planned_s2_bootstrap_path()
        configured = (
            os.environ.get("REFCHECKER_DB_PATH")
            or os.environ.get("REFCHECKER_DATABASE_DIRECTORY")
            or await db.get_setting("db_path")
        )
        targets.insert(0, ("s2", str(planned) if planned else configured, False))

    # stat()/sqlite reads hit a multi-GB file on a network disk — off-loop.
    statuses = await asyncio.to_thread(
        lambda: [_describe(name, path, exists) for name, path, exists in targets]
    )

    # A refresh needs room to stage a download beside a database that already
    # fills most of the disk, so free space is the first thing to check when
    # refreshes stop landing — and it is otherwise only visible over SSH.
    disk = await asyncio.to_thread(_describe_data_disk, statuses)

    return {
        "databases": statuses,
        "disk": disk,
        "active": sorted(active_paths.keys()),
        "using_local_s2": "s2" in active_paths,
        "refresh_interval_hours": (
            (_db_refresh_interval_seconds() or 0) / 3600.0 or None
        ),
        "auto_bootstrap_enabled": _env_flag("REFCHECKER_DB_AUTO_BOOTSTRAP", default=True),
    }


@app.get("/api/databases/download/status")
async def get_database_download_status(current_user: UserInfo = Depends(require_user)):
    """Return current state of in-flight and recently-finished downloads."""
    _require_admin(current_user)
    tasks: Dict[str, Dict[str, object]] = {}
    for name, state in _DB_DOWNLOAD_TASKS.items():
        tasks[name] = {
            "status": state.status,
            "started_at": state.started_at,
            "finished_at": state.finished_at,
            "error": state.error,
            "log_tail": _read_log_tail(state.log_path),
        }
    return {"tasks": tasks, "supported": list(_DB_DOWNLOAD_SUPPORTED)}


@app.post("/api/databases/download/cancel")
async def cancel_database_download(payload: Dict[str, str] = Body(...), current_user: UserInfo = Depends(require_user)):
    """Cancel a running database download."""
    _require_admin(current_user)
    db_name = payload.get("database")
    if not db_name:
        raise HTTPException(status_code=400, detail="`database` is required")
    state = _DB_DOWNLOAD_TASKS.get(db_name)
    if not state or state.status != "running":
        return {"cancelled": False, "reason": "no running task"}
    state.task.cancel()
    return {"cancelled": True}


# Mount static files for bundled frontend (if available)
# This must be after all API routes to avoid conflicts
if STATIC_DIR.exists() and (STATIC_DIR / "index.html").exists():
    # Mount assets directory for JS/CSS files
    if (STATIC_DIR / "assets").exists():
        app.mount("/assets", StaticFiles(directory=str(STATIC_DIR / "assets")), name="assets")
    
    @app.get("/favicon.svg")
    async def favicon():
        """Serve favicon"""
        favicon_path = STATIC_DIR / "favicon.svg"
        if favicon_path.exists():
            return FileResponse(str(favicon_path), media_type="image/svg+xml")
        raise HTTPException(status_code=404)
    
    @app.get("/{full_path:path}")
    async def serve_spa(request: Request, full_path: str):
        """
        Serve the SPA frontend for all non-API routes.
        This enables client-side routing.
        """
        # Don't serve SPA for API routes (they're handled above)
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        
        # Serve the exact file if the web UI has it. The path comes from the request
        # and may be absolute or hold "..": check it by name before touching the disk
        # (on Windows even looking at a network path contacts that host), then its target.
        static_root = os.path.abspath(STATIC_DIR)
        file_path = Path(os.path.abspath(os.path.join(static_root, full_path)))
        if (
            file_path.is_relative_to(static_root)
            and file_path.is_file()
            and file_path.resolve().is_relative_to(Path(static_root).resolve())
        ):
            # Determine content type
            suffix = file_path.suffix.lower()
            media_types = {
                ".html": "text/html",
                ".css": "text/css",
                ".js": "application/javascript",
                ".json": "application/json",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".svg": "image/svg+xml",
                ".ico": "image/x-icon",
            }
            media_type = media_types.get(suffix, "application/octet-stream")
            return FileResponse(str(file_path), media_type=media_type)
        
        # For all other paths, serve index.html (SPA routing)
        index_path = STATIC_DIR / "index.html"
        return FileResponse(
            str(index_path),
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
