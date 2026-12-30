"""The version names the running commit, so that a deployment can be told apart from outside."""
from fastapi.testclient import TestClient

from backend import main


def test_the_version_names_the_commit(monkeypatch):
    monkeypatch.setenv("REFCHECKER_GIT_SHA", "abc123")
    answer = TestClient(main.app).get("/api/version").json()
    assert answer == {"version": main.__version__, "commit": "abc123"}
