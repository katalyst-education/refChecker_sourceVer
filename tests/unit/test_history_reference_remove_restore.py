"""Exercise the saved bibliography over the API and a real SQLite database."""

import asyncio
import sqlite3

import aiosqlite
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.database import Database


@pytest.fixture
def saved_check(tmp_path, monkeypatch):
    database = Database(str(tmp_path / "history.db"))
    asyncio.run(database.init_db())
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setattr(main, "get_user_id_filter", lambda user: user.id)
    # Other API tests reload auth and main. Override the callable bound to this app,
    # not a copy imported at collection time.
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: main.UserInfo(id=7, provider="test"))

    def create(size, reported, *, status="completed"):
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
            conn.execute("UPDATE check_history SET total_refs = ?, status = ? WHERE id = ?", (reported, status, check_id))
        return check_id

    return TestClient(main.app), create


@pytest.mark.parametrize("size,reported", [(196, 262), (9, 9), (7, 7), (1, 1)])
def test_remove_keeps_reported_total_and_recomputes_processed_and_stats(saved_check, size, reported):
    client, create = saved_check
    check_id = create(size, reported)
    path = f"/api/history/{check_id}"
    position = min(6, size - 1)
    removal = client.delete(f"{path}/references/uid:ref-{position}")
    assert removal.status_code == 200, removal.text
    assert removal.json()["total_refs"] == size - 1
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
        unauthorized.setitem(main.app.dependency_overrides, main.require_user, lambda: main.UserInfo(id=8, provider="test"))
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


def _finish_scan(check_id, results):
    return asyncio.run(main.db.update_check_results(
        check_id, None, len(results), 0, 0, 0, 0, 0, 0, 0, results,
    ))


def test_active_removal_cannot_conflict_with_the_final_scan_write(saved_check):
    client, create = saved_check
    check_id = create(2, 2, status="in_progress")
    path = f"/api/history/{check_id}"
    original = asyncio.run(main.db.get_check_references(check_id, user_id=7))
    removal = client.delete(f"{path}/references/uid:ref-1")
    assert _finish_scan(check_id, original)
    detail = client.get(path).json()
    assert (removal.status_code, detail["results"], detail["removed_references"]) == (409, original, [])
    assert client.delete(f"{path}/references/uid:ref-1").status_code == 200
    assert client.post(f"{path}/references/uid:ref-1/restore").status_code == 200


@pytest.mark.parametrize("status", ["in_progress", "checking", "pending", "queued", "processing", "started"])
def test_active_statuses_block_both_remove_and_restore(saved_check, status):
    client, create = saved_check
    check_id = create(2, 2)
    path = f"/api/history/{check_id}/references"
    assert client.delete(f"{path}/uid:ref-1").status_code == 200
    with sqlite3.connect(main.db.db_path) as conn:
        conn.execute("UPDATE check_history SET status = ? WHERE id = ?", (status, check_id))
    assert client.delete(f"{path}/uid:ref-0").status_code == 409
    assert client.post(f"{path}/uid:ref-1/restore").status_code == 409


@pytest.mark.parametrize("operation", ["remove", "add"])
def test_edits_check_status_after_acquiring_the_sqlite_write_lock(saved_check, monkeypatch, operation):
    _, create = saved_check
    check_id = create(2, 2)

    async def race():
        database = main.db
        original = await database.get_check_references(check_id, user_id=7)
        loop = asyncio.get_running_loop()
        lock_requested = asyncio.Event()
        read_for_edit = main.db._read_bibliography_for_edit

        async def traced_read(connection, *args):
            def trace(statement):
                if statement == "BEGIN IMMEDIATE":
                    loop.call_soon_threadsafe(lock_requested.set)

            await connection.set_trace_callback(trace)
            return await read_for_edit(connection, *args)

        monkeypatch.setattr(main.db, "_read_bibliography_for_edit", traced_read)
        async with aiosqlite.connect(main.db.db_path) as writer:
            await writer.execute("BEGIN IMMEDIATE")
            await writer.execute("UPDATE check_history SET status = 'in_progress' WHERE id = ?", (check_id,))
            if operation == "remove":
                edit = database.remove_check_reference(check_id, 7, lambda _refs: 1)
            else:
                edit = database.insert_check_reference(
                    check_id, {"title": "New reference"}, user_id=7,
                    expected_uids=[ref["ref_uid"] for ref in original],
                )
            waiter = asyncio.create_task(edit)
            await asyncio.wait_for(lock_requested.wait(), timeout=2)
            await writer.commit()
        with pytest.raises(ValueError, match="Wait for the check to finish"):
            await waiter
        assert await database.get_check_references(check_id, user_id=7) == original

    asyncio.run(race())


@pytest.mark.parametrize("status", ["completed", "cancelled", "error"])
def test_terminal_checks_allow_undo_and_ignore_late_scan_writes(saved_check, status):
    client, create = saved_check
    check_id = create(2, 2, status=status)
    path = f"/api/history/{check_id}"
    original = client.get(path).json()["results"]
    assert client.delete(f"{path}/references/uid:ref-1").status_code == 200
    assert not asyncio.run(main.db.update_check_progress(check_id, 2, 0, 0, 0, 0, results=original))
    assert not _finish_scan(check_id, original)
    assert client.get(path).json()["results"] == original[:1]
    assert client.post(f"{path}/references/uid:ref-1/restore").status_code == 200
    assert client.get(path).json()["results"] == original


@pytest.mark.parametrize("insert_at", [None, 0, 1])
def test_manual_add_never_reuses_an_index_reserved_for_undo(saved_check, insert_at):
    client, create = saved_check
    check_id = create(2, 2)
    path = f"/api/history/{check_id}"
    original = client.get(path).json()["results"][1]
    assert client.delete(f"{path}/references/uid:ref-1").status_code == 200
    payload = {"title": "Manual work"}
    if insert_at is not None:
        payload["insert_at_index"] = insert_at
    added = client.post(f"{path}/references", json=payload).json()
    assert added["inserted_index"] != original["index"]
    assert client.post(f"{path}/references/uid:ref-1/restore").json()["reference"] == original
    rows = client.get(path).json()["results"]
    assert sorted(row["index"] for row in rows) == [1, 2, 3]
    assert next(row for row in rows if row["ref_uid"] == original["ref_uid"]) == original
    if insert_at is None:
        assert [row["index"] for row in rows] == [1, 2, 3]


def test_restore_after_its_list_was_deleted_returns_the_reference_to_unverified(saved_check):
    client, create = saved_check
    path = f"/api/history/{create(3, 3)}"
    list_id = client.post(f"{path}/reference-lists", json={"name": "Ask the author"}).json()["list"]["id"]
    assert client.patch(f"{path}/references/uid:ref-1/review-list", json={"destination": list_id}).status_code == 200
    assert client.delete(f"{path}/references/uid:ref-1").status_code == 200
    assert client.delete(f"{path}/reference-lists/{list_id}").status_code == 200

    restored = client.post(f"{path}/references/uid:ref-1/restore")

    assert restored.status_code == 200, restored.text
    # Same outcome as for rows that were still active when the list was deleted.
    assert "review_list" not in restored.json()["reference"]
    assert restored.json()["reference"]["status"] == "unverified"
    detail = client.get(path).json()
    assert detail["results"][1] == restored.json()["reference"]
    assert (detail["processed_refs"], detail["unverified_count"]) == (3, 1)
    assert detail["refs_verified"] + detail["refs_with_warnings_only"] == 2
    # The restored row can be edited again, e.g. by the user's verdict.
    verdict = client.post(f"{path}/references/uid:ref-1/warning-decision", json={"decision": "kept_verified"})
    assert verdict.status_code == 200, verdict.text
    assert client.get(path).json()["unverified_count"] == 0


def test_filing_a_reference_waits_until_the_running_check_has_finished(saved_check):
    """The scan rewrites the whole list on its next write, so the move would be lost."""
    client, create = saved_check
    check_id = create(3, 3, status="in_progress")
    database = main.db

    def stored():
        return asyncio.run(database.get_check_references(check_id, user_id=7))

    def move():
        return client.patch(
            f"/api/history/{check_id}/references/uid:ref-1/review-list", json={"destination": "further_checks"},
        )

    scanned = stored()
    running = move()
    assert running.status_code == 409, running.text
    assert running.json()["detail"] == "Wait for the check to finish, then try again."
    assert stored() == scanned
    # The scan's own progress and completion writes are not affected.
    assert asyncio.run(database.update_check_progress(check_id, 3, 0, 1, 0, 0, refs_verified=2, results=scanned))
    assert asyncio.run(database.update_check_results(check_id, None, 3, 0, 1, 0, 0, 0, 1, 2, scanned))
    assert stored() == scanned

    assert move().status_code == 200
    assert stored()[1]["review_list"] == "further_checks"


def test_add_waits_for_scan_completion(saved_check):
    client, create = saved_check
    check_id = create(2, 2, status="in_progress")
    path = f"/api/history/{check_id}/references"
    before = asyncio.run(main.db.get_check_references(check_id, user_id=7))

    response = client.post(path, json={"title": "New reference"})
    assert response.status_code == 409, response.text
    assert asyncio.run(main.db.get_check_references(check_id, user_id=7)) == before
    assert _finish_scan(check_id, before)
    assert client.post(path, json={"title": "New reference"}).status_code == 200


def test_only_list_deletion_that_rewrites_rows_waits_for_scan(saved_check):
    client, create = saved_check
    check_id = create(2, 2)
    path = f"/api/history/{check_id}"
    occupied = client.post(f"{path}/reference-lists", json={"name": "Occupied"}).json()["list"]["id"]
    empty = client.post(f"{path}/reference-lists", json={"name": "Empty"}).json()["list"]["id"]
    assert client.patch(f"{path}/references/uid:ref-1/review-list", json={"destination": occupied}).status_code == 200
    with sqlite3.connect(main.db.db_path) as conn:
        conn.execute("UPDATE check_history SET status = 'in_progress' WHERE id = ?", (check_id,))

    before = asyncio.run(main.db.get_check_references(check_id, user_id=7))
    assert client.delete(f"{path}/reference-lists/{empty}").status_code == 200
    assert client.delete(f"{path}/reference-lists/{occupied}").status_code == 409
    assert asyncio.run(main.db.get_check_references(check_id, user_id=7)) == before
    assert _finish_scan(check_id, before)
    assert client.delete(f"{path}/reference-lists/{occupied}").status_code == 200
