"""/api/databases/download/status reports how the download process ended."""

import asyncio

import pytest

import backend.main as api_main

ADMIN = api_main.UserInfo(id=1, email="a@example.com", name="a", provider="github", is_admin=True)


class FakeProcess:
    def __init__(self, exit_code):
        self.returncode = None
        self._exit_code = exit_code
        self.finish = asyncio.Event()

    async def wait(self):
        await self.finish.wait()
        self.returncode = self._exit_code
        return self.returncode


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(api_main, "_DB_DOWNLOAD_TASKS", {})
    monkeypatch.setattr(api_main, "_DB_REFRESH_STATE", {})
    monkeypatch.setattr(api_main, "get_logs_dir", lambda: tmp_path)


def _download(tmp_path, monkeypatch, exit_code):
    """Status while the process runs, after it ended, and the automatic refresh's view of it."""
    async def drive():
        process = FakeProcess(exit_code)

        async def spawn(*args, **kwargs):
            return process

        monkeypatch.setattr(api_main.asyncio, "create_subprocess_exec", spawn)
        await api_main._start_db_download("dblp", tmp_path / "dblp.db", None)
        await asyncio.sleep(0)
        running = (await api_main.get_database_download_status(ADMIN))["tasks"]["dblp"]
        process.finish.set()
        await api_main._DB_DOWNLOAD_TASKS["dblp"].task
        await asyncio.sleep(0)
        ended = (await api_main.get_database_download_status(ADMIN))["tasks"]["dblp"]
        return running, ended, api_main._DB_REFRESH_STATE["dblp"]

    return asyncio.run(drive())


@pytest.mark.parametrize("exit_code", [1, -9])
def test_download_that_exits_with_an_error_is_reported_as_failed(tmp_path, monkeypatch, exit_code):
    running, ended, refresh = _download(tmp_path, monkeypatch, exit_code)

    assert (running["status"], running["error"], running["finished_at"]) == ("running", None, None)
    assert ended["status"] == refresh["status"] == "failed"
    assert f"exit code {exit_code}" in ended["error"]
    assert ended["finished_at"] is not None


def test_download_that_exits_cleanly_is_reported_as_success(tmp_path, monkeypatch):
    _, ended, refresh = _download(tmp_path, monkeypatch, 0)

    assert (ended["status"], ended["error"]) == ("success", None)
    assert refresh["status"] == "success"


def test_download_that_was_never_started_is_not_listed():
    assert asyncio.run(api_main.get_database_download_status(ADMIN))["tasks"] == {}
