import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.auth import UserInfo
from backend.database import Database
from refchecker.core.inline_citation_checker import audit_citation_numbering


BODY = "The baseline [1] precedes the comparison [3]. We then discuss [2] before presenting [4]."
REFS = [{"index": n, "title": f"Synthetic reference {n}"} for n in range(1, 5)]
OLD_REPORT = audit_citation_numbering(BODY, REFS)


@pytest.fixture
def api(monkeypatch, tmp_path):
    database = Database(str(tmp_path / "checks.db"))
    asyncio.run(database.init_db())
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setattr(main, "_get_configured_cache_dir", AsyncMock(return_value=str(tmp_path)))
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: UserInfo(id=1, provider="test"))
    return TestClient(main.app), database


def _check(database, path, *, status="completed", user_id=1):
    async def create():
        check_id = await database.create_pending_check("Synthetic check", str(path), "file", user_id=user_id)
        await database.update_check_results(
            check_id, "Synthetic check", len(REFS), 0, 0, 0, 0, 0, 0, 0, REFS,
            status=status, citation_order=OLD_REPORT,
        )
        return check_id, f"/api/check/{check_id}/citation-integrity"

    return asyncio.run(create())


def test_recheck_uses_cached_body_and_current_refs_and_only_updates_the_report(api, tmp_path):
    client, database = api
    check_id, path = _check(database, tmp_path / "missing.pdf")
    cache = tmp_path / "paper_text"
    cache.mkdir()
    (cache / f"{check_id}.txt").write_text(BODY, encoding="utf-8")
    edited = [*REFS, {"index": 5, "title": "New synthetic reference"}]
    assert asyncio.run(database.replace_check_references(check_id, edited, user_id=1))
    before = asyncio.run(database.get_check_by_id(check_id))

    response = client.post(path)

    assert response.status_code == 200
    expected = audit_citation_numbering(BODY, edited)
    assert expected != OLD_REPORT
    assert response.json() == expected
    assert client.get(path).json() == expected
    assert asyncio.run(database.get_check_by_id(check_id)) == {**before, "citation_order": expected}
    assert asyncio.run(database.get_check_by_id(check_id + 1)) is None


def test_history_row_carries_the_saved_report_like_the_detail(api, tmp_path):
    """The app opens a finished check from its history row without loading the detail."""
    client, database = api
    check_id, path = _check(database, tmp_path / "missing.pdf")
    unaudited = asyncio.run(database.create_pending_check("Older check", "older.pdf", "file", user_id=1))

    rows = {row["id"]: row for row in client.get("/api/history").json()}

    assert rows[check_id]["citation_order"] == OLD_REPORT
    assert rows[check_id]["citation_order"] == client.get(f"/api/history/{check_id}").json()["citation_order"]
    assert rows[unaudited]["citation_order"] is None
    assert "citation_order_json" not in rows[check_id]


def test_recheck_without_available_body_keeps_saved_report(api, tmp_path):
    client, database = api
    check_id, path = _check(database, tmp_path / "missing.pdf")

    response = client.post(path)

    assert response.status_code == 409
    assert "document text is unavailable" in response.json()["detail"]
    assert asyncio.run(database.get_check_by_id(check_id))["citation_order"] == OLD_REPORT


@pytest.mark.parametrize("status, owner, expected_status", [("in_progress", 1, 409), ("completed", 2, 404)])
def test_recheck_refuses_running_and_other_users_checks(api, monkeypatch, tmp_path, status, owner, expected_status):
    client, database = api
    check_id, path = _check(database, tmp_path / "synthetic.pdf", status=status, user_id=owner)
    extract = AsyncMock(side_effect=AssertionError("The document must not be opened"))
    monkeypatch.setattr(main, "_extract_paper_text_for_check", extract)

    response = client.post(path)

    assert response.status_code == expected_status
    if status == "in_progress":
        assert response.json()["detail"] == "Wait for the check to finish, then try again."
    extract.assert_not_awaited()
    assert asyncio.run(database.get_check_by_id(check_id))["citation_order"] == OLD_REPORT


def test_recheck_does_not_save_a_report_for_refs_edited_during_the_audit(api, monkeypatch, tmp_path):
    client, database = api
    check_id, path = _check(database, tmp_path / "synthetic.pdf")

    async def extract(*_):
        await database.replace_check_references(check_id, REFS[:-1], user_id=1)
        return BODY

    monkeypatch.setattr(main, "_extract_paper_text_for_check", extract)
    response = client.post(path)

    assert response.status_code == 409
    assert "reference list changed" in response.json()["detail"]
    assert asyncio.run(database.get_check_by_id(check_id))["citation_order"] == OLD_REPORT
