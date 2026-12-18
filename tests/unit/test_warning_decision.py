"""User decisions for speculative reference-match warnings."""

import pytest

from backend.reference_status import classify_verification_result
from backend.database import _sanitize_loaded_reference_results


def test_candidate_warning_keeps_confirmation_metadata_during_classification():
    status, issues = classify_verification_result(
        {"title": "Original"},
        {"title": "Candidate"},
        [{
            "warning_type": "possible_alternative",
            "warning_details": "Possibly this work was meant.",
            "requires_user_confirmation": True,
            "match_provenance": "author_fallback",
            "ref_title_correct": "Candidate",
        }],
        None,
    )

    assert status == "warning"
    assert issues[0]["requires_user_confirmation"] is True
    assert issues[0]["match_provenance"] == "author_fallback"


@pytest.fixture
def warning_client(monkeypatch):
    from fastapi.testclient import TestClient
    from backend import main as backend_main
    from backend.auth import UserInfo, require_user

    backend_main.app.dependency_overrides[require_user] = (
        lambda: UserInfo(id=1, provider="test")
    )
    existing = [{
        "id": "candidate-1",
        "index": 1,
        "title": "Guidelines for performing Systematic Literature Reviews",
        "status": "warning",
        "errors": [],
        "warnings": [{
            "error_type": "possible_alternative",
            "error_details": "Title and authors could not be found.",
            "requires_user_confirmation": True,
        }],
        "corrected_reference": {"title": "A different candidate"},
    }]
    captured = {}

    async def get_refs(check_id, user_id=None):
        return [dict(ref, warnings=[dict(w) for w in ref["warnings"]]) for ref in existing]

    async def replace_ref(check_id, expected, updated, user_id=None, **_):
        assert expected == (await get_refs(check_id))[0]
        captured["refs"] = [updated]
        return "saved"

    monkeypatch.setattr(backend_main.db, "get_check_references", get_refs)
    monkeypatch.setattr(backend_main.db, "replace_check_reference_if_unchanged", replace_ref)

    client = TestClient(backend_main.app)
    try:
        yield client, captured
    finally:
        backend_main.app.dependency_overrides.clear()


def test_dismiss_moves_confirmation_warning_to_audit_list(warning_client):
    client, captured = warning_client
    response = client.post(
        "/api/history/42/references/candidate-1/warning-decision",
        json={"warning_type": "possible_alternative", "decision": "dismissed"},
    )

    assert response.status_code == 200
    reference = response.json()["reference"]
    assert reference["status"] == "unverified"
    assert reference["warnings"] == []
    assert reference["dismissed_warnings"][0]["user_decision"] == "dismissed"
    assert reference["match_decision"] == "kept_cited"
    assert reference["corrected_reference"] is None
    assert reference["dismissed_corrected_reference"]["title"] == "A different candidate"
    assert captured["refs"][0]["dismissed_warnings"]


def test_only_confirmation_warnings_can_be_dismissed(warning_client):
    client, _ = warning_client
    response = client.post(
        "/api/history/42/references/candidate-1/warning-decision",
        json={"warning_type": "year", "decision": "dismissed"},
    )

    assert response.status_code == 404


def test_old_dismissal_is_loaded_as_kept_cited_without_active_candidate():
    loaded = _sanitize_loaded_reference_results([{
        "title": "Original",
        "status": "unverified",
        "corrected_reference": {"title": "Rejected candidate"},
        "dismissed_warnings": [{
            "error_type": "possible_alternative",
            "user_decision": "dismissed",
        }],
    }])[0]

    assert loaded["match_decision"] == "kept_cited"
    assert loaded["corrected_reference"] is None
    assert loaded["dismissed_corrected_reference"]["title"] == "Rejected candidate"


# ---- concurrent decisions (real SQLite) --------------------------------------

def _candidate_ref():
    return {
        "ref_uid": "a", "id": 1, "index": 1, "title": "Cited work", "status": "warning", "errors": [],
        "warnings": [{
            "error_type": "possible_alternative", "error_details": "Possibly another work.",
            "requires_user_confirmation": True,
        }],
        "corrected_reference": {"title": "A different candidate"},
    }


def _other_ref():
    return {
        "ref_uid": "b", "id": 2, "index": 2, "title": "Other work", "status": "error",
        "errors": [{"error_type": "year", "error_details": "Year mismatch"}], "warnings": [],
    }


@pytest.fixture
def stored_check(tmp_path, monkeypatch):
    import asyncio
    from fastapi.testclient import TestClient
    from backend import main
    from backend.database import Database

    database = Database(str(tmp_path / "history.db"))
    asyncio.run(database.init_db())
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setattr(main, "get_user_id_filter", lambda user: user.id)
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: main.UserInfo(id=7, provider="test"))
    check_id = asyncio.run(database.create_pending_check(
        paper_title="Decisions", paper_source="fixture.pdf", source_type="file", user_id=7,
    ))
    asyncio.run(database.replace_check_references(check_id, [_candidate_ref(), _other_ref()], user_id=7))
    asyncio.run(database.update_check_status(check_id, "completed"))

    def after_dismiss_has_read(concurrent_edit):
        """Run another request's write between the dismissal's read and its write."""
        read = database.get_check_references

        async def read_then_edit(*args, **kwargs):
            refs = await read(*args, **kwargs)
            monkeypatch.setattr(database, "get_check_references", read)
            await concurrent_edit(await read(check_id, user_id=7))
            return refs

        monkeypatch.setattr(database, "get_check_references", read_then_edit)

    def stored():
        return asyncio.run(database.get_check_references(check_id, user_id=7))

    return TestClient(main.app), database, check_id, after_dismiss_has_read, stored


def _dismiss(client, check_id):
    return client.post(
        f"/api/history/{check_id}/references/uid:a/warning-decision",
        json={"warning_type": "possible_alternative", "decision": "dismissed"},
    )


def test_dismiss_keeps_a_verdict_saved_meanwhile_on_another_reference(stored_check):
    from backend.user_verdict import apply_user_verdict

    client, database, check_id, after_dismiss_has_read, stored = stored_check

    async def save_verdict_on_other_reference(refs):
        assert await database.replace_check_reference_if_unchanged(
            check_id, refs[1], apply_user_verdict(refs[1], "verified"), user_id=7,
        ) == "saved"

    after_dismiss_has_read(save_verdict_on_other_reference)
    response = _dismiss(client, check_id)

    assert response.status_code == 200, response.text
    dismissed, judged = stored()
    assert dismissed["status"] == "unverified"
    assert dismissed["dismissed_warnings"][0]["user_decision"] == "dismissed"
    assert judged["status"] == "verified"
    assert judged["user_verdict"]["status"] == "verified"


def test_dismiss_conflicts_when_the_same_reference_changed_meanwhile(stored_check):
    client, database, check_id, after_dismiss_has_read, stored = stored_check

    async def edit_same_reference(refs):
        assert await database.replace_check_reference_if_unchanged(
            check_id, refs[0], {**refs[0], "year": 2025}, user_id=7,
        ) == "saved"

    after_dismiss_has_read(edit_same_reference)
    response = _dismiss(client, check_id)

    assert response.status_code == 409, response.text
    changed = stored()[0]
    assert changed["year"] == 2025
    assert changed["warnings"] and not changed.get("dismissed_warnings")


def test_dismiss_waits_until_the_running_check_has_finished(stored_check):
    import asyncio
    import sqlite3

    client, database, check_id, _, stored = stored_check
    with sqlite3.connect(database.db_path) as conn:
        conn.execute("UPDATE check_history SET status = 'in_progress' WHERE id = ?", (check_id,))
    scanned = stored()

    response = _dismiss(client, check_id)

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Wait for the check to finish, then try again."
    assert stored() == scanned
    # No caller has to ask for this: the single-row write itself refuses a running check.
    assert asyncio.run(database.replace_check_reference_if_unchanged(
        check_id, scanned[1], {**scanned[1], "year": 2025}, user_id=7,
    )) == "check_running"
    # The scan's own writes still land; afterwards the decision is accepted.
    assert asyncio.run(database.update_check_progress(check_id, 2, 1, 1, 0, 0, results=scanned))
    assert asyncio.run(database.update_check_results(check_id, None, 2, 1, 1, 0, 0, 1, 1, 0, scanned))
    assert stored() == scanned
    assert _dismiss(client, check_id).status_code == 200
    assert stored()[0]["dismissed_warnings"][0]["user_decision"] == "dismissed"
