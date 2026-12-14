"""Exercise the saved bibliography over the API and a real SQLite database."""

import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.auth import UserInfo, require_user
from backend.database import Database


@pytest.fixture
def saved_check(tmp_path, monkeypatch):
    database = Database(str(tmp_path / "history.db"))
    asyncio.run(database.init_db())
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setattr(main, "get_user_id_filter", lambda user: user.id)
    monkeypatch.setitem(main.app.dependency_overrides, require_user, lambda: UserInfo(id=7, provider="test"))

    def create(size, reported):
        check_id = asyncio.run(database.create_pending_check(
            paper_title="Synthetic bibliography", paper_source="fixture.pdf", source_type="file", user_id=7,
        ))
        refs = [dict(ref_uid=f"ref-{i}", index=i + 1, title=f"Source {i}", status="verified") for i in range(size)]
        cited = refs[min(6, size - 1)]
        cited.update(entry_number=36, citation_contexts=[{"sentence": "An example [36].", "marker": "[36]"}],
                     extraction_provenance={"entry_number": 36, "source": "fixture"},
                     cited_metadata={"title": cited["title"]}, matched_database="fixture", status="warning",
                     warnings=[{"warning_type": "year"}])
        asyncio.run(database.replace_check_references(check_id, refs, user_id=7))
        # A legacy, pre-mutation row with the original reported total.
        with sqlite3.connect(database.db_path) as conn:
            conn.execute("UPDATE check_history SET total_refs = ?, status = 'completed' WHERE id = ?", (reported, check_id))
        return check_id

    return TestClient(main.app), create


@pytest.mark.parametrize("size,reported", [(196, 262), (9, 9), (7, 7), (1, 1)])
def test_remove_keeps_reported_total_and_recomputes_processed_and_stats(saved_check, size, reported):
    client, create = saved_check
    check_id = create(size, reported)
    path = f"/api/history/{check_id}"
    position = min(6, size - 1)
    assert client.delete(f"{path}/references/uid:ref-{position}").json()["total_refs"] == size - 1
    detail = client.get(path).json()
    assert detail["total_refs"] == reported
    assert detail["processed_refs"] == len(detail["results"]) == size - 1
    assert detail["warnings_count"] == 0
    assert detail["refs_verified"] == size - 1
    assert detail["removed_references"][0]["position"] == position
    assert detail["removed_references"][0]["reference"]["ref_uid"] == f"ref-{position}"
    historical = next(row for row in client.get("/api/history").json() if row["id"] == check_id)
    assert (historical["total_refs"], historical["processed_refs"], historical["warnings_count"]) == (reported, size - 1, 0)


def test_undo_restores_the_original_reference_at_its_original_position(saved_check, monkeypatch):
    client, create = saved_check
    path = f"/api/history/{create(9, 15)}"
    before = client.get(path).json()["results"]
    removal = client.delete(f"{path}/references/uid:ref-6")
    assert removal.status_code == 200
    restore = f"{path}/references/uid:ref-6/restore"
    assert client.post(f"{path}/references/uid:ref-5/restore").status_code == 404
    with monkeypatch.context() as unauthorized:
        unauthorized.setitem(main.app.dependency_overrides, require_user, lambda: UserInfo(id=8, provider="test"))
        assert client.post(restore).status_code == 404
    response = client.post(restore, json={"entry_number": 7, "title": "Forged restore", "status": "pending"})
    assert response.status_code == 200
    assert response.json()["position"] == 6
    after = client.get(path).json()
    assert after["results"] == before
    assert after["processed_refs"] == 9
    assert after["warnings_count"] == 1
    assert after["removed_references"] == []
    assert after["total_refs"] == 15
    assert client.post(restore).status_code == 404


def test_multiple_removals_and_manual_add_preserve_the_missing_count(saved_check):
    client, create = saved_check
    path = f"/api/history/{create(8, 14)}"
    for uid in ("ref-2", "ref-6"):
        assert client.delete(f"{path}/references/uid:{uid}").status_code == 200

    response = client.post(f"{path}/references", json={
        "title": "Manual work", "ref_uid": "ref-6", "entry_number": 36, "status": "verified",
        "extraction_provenance": {"entry_number": 36}, "citation_contexts": [{"sentence": "Not from the source"}],
    })
    assert response.status_code == 200
    manual = response.json()["reference"]
    assert manual["status"] == "pending"
    assert manual["ref_uid"] != "ref-6"
    assert not {"entry_number", "extraction_provenance", "citation_contexts"} & manual.keys()
    detail = client.get(path).json()
    assert detail["total_refs"] - len(detail["results"]) - len(detail["removed_references"]) == 6
    assert (detail["total_refs"], detail["processed_refs"]) == (15, 6)
    for uid in ("ref-6", "ref-2"):
        assert client.post(f"{path}/references/uid:{uid}/restore").status_code == 200
    detail = client.get(path).json()
    assert [row["ref_uid"] for row in detail["results"]] == [f"ref-{i}" for i in range(8)] + [manual["ref_uid"]]
    assert (detail["total_refs"], detail["processed_refs"]) == (15, 8)


def test_stale_list_edit_cannot_reinsert_a_removed_reference(saved_check):
    client, create = saved_check
    check_id = create(7, 7)
    path = f"/api/history/{check_id}"
    stale = client.get(path).json()["results"]
    assert client.delete(f"{path}/references/uid:ref-6").status_code == 200
    assert not asyncio.run(main.db.replace_check_references(
        check_id, stale, user_id=7, expected_uids=[ref["ref_uid"] for ref in stale],
    ))
    assert len(client.get(path).json()["results"]) == 6
    assert client.post(f"{path}/references/uid:ref-6/restore").status_code == 200
    assert client.get(path).json()["results"] == stale
