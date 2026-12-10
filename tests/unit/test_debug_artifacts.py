"""Opt-in per-run debug artifacts (backend/debug_artifacts.py)."""

import asyncio
import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

import pytest

from backend import debug_artifacts as da
from backend.debug_artifacts import (
    RUN_DIR_PATTERN, ScanRun, prune_run_dirs, resolve_debug_dir, resolve_keep,
    run_dir_name, source_slug,
)

NOW = datetime(2026, 12, 3, 13, 9, 7).astimezone()


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def no_leaked_run_context():
    """ScanRun.start runs in the test's own context here (in run_check it is the
    task's context), so clear the active run after each test."""
    from refchecker.utils import run_context
    yield
    run_context._RECORDER.set(None)


@pytest.fixture
def root_logger_info():
    root = logging.getLogger()
    previous = root.level
    root.setLevel(logging.INFO)
    handlers = list(root.handlers)
    yield root
    root.setLevel(previous)
    assert list(root.handlers) == handlers, "scan log handler leaked"


@pytest.fixture
def logs_dir(tmp_path):
    path = tmp_path / "logs"
    return lambda: path


def _start(tmp_path, env, logs_dir, source=None, source_type="file", check_id=7, now=NOW):
    if source is None:
        source = tmp_path / "upload" / "0b1c6a3e-1111-4222-8333-944445555666_My Paper (final).pdf"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"%PDF-1.4 test")
    return ScanRun.start(check_id, str(source), source_type, env=env, now=now, logs_dir=logs_dir)


# -- configuration ---------------------------------------------------------

def test_resolve_debug_dir_unset_and_empty():
    assert resolve_debug_dir({}) is None
    assert resolve_debug_dir({"REFCHECKER_DEBUG_DIR": ""}) is None
    assert resolve_debug_dir({"REFCHECKER_DEBUG_DIR": "   "}) is None


def test_resolve_debug_dir_relative_uses_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert resolve_debug_dir({"REFCHECKER_DEBUG_DIR": "debug-runs"}) == (tmp_path / "debug-runs").resolve()


def test_resolve_debug_dir_absolute(tmp_path):
    assert resolve_debug_dir({"REFCHECKER_DEBUG_DIR": str(tmp_path / "x")}) == (tmp_path / "x").resolve()


def test_resolve_debug_dir_does_not_create(tmp_path):
    resolve_debug_dir({"REFCHECKER_DEBUG_DIR": str(tmp_path / "lazy")})
    assert not (tmp_path / "lazy").exists()


@pytest.mark.parametrize("raw, expected", [(None, 0), ("", 0), ("0", 0), ("5", 5), ("-3", 0), ("abc", 0)])
def test_resolve_keep(raw, expected):
    env = {} if raw is None else {"REFCHECKER_DEBUG_KEEP": raw}
    assert resolve_keep(env) == expected


# -- naming ----------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "../../etc/passwd", "..\\..\\windows\\system32", "/abs/path", "a/../b", ".hidden",
    "x" * 200, "Ünïcødé – paper?.pdf", "", "...", "C:\\evil\\name.pdf", "a\x00b",
])
def test_slug_is_safe(name):
    slug = source_slug(name)
    assert slug and len(slug) <= 40
    assert all(c.isascii() and (c.isalnum() or c in "._-") for c in slug)
    assert not slug.startswith(".") and slug not in (".", "..")
    assert "/" not in slug and "\\" not in slug


def test_run_dir_name_format():
    name = run_dir_name(42, "https://arxiv.org/abs/2303.18223", NOW)
    assert name == "20261203-130907_check-42_arxiv.org-abs-2303.18223"
    assert RUN_DIR_PATTERN.match(name)
    assert RUN_DIR_PATTERN.match(run_dir_name(1, "x" * 300, NOW) + "-12")


# -- disabled --------------------------------------------------------------

def test_unset_creates_no_debug_folder_but_keeps_scan_log(tmp_path, logs_dir, root_logger_info, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "paper.pdf"
    source.write_bytes(b"%PDF")
    before = set(tmp_path.iterdir())
    run = _start(tmp_path, {}, logs_dir, source=source)
    logging.getLogger("refchecker.test").info("inside run")
    _run(run.finish("completed", render_html=_fail_renderer))
    assert run.run_dir is None
    created = set(tmp_path.iterdir()) - before
    assert created == {tmp_path / "logs"}
    logs = list((tmp_path / "logs" / "scan-logs").iterdir())
    assert len(logs) == 1 and "inside run" in logs[0].read_text()


def test_unset_with_unwritable_logs_dir_warns_once(tmp_path, root_logger_info, caplog):
    def broken():
        raise PermissionError("read-only")
    run = ScanRun.start(1, "x", "url", env={}, now=NOW, logs_dir=broken)
    _run(run.finish("completed"))
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name == da.__name__]
    assert len(warnings) == 1


async def _fail_renderer():
    raise AssertionError("renderer must not run without REFCHECKER_DEBUG_DIR")


# -- artifacts -------------------------------------------------------------

def test_artifacts_written_for_file_run(tmp_path, logs_dir, root_logger_info):
    debug = tmp_path / "debug"
    env = {"REFCHECKER_DEBUG_DIR": str(debug)}
    run = _start(tmp_path, env, logs_dir)
    logging.getLogger("refchecker.core").info("record during run")
    logging.getLogger("backend.main").warning("warning during run")

    async def renderer():
        return "<html>report 7</html>"

    _run(run.finish("completed", render_html=renderer))
    logging.getLogger("refchecker.core").info("record after run")

    assert run.run_dir.parent == debug.resolve()
    assert run.run_dir.name == "20261203-130907_check-7_My-Paper-final.pdf"
    files = sorted(p.name for p in run.run_dir.iterdir())
    assert files == ["backend.log", "document.pdf", "meta.json", "ui.html"]
    log = (run.run_dir / "backend.log").read_text()
    assert "record during run" in log and "warning during run" in log
    assert "record after run" not in log
    assert (run.run_dir / "document.pdf").read_bytes() == b"%PDF-1.4 test"
    assert (run.run_dir / "ui.html").read_text() == "<html>report 7</html>"
    meta = json.loads((run.run_dir / "meta.json").read_text())
    assert meta["check_id"] == 7 and meta["status"] == "completed"
    assert meta["source_type"] == "file" and meta["source_name"] == "My Paper (final).pdf"
    assert meta["started_at"] and meta["finished_at"]
    assert "verification_logic_version" in meta and "app_version" in meta
    assert not (tmp_path / "logs").exists()  # debug run replaces the scan-log file


def test_converted_upload_keeps_original_and_text(tmp_path, logs_dir, root_logger_info):
    original = tmp_path / "up" / "paper.docx"
    original.parent.mkdir()
    original.write_bytes(b"DOCX")
    converted = tmp_path / "up" / "paper.docx.txt"
    converted.write_text("text body")
    run = ScanRun.start(3, str(converted), "file", env={"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")},
                        now=NOW, logs_dir=logs_dir)
    _run(run.finish("completed"))
    assert (run.run_dir / "document.docx").read_bytes() == b"DOCX"
    assert (run.run_dir / "document.extracted.txt").read_text() == "text body"


def test_url_run_writes_redacted_source_txt(tmp_path, logs_dir, root_logger_info):
    run = ScanRun.start(5, "https://user:secret@example.com/p.pdf?token=abc#x", "url",
                        env={"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")}, now=NOW, logs_dir=logs_dir)
    _run(run.finish("error"))
    text = (run.run_dir / "source.txt").read_text()
    assert text.strip() == "url: https://example.com/p.pdf"
    meta = (run.run_dir / "meta.json").read_text()
    assert "secret" not in meta and "token" not in meta
    assert "secret" not in run.run_dir.name
    assert json.loads(meta)["status"] == "error"


def test_url_run_copies_cached_download(tmp_path, logs_dir, root_logger_info):
    from refchecker.utils.cache_utils import get_cached_artifact_path
    cache = tmp_path / "cache"
    url = "https://example.com/p.pdf"
    cached = Path(get_cached_artifact_path(str(cache), url, "paper.pdf", create_dir=True))
    cached.write_bytes(b"%PDF cached")
    run = ScanRun.start(5, url, "url", env={"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")},
                        now=NOW, logs_dir=logs_dir)
    _run(run.finish("completed", cache_dir=str(cache)))
    assert (run.run_dir / "document.pdf").read_bytes() == b"%PDF cached"


@pytest.mark.parametrize("raw, expected", [
    ("example.org/p.pdf?token=abc#frag", "example.org/p.pdf"),
    ("user:pw@example.org/p.pdf", "example.org/p.pdf"),
    ("https://user:pw@example.org:8443/p.pdf?k=v", "https://example.org:8443/p.pdf"),
    ("2303.18223", "2303.18223"),
    ("arXiv:2303.18223", "arXiv:2303.18223"),
])
def test_redact_url(raw, expected):
    assert da.redact_url(raw) == expected


def test_text_run_without_file_stores_text(tmp_path, logs_dir, root_logger_info):
    run = ScanRun.start(9, "Smith 2020. A title.", "text",
                        env={"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")}, now=NOW, logs_dir=logs_dir)
    _run(run.finish("cancelled"))
    assert run.run_dir.name.endswith("_check-9_pasted-text")
    assert (run.run_dir / "source.txt").read_text() == "Smith 2020. A title."


def test_renderer_failure_still_writes_meta(tmp_path, logs_dir, root_logger_info, caplog):
    async def broken():
        raise RuntimeError("db gone")
    run = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")}, logs_dir)
    _run(run.finish("error", render_html=broken))
    assert not (run.run_dir / "ui.html").exists()
    assert json.loads((run.run_dir / "meta.json").read_text())["status"] == "error"
    assert sum(r.levelno == logging.WARNING and r.name == da.__name__ for r in caplog.records) == 1


def test_unwritable_debug_dir_warns_and_continues(tmp_path, logs_dir, root_logger_info, caplog):
    blocker = tmp_path / "file-not-dir"
    blocker.write_text("x")
    env = {"REFCHECKER_DEBUG_DIR": str(blocker / "debug")}
    run = _start(tmp_path, env, logs_dir)
    _run(run.finish("completed", render_html=_fail_renderer))
    assert run.run_dir is None
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name == da.__name__]
    assert len(warnings) == 1
    # the plain scan log still works
    assert len(list((tmp_path / "logs" / "scan-logs").iterdir())) == 1


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs POSIX permissions and a non-root user")
def test_read_only_debug_dir_warns_and_continues(tmp_path, logs_dir, root_logger_info, caplog):
    debug = tmp_path / "ro"
    debug.mkdir()
    debug.chmod(0o500)
    try:
        run = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(debug)}, logs_dir)
        _run(run.finish("completed"))
    finally:
        debug.chmod(0o700)
    assert run.run_dir is None
    assert list(debug.iterdir()) == []
    assert sum(r.levelno == logging.WARNING and r.name == da.__name__ for r in caplog.records) == 1


def test_handler_removed_even_if_finish_artifacts_fail(tmp_path, logs_dir, root_logger_info, monkeypatch):
    run = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")}, logs_dir)
    monkeypatch.setattr(ScanRun, "_write_meta", lambda self, status: (_ for _ in ()).throw(ValueError("boom")))
    _run(run.finish("completed"))  # must not raise; fixture checks handler removal


# -- retention -------------------------------------------------------------

def test_keep_prunes_only_matching_folders(tmp_path, logs_dir, root_logger_info):
    debug = tmp_path / "d"
    debug.mkdir()
    old = [debug / f"2026010{i}-120000_check-{i}_paper" for i in range(1, 5)]
    for p in old:
        p.mkdir()
        (p / "backend.log").write_text("x")
    foreign = [debug / "notes", debug / "20260101-120000_check-1", debug / "keep-me.txt",
               debug / "20260101-120000_check-x_paper"]
    foreign[0].mkdir(); foreign[1].mkdir(); foreign[2].write_text("x"); foreign[3].mkdir()
    run = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(debug), "REFCHECKER_DEBUG_KEEP": "3"}, logs_dir)
    _run(run.finish("completed"))

    remaining = sorted(p.name for p in debug.iterdir() if RUN_DIR_PATTERN.match(p.name) and not p.is_symlink())
    assert remaining == [old[2].name, old[3].name, run.run_dir.name]
    assert all(p.exists() for p in foreign)


def test_keep_leaves_symlink_and_its_target_alone(tmp_path, logs_dir, root_logger_info):
    debug = tmp_path / "d"
    debug.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = debug / "20250101-000000_check-9_link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        pytest.skip("Windows does not grant this process permission to create symbolic links")

    run = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(debug), "REFCHECKER_DEBUG_KEEP": "1"}, logs_dir)
    _run(run.finish("completed"))

    assert link.is_symlink() and outside.is_dir()


def test_keep_never_prunes_active_runs(tmp_path, logs_dir, root_logger_info):
    env = {"REFCHECKER_DEBUG_DIR": str(tmp_path / "d"), "REFCHECKER_DEBUG_KEEP": "1"}
    first = ScanRun.start(1, "https://example.com/a.pdf", "url", env=env, now=NOW, logs_dir=logs_dir)
    second = ScanRun.start(2, "https://example.com/b.pdf", "url", env=env, now=NOW, logs_dir=logs_dir)
    assert first.run_dir.is_dir() and second.run_dir.is_dir()
    _run(first.finish("completed"))
    _run(second.finish("completed"))
    assert (first.run_dir / "meta.json").is_file()
    third = ScanRun.start(3, "https://example.com/c.pdf", "url", env=env, now=NOW, logs_dir=logs_dir)
    _run(third.finish("completed"))
    assert sorted(p.name for p in (tmp_path / "d").iterdir()) == [third.run_dir.name]


def test_prune_failures_and_invalid_keep_give_one_warning(tmp_path, logs_dir, root_logger_info, caplog, monkeypatch):
    debug = tmp_path / "d"
    debug.mkdir()
    for i in range(3):
        (debug / f"2026010{i + 1}-120000_check-{i}_p").mkdir()

    def refuse(path, *a, **k):
        raise PermissionError(path)

    monkeypatch.setattr(da.shutil, "rmtree", refuse)
    run = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(debug), "REFCHECKER_DEBUG_KEEP": "1"}, logs_dir)
    _run(run.finish("completed"))
    run2 = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(debug), "REFCHECKER_DEBUG_KEEP": "many"}, logs_dir,
                  check_id=8)
    _run(run2.finish("completed"))
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name == da.__name__]
    assert len(warnings) == 2  # one per run
    assert run.run_dir.is_dir() and run2.run_dir.is_dir()


def test_folder_is_owner_only(tmp_path, logs_dir, root_logger_info):
    if os.name == "nt":
        pytest.skip("POSIX permissions")
    run = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")}, logs_dir)
    _run(run.finish("completed"))
    assert (run.run_dir.stat().st_mode & 0o077) == 0
    assert ((tmp_path / "d").stat().st_mode & 0o077) == 0


def test_keep_zero_keeps_all(tmp_path):
    for i in range(3):
        (tmp_path / f"2026010{i + 1}-120000_check-{i}_p").mkdir()
    assert prune_run_dirs(tmp_path, 0) == []
    assert len(list(tmp_path.iterdir())) == 3


# -- concurrency -----------------------------------------------------------

def test_concurrent_runs_get_distinct_folders(tmp_path, logs_dir, root_logger_info):
    env = {"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")}
    runs = []
    lock = threading.Lock()

    def start():
        run = ScanRun.start(11, "https://example.com/same.pdf", "url", env=env, now=NOW, logs_dir=logs_dir)
        with lock:
            runs.append(run)

    threads = [threading.Thread(target=start) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    try:
        dirs = {run.run_dir for run in runs}
        assert len(dirs) == 6 and None not in dirs
        assert all(RUN_DIR_PATTERN.match(d.name) for d in dirs)
    finally:
        for run in runs:
            _run(run.finish("completed"))


# -- integration with run_check -------------------------------------------

def test_render_debug_html_uses_export_renderer(monkeypatch):
    pytest.importorskip("fastapi")
    from unittest.mock import AsyncMock
    import backend.main as main

    check = {"id": 5, "paper_title": "Debug Paper", "paper_source": "x.pdf", "source_type": "file",
             "status": "completed", "results": [], "total_refs": 0}
    monkeypatch.setattr(main.db, "get_check_by_id", AsyncMock(return_value=check))
    html = _run(main._render_debug_html(5))
    assert html.lstrip().lower().startswith("<!doctype html") and "Debug Paper" in html
    main.db.get_check_by_id.assert_awaited_once_with(5)


@pytest.fixture
def stub_run_check(tmp_path, monkeypatch, root_logger_info):
    """backend.main with run_check's collaborators stubbed; returns (main, set_behaviour)."""
    pytest.importorskip("fastapi")
    from unittest.mock import AsyncMock
    import backend.main as main

    monkeypatch.delenv("REFCHECKER_DEBUG_KEEP", raising=False)
    monkeypatch.setenv("REFCHECKER_LOG_DIR", str(tmp_path / "logs"))
    for name in ("_resolve_semantic_scholar_api_key", "_resolve_google_books_api_key",
                 "_resolve_paperclip_api_key", "_resolve_springer_nature_api_key"):
        monkeypatch.setattr(main, name, AsyncMock(return_value=None))
    monkeypatch.setattr(main, "_get_configured_database_paths", AsyncMock(return_value={}))
    monkeypatch.setattr(main, "_get_database_health_paths", AsyncMock(return_value={}))
    monkeypatch.setattr(main, "_get_configured_cache_dir", AsyncMock(return_value=None))
    monkeypatch.setattr(main, "_release_user_check_slot", AsyncMock())
    monkeypatch.setattr(main, "_log_usage_event_safe", AsyncMock())
    monkeypatch.setattr(main.manager, "active_connections", {"s": object()})
    monkeypatch.setattr(main.manager, "send_message", AsyncMock())
    monkeypatch.setattr(main.db, "get_setting", AsyncMock(return_value=None))
    monkeypatch.setattr(main.db, "update_check_status", AsyncMock())
    monkeypatch.setattr(main.db, "update_check_results", AsyncMock())
    monkeypatch.setattr(main.db, "get_check_by_id", AsyncMock(return_value={
        "id": 0, "status": "completed", "results": [{"index": 1, "title": "R", "status": "verified"}]}))
    monkeypatch.setattr(main, "_render_debug_html", AsyncMock(return_value="<html>ok</html>"))
    behaviour = {}

    class Checker:
        def __init__(self, **kwargs):
            pass

        async def check_paper(self, source, source_type):
            logging.getLogger("refchecker.core").info("checker ran for %s", source_type)
            return await behaviour["check_paper"]()

        def close(self):
            pass

    monkeypatch.setattr(main, "ProgressRefChecker", Checker)
    return main, behaviour


def _check_doc(tmp_path):
    doc = tmp_path / "a.bib"
    doc.write_text("@article{x}")
    return doc


def test_run_check_writes_debug_artifacts_on_error(tmp_path, monkeypatch, stub_run_check):
    """run_check hooks: folder, log, document, ui.html, meta (error path)."""
    main, behaviour = stub_run_check
    debug = tmp_path / "debug"
    monkeypatch.setenv("REFCHECKER_DEBUG_DIR", str(debug))

    async def fail():
        raise RuntimeError("extraction failed")

    behaviour["check_paper"] = fail
    doc = tmp_path / "a.bib"
    doc.write_text("@article{x}")
    _run(main.run_check("s", 77, str(doc), "file", "anthropic", None, None, None, False, asyncio.Event()))

    (run_dir,) = list(debug.iterdir())
    assert run_dir.name.endswith("_check-77_a.bib")
    assert "checker ran for file" in (run_dir / "backend.log").read_text()
    assert (run_dir / "document.bib").read_text() == "@article{x}"
    assert (run_dir / "ui.html").read_text() == "<html>ok</html>"
    assert json.loads((run_dir / "meta.json").read_text())["status"] == "error"


def test_run_check_completed_status(tmp_path, monkeypatch, stub_run_check):
    main, behaviour = stub_run_check
    debug = tmp_path / "debug"
    monkeypatch.setenv("REFCHECKER_DEBUG_DIR", str(debug))
    monkeypatch.setattr(main, "generate_pdf_thumbnail_async", lambda *a, **k: None, raising=False)

    async def ok():
        return {"paper_title": "T", "references": [], "extraction_method": "bib",
                "summary": {"total_refs": 0, "errors_count": 0, "warnings_count": 0, "unverified_count": 0}}

    behaviour["check_paper"] = ok
    _run(main.run_check("s", 78, str(_check_doc(tmp_path)), "file", "anthropic", None, None, None,
                        False, asyncio.Event()))
    (run_dir,) = list(debug.iterdir())
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["status"] == "completed"
    assert meta["config"]["llm_provider"] == "anthropic" and meta["config"]["use_llm"] is False
    assert meta["execution_path"] == "webui" and "git_commit" in meta
    assert (run_dir / "ui.html").is_file()
    assert json.loads((run_dir / "result.json").read_text())["results"][0]["title"] == "R"
    assert json.loads((run_dir / "feedback.json").read_text())["references"][0]["tool_status"] == "verified"
    assert "[check 78] - refchecker.core - INFO - checker ran for file" in (run_dir / "backend.log").read_text()


def test_run_check_cancelled_status(tmp_path, monkeypatch, stub_run_check):
    main, behaviour = stub_run_check
    debug = tmp_path / "debug"
    monkeypatch.setenv("REFCHECKER_DEBUG_DIR", str(debug))

    async def cancelled():
        raise asyncio.CancelledError()

    behaviour["check_paper"] = cancelled
    _run(main.run_check("s", 79, str(_check_doc(tmp_path)), "file", "anthropic", None, None, None,
                        False, asyncio.Event()))
    (run_dir,) = list(debug.iterdir())
    assert json.loads((run_dir / "meta.json").read_text())["status"] == "cancelled"
    assert (run_dir / "ui.html").is_file()


def test_run_check_unset_writes_only_scan_log(tmp_path, monkeypatch, stub_run_check):
    main, behaviour = stub_run_check
    monkeypatch.delenv("REFCHECKER_DEBUG_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    async def fail():
        raise RuntimeError("x")

    behaviour["check_paper"] = fail
    doc = _check_doc(tmp_path)
    before = set(tmp_path.iterdir())
    _run(main.run_check("s", 80, str(doc), "file", "anthropic", None, None, None, False, asyncio.Event()))
    assert set(tmp_path.iterdir()) - before == {tmp_path / "logs"}
    (log,) = list((tmp_path / "logs" / "scan-logs").iterdir())
    assert "checker ran for file" in log.read_text()
    main._render_debug_html.assert_not_awaited()


# -- evidence, result, feedback, meta --------------------------------------

def test_bundle_has_evidence_result_feedback_and_rich_meta(tmp_path, logs_dir, root_logger_info, monkeypatch):
    from refchecker.utils import run_context
    monkeypatch.setenv("REFCHECKER_GIT_SHA", "abc123")
    monkeypatch.setenv("REFCHECKER_EXTRACTION_MODE", "cascade")
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "secret-value")
    run = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")}, logs_dir)
    run.set_config(llm_provider="vllm", llm_model="ds41", max_tokens=4000)
    run_context.record("llm", "call", origin="live", prompt="chunk", response="", finish_reason="stop")
    run_context.record("databases", "attempt", database="dblp", success=False, failure_type="not_found")

    check = {"id": 7, "status": "completed", "results": [
        {"index": 1, "title": "A", "status": "verified"},
        {"index": 2, "title": "B", "status": "unverified"},
    ]}

    async def load():
        return check

    _run(run.finish("completed", load_check=load))
    files = {p.name for p in run.run_dir.iterdir()}
    assert {"llm.jsonl", "databases.jsonl", "result.json", "feedback.json"} <= files
    assert json.loads((run.run_dir / "result.json").read_text()) == check
    feedback = json.loads((run.run_dir / "feedback.json").read_text())
    assert [r["tool_status"] for r in feedback["references"]] == ["verified", "unverified"]
    assert all(r["verdict_correct"] is None for r in feedback["references"])
    meta = json.loads((run.run_dir / "meta.json").read_text())
    assert meta["git_commit"] == "abc123" and meta["execution_path"] == "webui"
    assert meta["config"] == {"llm_provider": "vllm", "llm_model": "ds41", "max_tokens": 4000}
    assert meta["input"]["checked_sha256"] and len(meta["input"]["checked_sha256"]) == 64
    assert meta["environment"]["REFCHECKER_EXTRACTION_MODE"] == "cascade"
    assert meta["environment"]["SEMANTIC_SCHOLAR_API_KEY"] == "<set>"
    assert "secret-value" not in (run.run_dir / "meta.json").read_text()
    assert meta["evidence_counts"] == {"llm.call": 1, "databases.attempt": 1}
    assert run.recorder is None and run_context.current().closed  # stopped at finish


def test_log_keeps_own_and_unattributed_lines_but_drops_other_checks(tmp_path, logs_dir, root_logger_info):
    from refchecker.utils import run_context
    run = _start(tmp_path, {"REFCHECKER_DEBUG_DIR": str(tmp_path / "d")}, logs_dir, check_id=7)
    log = logging.getLogger("refchecker.core")
    log.info("own line")

    def other_check():
        token = run_context.activate(run_context.RunRecorder("8", None))
        try:
            log.info("line of check 8")
        finally:
            run_context.deactivate(token)

    import contextvars
    contextvars.Context().run(other_check)          # another check's task
    contextvars.Context().run(log.info, "shared pool line")  # no run attached
    _run(run.finish("completed"))
    text = (run.run_dir / "backend.log").read_text()
    assert "[check 7] - refchecker.core - INFO - own line" in text
    assert "[check -] - refchecker.core - INFO - shared pool line" in text
    assert "line of check 8" not in text
