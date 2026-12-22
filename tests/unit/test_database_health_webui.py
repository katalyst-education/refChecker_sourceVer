"""Availability transport, saved observations, and WebUI scan configuration parity."""

import asyncio
import importlib
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient

from backend.database import Database
from refchecker.core.inline_citation_checker import audit_citation_numbering
from refchecker.utils import provider_health


def run(awaitable):
    return asyncio.run(awaitable)


@pytest.fixture
def api(monkeypatch, tmp_path):
    main = importlib.import_module("backend.main")
    database = Database(str(tmp_path / "health-history.db"))
    run(database.init_db())
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setattr(main, "is_multiuser_mode", lambda: False)
    for name in ("SEMANTIC_SCHOLAR_API_KEY", "GOOGLE_BOOKS_API_KEY", "PAPERCLIP_API_KEY",
                 "SPRINGER_NATURE_API_KEY", "SPRINGER_API_KEY", "REFCHECKER_DB_PATH",
                 "REFCHECKER_DATABASE_DIRECTORY", "REFCHECKER_OPENALEX_DB_PATH",
                 "REFCHECKER_CROSSREF_DB_PATH", "REFCHECKER_DBLP_DB_PATH", "REFCHECKER_ACL_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    return main, database


def snapshot():
    return [{
        "provider": "crossref", "label": "CrossRef", "status": "ok",
        "detail": "Test reference found", "duration_ms": 121,
        "checked_at": "2026-12-01T10:00:00+00:00", "kind": "remote", "enabled": True,
    }]


def test_health_endpoint_uses_effective_scan_settings_and_private_response(api, monkeypatch, tmp_path):
    main, database = api
    run(database.set_setting("semantic_scholar_api_key", "stored-ss"))
    run(database.set_setting("google_books_api_key", "stored-books"))
    run(database.set_setting("paperclip_api_key", "stored-paperclip"))
    cache_dir = str(tmp_path / "checker-cache")
    monkeypatch.setenv("REFCHECKER_CACHE_DIR", cache_dir)
    monkeypatch.setenv("SPRINGER_NATURE_API_KEY", "server-springer")
    monkeypatch.setenv("REFCHECKER_CONTACT_EMAIL", "operator@example.com")
    monkeypatch.setattr(main, "_get_database_health_paths", AsyncMock(return_value={"s2": "missing.db"}))
    calls = []

    def check(configuration, *, force=False, max_age=None):
        calls.append((configuration, force, max_age))
        return snapshot()

    monkeypatch.setattr(provider_health, "check_configured_providers", check)
    main.app.dependency_overrides[main.require_user] = lambda: main.UserInfo(id=0, provider="local")
    try:
        client = TestClient(main.app)
        response = client.post("/api/databases/health", json={"force": True, "semantic_scholar_api_key": "browser-ss"})
    finally:
        main.app.dependency_overrides.pop(main.require_user, None)
    assert response.status_code == 200
    assert calls == [({
        "semantic_scholar_api_key": "browser-ss", "google_books_api_key": "stored-books",
        "paperclip_api_key": "stored-paperclip", "springer_nature_api_key": "server-springer",
        "contact_email": "operator@example.com", "db_paths": {"s2": "missing.db"},
        "cache_dir": cache_dir,
    }, True, provider_health.STORED_OBSERVATION_TTL_SECONDS)]
    body = response.json()
    assert body["providers"] == snapshot()
    assert datetime.fromisoformat(body["expires_at"]) - datetime.fromisoformat(body["checked_at"]) == timedelta(seconds=provider_health.STORED_OBSERVATION_TTL_SECONDS)
    assert "no-store" in response.headers["cache-control"]
    assert "browser-ss" not in response.text
    assert "missing.db" not in response.text


def test_multiuser_health_uses_shared_env_and_request_credentials(api, monkeypatch):
    main, database = api
    for name in ("semantic_scholar_api_key", "google_books_api_key", "paperclip_api_key", "springer_nature_api_key"):
        run(database.set_setting(name, "local-secret"))
    monkeypatch.setattr(main, "is_multiuser_mode", lambda: True)
    monkeypatch.setenv("PAPERCLIP_API_KEY", "shared-paperclip")
    monkeypatch.setattr(main, "_get_database_health_paths", AsyncMock(return_value={}))
    calls = []

    def check(configuration, *, force=False, max_age=None):
        calls.append(configuration)
        return []

    monkeypatch.setattr(provider_health, "check_configured_providers", check)
    run(main.database_health(main.DatabaseHealthRequest(springer_nature_api_key="user-springer"), Response(), main.UserInfo(id=7, provider="github")))
    assert calls[0]["semantic_scholar_api_key"] is None
    assert calls[0]["google_books_api_key"] is None
    assert calls[0]["paperclip_api_key"] == "shared-paperclip"
    assert calls[0]["springer_nature_api_key"] == "user-springer"
    assert "local-secret" not in str(calls)


def test_health_endpoint_requires_signed_in_user(api, monkeypatch):
    main, _ = api

    async def signed_out():
        raise HTTPException(status_code=401, detail="Authentication required")

    def unexpected_probe(*args, **kwargs):
        pytest.fail("Unauthenticated request reached provider probes")

    main.app.dependency_overrides[main.require_user] = signed_out
    monkeypatch.setattr(provider_health, "check_configured_providers", unexpected_probe)
    try:
        assert TestClient(main.app).post("/api/databases/health", json={}).status_code == 401
    finally:
        main.app.dependency_overrides.pop(main.require_user, None)


def test_missing_explicit_local_database_is_reported_without_creating_file(api, monkeypatch, tmp_path):
    main, _ = api
    missing = tmp_path / "missing.db"
    monkeypatch.setenv("REFCHECKER_DB_PATH", str(missing))
    assert run(main._get_database_health_paths())["s2"] == str(missing)
    assert not missing.exists()


def test_unreadable_local_database_leaves_online_verification_available(tmp_path):
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker

    corrupt = tmp_path / "corrupt.db"
    corrupt.write_text("Not a SQLite database", encoding="utf-8")
    checker = EnhancedHybridReferenceChecker(
        db_paths={"s2": str(corrupt)},
        enable_google_books=False, enable_paperclip=False, enable_springer_nature=False,
    )
    assert [key for key, _label, _checker in checker.local_db_checkers] == ["local_s2"]  # asked, but never answers
    assert checker.crossref is not None
    assert checker.db_paths == {"s2": str(corrupt)}
    result = provider_health._local_health("s2", checker.db_paths["s2"], time.monotonic() + 1)
    assert result["status"] == "failed"
    assert result["reason"] == "local_read"


def test_scan_snapshot_survives_history_detail_batch_and_migration(api):
    _, database = api
    check_id = run(database.create_pending_check(
        "Example", "https://example.com/paper", "url", batch_id="health-batch",
    ))
    assert run(database.update_check_provider_health(check_id, snapshot()))
    run(database.init_db())
    assert run(database.get_check_by_id(check_id))["provider_health"] == snapshot()
    assert run(database.get_history())[0]["provider_health"] == snapshot()
    assert run(database.get_batch_checks("health-batch"))[0]["provider_health"] == snapshot()
    assert run(database.get_batch_checks_accessible("health-batch", None))[0]["provider_health"] == snapshot()
    older_id = run(database.create_pending_check("Older", "old.txt", "text"))
    assert run(database.get_check_by_id(older_id))["provider_health"] == []


def test_wrapper_emits_shared_probe_and_tolerates_probe_failure(monkeypatch):
    from backend.refchecker_wrapper import ProgressRefChecker

    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker.checker = object()
    checker.emit_progress = AsyncMock()
    calls = []

    def check(hybrid):
        calls.append(hybrid)
        return snapshot()

    monkeypatch.setattr(provider_health, "check_providers", check)
    assert run(checker._collect_provider_health()) == snapshot()
    assert calls == [checker.checker]
    assert checker.provider_health == snapshot()
    assert checker.emit_progress.call_args.args[0] == "provider_health"

    def failed(hybrid):
        raise RuntimeError("network probe failed")

    monkeypatch.setattr(provider_health, "check_providers", failed)
    assert run(checker._collect_provider_health()) == []


def test_scan_does_not_start_a_health_check(monkeypatch, tmp_path):
    from backend import refchecker_wrapper as wrapper

    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.checker = object()
    checker.check_id = None
    checker.llm = None
    checker.extraction_mode = "cascade"
    checker.cache_dir = str(tmp_path)
    checker.emit_progress = AsyncMock()
    checker._check_cancelled = AsyncMock()
    checker._bibliography_cache_identity = lambda: "test"
    monkeypatch.setattr(wrapper, "_make_cli_checker", lambda *args: SimpleNamespace(
        parse_references=lambda text: [], incomplete_extraction=None))
    monkeypatch.setattr(wrapper, "cached_bibliography", lambda *args: [])

    asked = []

    def check(hybrid):
        asked.append(hybrid)
        return snapshot()

    monkeypatch.setattr(provider_health, "check_providers", check)
    result = run(checker.check_paper("A short paper without a bibliography.", "text"))
    assert result["references"] == []
    assert result["provider_health"] == []
    assert result["summary"]["total_refs"] == 0
    assert asked == []
    events = [call.args[0] for call in checker.emit_progress.call_args_list]
    assert "provider_health" not in events
    assert "completed" in events


@pytest.mark.parametrize("fail_first_write", [False, True])
def test_scan_persists_health_event_and_matches_preflight_credentials(api, monkeypatch, tmp_path, fail_first_write):
    main, database = api
    check_id = run(database.create_pending_check("Example", "example text", "text"))
    monkeypatch.setattr(main, "_get_configured_database_paths", AsyncMock(return_value={}))
    monkeypatch.setattr(main, "_get_configured_cache_dir", AsyncMock(return_value=str(tmp_path)))
    monkeypatch.setattr(main, "_broadcast_check_event_to_batch_room", AsyncMock())
    monkeypatch.setattr(main, "_release_user_check_slot", AsyncMock())
    monkeypatch.setattr(main, "_log_usage_event_safe", AsyncMock())
    monkeypatch.setattr(main.manager, "active_connections", {"health-session": object()})
    monkeypatch.setattr(main.manager, "send_message", AsyncMock())
    constructor_args = []
    citation_order = audit_citation_numbering("example text", [])
    saved = database.update_check_provider_health
    writes = []

    async def save_health(check_id, providers):
        writes.append(providers)
        if fail_first_write and len(writes) == 1:
            raise RuntimeError("Temporary database lock")
        return await saved(check_id, providers)

    monkeypatch.setattr(database, "update_check_provider_health", save_health)

    class Checker:
        def __init__(self, **kwargs):
            constructor_args.append(kwargs)
            self.callback = kwargs["progress_callback"]

        async def check_paper(self, source, source_type):
            await self.callback("provider_health", {"providers": snapshot(), "message": None})
            return {"paper_title": "Example", "references": [], "provider_health": snapshot(), "extraction_method": "text",
                    "citation_order": citation_order,
                    "summary": {"total_refs": 0, "errors_count": 0, "warnings_count": 0, "unverified_count": 0}}

        def close(self):
            pass

    monkeypatch.setattr(main, "ProgressRefChecker", Checker)
    run(main.run_check(
        "health-session", check_id, "example text", "text", "anthropic", None,
        None, None, False, asyncio.Event(), semantic_scholar_api_key="request-ss",
        google_books_api_key="request-books", paperclip_api_key="request-paperclip",
        springer_nature_api_key="request-springer",
    ))
    record = run(database.get_check_by_id(check_id))
    assert record["status"] == "completed"
    assert record["provider_health"] == snapshot()
    assert record["citation_order"] == citation_order
    monkeypatch.setattr(main, "_extract_paper_text_for_check", AsyncMock(side_effect=AssertionError("Audit was already saved")))
    response = TestClient(main.app).get(f"/api/check/{check_id}/citation-integrity")
    assert response.status_code == 200
    assert response.json() == citation_order
    assert record["total_refs"] == 0
    assert len(writes) == 2
    for argument, expected in (
        ("semantic_scholar_api_key", "request-ss"), ("google_books_api_key", "request-books"),
        ("paperclip_api_key", "request-paperclip"), ("springer_nature_api_key", "request-springer"),
    ):
        assert constructor_args[0][argument] == expected


def test_initial_scan_finishes_before_retraction_screening_and_saves_result(api, monkeypatch, tmp_path):
    from backend import retraction_screening

    main, database = api
    monkeypatch.setattr(main, "_get_configured_database_paths", AsyncMock(return_value={}))
    monkeypatch.setattr(main, "_get_configured_cache_dir", AsyncMock(return_value=str(tmp_path)))
    monkeypatch.setattr(main, "_log_usage_event_safe", AsyncMock())
    monkeypatch.setattr(main.manager, "active_connections", {"retraction-session": object()})
    monkeypatch.setattr(main.manager, "send_message", AsyncMock())
    monkeypatch.setattr(main, "ProgressRefChecker", lambda **kwargs: SimpleNamespace(
        close=lambda: None,
        check_paper=AsyncMock(return_value={
            "paper_title": "Trial",
            "references": [{"index": 1, "title": "Cited trial", "verified_doi": "10.1000/trial"}],
            "summary": {"total_refs": 1, "errors_count": 0, "warnings_count": 0, "unverified_count": 0},
        }),
    ))

    release = threading.Event()
    calls = []

    def lookup(dois):
        calls.append(dois)
        assert release.wait(5)
        return {"10.1000/trial": {"is_retracted": True}}

    monkeypatch.setattr(retraction_screening, "lookup_retractions", lookup)

    async def check():
        check_id = await database.create_pending_check("Trial", "source text", "text")
        user = SimpleNamespace(id=0)
        try:
            await asyncio.wait_for(main.run_check(
                "retraction-session", check_id, "source text", "text", "anthropic",
                None, None, None, False, asyncio.Event(),
            ), timeout=3)
            assert (await database.get_check_by_id(check_id))["status"] == "completed"
            pending = await main.get_check_retractions(check_id, user, wait=False)
            assert pending["pending"] == 1
        finally:
            release.set()

        result = await main.get_check_retractions(check_id, user)
        assert result["retracted"] == 1
        assert result["pending"] == 0
        assert await main.get_check_retractions(check_id, user, wait=False) == result
        assert calls == [["10.1000/trial"]]

    run(check())
