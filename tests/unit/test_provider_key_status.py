"""Settings -> API Keys status endpoints must report the key a check would use.

Regression: in single-user mode the status endpoints only looked at the
database, so keys supplied via the environment (e.g. a Docker env_file)
showed as "not set" although the resolvers used them during checks.
"""
import asyncio
import importlib

import pytest

from backend.database import Database

ALL_ENV_VARS = (
    "SEMANTIC_SCHOLAR_API_KEY",
    "GOOGLE_BOOKS_API_KEY",
    "SPRINGER_NATURE_API_KEY",
    "SPRINGER_API_KEY",
    "PAPERCLIP_API_KEY",
)

# provider id, status endpoint name, env var(s), database setting
PROVIDERS = [
    ("semantic_scholar", "get_semantic_scholar_key_status", "SEMANTIC_SCHOLAR_API_KEY", "semantic_scholar_api_key"),
    ("google_books", "get_google_books_key_status", "GOOGLE_BOOKS_API_KEY", "google_books_api_key"),
    ("springer_nature", "get_springer_nature_key_status", "SPRINGER_NATURE_API_KEY", "springer_nature_api_key"),
    ("springer_nature", "get_springer_nature_key_status", "SPRINGER_API_KEY", "springer_nature_api_key"),
    ("paperclip", "get_paperclip_key_status", "PAPERCLIP_API_KEY", "paperclip_api_key"),
]
PROVIDER_IDS = [f"{endpoint}-{env_var}" for _, endpoint, env_var, _ in PROVIDERS]


def _run(coro):
    return asyncio.run(coro)


def _load(tmp_path, monkeypatch, *, multiuser: bool):
    for name in ALL_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    if multiuser:
        monkeypatch.setenv("REFCHECKER_MULTIUSER", "true")
    else:
        monkeypatch.setenv("REFCHECKER_MULTIUSER", "false")
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_provider_key_status")
    api_main = importlib.reload(importlib.import_module("backend.main"))
    temp_db = Database(str(tmp_path / "keys.db"))
    _run(temp_db.init_db())
    monkeypatch.setattr(api_main, "db", temp_db)
    user = api_main.UserInfo(id=0, name="Local User", provider="local", is_admin=True)
    return api_main, temp_db, user


@pytest.fixture
def single_user(tmp_path, monkeypatch):
    return _load(tmp_path, monkeypatch, multiuser=False)


@pytest.fixture
def multi_user(tmp_path, monkeypatch):
    return _load(tmp_path, monkeypatch, multiuser=True)


@pytest.mark.parametrize("provider,endpoint,env_var,db_key", PROVIDERS, ids=PROVIDER_IDS)
def test_single_user_env_key_is_reported(single_user, monkeypatch, provider, endpoint, env_var, db_key):
    api_main, _, user = single_user
    monkeypatch.setenv(env_var, "env-key")

    status = _run(getattr(api_main, endpoint)(user))

    assert status["has_key"] is True
    assert status["storage"] == "environment"
    assert status["message"]
    # Status mirrors what a check actually uses.
    assert _run(api_main._resolve_provider_api_key(provider, None)) == "env-key"


@pytest.mark.parametrize("provider,endpoint,env_var,db_key", PROVIDERS, ids=PROVIDER_IDS)
def test_single_user_env_key_wins_over_database_key(single_user, monkeypatch, provider, endpoint, env_var, db_key):
    api_main, db, user = single_user
    _run(db.set_setting(db_key, "db-key"))
    monkeypatch.setenv(env_var, "env-key")

    status = _run(getattr(api_main, endpoint)(user))

    assert status["has_key"] is True
    assert status["storage"] == "environment"
    assert _run(api_main._resolve_provider_api_key(provider, None)) == "env-key"


@pytest.mark.parametrize("provider,endpoint,env_var,db_key", PROVIDERS, ids=PROVIDER_IDS)
def test_single_user_no_key_anywhere(single_user, provider, endpoint, env_var, db_key):
    api_main, _, user = single_user

    status = _run(getattr(api_main, endpoint)(user))

    assert status["has_key"] is False
    assert status["storage"] == "database"
    assert _run(api_main._resolve_provider_api_key(provider, None)) is None


@pytest.mark.parametrize("provider,endpoint,env_var,db_key", PROVIDERS, ids=PROVIDER_IDS)
def test_single_user_database_key_only(single_user, provider, endpoint, env_var, db_key):
    api_main, db, user = single_user
    _run(db.set_setting(db_key, "db-key"))

    status = _run(getattr(api_main, endpoint)(user))

    assert status["has_key"] is True
    assert status["storage"] == "database"
    assert _run(api_main._resolve_provider_api_key(provider, None)) == "db-key"


@pytest.mark.parametrize("provider,endpoint,env_var,db_key", PROVIDERS, ids=PROVIDER_IDS)
def test_multiuser_status_unchanged(multi_user, monkeypatch, provider, endpoint, env_var, db_key):
    api_main, db, user = multi_user
    # A leftover database key never counts in multi-user mode.
    _run(db.set_setting(db_key, "db-key"))

    status = _run(getattr(api_main, endpoint)(user))
    assert status["has_key"] is False
    expected_missing = "environment-only" if provider == "springer_nature" else "browser-only"
    assert status["storage"] == expected_missing

    monkeypatch.setenv(env_var, "env-key")
    status = _run(getattr(api_main, endpoint)(user))
    assert status["has_key"] is True
    assert status["storage"] == "environment"


# Keys saved through the UI are mirrored into os.environ so the checkers see
# them; that mirror must still read as a database key the user can remove.
SAVE_DELETE = [
    ("google_books", "GOOGLE_BOOKS_API_KEY", "set_google_books_key", "delete_google_books_key",
     "get_google_books_key_status", "GoogleBooksKeyUpdate"),
    ("springer_nature", "SPRINGER_NATURE_API_KEY", "set_springer_nature_key", "delete_springer_nature_key",
     "get_springer_nature_key_status", "SpringerNatureKeyUpdate"),
    ("paperclip", "PAPERCLIP_API_KEY", "set_paperclip_key", "delete_paperclip_key",
     "get_paperclip_key_status", "PaperclipKeyUpdate"),
]


@pytest.mark.parametrize("provider,env_var,setter,deleter,getter,model", SAVE_DELETE, ids=[s[0] for s in SAVE_DELETE])
def test_single_user_saved_key_stays_database_backed(single_user, provider, env_var, setter, deleter, getter, model):
    import os

    api_main, _, user = single_user
    _run(getattr(api_main, setter)(getattr(api_main, model)(api_key="ui-key"), user))
    assert os.environ.get(env_var) == "ui-key"  # checkers see the saved key

    status = _run(getattr(api_main, getter)(user))
    assert status["has_key"] is True
    assert status["storage"] == "database"

    _run(getattr(api_main, deleter)(user))
    assert os.environ.get(env_var) is None
    status = _run(getattr(api_main, getter)(user))
    assert status["has_key"] is False
    assert status["storage"] == "database"


@pytest.mark.parametrize("provider,env_var,setter,deleter,getter,model", SAVE_DELETE, ids=[s[0] for s in SAVE_DELETE])
def test_single_user_save_and_delete_keep_deployment_env_key(
    single_user, monkeypatch, provider, env_var, setter, deleter, getter, model
):
    import os

    api_main, db, user = single_user
    monkeypatch.setenv(env_var, "env-key")

    _run(getattr(api_main, setter)(getattr(api_main, model)(api_key="ui-key"), user))
    assert os.environ.get(env_var) == "env-key"
    _run(getattr(api_main, deleter)(user))
    assert os.environ.get(env_var) == "env-key"

    status = _run(getattr(api_main, getter)(user))
    assert status["has_key"] is True
    assert status["storage"] == "environment"
