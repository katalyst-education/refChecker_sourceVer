import asyncio
import importlib
import os
import sqlite3

import pytest
from fastapi import HTTPException

from backend.database import Database


class _DummyTask:
    def __init__(self):
        self.cancel_called = False

    def cancel(self):
        self.cancel_called = True


def _run(coro):
    return asyncio.run(coro)


async def _create_user(api_main, db: Database, provider_id: str):
    user_id = await db.create_or_update_user(
        provider="github",
        provider_id=provider_id,
        email=f"{provider_id}@example.com",
        name=provider_id,
    )
    return api_main.UserInfo(
        id=user_id,
        email=f"{provider_id}@example.com",
        name=provider_id,
        provider="github",
        is_admin=False,
    )


@pytest.fixture
def auth_db(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization")
    monkeypatch.setenv("REFCHECKER_MULTIUSER", "true")
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    temp_db = Database(str(tmp_path / "authz.db"))
    _run(temp_db.init_db())
    api_main.active_checks.clear()
    monkeypatch.setattr(api_main, "db", temp_db)
    yield api_main, temp_db
    api_main.active_checks.clear()


def test_uploaded_file_access_is_user_scoped(auth_db, tmp_path):
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner"))
    other = _run(_create_user(api_main, db, "other"))

    uploaded_file = tmp_path / "paper.pdf"
    uploaded_file.write_bytes(b"%PDF-1.4 test")

    check_id = _run(db.create_pending_check(
        paper_title="Owner file",
        paper_source=str(uploaded_file),
        source_type="file",
        user_id=owner.id,
    ))

    response = _run(api_main.get_uploaded_file(check_id, owner))
    assert response.path == str(uploaded_file)

    with pytest.raises(HTTPException) as exc:
        _run(api_main.get_uploaded_file(check_id, other))
    assert exc.value.status_code == 404


def test_check_mutations_are_user_scoped(auth_db):
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-check"))
    other = _run(_create_user(api_main, db, "other-check"))

    check_id = _run(db.create_pending_check(
        paper_title="Owner check",
        paper_source="https://arxiv.org/abs/1706.03762",
        source_type="url",
        user_id=owner.id,
    ))

    with pytest.raises(HTTPException) as exc:
        _run(api_main.update_check_label(check_id, api_main.CheckLabelUpdate(custom_label="hijack"), other))
    assert exc.value.status_code == 404

    result = _run(api_main.update_check_label(check_id, api_main.CheckLabelUpdate(custom_label="owner-label"), owner))
    assert result["message"] == "Label updated successfully"

    updated = _run(db.get_check_by_id(check_id, user_id=owner.id))
    assert updated["custom_label"] == "owner-label"

    cancel_event = asyncio.Event()
    task = _DummyTask()
    api_main.active_checks["session-owner"] = {
        "task": task,
        "cancel_event": cancel_event,
        "check_id": check_id,
        "user_id": owner.id,
        "started": True,
    }

    with pytest.raises(HTTPException) as exc:
        _run(api_main.cancel_check("session-owner", other))
    assert exc.value.status_code == 404
    assert not task.cancel_called
    assert not cancel_event.is_set()

    result = _run(api_main.cancel_check("session-owner", owner))
    assert result["message"] == "Cancellation requested"
    assert task.cancel_called
    assert cancel_event.is_set()


def test_cancel_before_start_signals_without_interrupting_the_task(auth_db):
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-prestart"))
    check_id = _run(db.create_pending_check(
        paper_title="Queued check", paper_source="https://example.org/paper",
        source_type="url", user_id=owner.id,
    ))
    cancel_event = asyncio.Event()
    task = _DummyTask()
    # No "started": run_check has not entered its try block yet. Cancelling the
    # task now would skip the handler that records and announces cancellation.
    api_main.active_checks["session-prestart"] = {
        "task": task, "cancel_event": cancel_event, "check_id": check_id, "user_id": owner.id,
    }
    result = _run(api_main.cancel_check("session-prestart", owner))
    assert result == {"message": "Cancellation requested", "cancelled": True}
    assert cancel_event.is_set()
    assert not task.cancel_called
    assert _run(db.get_check_by_id(check_id, user_id=owner.id))["status"] == "cancelled"


def test_batch_routes_are_user_scoped(auth_db):
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-batch"))
    other = _run(_create_user(api_main, db, "other-batch"))
    batch_id = "batch-123"

    first_check_id = _run(db.create_pending_check(
        paper_title="Batch one",
        paper_source="https://arxiv.org/abs/1706.03762",
        source_type="url",
        batch_id=batch_id,
        batch_label="Owner batch",
        user_id=owner.id,
    ))
    _run(db.create_pending_check(
        paper_title="Batch two",
        paper_source="https://arxiv.org/abs/1810.04805",
        source_type="url",
        batch_id=batch_id,
        batch_label="Owner batch",
        user_id=owner.id,
    ))

    batch_task = _DummyTask()
    batch_event = asyncio.Event()
    api_main.active_checks["batch-session"] = {
        "task": batch_task,
        "cancel_event": batch_event,
        "check_id": first_check_id,
        "batch_id": batch_id,
        "user_id": owner.id,
        "started": True,
    }

    with pytest.raises(HTTPException) as exc:
        _run(api_main.get_batch(batch_id, other))
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        _run(api_main.update_batch_label(batch_id, api_main.BatchLabelUpdate(batch_label="stolen"), other))
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        _run(api_main.cancel_batch(batch_id, other))
    assert exc.value.status_code == 404
    assert not batch_task.cancel_called
    assert not batch_event.is_set()

    result = _run(api_main.update_batch_label(batch_id, api_main.BatchLabelUpdate(batch_label="owner-updated"), owner))
    assert result["message"] == "Batch label updated successfully"

    summary = _run(api_main.get_batch(batch_id, owner))
    assert summary["batch_label"] == "owner-updated"

    result = _run(api_main.cancel_batch(batch_id, owner))
    assert result["message"] == "Batch cancellation requested"
    assert batch_task.cancel_called
    assert batch_event.is_set()


def test_llm_config_mutations_are_user_scoped(auth_db):
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-config"))
    other = _run(_create_user(api_main, db, "other-config"))

    config_id = _run(db.create_llm_config(
        name="Owner config",
        provider="anthropic",
        model="claude-3-5-sonnet",
        api_key=None,
        user_id=owner.id,
    ))

    with pytest.raises(HTTPException) as exc:
        _run(api_main.update_llm_config(config_id, api_main.LLMConfigUpdate(name="hijacked"), other))
    assert exc.value.status_code == 404

    result = _run(api_main.update_llm_config(config_id, api_main.LLMConfigUpdate(name="owner-updated"), owner))
    assert result["id"] == config_id
    assert result["name"] == "owner-updated"

    with pytest.raises(HTTPException) as exc:
        _run(api_main.delete_llm_config(config_id, other))
    assert exc.value.status_code == 404

    delete_result = _run(api_main.delete_llm_config(config_id, owner))
    assert delete_result["message"] == "Config deleted successfully"
    assert _run(db.get_llm_config_by_id(config_id, user_id=owner.id)) is None


def test_single_user_llm_config_update_validates_model_with_stored_key(tmp_path, monkeypatch):
    monkeypatch.delenv("REFCHECKER_MULTIUSER", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization")
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    temp_db = Database(str(tmp_path / "local.db"))
    _run(temp_db.init_db())
    monkeypatch.setattr(api_main, "db", temp_db)

    config_id = _run(temp_db.create_llm_config(
        name="Anthropic",
        provider="anthropic",
        model="claude-sonnet-4-6",
        api_key="stored-key",
        user_id=None,
    ))

    async def reject_invalid_model(**kwargs):
        raise HTTPException(status_code=400, detail="Invalid model name")

    monkeypatch.setattr(api_main, "_validate_llm_connection_or_raise", reject_invalid_model)

    with pytest.raises(HTTPException) as exc:
        _run(api_main.update_llm_config(
            config_id,
            api_main.LLMConfigUpdate(model="claude-does-not-exist"),
            api_main.UserInfo(id=0, name="Local User", provider="local", is_admin=True),
        ))

    assert exc.value.status_code == 400
    stored = _run(temp_db.get_llm_config_by_id(config_id))
    assert stored["model"] == "claude-sonnet-4-6"


def test_single_user_lmstudio_config_round_trips_reasoning_effort(tmp_path, monkeypatch):
    monkeypatch.delenv("REFCHECKER_MULTIUSER", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization")
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    temp_db = Database(str(tmp_path / "local-lmstudio.db"))
    _run(temp_db.init_db())
    monkeypatch.setattr(api_main, "db", temp_db)
    validated = {}

    async def record_validation(**kwargs):
        validated.update(kwargs)

    monkeypatch.setattr(api_main, "_validate_llm_connection_or_raise", record_validation)
    local_user = api_main.UserInfo(id=0, name="Local User", provider="local", is_admin=True)

    created = _run(api_main.create_llm_config(
        api_main.LLMConfigCreate(
            name="LM Studio",
            provider="lmstudio",
            model="qwen/test",
            endpoint="http://localhost:1234",
            reasoning_effort="none",
            max_tokens=4000,
            context_length=8192,
            timeout_seconds=21600,
        ),
        local_user,
    ))

    assert created["reasoning_effort"] == "none"
    assert created["max_tokens"] == 4000
    assert created["context_length"] == 8192
    assert created["timeout_seconds"] == 21600
    assert validated["reasoning_effort"] == "none"
    assert validated["max_tokens"] == 4000
    assert validated["context_length"] == 8192
    assert validated["timeout_seconds"] == 21600
    resolved = _run(api_main._resolve_llm_config_for_request(
        user_id=None,
        use_llm=True,
        llm_config_id=created["id"],
        llm_provider=None,
        llm_model=None,
        api_key=None,
    ))
    assert resolved == (
        "lmstudio",
        "qwen/test",
        None,
        "http://localhost:1234",
        "none",
        4000,
        8192,
        21600,
    )


def test_lmstudio_model_list_includes_loaded_context_metadata(tmp_path, monkeypatch):
    import httpx

    monkeypatch.delenv("REFCHECKER_MULTIUSER", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization")
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    requested_urls = []

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "models": [{
                    "key": "qwen/test",
                    "max_context_length": 262144,
                    "loaded_instances": [{
                        "id": "qwen/test",
                        "config": {"context_length": 8192},
                    }],
                }],
            }

    def fake_get(url, **_kwargs):
        requested_urls.append(url)
        return Response()

    monkeypatch.setattr(httpx, "get", fake_get)
    local_user = api_main.UserInfo(id=0, name="Local User", provider="local", is_admin=True)
    result = _run(api_main.list_llm_models(
        api_main._ListModelsRequest(
            provider="lmstudio",
            endpoint="http://localhost:1234/v1",
        ),
        local_user,
    ))

    assert requested_urls == ["http://localhost:1234/api/v1/models"]
    assert result["models"] == ["qwen/test"]
    assert result["model_details"]["qwen/test"] == {
        "loaded": True,
        "instance_id": "qwen/test",
        "context_length": 8192,
        "max_context_length": 262144,
    }


@pytest.mark.parametrize(
    ("provider", "endpoint", "model"),
    [
        ("vllm", "http://localhost:8000", None),
        ("lmstudio", "http://localhost:1234", "loaded-model"),
    ],
)
def test_multiuser_rejects_local_llm_config_creation_and_validation(
    auth_db, provider, endpoint, model
):
    api_main, _db = auth_db
    owner = _run(_create_user(api_main, _db, f"owner-{provider}"))

    with pytest.raises(HTTPException) as exc:
        _run(api_main.create_llm_config(
            api_main.LLMConfigCreate(
                name=f"Local {provider}",
                provider=provider,
                endpoint=endpoint,
                model=model,
            ),
            owner,
        ))
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        _run(api_main.validate_llm_config(
            api_main.LLMConfigValidate(provider=provider, endpoint=endpoint, model=model),
            owner,
        ))
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        _run(api_main.list_llm_models(
            api_main._ListModelsRequest(provider=provider, endpoint=endpoint),
            owner,
        ))
    assert exc.value.status_code == 403


def test_private_artifact_routes_disable_shared_caching(auth_db, tmp_path):
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-cache"))

    uploaded_file = tmp_path / "paper.pdf"
    uploaded_file.write_bytes(b"%PDF-1.4 test")
    file_check_id = _run(db.create_pending_check(
        paper_title="Owner file",
        paper_source=str(uploaded_file),
        source_type="file",
        user_id=owner.id,
    ))
    file_response = _run(api_main.get_uploaded_file(file_check_id, owner))
    assert file_response.headers["cache-control"] == "private, no-store, max-age=0"
    assert file_response.headers["vary"] == "Cookie"

    text_file = tmp_path / "pasted.txt"
    text_file.write_text("reference text", encoding="utf-8")
    text_check_id = _run(db.create_pending_check(
        paper_title="Pasted Text",
        paper_source=str(text_file),
        source_type="text",
        user_id=owner.id,
    ))
    text_response = _run(api_main.get_pasted_text(text_check_id, owner))
    assert text_response.headers["cache-control"] == "private, no-store, max-age=0"
    assert text_response.headers["vary"] == "Cookie"


def test_settings_updates_require_admin(auth_db, monkeypatch):
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-settings"))
    admin = api_main.UserInfo(
        id=owner.id,
        email=owner.email,
        name=owner.name,
        provider=owner.provider,
        is_admin=True,
    )

    with pytest.raises(HTTPException) as exc:
        _run(api_main.update_setting(
            "max_concurrent_checks",
            api_main.SettingUpdate(value="7"),
            owner,
        ))
    assert exc.value.status_code == 403

    result = _run(api_main.update_setting(
        "max_concurrent_checks",
        api_main.SettingUpdate(value="7"),
        admin,
    ))
    assert result["value"] == "7"

    monkeypatch.delenv("REFCHECKER_GOOGLE_BOOKS_INCLUDE_MAGAZINES", raising=False)
    result = _run(api_main.update_setting(
        "google_books_include_magazines",
        api_main.SettingUpdate(value="false"),
        admin,
    ))
    assert result["value"] is False
    assert _run(db.get_setting("google_books_include_magazines")) == "false"
    assert os.environ["REFCHECKER_GOOGLE_BOOKS_INCLUDE_MAGAZINES"] == "false"


def test_user_preferences_are_user_scoped(auth_db):
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-preferences"))
    other = _run(_create_user(api_main, db, "other-preferences"))

    defaults = _run(api_main.get_user_preferences(owner))
    assert defaults["citation_format"] == "plaintext"
    assert defaults["has_citation_format"] is False

    updated = _run(api_main.update_user_preferences(
        api_main.UserPreferencesUpdate(
            citation_format="ieee",
            citation_style_options={"include_url": False},
        ),
        owner,
    ))
    assert updated["citation_format"] == "ieee"
    assert updated["citation_style_options"] == {"include_url": False}
    assert updated["has_citation_format"] is True

    owner_preferences = _run(api_main.get_user_preferences(owner))
    other_preferences = _run(api_main.get_user_preferences(other))
    assert owner_preferences["citation_format"] == "ieee"
    assert owner_preferences["citation_style_options"] == {"include_url": False}
    assert other_preferences["citation_format"] == "plaintext"
    assert other_preferences["has_citation_format"] is False


def test_single_user_preferences_persist_for_local_user(tmp_path, monkeypatch):
    monkeypatch.delenv("REFCHECKER_MULTIUSER", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization_single_user_preferences")
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    temp_db = Database(str(tmp_path / "local-preferences.db"))
    _run(temp_db.init_db())
    monkeypatch.setattr(api_main, "db", temp_db)
    local_user = api_main.UserInfo(id=0, name="Local User", provider="local", is_admin=True)

    initial = _run(api_main.get_user_preferences(local_user))
    assert initial["citation_format"] == "plaintext"
    assert initial["has_citation_format"] is False

    updated = _run(api_main.update_user_preferences(
        api_main.UserPreferencesUpdate(citation_format="apa"),
        local_user,
    ))
    assert updated["citation_format"] == "apa"
    assert updated["has_citation_format"] is True
    assert _run(temp_db.get_user_preference(0, "citation_format")) == "apa"


def test_multiuser_semantic_scholar_keys_are_browser_only(auth_db, monkeypatch):
    """Semantic Scholar keys are managed in browser storage in multi-user mode."""
    api_main, db = auth_db
    monkeypatch.delenv("SEMANTIC_SCHOLAR_API_KEY", raising=False)
    owner = _run(_create_user(api_main, db, "owner-ss"))

    status = _run(api_main.get_semantic_scholar_key_status(owner))
    assert status["has_key"] is False
    assert status["storage"] == "browser-only"

    # POST and DELETE now return 410 Gone
    with pytest.raises(HTTPException) as exc_info:
        _run(api_main.set_semantic_scholar_key(
            api_main.SemanticScholarKeyUpdate(api_key="ss-key"),
            owner,
        ))
    assert exc_info.value.status_code == 410

    with pytest.raises(HTTPException) as exc_info:
        _run(api_main.delete_semantic_scholar_key(owner))
    assert exc_info.value.status_code == 410

    status3 = _run(api_main.get_semantic_scholar_key_status(owner))
    assert status3["has_key"] is False


def test_multiuser_semantic_scholar_key_resolves_from_environment(auth_db, monkeypatch):
    api_main, db = auth_db
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "env-ss-key")

    assert _run(api_main._resolve_semantic_scholar_api_key(None)) == "env-ss-key"
    assert _run(api_main._resolve_semantic_scholar_api_key("browser-key")) == "browser-key"

    # Like env LLM keys, the shared server key is surfaced to every session.
    owner = _run(_create_user(api_main, db, "owner-ss-env"))
    status = _run(api_main.get_semantic_scholar_key_status(owner))
    assert status["has_key"] is True
    assert status["storage"] == "environment"


def test_multiuser_paperclip_key_resolves_from_environment(auth_db, monkeypatch):
    api_main, db = auth_db
    monkeypatch.setenv("PAPERCLIP_API_KEY", "env-pc-key")

    assert _run(api_main._resolve_paperclip_api_key(None)) == "env-pc-key"
    assert _run(api_main._resolve_paperclip_api_key("browser-key")) == "browser-key"

    owner = _run(_create_user(api_main, db, "owner-pc-env"))
    status = _run(api_main.get_paperclip_key_status(owner))
    assert status["has_key"] is True
    assert status["storage"] == "environment"


def test_multiuser_google_books_key_resolves_from_environment(auth_db, monkeypatch):
    api_main, db = auth_db
    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "env-books-key")

    assert _run(api_main._resolve_google_books_api_key(None)) == "env-books-key"
    assert _run(api_main._resolve_google_books_api_key("browser-key")) == "browser-key"

    owner = _run(_create_user(api_main, db, "owner-books-env"))
    status = _run(api_main.get_google_books_key_status(owner))
    assert status["has_key"] is True
    assert status["storage"] == "environment"


def test_multiuser_paperclip_key_skips_database_without_environment(auth_db, monkeypatch):
    api_main, db = auth_db
    monkeypatch.delenv("PAPERCLIP_API_KEY", raising=False)

    # A leftover single-user database key must not leak into multi-user sessions.
    _run(db.set_setting("paperclip_api_key", "db-pc-key"))
    assert _run(api_main._resolve_paperclip_api_key(None)) is None
    assert _run(api_main._resolve_paperclip_api_key("browser-key")) == "browser-key"


def test_single_user_semantic_scholar_key_is_stored_in_database(tmp_path, monkeypatch):
    monkeypatch.delenv("REFCHECKER_MULTIUSER", raising=False)
    monkeypatch.delenv("SEMANTIC_SCHOLAR_API_KEY", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization")
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    temp_db = Database(str(tmp_path / "local-ss.db"))
    _run(temp_db.init_db())
    monkeypatch.setattr(api_main, "db", temp_db)
    local_user = api_main.UserInfo(id=0, name="Local User", provider="local", is_admin=True)

    status = _run(api_main.get_semantic_scholar_key_status(local_user))
    assert status["has_key"] is False
    assert status["storage"] == "database"

    result = _run(api_main.set_semantic_scholar_key(
        api_main.SemanticScholarKeyUpdate(api_key="ss-key"),
        local_user,
    ))
    assert result["has_key"] is True
    assert result["storage"] == "database"
    assert _run(temp_db.get_setting("semantic_scholar_api_key")) == "ss-key"
    stored_encrypted = _run(temp_db.get_setting("semantic_scholar_api_key", decrypt=False))
    assert stored_encrypted != "ss-key"
    assert stored_encrypted.startswith("enc:")

    status = _run(api_main.get_semantic_scholar_key_status(local_user))
    assert status["has_key"] is True
    assert status["storage"] == "database"
    assert _run(api_main._resolve_semantic_scholar_api_key(None)) == "ss-key"
    assert _run(api_main._resolve_semantic_scholar_api_key("browser-key")) == "browser-key"

    delete_result = _run(api_main.delete_semantic_scholar_key(local_user))
    assert delete_result["has_key"] is False
    assert _run(temp_db.has_setting("semantic_scholar_api_key")) is False


def test_single_user_semantic_scholar_environment_key_precedes_database(tmp_path, monkeypatch):
    monkeypatch.delenv("REFCHECKER_MULTIUSER", raising=False)
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "env-ss-key")
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization_single_user_semantic_scholar_env")
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    temp_db = Database(str(tmp_path / "local-ss-env.db"))
    _run(temp_db.init_db())
    monkeypatch.setattr(api_main, "db", temp_db)

    _run(temp_db.set_setting("semantic_scholar_api_key", "db-ss-key"))

    assert _run(api_main._resolve_semantic_scholar_api_key(None)) == "env-ss-key"
    assert _run(api_main._resolve_semantic_scholar_api_key("browser-key")) == "browser-key"


def test_single_user_paperclip_key_resolves_env_then_database(tmp_path, monkeypatch):
    monkeypatch.delenv("REFCHECKER_MULTIUSER", raising=False)
    monkeypatch.delenv("PAPERCLIP_API_KEY", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization_single_user_paperclip")
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    temp_db = Database(str(tmp_path / "local-pc.db"))
    _run(temp_db.init_db())
    monkeypatch.setattr(api_main, "db", temp_db)

    assert _run(api_main._resolve_paperclip_api_key(None)) is None

    _run(temp_db.set_setting("paperclip_api_key", "db-pc-key"))
    assert _run(api_main._resolve_paperclip_api_key(None)) == "db-pc-key"

    monkeypatch.setenv("PAPERCLIP_API_KEY", "env-pc-key")
    assert _run(api_main._resolve_paperclip_api_key(None)) == "env-pc-key"
    assert _run(api_main._resolve_paperclip_api_key("browser-key")) == "browser-key"


def test_single_user_google_books_key_is_encrypted_and_resolved(tmp_path, monkeypatch):
    monkeypatch.delenv("REFCHECKER_MULTIUSER", raising=False)
    monkeypatch.delenv("GOOGLE_BOOKS_API_KEY", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization_single_user_google_books")
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    temp_db = Database(str(tmp_path / "local-books.db"))
    _run(temp_db.init_db())
    monkeypatch.setattr(api_main, "db", temp_db)
    local_user = api_main.UserInfo(id=0, name="Local User", provider="local", is_admin=True)

    result = _run(api_main.set_google_books_key(
        api_main.GoogleBooksKeyUpdate(api_key="books-key"), local_user
    ))
    assert result["has_key"] is True
    assert _run(temp_db.get_setting("google_books_api_key")) == "books-key"
    encrypted = _run(temp_db.get_setting("google_books_api_key", decrypt=False))
    assert encrypted.startswith("enc:")
    assert _run(api_main._resolve_google_books_api_key(None)) == "books-key"

    deleted = _run(api_main.delete_google_books_key(local_user))
    assert deleted["has_key"] is False
    assert _run(temp_db.has_setting("google_books_api_key")) is False


def _create_local_reference_db(path, *, with_snapshot=False):
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            CREATE TABLE papers (
                paperId TEXT PRIMARY KEY,
                title TEXT,
                normalized_paper_title TEXT,
                venue TEXT,
                year INTEGER,
                externalIds_DOI TEXT,
                externalIds_ArXiv TEXT,
                authors TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO papers VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "paper-1",
                "Test Paper",
                "testpaper",
                "TestConf",
                2024,
                "10.1000/test",
                None,
                '["Author One"]',
            ),
        )
        conn.execute("CREATE INDEX idx_papers_normalized_title ON papers(normalized_paper_title)")
        if with_snapshot:
            conn.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute(
                "INSERT INTO metadata VALUES (?, ?)",
                ("last_release_id", "2025-01-15"),
            )


@pytest.fixture
def single_user_settings_db(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_api_authorization_single_user")
    monkeypatch.delenv("REFCHECKER_MULTIUSER", raising=False)
    for env_name in (
        "REFCHECKER_DATABASE_DIRECTORY",
        "REFCHECKER_DB_PATH",
        "REFCHECKER_OPENALEX_DB_PATH",
        "REFCHECKER_CROSSREF_DB_PATH",
        "REFCHECKER_DBLP_DB_PATH",
        "REFCHECKER_ACL_DB_PATH",
    ):
        monkeypatch.delenv(env_name, raising=False)
    api_main = importlib.import_module("backend.main")
    api_main = importlib.reload(api_main)
    temp_db = Database(str(tmp_path / "single-user.db"))
    _run(temp_db.init_db())
    monkeypatch.setattr(api_main, "db", temp_db)
    yield api_main, temp_db


def test_single_user_db_setting_accepts_database_directory(single_user_settings_db, tmp_path):
    api_main, db = single_user_settings_db
    admin = api_main.UserInfo(
        id=1,
        email="admin@example.com",
        name="admin",
        provider="github",
        is_admin=True,
    )

    db_dir = tmp_path / "local-dbs"
    db_dir.mkdir()
    _create_local_reference_db(db_dir / "semantic_scholar.db", with_snapshot=True)
    _create_local_reference_db(db_dir / "openalex.db")

    result = _run(api_main.update_setting(
        "db_path",
        api_main.SettingUpdate(value=str(db_dir)),
        admin,
    ))

    assert result["value"] == str(db_dir)
    assert "Local database directory configured" in result["message"]
    assert "Semantic Scholar" in result["message"]
    assert "OpenAlex" in result["message"]
    assert result["current_snapshot"] == "2025-01-15"

    configured_paths = _run(api_main._get_configured_database_paths())
    assert configured_paths["s2"] == str(db_dir / "semantic_scholar.db")
    assert configured_paths["openalex"] == str(db_dir / "openalex.db")

    settings = _run(api_main.get_all_settings(admin))
    assert settings["db_path"]["label"] == "Local Database Directory"


def test_multiuser_create_llm_config_does_not_store_api_key(auth_db):
    """Regression: in multi-user mode, API keys must never be persisted server-side."""
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-key-nostore"))

    result = _run(api_main.create_llm_config(
        api_main.LLMConfigCreate(
            name="Anthropic",
            provider="anthropic",
            model="claude-sonnet-4-6",
            api_key="sk-secret-key-12345",
        ),
        owner,
    ))
    config_id = result["id"]

    # The posted key must not be stored; any key availability can only come
    # from server environment configuration.
    assert result.get("key_source") in (None, "environment")

    # Verify the database has no key
    stored = _run(db.get_llm_config_by_id(config_id, user_id=owner.id))
    assert stored["api_key"] is None or stored["api_key"] == ""


def test_multiuser_update_llm_config_does_not_store_api_key(auth_db):
    """Regression: updating a config in multi-user mode must not persist the API key."""
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-key-noupdate"))

    result = _run(api_main.create_llm_config(
        api_main.LLMConfigCreate(name="OpenAI", provider="openai", model="gpt-4.1"),
        owner,
    ))
    config_id = result["id"]

    _run(api_main.update_llm_config(
        config_id,
        api_main.LLMConfigUpdate(name="OpenAI Updated", api_key="sk-updated-secret"),
        owner,
    ))

    stored = _run(db.get_llm_config_by_id(config_id, user_id=owner.id))
    assert stored["api_key"] is None or stored["api_key"] == ""


def test_multiuser_llm_configs_include_server_env_metadata(auth_db, monkeypatch):
    api_main, _db = auth_db
    owner = _run(_create_user(api_main, _db, "owner-env-config"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "server-env-secret")

    configs = _run(api_main.get_llm_configs(owner))
    env_config = next(config for config in configs if config["id"] == "env:anthropic")

    assert env_config["provider"] == "anthropic"
    assert env_config["has_key"] is True
    assert env_config["key_source"] == "environment"
    assert env_config["is_environment"] is True
    assert "api_key" not in env_config
    assert "server-env-secret" not in repr(configs)


def test_env_llm_config_resolution_prefers_request_key(auth_db, monkeypatch):
    api_main, _db = auth_db
    owner = _run(_create_user(api_main, _db, "owner-env-resolution"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "server-env-secret")

    (
        provider,
        model,
        api_key,
        endpoint,
        reasoning_effort,
        max_tokens,
        context_length,
        timeout_seconds,
    ) = _run(api_main._resolve_llm_config_for_request(
        user_id=owner.id,
        use_llm=True,
        llm_config_id="env:anthropic",
        llm_provider=None,
        llm_model=None,
        api_key=None,
    ))
    assert provider == "anthropic"
    assert model
    assert api_key == "server-env-secret"
    assert endpoint is None
    assert reasoning_effort is None
    assert max_tokens is None
    assert context_length is None
    assert timeout_seconds is None

    (
        _provider,
        _model,
        override_key,
        _endpoint,
        _reasoning_effort,
        _max_tokens,
        _context_length,
        _timeout_seconds,
    ) = _run(api_main._resolve_llm_config_for_request(
        user_id=owner.id,
        use_llm=True,
        llm_config_id="env:anthropic",
        llm_provider=None,
        llm_model=None,
        api_key="browser-override",
    ))
    assert override_key == "browser-override"


def test_multiuser_rejects_server_side_paperclip_key_storage(auth_db, monkeypatch):
    api_main, db = auth_db
    monkeypatch.delenv("PAPERCLIP_API_KEY", raising=False)
    owner = _run(_create_user(api_main, db, "owner-paperclip-browser"))

    status = _run(api_main.get_paperclip_key_status(owner))
    assert status["has_key"] is False
    assert status["storage"] == "browser-only"

    with pytest.raises(HTTPException) as exc:
        _run(api_main.set_paperclip_key(api_main.PaperclipKeyUpdate(api_key="pc-key"), owner))
    assert exc.value.status_code == 410
    assert _run(db.has_setting("paperclip_api_key")) is False


def test_batch_cancel_stores_the_partial_snapshot_of_running_children(auth_db):
    """cancel_batch freezes result frames and saves checked/unchecked rows like cancel_check."""
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-batch-snapshot"))
    batch_id = "batch-snapshot"
    running_id = _run(db.create_pending_check(
        paper_title="Running", paper_source="https://example.org/a", source_type="url",
        batch_id=batch_id, batch_label="Snapshot batch", user_id=owner.id,
    ))
    queued_id = _run(db.create_pending_check(
        paper_title="Queued", paper_source="https://example.org/b", source_type="url",
        batch_id=batch_id, batch_label="Snapshot batch", user_id=owner.id,
    ))
    _run(db.update_check_status(running_id, "in_progress"))
    checked = {"ref_uid": "u1", "title": "Synthetic checked", "status": "verified", "errors": [], "warnings": []}
    pending = {"ref_uid": "u2", "title": "Synthetic unchecked", "status": "checking"}
    task = _DummyTask()

    async def scenario():
        lock = asyncio.Lock()
        api_main.active_checks["running-session"] = {
            "task": task, "cancel_event": asyncio.Event(), "check_id": running_id, "batch_id": batch_id,
            "user_id": owner.id, "started": True, "progress_lock": lock,
            "scan_rows": {"u1": checked, "u2": pending}, "accumulated_results": [checked],
        }
        async with lock:  # a result frame is being recorded
            cancelling = asyncio.create_task(api_main.cancel_batch(batch_id, owner))
            done, _ = await asyncio.wait({cancelling}, timeout=0.3)
            assert not done
            assert not task.cancel_called
            assert (await db.get_check_by_id(running_id, user_id=owner.id))["status"] == "in_progress"
        return await cancelling

    result = _run(scenario())

    assert result["cancelled_active"] == 1
    assert task.cancel_called
    running = _run(db.get_check_by_id(running_id, user_id=owner.id))
    assert running["status"] == "cancelled"
    assert [row["ref_uid"] for row in running["results"]] == ["u1"]
    assert [(row["ref_uid"], row["status"]) for row in running["unchecked_references"]] == [("u2", "pending")]
    assert _run(db.get_check_by_id(queued_id, user_id=owner.id))["status"] == "cancelled"


def test_batch_cancel_signals_children_registered_during_db_cancel(auth_db, monkeypatch):
    api_main, db = auth_db
    owner = _run(_create_user(api_main, db, "owner-batch-late-child"))
    batch_id = "batch-late-child"
    check_id = _run(db.create_pending_check(
        paper_title="Queued", paper_source="https://public.example/paper", source_type="url",
        batch_id=batch_id, batch_label="Late child", user_id=owner.id,
    ))
    original_cancel_batch = db.cancel_batch
    task = _DummyTask()
    child = {"task": task, "cancel_event": asyncio.Event(), "check_id": check_id,
             "batch_id": batch_id, "user_id": owner.id, "started": True}

    async def cancel_and_register(*args, **kwargs):
        result = await original_cancel_batch(*args, **kwargs)
        api_main.active_checks["late-session"] = child
        return result

    monkeypatch.setattr(db, "cancel_batch", cancel_and_register)
    result = _run(api_main.cancel_batch(batch_id, owner))

    assert child["cancel_event"].is_set()
    assert task.cancel_called
    assert result["cancelled_active"] == 1
