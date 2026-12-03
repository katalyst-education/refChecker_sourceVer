"""Opt-in per-run debug artifacts for Web UI checks.

When ``REFCHECKER_DEBUG_DIR`` is set, every Web UI check run gets its own
folder below that directory::

    <REFCHECKER_DEBUG_DIR>/<YYYYMMDD-HHMMSS>_check-<id>_<source-slug>/
        backend.log     all log records emitted while the run was active
        document.<ext>  copy of the checked document (source.txt for URLs)
        ui.html         standalone HTML report (same renderer as the export)
        meta.json       check id, source, timestamps, final status, versions

Without ``REFCHECKER_DEBUG_DIR`` no run folders are created; the backend log of
each scan is still written to ``get_logs_dir()/scan-logs`` (the former TEMPORARY
``backend-logs`` capture, moved to a writable location so it also works in the
Docker image where ``/app`` is owned by root).

Every artifact is best effort: a filesystem problem produces one warning and
the scan carries on.  Nothing in here may raise into ``run_check``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Mapping, Optional
from urllib.parse import urlsplit, urlunsplit


logger = logging.getLogger(__name__)

DEBUG_DIR_ENV = "REFCHECKER_DEBUG_DIR"
DEBUG_KEEP_ENV = "REFCHECKER_DEBUG_KEEP"
SLUG_MAX_LEN = 40

# <YYYYMMDD-HHMMSS>_check-<id>_<slug>[-<n>]. The slug only contains characters
# produced by source_slug(); retention never deletes anything else.
RUN_DIR_PATTERN = re.compile(
    r"^\d{8}-\d{6}_check-\d+_[A-Za-z0-9._-]{1,%d}$" % (SLUG_MAX_LEN + 4)
)

_LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
_UPLOAD_PREFIX = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}_"
)
_DIR_CREATE_LOCK = threading.Lock()
_ACTIVE_RUN_DIRS: set = set()  # never pruned while their run is still going

HtmlRenderer = Callable[[], Awaitable[str]]


def resolve_debug_dir(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """Return the configured debug directory, or None when disabled.

    Relative paths resolve against the process working directory. The
    directory is not created here.
    """
    env = os.environ if env is None else env
    raw = (env.get(DEBUG_DIR_ENV) or "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


def resolve_keep(env: Optional[Mapping[str, str]] = None,
                 warn: Optional[Callable[[str], None]] = None) -> int:
    """Number of run folders to keep; 0 (unset/invalid) keeps all."""
    env = os.environ if env is None else env
    raw = (env.get(DEBUG_KEEP_ENV) or "").strip()
    if not raw:
        return 0
    try:
        return max(0, int(raw))
    except ValueError:
        (warn or logger.warning)(f"Ignoring invalid {DEBUG_KEEP_ENV}={raw!r} (expected an integer)")
        return 0


def redact_url(value: str) -> str:
    """Drop credentials (user:pass@), query and fragment from a URL.

    Also handles scheme-less input such as "user@host/p.pdf?token=x"."""
    value = (value or "").strip()
    try:
        parts = urlsplit(value)
        if parts.scheme and parts.netloc:
            host = parts.hostname or ""
            if parts.port:
                host = f"{host}:{parts.port}"
            return urlunsplit((parts.scheme, host, parts.path, "", ""))
    except ValueError:
        pass
    value = re.split(r"[?#]", value, maxsplit=1)[0]
    return re.sub(r"^[^/@]*@", "", value)


def display_source_name(paper_source: str, source_type: str) -> str:
    """Human-readable, secret-free name of the checked source."""
    if source_type == "text":
        return "pasted-text"
    if source_type == "file":
        return _UPLOAD_PREFIX.sub("", Path(paper_source or "").name)
    return redact_url(paper_source or "")


def source_slug(name: str, max_len: int = SLUG_MAX_LEN) -> str:
    """Filesystem-safe slug: only [A-Za-z0-9._-], no leading dot, <= max_len."""
    name = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", name or "")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name)
    slug = re.sub(r"-*\.-*", ".", slug)  # "final-.pdf" -> "final.pdf"
    slug = re.sub(r"-{2,}", "-", slug)
    slug = slug.strip("-._")[:max_len].strip("-._")
    return slug or "source"


def run_dir_name(check_id: int, source_name: str, started: datetime) -> str:
    return f"{started.strftime('%Y%m%d-%H%M%S')}_check-{int(check_id)}_{source_slug(source_name)}"


def prune_run_dirs(debug_dir: Path, keep: int,
                   warn: Optional[Callable[[str], None]] = None) -> list:
    """Delete the oldest finished run folders so at most keep-1 remain.

    Called right before a new run folder is created, so ``keep`` folders exist
    afterwards. Only direct child directories (no symlinks) whose name matches
    RUN_DIR_PATTERN are considered; folders of runs still active in this
    process are kept (they count towards the limit).
    """
    if keep <= 0:
        return []
    warn = warn or (lambda message: logger.warning(message, exc_info=True))
    try:
        candidates = [
            p for p in debug_dir.iterdir()
            if RUN_DIR_PATTERN.match(p.name) and not p.is_symlink() and p.is_dir()
        ]
    except OSError:
        warn(f"Could not list debug run folders in {debug_dir}")
        return []
    candidates.sort(key=lambda p: p.name)  # names start with the timestamp
    excess = len(candidates) - (keep - 1)
    removed, failed = [], []
    for path in candidates:
        if excess <= 0:
            break
        if path in _ACTIVE_RUN_DIRS:
            continue
        try:
            shutil.rmtree(path)
            removed.append(path)
        except OSError:
            failed.append(path.name)
        excess -= 1
    if failed:
        warn(f"Could not remove {len(failed)} old debug run folder(s): {', '.join(failed[:3])}")
    return removed


def _utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _versions() -> dict:
    info = {}
    try:
        from refchecker.core.verification_logic_version import VERIFICATION_LOGIC_VERSION
        info["verification_logic_version"] = VERIFICATION_LOGIC_VERSION
    except Exception:
        pass
    try:
        from refchecker.__version__ import __version__
        info["app_version"] = __version__
    except Exception:
        pass
    return info


def _default_logs_dir() -> Path:
    from .database import get_logs_dir
    return get_logs_dir()


class ScanRun:
    """Diagnostics of one Web UI check: log capture plus optional artifacts.

    start() and finish() never raise. run_dir is None when debug artifacts are
    disabled or the run folder could not be created.
    """

    def __init__(self, check_id: int, paper_source: str, source_type: str, started: datetime):
        self.check_id = check_id
        self.paper_source = paper_source or ""
        self.source_type = source_type
        self.started = started
        self.source_name = display_source_name(self.paper_source, source_type)
        self.run_dir: Optional[Path] = None
        self.log_path: Optional[Path] = None
        self._handler: Optional[logging.Handler] = None
        self._warned = False

    @classmethod
    def start(cls, check_id: int, paper_source: str, source_type: str, *,
              env: Optional[Mapping[str, str]] = None,
              now: Optional[datetime] = None,
              logs_dir: Optional[Callable[[], Path]] = None) -> "ScanRun":
        run = cls(check_id, paper_source, source_type, now or datetime.now().astimezone())
        try:
            debug_dir = resolve_debug_dir(env)
            if debug_dir is not None:
                run._create_run_dir(debug_dir, resolve_keep(env, warn=run._warn))
            if run.run_dir is not None:
                run.log_path = run.run_dir / "backend.log"
            else:
                run.log_path = run._scan_log_path(logs_dir or _default_logs_dir)
            if run.log_path is not None:
                run._attach_handler()
            if run.run_dir is not None:
                run._copy_document()
        except Exception:  # never break the scan
            run._warn("Could not set up scan diagnostics")
        return run

    async def finish(self, status: str, *,
                     render_html: Optional[HtmlRenderer] = None,
                     cache_dir: Optional[str] = None) -> None:
        """Write end-of-run artifacts, then detach the log handler."""
        cancelled = False
        try:
            if self.run_dir is not None:
                if self.source_type == "url":
                    self._copy_cached_download(cache_dir)
                if render_html is not None:
                    try:
                        await self._write_html(render_html)
                    except asyncio.CancelledError:
                        # Cancelled again while rendering: still record the run.
                        cancelled = True
                        self._warn("ui.html not written: run cancelled during rendering")
                self._write_meta("cancelled" if cancelled else status)
        except Exception:
            self._warn("Could not write debug artifacts")
        finally:
            if self.run_dir is not None:
                _ACTIVE_RUN_DIRS.discard(self.run_dir)
            self._detach_handler()
        if cancelled:
            raise asyncio.CancelledError()

    # -- folders -----------------------------------------------------------
    def _create_run_dir(self, debug_dir: Path, keep: int) -> None:
        try:
            # Run folders hold private documents and full logs: owner-only.
            debug_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            self._warn(f"Could not create debug directory {debug_dir}; debug artifacts disabled for this run")
            return
        base = run_dir_name(self.check_id, self.source_name, self.started)
        with _DIR_CREATE_LOCK:
            prune_run_dirs(debug_dir, keep, warn=self._warn)
            for attempt in range(1, 100):
                candidate = debug_dir / (base if attempt == 1 else f"{base}-{attempt}")
                try:
                    candidate.mkdir(mode=0o700)
                except FileExistsError:
                    continue
                except OSError:
                    self._warn(f"Could not create a debug run folder in {debug_dir}; debug artifacts disabled for this run")
                    return
                self.run_dir = candidate
                _ACTIVE_RUN_DIRS.add(candidate)
                return
        self._warn(f"No free debug run folder name for {base}")

    def _scan_log_path(self, logs_dir: Callable[[], Path]) -> Optional[Path]:
        try:
            directory = Path(logs_dir()) / "scan-logs"
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            self._warn("Could not create the scan log directory; scan log disabled for this run")
            return None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        return directory / f"refchecker_scan_{self.check_id}_{stamp}.txt"

    # -- log capture -------------------------------------------------------
    def _attach_handler(self) -> None:
        try:
            handler = logging.FileHandler(self.log_path, mode="x", encoding="utf-8")
        except OSError:
            self._warn(f"Could not open scan log {self.log_path}")
            self.log_path = None
            return
        handler.setFormatter(logging.Formatter(_LOG_FORMAT))
        logging.getLogger().addHandler(handler)
        self._handler = handler
        try:
            from refchecker.utils import provider_diagnostics
            provider_diagnostics.reset()
        except Exception:  # diagnostics only
            pass
        logger.info("Saving backend logs for check %s to %s", self.check_id, self.log_path)
        logger.info("Scan source (%s): %s", self.source_type, self.source_name)
        logger.info("Capturing backend logs during this scan; concurrent scans may appear here.")

    def _detach_handler(self) -> None:
        handler, self._handler = self._handler, None
        if handler is None:
            return
        try:
            try:
                from refchecker.utils import provider_diagnostics
                provider_diagnostics.log_summary(logger)
            except Exception:  # diagnostics only
                logger.debug("Could not write the provider summary", exc_info=True)
            logger.info("Finished backend log capture: %s", self.log_path)
        finally:
            logging.getLogger().removeHandler(handler)
            try:
                handler.close()
            except OSError:
                self._warn("Could not close scan log file")

    # -- artifacts ---------------------------------------------------------
    def _copy_document(self) -> None:
        try:
            if self.source_type not in ("file", "text"):
                self._write_source_txt(f"{self.source_type}: {self.source_name}\n")
                return
            source = Path(self.paper_source)
            # Office/markup uploads are converted to "<upload>.<ext>.txt"; keep
            # the original upload as the document and the extracted text beside it.
            original = source.with_suffix("") if source.suffix.lower() == ".txt" else None
            if original is not None and original.suffix and original.is_file():
                shutil.copyfile(original, self.run_dir / f"document{original.suffix.lower()}")
                shutil.copyfile(source, self.run_dir / "document.extracted.txt")
            elif source.is_file():
                shutil.copyfile(source, self.run_dir / f"document{source.suffix.lower() or '.bin'}")
            elif self.source_type == "text":
                # Some callers hand over the text itself instead of a file path.
                self._write_source_txt(self.paper_source)
            else:
                self._write_source_txt(f"file (not found): {self.source_name}\n")
        except OSError:
            self._warn("Could not copy the checked document")

    def _write_source_txt(self, text: str) -> None:
        (self.run_dir / "source.txt").write_text(text, encoding="utf-8")

    def _copy_cached_download(self, cache_dir: Optional[str]) -> None:
        if not cache_dir:
            return
        try:
            from refchecker.utils.cache_utils import get_cached_artifact_path
            cached = get_cached_artifact_path(cache_dir, self.paper_source, "paper.pdf")
            if cached and os.path.isfile(cached) and os.path.getsize(cached) > 0:
                shutil.copyfile(cached, self.run_dir / "document.pdf")
        except Exception:
            self._warn("Could not copy the downloaded document")

    async def _write_html(self, render_html: HtmlRenderer) -> None:
        try:
            html = await render_html()
        except Exception:
            self._warn("Could not render ui.html")
            return
        try:
            (self.run_dir / "ui.html").write_text(html, encoding="utf-8")
        except OSError:
            self._warn("Could not write ui.html")

    def _write_meta(self, status: str) -> None:
        meta = {
            "check_id": self.check_id,
            "source_type": self.source_type,
            "source_name": self.source_name,
            "started_at": _utc_iso(self.started),
            "finished_at": _utc_iso(datetime.now(timezone.utc)),
            "status": status,
            **_versions(),
        }
        try:
            (self.run_dir / "meta.json").write_text(
                json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError:
            self._warn("Could not write meta.json")

    def _warn(self, message: str) -> None:
        """At most one warning per run; later problems are logged at debug."""
        has_exc = sys.exc_info()[0] is not None
        if self._warned:
            logger.debug(message, exc_info=has_exc)
            return
        self._warned = True
        logger.warning("%s (scan continues)", message, exc_info=has_exc)
