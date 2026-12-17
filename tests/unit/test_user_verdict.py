"""Keep original → the user's own verdict (verified / unverified) on a reference."""

import copy

import pytest

from backend.database import _compute_reference_buckets_from_results
from backend.export import serialize_check_to_markdown, _model
from backend.reference_result import merge_fresh_verification
from backend.user_verdict import apply_user_verdict, revert_user_verdict, user_verdict_label


def _error_ref(**extra):
    return {
        "ref_uid": "r1", "id": 1, "index": 1, "title": "Cited paper",
        "status": "error",
        "errors": [{"error_type": "year", "error_details": "Year mismatch", "cited_value": "2019", "actual_value": "2020"}],
        "warnings": [{"error_type": "venue", "error_details": "Venue differs", "is_warning": True}],
        "suggestions": [],
        "corrected_reference": {"title": "Cited paper", "year": 2020},
        **extra,
    }


def _unverified_ref():
    return {
        "ref_uid": "r2", "id": 2, "index": 2, "title": "Unknown paper", "status": "unverified",
        "errors": [{"error_type": "unverified", "error_details": "Not found"}], "warnings": [],
    }


def _verified_ref():
    return {"ref_uid": "r3", "id": 3, "index": 3, "title": "Fine paper", "status": "verified", "errors": [], "warnings": []}


# ---- pure model ----------------------------------------------------------

def test_verified_verdict_moves_the_finding_into_an_audit_snapshot():
    original = _error_ref()
    updated = apply_user_verdict(original, "verified")

    assert updated["status"] == "verified"
    assert updated["errors"] == [] and updated["warnings"] == [] and updated["suggestions"] == []
    assert updated["corrected_reference"] is None
    verdict = updated["user_verdict"]
    assert verdict["status"] == "verified"
    assert verdict["decided_at"]
    assert verdict["original"]["status"] == "error"
    assert verdict["original"]["errors"] == original["errors"]
    assert verdict["original"]["corrected_reference"] == original["corrected_reference"]
    assert original["status"] == "error", "the stored row must not be mutated in place"
    assert user_verdict_label(updated) == "Verified by you"


def test_unverified_verdict_keeps_the_reference_open():
    updated = apply_user_verdict(_error_ref(), "unverified")

    assert updated["status"] == "unverified"
    assert updated["errors"] == [] and updated["warnings"] == []
    assert user_verdict_label(updated) == "Marked unverified by you"


def test_revert_restores_the_checker_finding_exactly():
    original = _error_ref()
    assert revert_user_verdict(apply_user_verdict(original, "verified")) == original
    unverified = _unverified_ref()
    assert revert_user_verdict(apply_user_verdict(unverified, "unverified")) == unverified


def test_changing_the_verdict_keeps_the_first_checker_finding():
    original = _error_ref()
    twice = apply_user_verdict(apply_user_verdict(original, "verified"), "unverified")

    assert twice["user_verdict"]["status"] == "unverified"
    assert revert_user_verdict(twice) == original


def test_revert_without_verdict_and_unknown_verdict_are_rejected():
    with pytest.raises(LookupError):
        revert_user_verdict(_error_ref())
    with pytest.raises(ValueError):
        apply_user_verdict(_error_ref(), "maybe")


def test_fresh_verification_supersedes_the_verdict():
    judged = apply_user_verdict(_error_ref(), "unverified")
    merged = merge_fresh_verification(judged, {"status": "verified", "errors": [], "warnings": []})

    assert "user_verdict" not in merged
    assert merged["status"] == "verified"


def test_legacy_rows_have_no_verdict_label():
    assert user_verdict_label(_error_ref()) is None


# ---- counters ------------------------------------------------------------

def test_counters_follow_the_user_verdict():
    refs = [apply_user_verdict(_error_ref(), "verified"), apply_user_verdict(_unverified_ref(), "unverified"), _verified_ref()]
    buckets = _compute_reference_buckets_from_results(refs, is_complete=True)

    assert buckets["refs_with_errors"] == 0
    assert buckets["refs_with_warnings_only"] == 0
    assert buckets["errors_count"] == 0
    assert buckets["refs_verified"] == 2
    assert buckets["unverified_count"] == 1


def test_counters_for_legacy_checks_are_unchanged():
    refs = [_error_ref(), _unverified_ref(), _verified_ref()]
    before = copy.deepcopy(refs)
    buckets = _compute_reference_buckets_from_results(refs, is_complete=True)

    assert refs == before
    assert buckets["refs_with_errors"] == 1
    assert buckets["errors_count"] == 1
    assert buckets["unverified_count"] == 1
    assert buckets["refs_verified"] == 1


# ---- re-check open references -----------------------------------------------

def test_recheck_open_references_skips_rows_the_user_verified():
    from backend.main import _open_reference_positions

    refs = [
        apply_user_verdict(_error_ref(), "verified"),
        apply_user_verdict(_unverified_ref(), "unverified"),
        _error_ref(ref_uid="r4"),
        _verified_ref(),
        {**_unverified_ref(), "ref_uid": "r5", "review_list": "could_not_find"},
    ]
    assert _open_reference_positions(refs) == [1, 2]


# ---- exports ---------------------------------------------------------------

def test_export_marks_the_user_decision_and_the_checker_result():
    check = {"results": [apply_user_verdict(_error_ref(), "verified"), apply_user_verdict(_unverified_ref(), "unverified")]}
    rows = _model(check, corrections=False)["rows"]

    assert [row["status"] for row in rows] == ["verified", "unverified"]
    assert rows[0]["decision"] == "Verified by you (checker result: error)"
    assert rows[1]["decision"] == "Marked unverified by you (checker result: unverified)"
    markdown = serialize_check_to_markdown(check)
    assert "Verified by you (checker result: error)" in markdown
    assert "Marked unverified by you (checker result: unverified)" in markdown


def test_export_of_legacy_checks_has_no_decision():
    check = {"results": [_error_ref(), _unverified_ref()]}
    rows = _model(check, corrections=False)["rows"]

    assert [row["decision"] for row in rows] == [None, None]
    assert "by you" not in serialize_check_to_markdown(check)


@pytest.mark.parametrize("fmt", ["html", "md", "docx", "pdf"])
def test_each_report_format_labels_the_verdict(fmt, monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile
    from backend import export

    # Check PDF's renderer input as well, even without the optional PDF engine.
    if fmt == "pdf":
        monkeypatch.setattr(export, "_render_pdf_from_html", lambda source: source)
    source, _, _ = export.render_export({"results": [apply_user_verdict(_error_ref(), "verified")]}, fmt)
    if fmt == "docx":
        with ZipFile(BytesIO(source)) as archive:
            source = archive.read("word/document.xml").decode()
    assert "Verified by you (checker result: error)" in source


# ---- endpoint ----------------------------------------------------------------

@pytest.fixture
def verdict_client(monkeypatch):
    from fastapi.testclient import TestClient
    from backend import main as backend_main
    from backend.auth import UserInfo, require_user

    backend_main.app.dependency_overrides[require_user] = lambda: UserInfo(id=7, provider="test")
    state = {"refs": [_error_ref(), _verified_ref()], "user_ids": [], "saved": 0}

    async def get_refs(check_id, user_id=None):
        state["user_ids"].append(user_id)
        if check_id != 42:
            return None
        return copy.deepcopy(state["refs"])

    async def replace_ref(check_id, expected, updated, user_id=None, *, require_finished_check):
        assert require_finished_check is True
        assert user_id == state["user_ids"][-1]
        state["refs"][state["refs"].index(expected)] = copy.deepcopy(updated)
        state["saved"] += 1
        return "saved"

    monkeypatch.setattr(backend_main.db, "get_check_references", get_refs)
    monkeypatch.setattr(backend_main.db, "replace_check_reference_if_unchanged", replace_ref)
    client = TestClient(backend_main.app)
    try:
        yield client, state, backend_main
    finally:
        backend_main.app.dependency_overrides.clear()


URL = "/api/history/{}/references/{}/warning-decision"


def test_endpoint_persists_and_undoes_the_verdict(verdict_client):
    client, state, _ = verdict_client
    response = client.post(URL.format(42, "uid:r1"), json={"decision": "kept_verified", "expected_title": "Cited paper"})

    assert response.status_code == 200, response.text
    assert response.json()["reference"]["status"] == "verified"
    assert state["refs"][0]["user_verdict"]["status"] == "verified"
    assert state["refs"][1] == _verified_ref()

    response = client.post(URL.format(42, "uid:r1"), json={"decision": "undo_kept"})
    assert response.status_code == 200, response.text
    assert state["refs"][0] == _error_ref()
    assert response.json()["reference"] == _error_ref()


def test_endpoint_marks_unverified(verdict_client):
    client, state, _ = verdict_client
    response = client.post(URL.format(42, "uid:r1"), json={"decision": "kept_unverified"})

    assert response.status_code == 200
    assert state["refs"][0]["status"] == "unverified"


def test_endpoint_does_not_overwrite_a_concurrently_edited_reference(verdict_client, monkeypatch):
    client, state, backend_main = verdict_client
    original_get = backend_main.db.get_check_references

    async def get_then_edit(*args, **kwargs):
        refs = await original_get(*args, **kwargs)
        state["refs"][0]["year"] = 2025  # same UID, newer content
        return refs

    async def compare_and_swap(check_id, expected, updated, user_id=None, **_):
        assert expected != state["refs"][0]
        return "changed"

    monkeypatch.setattr(backend_main.db, "get_check_references", get_then_edit)
    monkeypatch.setattr(backend_main.db, "replace_check_reference_if_unchanged", compare_and_swap)
    response = client.post(URL.format(42, "uid:r1"), json={"decision": "kept_verified"})

    assert response.status_code == 409
    assert state["refs"][0] == _error_ref(year=2025)


def test_endpoint_undo_without_verdict_conflicts(verdict_client):
    client, state, _ = verdict_client
    response = client.post(URL.format(42, "uid:r1"), json={"decision": "undo_kept"})

    assert response.status_code == 409
    assert state["saved"] == 0


def test_endpoint_cannot_record_a_verdict_before_the_checker_result(verdict_client):
    client, state, _ = verdict_client
    state["refs"][0]["status"] = "pending"
    response = client.post(URL.format(42, "uid:r1"), json={"decision": "kept_verified"})

    assert response.status_code == 409
    assert state["saved"] == 0


def test_endpoint_is_scoped_to_the_owner_like_other_decisions(verdict_client):
    client, state, backend_main = verdict_client
    from backend.auth import UserInfo

    response = client.post(URL.format(99, "uid:r1"), json={"decision": "kept_verified"})
    assert response.status_code == 404
    assert state["user_ids"][-1] == backend_main.get_user_id_filter(UserInfo(id=7, provider="test"))
    response = client.post(URL.format(42, "uid:missing"), json={"decision": "kept_verified"})
    assert response.status_code == 404
    assert state["saved"] == 0


def test_endpoint_rejects_unknown_decisions_and_requires_a_warning_type_for_dismissal(verdict_client):
    client, state, _ = verdict_client
    assert client.post(URL.format(42, "uid:r1"), json={"decision": "kept_maybe"}).status_code == 400
    assert client.post(URL.format(42, "uid:r1"), json={"decision": "dismissed"}).status_code == 400
    assert state["saved"] == 0


# ---- persistence across reload (real SQLite) --------------------------------

def test_verdict_survives_reload_and_updates_history_counters(tmp_path, monkeypatch):
    import asyncio
    import sqlite3
    from fastapi.testclient import TestClient
    from backend import main
    from backend.database import Database

    database = Database(str(tmp_path / "history.db"))
    asyncio.run(database.init_db())
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setattr(main, "get_user_id_filter", lambda user: user.id)
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: main.UserInfo(id=7, provider="test"))
    check_id = asyncio.run(database.create_pending_check(
        paper_title="Verdict", paper_source="fixture.pdf", source_type="file", user_id=7,
    ))
    asyncio.run(database.replace_check_references(check_id, [_error_ref(), _verified_ref()], user_id=7))
    asyncio.run(database.update_check_status(check_id, "completed"))
    client = TestClient(main.app)

    def counters():
        with sqlite3.connect(database.db_path) as conn:
            return conn.execute(
                "SELECT refs_with_errors, refs_verified, unverified_count FROM check_history WHERE id = ?", (check_id,),
            ).fetchone()

    assert counters() == (1, 1, 0)
    foreign_check = asyncio.run(database.create_pending_check(
        paper_title="Other owner", paper_source="fixture.pdf", source_type="file", user_id=8,
    ))
    asyncio.run(database.replace_check_references(foreign_check, [_error_ref()], user_id=8))
    assert client.post(URL.format(foreign_check, "uid:r1"), json={"decision": "kept_verified"}).status_code == 404
    assert asyncio.run(database.get_check_references(foreign_check, user_id=8)) == [_error_ref()]

    assert client.post(URL.format(check_id, "uid:r1"), json={"decision": "kept_verified"}).status_code == 200
    reloaded = asyncio.run(database.get_check_references(check_id, user_id=7))
    assert reloaded[0]["status"] == "verified"
    assert reloaded[0]["user_verdict"]["original"]["status"] == "error"
    assert counters() == (0, 2, 0)
    assert main._open_reference_positions(reloaded) == []

    assert client.post(URL.format(check_id, "uid:r1"), json={"decision": "kept_unverified"}).status_code == 200
    assert counters() == (0, 1, 1)
    assert main._open_reference_positions(asyncio.run(database.get_check_references(check_id, user_id=7))) == [0]

    assert client.post(URL.format(check_id, "uid:r1"), json={"decision": "undo_kept"}).status_code == 200
    reloaded = asyncio.run(database.get_check_references(check_id, user_id=7))
    assert "user_verdict" not in reloaded[0]
    assert reloaded[0]["status"] == "error"
    assert counters() == (1, 1, 0)


def test_verdict_waits_until_the_running_check_has_finished(tmp_path, monkeypatch):
    """A verdict saved mid-run would be lost to the checker's next whole-list write."""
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
        paper_title="Running", paper_source="fixture.pdf", source_type="file", user_id=7,
    ))
    # The first reference already has its checker result; the check itself is still running.
    assert asyncio.run(database.update_check_progress(check_id, 2, 1, 0, 0, 0, refs_with_errors=1, results=[_error_ref()]))
    client = TestClient(main.app)

    response = client.post(URL.format(check_id, "uid:r1"), json={"decision": "kept_verified"})
    assert response.status_code == 409, response.text
    assert "finish" in response.json()["detail"]
    assert asyncio.run(database.get_check_references(check_id, user_id=7)) == [_error_ref()]

    # The checker's own writes still land, and afterwards the verdict is accepted and kept.
    assert asyncio.run(database.update_check_results(
        check_id, None, 2, 1, 0, 0, 0, 1, 0, 1, [_error_ref(), _verified_ref()],
    ))
    assert client.post(URL.format(check_id, "uid:r1"), json={"decision": "kept_verified"}).status_code == 200
    reloaded = asyncio.run(database.get_check_references(check_id, user_id=7))
    assert reloaded[0]["user_verdict"]["status"] == "verified"
    assert reloaded[1] == _verified_ref()
