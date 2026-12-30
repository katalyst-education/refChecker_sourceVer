import asyncio
import sqlite3

from fastapi.testclient import TestClient

from backend import main
from backend.database import Database


def test_library_origin_follows_current_check_visibility(tmp_path, monkeypatch):
    database = Database(str(tmp_path / "library.db"))
    asyncio.run(database.init_db())
    with sqlite3.connect(database.db_path) as conn:
        conn.executemany(
            "INSERT INTO check_history (id, user_id, team_id, paper_title, paper_source) VALUES (?, ?, ?, ?, 'test')",
            [(11, 1, 21, "Accessible title"), (12, 3, None, "Different title")],
        )
        conn.execute("INSERT INTO team_members (team_id, user_id, role) VALUES (21, 2, 'member')")

    reference = {"title": "Shared reference", "doi": "10.1/shared", "status": "verified"}
    asyncio.run(database.upsert_verified_reference(reference, check_id=11, paper_title="Old cached title"))
    monkeypatch.setattr(main, "db", database)
    user_id = 1
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user,
                        lambda: main.UserInfo(id=user_id, provider="test"))
    client = TestClient(main.app)

    def origin(viewer):
        nonlocal user_id
        user_id = viewer
        response = client.get("/api/references/seen")
        assert response.status_code == 200
        page = response.json()
        assert page["total"] == 1
        row, = page["items"]
        assert row["title"] == "Shared reference"
        return row["last_seen_check_id"], row["last_seen_paper_title"]

    assert origin(1) == (11, "Accessible title")
    assert origin(2) == (11, "Accessible title")
    assert origin(3) == (None, None)
    assert origin(0) == (11, "Accessible title")

    asyncio.run(database.upsert_verified_reference(reference, check_id=12))
    assert origin(1) == (None, None)
    assert origin(2) == (None, None)
    assert origin(3) == (12, "Different title")
    assert origin(0) == (12, "Different title")
