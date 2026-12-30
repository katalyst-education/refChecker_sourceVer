"""A saved check runs again with the settings of its first run ("Check again", one check or a batch).

Real endpoints and real SQLite; only the scan itself is replaced.
"""

import asyncio
import inspect
import sys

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


# ---- "Re-check open references" -----------------------------------------


async def test_reading_open_references_again_needs_the_profile_too(multiuser, monkeypatch):
    api = multiuser
    if api.mode == "batch":
        pytest.skip("one check only")
    from backend import refchecker_wrapper

    built = []
    monkeypatch.setattr(refchecker_wrapper, "ProgressRefChecker", lambda **options: built.append(options))
    profile = await api.profile(**CLOUD)
    check = {"llm_provider": "openai", "llm_model": "synthetic-large"}

    with pytest.raises(api.main.HTTPException, match="API key"):
        await api.main._create_document_reextractor(1, check, api.user.id)
    assert built == []
    await api.main._create_document_reextractor(1, check, api.user.id, llm_config_id=profile, api_key="browser-key")
    assert (built[0]["api_key"], built[0]["endpoint"], built[0]["use_llm"]) == ("browser-key", CLOUD["endpoint"], True)


async def test_the_browser_key_reaches_the_job_that_reads_open_references_again(multiuser, monkeypatch):
    api = multiuser
    if api.mode == "batch":
        pytest.skip("one check only")
    jobs = []

    async def job(**options):
        jobs.append(options)

    monkeypatch.setattr(api.main, "active_reference_searches", {})
    monkeypatch.setattr(api.main, "_run_reference_reextraction_job", job)
    started, _ = await api.start(await api.profile(**CLOUD), api_key="browser-key")
    await api.database.update_check_status(started["check_id"], "completed")

    response = await api.request("POST", f"/api/history/{started['check_id']}/reextract-errors",
                                 json={"llm_config_id": 1, "api_key": "browser-key"})

    assert response.status_code == 202, response.text
    await asyncio.sleep(0)
    assert (jobs[0]["llm_config_id"], jobs[0]["api_key"]) == (1, "browser-key")
    assert "browser-key" not in response.text
