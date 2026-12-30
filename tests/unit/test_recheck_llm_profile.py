"""A saved check runs again with the settings of its first run ("Check again", one check or a batch).

Real endpoints and real SQLite; only the scan itself is replaced.
"""

import asyncio
import inspect
import sys
from pathlib import Path

import aiosqlite
import pytest
from httpx import ASGITransport, AsyncClient

from backend.auth import UserInfo
from backend.database import Database

pytestmark = pytest.mark.anyio

LLM = ("llm_provider", "llm_model", "api_key", "endpoint", "use_llm",
       "reasoning_effort", "max_tokens", "context_length", "timeout_seconds")
SOURCES = ("semantic_scholar", "google_books", "paperclip", "springer_nature")
LOCAL = {"name": "Server", "provider": "vllm", "model": "synthetic-7b", "endpoint": "http://model.test:8001",
         "reasoning_effort": "none", "max_tokens": 8000, "context_length": 32000, "timeout_seconds": 600}
CLOUD = {"name": "Cloud", "provider": "openai", "model": "synthetic-large", "endpoint": "https://models.example.test/v1"}


class Api:
    def __init__(self, main, database, signature, mode):
        self.main, self.database, self.signature, self.mode = main, database, signature, mode
        self.user = UserInfo(id=0, provider="local", name="Fixture")
        self.runs = []

    async def request(self, method, path, **options):
        async with AsyncClient(transport=ASGITransport(app=self.main.app), base_url="http://test") as client:
            return await client.request(method, path, **options)

    async def profile(self, **values):
        return await self.database.create_llm_config(**values, user_id=self.user.id or None)

    async def start(self, profile=None, **data):
        """Start one pasted text or a batch of two papers, as the start page does."""
        data = {**({"llm_config_id": profile} if profile else {}), "use_llm": bool(profile), **data}
        if self.mode == "batch":
            response = await self.request("POST", "/api/check/batch", json={"urls": ["1706.03762", "2303.18223"], **data})
        else:
            data["use_llm"] = str(data["use_llm"]).lower()
            response = await self.request("POST", "/api/check", data={"source_type": "text", "source_text": "[1] Synthetic.", **data})
        assert response.status_code == 200, response.text
        return response.json(), self.taken()

    async def again(self, started, **body):
        path = f"batch/{started['batch_id']}" if self.mode == "batch" else started["check_id"]
        return await self.request("POST", f"/api/recheck/{path}", **({"json": body} if body else {}))

    def taken(self):
        """The settings of the runs since the last call; all runs of a batch share them."""
        runs, self.runs = self.runs, []
        assert len(runs) == (2 if self.mode == "batch" else 1), runs
        assert all({**run, "check_id": 0, "session_id": 0, "paper_source": 0, "cancel_event": 0}
                   == {**runs[0], "check_id": 0, "session_id": 0, "paper_source": 0, "cancel_event": 0} for run in runs)
        return runs[0]

    async def checks(self):
        return await self.database.get_history(100, user_id=self.user.id or None)


@pytest.fixture(params=["single", "batch"])
async def api(request, tmp_path, monkeypatch):
    from backend import main
    from refchecker.config import settings

    for variables in (*settings._PROVIDER_ENV_VARS.values(), *settings._ENDPOINT_ENV_VARS.values(),
                      *(spec["env_vars"] for spec in main._PROVIDER_KEY_SPECS.values())):
        for variable in variables:
            monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("REFCHECKER_MULTIUSER", "false")
    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(tmp_path))
    database = Database(str(tmp_path / "history.db"))
    await database.init_db()
    found = Api(main, database, inspect.signature(main.run_check), request.param)

    def scan(*args, **options):
        bound = found.signature.bind(*args, **options)
        bound.apply_defaults()
        found.runs.append(bound.arguments)
        return main._release_user_check_slot(bound.arguments["user_id"])

    monkeypatch.setattr(main, "db", database)
    monkeypatch.setattr(main, "run_check", scan)
    monkeypatch.setattr(main, "active_checks", {})
    monkeypatch.setattr(main, "_user_active_checks", {})
    # Other tests reload backend.auth and backend.main.
    for dependency in {sys.modules["backend.auth"].require_user, main.require_user}:
        monkeypatch.setitem(main.app.dependency_overrides, dependency, lambda: found.user)
    return found


@pytest.fixture
def multiuser(api, monkeypatch):
    monkeypatch.setenv("REFCHECKER_MULTIUSER", "true")
    api.user = UserInfo(id=7, provider="github", name="Owner")
    return api


def llm(run):
    return {name: run[name] for name in LLM}


async def refused(api, response, *texts):
    """A readable answer, and neither a run nor a new entry in Recent checks."""
    assert response.status_code == 409, response.text
    assert all(text in response.json()["detail"] for text in texts), response.json()
    assert api.runs == []
    assert len(await api.checks()) == (2 if api.mode == "batch" else 1)


@pytest.mark.parametrize("profile", [LOCAL, {**CLOUD, "api_key": "synthetic-key"}], ids=["local", "cloud"])
async def test_runs_with_the_settings_of_the_first_run(api, profile):
    for name in SOURCES:
        await api.database.set_setting(api.main._PROVIDER_KEY_SPECS[name]["db_key"], f"synthetic-{name}")
    started, first = await api.start(await api.profile(**profile))
    assert first["endpoint"] == profile["endpoint"]

    response = await api.again(started)

    assert response.status_code == 200, response.text
    run = api.taken()
    assert llm(run) == llm(first)
    assert [run[f"{name}_api_key"] for name in SOURCES] == [f"synthetic-{name}" for name in SOURCES]
    assert {(check["llm_provider"], check["llm_model"]) for check in await api.checks()} == {(profile["provider"], profile["model"])}


async def test_an_older_check_takes_the_default_of_two_profiles_with_the_same_model(api):
    """Checks from before the profile was stored name only its provider and model."""
    default = await api.profile(**LOCAL)
    await api.database.set_default_llm_config(default)
    await api.profile(**{**LOCAL, "name": "Other", "endpoint": "http://other.test:8002"})
    started, first = await api.start(default)
    async with aiosqlite.connect(api.database.db_path) as connection:
        await connection.execute("UPDATE check_history SET llm_config_id = NULL")
        await connection.commit()

    assert (await api.again(started)).status_code == 200
    assert llm(api.taken()) == llm(first)


async def test_the_original_one_of_two_profiles_with_the_same_model_is_used(api):
    other = await api.profile(**{**LOCAL, "name": "Other", "endpoint": "http://other.test:8002"})
    await api.database.set_default_llm_config(await api.profile(**LOCAL))
    started, first = await api.start(other)

    assert (await api.again(started)).status_code == 200
    assert llm(api.taken()) == llm(first)
    assert {str(check["llm_config_id"]) for check in await api.checks()} == {str(other)}


async def test_a_renamed_profile_with_a_new_endpoint_is_used_as_it_is_now(api):
    profile = await api.profile(**LOCAL)
    started, first = await api.start(profile)
    await api.database.update_llm_config(profile, name="Renamed", endpoint="http://moved.test:8003")

    assert (await api.again(started)).status_code == 200
    assert llm(api.taken()) == {**llm(first), "endpoint": "http://moved.test:8003"}


async def test_a_profile_without_a_model_is_found_again(api):
    started, first = await api.start(await api.profile(**{**CLOUD, "model": None, "api_key": "synthetic-key"}))

    assert (await api.again(started)).status_code == 200
    assert llm(api.taken()) == llm(first)


async def test_a_key_of_the_server_environment_is_used(api, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-environment-key")
    started, first = await api.start("env:openai")
    assert first["api_key"] == "synthetic-environment-key"

    assert (await api.again(started)).status_code == 200
    assert llm(api.taken()) == llm(first)


async def test_a_run_without_llm_stays_without_llm(api):
    await api.database.set_default_llm_config(await api.profile(**LOCAL))
    started, first = await api.start()
    assert first["use_llm"] is False

    assert (await api.again(started)).status_code == 200
    run = api.taken()
    assert (run["use_llm"], run["llm_provider"], run["api_key"], run["endpoint"]) == (False, None, None, None)
    assert {check["llm_provider"] for check in await api.checks()} == {None}


@pytest.mark.parametrize("change", ["deleted", "other model"])
async def test_without_its_profile_nothing_starts(api, change):
    profile = await api.profile(**{**CLOUD, "api_key": "synthetic-key"})
    await api.profile(**{**CLOUD, "model": "synthetic-small", "api_key": "synthetic-key"})
    started, _ = await api.start(profile)
    if change == "deleted":
        await api.database.delete_llm_config(profile)
    else:
        await api.database.update_llm_config(profile, model="synthetic-next")

    await refused(api, await api.again(started), "openai / synthetic-large", "new check")


async def test_a_profile_without_a_key_starts_nothing(api):
    started, _ = await api.start(await api.profile(**CLOUD), api_key="synthetic-key")

    await refused(api, await api.again(started), "openai / synthetic-large", "API key")


async def test_multiuser_takes_the_keys_from_the_browser(multiuser):
    api = multiuser
    profile = await api.profile(**CLOUD)
    keys = {"api_key": "browser-key", **{f"{name}_api_key": f"browser-{name}" for name in SOURCES}}
    started, first = await api.start(profile, **keys)

    assert (await api.again(started, llm_config_id=profile, **keys)).status_code == 200
    run = api.taken()
    assert {**run, "check_id": 0, "session_id": 0, "cancel_event": 0, "paper_source": 0} == {
        **first, "check_id": 0, "session_id": 0, "cancel_event": 0, "paper_source": 0}


async def test_batch_does_not_spend_slots_of_concurrent_checks(multiuser, monkeypatch):
    api = multiuser
    if api.mode != "batch":
        pytest.skip("batches only")
    started, _ = await api.start()
    await asyncio.sleep(0)
    monkeypatch.setattr(api.main, "MAX_CHECKS_PER_USER", 2)
    assert await api.main._acquire_user_check_slot(api.user.id)

    response = await api.again(started)

    assert response.status_code == 429
    assert len(await api.checks()) == 2 and not api.runs
    assert api.main._user_active_checks[api.user.id] == 1


async def test_multiuser_without_the_key_starts_nothing(multiuser):
    api = multiuser
    started, _ = await api.start(await api.profile(**CLOUD), api_key="browser-key")

    await refused(api, await api.again(started), "openai / synthetic-large", "API key")


async def test_multiuser_never_uses_the_profile_of_someone_else(multiuser):
    api = multiuser
    own = await api.profile(**CLOUD)
    started, _ = await api.start(own, api_key="browser-key")
    foreign = await api.database.create_llm_config(
        **{**CLOUD, "endpoint": "https://foreign.example.test/v1", "api_key": "foreign-key"}, user_id=8)
    await api.database.delete_llm_config(own)

    for body in ({}, {"llm_config_id": foreign}, {"llm_config_id": foreign, "api_key": "browser-key"}):
        await refused(api, await api.again(started, **body), "openai / synthetic-large")


async def test_a_deleted_profile_is_not_replaced_by_an_identically_named_model(multiuser):
    """The browser named a profile that is gone; its key must not reach another endpoint."""
    api = multiuser
    first = await api.profile(**CLOUD)
    started, _ = await api.start(first, api_key="browser-key")
    await api.database.delete_llm_config(first)
    await api.profile(**{**CLOUD, "endpoint": "https://second.example.test/v1"})

    await refused(api, await api.again(started, llm_config_id=first, api_key="browser-key"), "no longer available")


async def test_a_provider_that_multiuser_mode_blocks_starts_nothing(api, monkeypatch):
    started, _ = await api.start(await api.profile(**LOCAL))
    monkeypatch.setenv("REFCHECKER_MULTIUSER", "true")

    await refused(api, await api.again(started), "vllm", "single-user", "new check")


# ---- the source of the first run is gone --------------------------------


@pytest.mark.parametrize("source_type, text", [("text", "Paste the text again"), ("file", "Upload the file again")])
async def test_a_lost_source_starts_nothing(api, tmp_path, source_type, text):
    batch = {"batch_id": "b1", "batch_label": "Synthetic"} if api.mode == "batch" else {}
    for name in ("one", "two")[:2 if batch else 1]:
        check_id = await api.database.create_pending_check(name, str(tmp_path / f"{name}.txt"), source_type, **batch)

    await refused(api, await api.again({"check_id": check_id, **batch}), text)


async def test_a_lost_paste_with_a_relative_path_starts_nothing(api):
    batch = {"batch_id": "missing", "batch_label": "Synthetic"} if api.mode == "batch" else {}
    for _ in range(2 if batch else 1):
        check_id = await api.database.create_pending_check(
            "Lost paste", "data/uploads/texts/pasted_missing.txt", "text", **batch,
        )

    await refused(api, await api.again({"check_id": check_id, **batch}), "Paste the text again")


async def test_empty_paste_starts_nothing(api, tmp_path):
    batch = {"batch_id": "empty", "batch_label": "Synthetic"} if api.mode == "batch" else {}
    path = tmp_path / "pasted_empty.txt"
    path.touch()
    for _ in range(2 if batch else 1):
        check_id = await api.database.create_pending_check("Empty", str(path), "text", **batch)

    await refused(api, await api.again({"check_id": check_id, **batch}), "Paste the text again")


async def test_a_batch_with_a_lost_document_starts_nothing(api, tmp_path):
    if api.mode == "single":
        pytest.skip("batches only")
    kept = tmp_path / "kept.txt"
    kept.write_text("[1] Synthetic.", encoding="utf-8")
    for source in (kept, tmp_path / "lost.txt"):
        await api.database.create_pending_check(source.name, str(source), "file", batch_id="b1", batch_label="Synthetic")

    await refused(api, await api.again({"batch_id": "b1"}), "lost.txt", "Upload the file again")


async def test_a_text_that_an_old_check_holds_itself_runs_again(api):
    batch = {"batch_id": "old", "batch_label": "Synthetic"} if api.mode == "batch" else {}
    for _ in range(2 if batch else 1):
        check_id = await api.database.create_pending_check("Old", "[1] Synthetic.\n[2] Synthetic.", "text", **batch)

    assert (await api.again({"check_id": check_id, **batch})).status_code == 200
    assert api.taken()["paper_source"] == "[1] Synthetic.\n[2] Synthetic."


# ---- the profile that a start without a named one used -------------------


NAMELESS = {"use_llm": True, "llm_provider": "openai", "llm_model": "synthetic-large"}


async def test_the_default_profile_of_the_first_run_is_kept(api):
    first_profile = await api.profile(**{**CLOUD, "api_key": "synthetic-key"})
    await api.database.set_default_llm_config(first_profile)
    started, first = await api.start(**NAMELESS)
    assert {check["llm_config_id"] for check in await api.checks()} == {str(first_profile)}

    second = {**CLOUD, "endpoint": "https://second.example.test/v1", "api_key": "second-key"}
    await api.database.set_default_llm_config(await api.profile(**second))

    assert (await api.again(started)).status_code == 200
    assert llm(api.taken()) == llm(first)


@pytest.mark.parametrize("mode", ["false", "true"], ids=["single-user", "multiuser"])
@pytest.mark.parametrize("start", [{}, {"llm_model": None}, {"llm_config_id": "env:openai"}, {"llm_config_id": 99}],
                         ids=["own model", "no model", "environment profile", "unknown profile"])
async def test_a_run_with_the_server_environment_is_repeated(api, monkeypatch, mode, start):
    monkeypatch.setenv("REFCHECKER_MULTIUSER", mode)
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-environment-key")
    monkeypatch.setenv("OPENAI_CHAT_ENDPOINT", "https://server.example.test/v1")
    api.user = UserInfo(id=7 if mode == "true" else 0, provider="github", name="Owner")
    started, first = await api.start(**{name: value for name, value in {**NAMELESS, **start}.items() if value})
    assert (first["api_key"], first["endpoint"]) == ("synthetic-environment-key", "https://server.example.test/v1")
    # A profile created later is not the one of this run.
    await api.profile(**{**CLOUD, "model": first["llm_model"]})

    response = await api.again(started)

    assert response.status_code == 200, response.text
    assert llm(api.taken()) == llm(first)


# ---- a key of the server and an endpoint of a user -----------------------


@pytest.fixture
def server_key(multiuser, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-environment-key")
    monkeypatch.setenv("OPENAI_CHAT_ENDPOINT", "https://server.example.test/v1")
    return multiuser


@pytest.fixture
def providers(monkeypatch):
    """The configurations that reach an LLM client."""
    from refchecker.llm import base

    built = []

    class Provider:
        def _call_llm(self, prompt):
            return "[]"

    monkeypatch.setattr(base, "create_llm_provider", lambda name, config: built.append(config) or Provider())
    return built


@pytest.mark.parametrize("route", ["start", "matching", "files", "summarize", "chat", "validate"])
async def test_a_server_key_never_goes_to_the_endpoint_of_a_user(server_key, providers, monkeypatch, route):
    from backend import article_chat

    api = server_key
    monkeypatch.setattr(article_chat, "ArticleAssistant", lambda **options: pytest.fail("client created"))
    profile = await api.profile(**CLOUD)
    named = {"llm_config_id": profile}
    path = "/api/check/batch" if api.mode == "batch" else "/api/check"
    source = {"urls": ["1706.03762"]} if api.mode == "batch" else {"source_type": "text", "source_text": "[1] Synthetic."}
    kind = "json" if api.mode == "batch" else "data"
    if route in ("summarize", "chat"):
        check_id = await api.database.create_pending_check("Old", "Synthetic text. " * 20, "text", user_id=api.user.id)
        path, kind, source = f"/api/check/{check_id}/{route}", "json", {"messages": [{"role": "user", "content": "Why?"}]}
    elif route == "validate":
        path, kind, source, named = "/api/llm-configs/validate", "json", {}, {
            name: CLOUD[name] for name in ("provider", "model", "endpoint")}
    elif route == "matching":
        named = {name: NAMELESS[name] for name in ("llm_provider", "llm_model")}
    options = {kind: {**source, **named}}
    if route == "files":
        path, options = "/api/check/batch/files", {"data": named, "files": [("files", ("one.txt", b"[1] Synthetic.", "text/plain"))]}

    response = await api.request("POST", path, **options)

    assert response.status_code == 409, response.text
    assert "openai / synthetic-large" in response.json()["detail"] and "own API key" in response.json()["detail"]
    assert api.runs == [] and providers == []


async def test_suggestions_do_not_send_a_server_key_to_the_endpoint_of_a_user(server_key, providers, monkeypatch):
    import httpx

    api = server_key
    if api.mode == "batch":
        pytest.skip("one check only")

    class Offline:
        def __init__(self, **options): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *error): return False
        async def get(self, *args, **options): return httpx.Response(200, json={})

    profile = await api.profile(**CLOUD)
    await api.database.set_default_llm_config(profile, user_id=api.user.id)
    check_id = await api.database.create_pending_check("Old", "1706.03762", "url", user_id=api.user.id)
    await api.database.replace_check_references(check_id, [{"index": 1, "title": "Synthetic item"}], user_id=api.user.id)
    monkeypatch.setattr(httpx, "AsyncClient", Offline)

    await api.main.suggest_alternative_reference(check_id, "1", current_user=api.user)
    assert providers == []

    await api.database.update_llm_config(profile, endpoint="", user_id=api.user.id)
    await api.main.suggest_alternative_reference(check_id, "1", current_user=api.user)
    assert len(providers) == 1


async def test_checking_again_never_sends_the_server_key_to_the_endpoint_of_a_user(server_key):
    api = server_key
    started, _ = await api.start(await api.profile(**CLOUD), api_key="browser-key")

    await refused(api, await api.again(started), "openai / synthetic-large", "own API key")


@pytest.mark.parametrize("endpoint", [None, "https://server.example.test/v1/"], ids=["none", "the one of the server"])
async def test_the_server_key_still_serves_the_endpoint_of_the_server(server_key, endpoint):
    api = server_key
    started, first = await api.start(await api.profile(**{**CLOUD, "endpoint": endpoint}))
    assert first["api_key"] == "synthetic-environment-key"
    assert first["endpoint"].rstrip("/") == "https://server.example.test/v1"

    assert (await api.again(started)).status_code == 200
    assert llm(api.taken()) == llm(first)


async def test_a_single_user_may_combine_the_environment_key_with_an_own_endpoint(api, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-environment-key")
    started, first = await api.start(await api.profile(**CLOUD))
    assert (first["api_key"], first["endpoint"]) == ("synthetic-environment-key", CLOUD["endpoint"])

    assert (await api.again(started)).status_code == 200
    assert llm(api.taken()) == llm(first)


# ---- "Re-check open references" -----------------------------------------


class OpenReferences:
    """One finished check of the multi-user owner with an unverified reference."""

    def __init__(self, api):
        self.api = api

    async def start(self):
        self.profile = await self.api.profile(**CLOUD)
        self.keys = {"llm_config_id": self.profile, "api_key": "browser-key",
                     **{f"{name}_api_key": f"browser-{name}" for name in SOURCES}}
        started, self.first = await self.api.start(self.profile, **{k: v for k, v in self.keys.items() if k != "llm_config_id"})
        self.path = f"/api/history/{started['check_id']}/reextract-errors"
        self.check_id = started["check_id"]
        await self.api.database.replace_check_references(self.check_id, [
            {"index": 1, "entry_number": 1, "title": "Old title", "authors": ["A. Author"], "status": "unverified",
             "errors": [], "warnings": []}], user_id=self.api.user.id)
        await self.api.database.update_check_status(self.check_id, "completed")

    async def rows(self):
        return await self.api.database.get_check_references(self.check_id, user_id=self.api.user.id)

    async def run(self, **body):
        response = await self.api.request("POST", self.path, json=body)
        await asyncio.gather(*(job["task"] for job in self.api.main.active_reference_searches.values()))
        return response, (await self.api.request("GET", self.path)).json()["operations"]


@pytest.fixture
async def open_references(multiuser, monkeypatch):
    if multiuser.mode == "batch":
        pytest.skip("one check only")
    monkeypatch.setattr(multiuser.main, "active_reference_searches", {})
    monkeypatch.setattr(multiuser.main, "_reference_search_lanes", {})
    monkeypatch.setattr(multiuser.main, "_reference_search_global_lane", asyncio.Semaphore(2))
    found = OpenReferences(multiuser)
    await found.start()
    return found


@pytest.mark.parametrize("missing, text", [
    ("profile", "no longer available"), ("key", "own API key"), ("text", "Paste the text again"), ("link", "original document"),
])
async def test_open_references_need_profile_key_and_text_before_the_job_starts(open_references, missing, text):
    api, before = open_references.api, await open_references.rows()
    if missing == "profile":
        await api.database.delete_llm_config(open_references.profile, user_id=api.user.id)
    elif missing == "text":
        Path(open_references.first["paper_source"]).unlink()
    elif missing == "link":
        async with aiosqlite.connect(api.database.db_path) as connection:
            await connection.execute("UPDATE check_history SET source_type = 'url', paper_source = 'https://paper.example.test/a.pdf'")
            await connection.commit()

    response, operations = await open_references.run(**({} if missing == "key" else open_references.keys))

    assert response.status_code == 409, response.text
    assert text in response.json()["detail"]
    assert operations == []
    assert await open_references.rows() == before


async def test_open_references_are_checked_with_the_keys_of_the_first_run(open_references, monkeypatch, caplog):
    from backend import refchecker_wrapper
    from refchecker.checkers import enhanced_hybrid_checker
    from refchecker.core.refchecker import ArxivReferenceChecker

    api, extractors, checkers = open_references.api, [], []

    async def read_again(*args, **options):
        return [{"index": 1, "entry_number": 1, "title": "New title", "authors": ["A. Author"]}], []

    class Extractor:
        _extract_references_for_reverification = staticmethod(read_again)

        def __init__(self, **options):
            extractors.append(options)

    monkeypatch.setattr(refchecker_wrapper, "ProgressRefChecker", Extractor)
    monkeypatch.setattr(enhanced_hybrid_checker, "EnhancedHybridReferenceChecker", lambda **options: checkers.append(options))
    monkeypatch.setattr(ArxivReferenceChecker, "verify_reference_standard", lambda *args, **options: ([], None, None))
    caplog.set_level("DEBUG")

    response, operations = await open_references.run(**open_references.keys)

    assert response.status_code == 202, response.text
    assert (operations[0]["status"], operations[0]["progress"]["updated"]) == ("completed", 1), operations
    assert {name: extractors[0][name] for name in LLM} == llm(open_references.first)
    assert [checkers[0][f"{name}_api_key"] for name in SOURCES] == [f"browser-{name}" for name in SOURCES]
    stored = b"".join(path.read_bytes() for path in Path(api.database.db_path).parent.glob("history.db*"))
    for key in (value for name, value in open_references.keys.items() if name.endswith("api_key")):
        assert key not in caplog.text and key not in response.text and key not in str(operations)
        assert key.encode() not in stored
