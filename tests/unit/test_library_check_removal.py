"""Remove the references of one check from the shared library, on real SQLite files."""

import asyncio
import json
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend import auth, library_check_removal, main
from backend.database import Database
from backend.reference_editing import apply_manual_reference_edit

PATH = "/api/check/{check_id}/library-references"


def _ref(name, **extra):
    return {"title": f"Synthetic study of {name}", "authors": ["Ada Example"], "year": 2021,
            "doi": f"10.5555/{name}", "status": "verified", **extra}


ONLY, SHARED, OTHER = _ref("only"), _ref("shared"), _ref("other")


@pytest.fixture
def library(tmp_path):
    database = Database(str(tmp_path / "library.db"))
    asyncio.run(database.init_db())
    return database


def _check(database, refs, title="Synthetic paper", status="completed", user_id=None):
    async def run():
        check_id = await database.create_pending_check(title, "synthetic.txt", "file", user_id=user_id)
        for ref in refs:
            await database.upsert_verified_reference(ref, check_id=check_id, paper_title=title)
        if status != "in_progress":
            assert await database.update_check_results(
                check_id=check_id, paper_title=title, total_refs=len(refs), errors_count=0, warnings_count=0,
                suggestions_count=0, unverified_count=0, refs_with_errors=0, refs_with_warnings_only=0,
                refs_verified=len(refs), results=refs, status=status)
        return check_id

    return asyncio.run(run())


def _seen(database):
    rows = asyncio.run(database.list_verified_references())
    return {row["doi"].removeprefix("10.5555/"): row["times_seen"] for row in rows}


def _row(database, name):
    return next(row for row in asyncio.run(database.list_verified_references()) if row["doi"] == f"10.5555/{name}")


def _preview(database, check_id):
    return asyncio.run(library_check_removal.preview(database, check_id))


def _remove(database, check_id):
    return asyncio.run(library_check_removal.remove(database, check_id))


def _as_written_by_an_older_version(database, times_seen):
    """No sightings, and counters that grew with every save."""
    with sqlite3.connect(database.db_path) as con:
        con.execute("DROP TABLE verified_reference_sighting")
        con.execute("UPDATE verified_reference_identity SET times_seen = ?", (times_seen,))
    asyncio.run(database.init_db())


def _dump(database):
    with sqlite3.connect(database.db_path) as con:
        return list(con.iterdump())


def test_only_rows_of_this_check_go_and_shared_rows_lose_one_sighting(library):
    first = _check(library, [ONLY, SHARED], "First paper")
    _check(library, [SHARED, OTHER], "Second paper")
    before = _dump(library)

    assert _preview(library, first) == {"removed": 1, "kept": 1}
    assert _dump(library) == before
    assert _remove(library, first) == {"removed": 1, "kept": 1}
    assert _seen(library) == {"shared": 1, "other": 1}


def test_the_check_itself_is_not_changed(library):
    check_id = _check(library, [ONLY, SHARED])
    before = asyncio.run(library.get_check_by_id(check_id))
    _remove(library, check_id)
    assert asyncio.run(library.get_check_by_id(check_id)) == before


def test_a_second_removal_changes_nothing(library):
    first = _check(library, [ONLY, SHARED])
    _check(library, [SHARED])
    _check(library, [SHARED])
    _remove(library, first)
    before = _dump(library)
    assert _preview(library, first) == _remove(library, first) == {"removed": 0, "kept": 0}
    assert _dump(library) == before


def test_last_seen_in_names_a_check_that_still_counts(library):
    _check(library, [SHARED], "First paper")
    second = _check(library, [SHARED], "Second paper")
    third = _check(library, [SHARED], "Third paper")
    _remove(library, third)
    assert (_row(library, "shared")["last_seen_check_id"], _row(library, "shared")["last_seen_paper_title"]) == (second, "Second paper")


def test_the_removed_check_can_be_added_and_counted_again(library):
    first = _check(library, [ONLY, SHARED])
    _check(library, [SHARED])
    _remove(library, first)
    for _ in range(2):
        asyncio.run(library.backfill_seen_references())
        assert _seen(library) == {"only": 1, "shared": 2}


def test_a_row_of_a_deleted_check_stays(library):
    """The library kept it when that check was deleted; this action is about another check."""
    first = _check(library, [SHARED])
    second = _check(library, [SHARED])
    assert asyncio.run(library.delete_check(first))
    assert _remove(library, second) == {"removed": 0, "kept": 1}
    row = _row(library, "shared")
    assert (row["times_seen"], row["last_seen_check_id"], row["last_seen_paper_title"]) == (1, None, None)


def test_a_row_also_seen_without_a_stored_check_stays(library):
    """The command line has no stored check, only the counter knows about it."""
    asyncio.run(library.upsert_verified_reference(ONLY))
    check_id = _check(library, [ONLY])
    assert _remove(library, check_id) == {"removed": 0, "kept": 1}
    assert _seen(library) == {"only": 1}


def test_an_edited_reference_takes_both_of_its_rows_along(library):
    check_id = _check(library, [ONLY])
    asyncio.run(library.upsert_verified_reference(OTHER, check_id=check_id))
    assert _remove(library, check_id) == {"removed": 2, "kept": 0}


class TestRowsFromBeforeTheSightings:
    """Older versions stored no sightings; the saved checks tell who contained a row."""

    def test_the_saved_checks_decide(self, library):
        first = _check(library, [ONLY, SHARED], "First paper")
        second = _check(library, [SHARED, OTHER], "Second paper")
        _as_written_by_an_older_version(library, 8)
        assert _preview(library, first) == {"removed": 1, "kept": 1}
        assert _remove(library, first) == {"removed": 1, "kept": 1}
        assert _seen(library) == {"shared": 7, "other": 8}
        assert _remove(library, first) == {"removed": 0, "kept": 0}
        assert _seen(library) == {"shared": 7, "other": 8}
        # The remaining check is still counted, so its removal takes the row.
        asyncio.run(library.backfill_seen_references())
        assert _seen(library) == {"only": 1, "shared": 8, "other": 8}
        _remove(library, first)
        assert _remove(library, second) == {"removed": 2, "kept": 0}

    def test_a_counter_that_was_too_low_does_not_grow(self, library):
        checks = [_check(library, [SHARED]) for _ in range(4)]
        _as_written_by_an_older_version(library, 2)
        seen = [_remove(library, check_id) and _seen(library).get("shared") for check_id in checks]
        assert seen == [1, 1, 1, None]

    def test_a_new_check_does_not_take_an_old_row(self, library):
        _check(library, [SHARED])
        _as_written_by_an_older_version(library, 2)
        new = _check(library, [SHARED, ONLY])
        assert _remove(library, new) == {"removed": 1, "kept": 1}
        assert _seen(library) == {"shared": 2}

    def test_an_old_row_seen_again_by_a_new_check_stays(self, library):
        old = _check(library, [SHARED])
        _as_written_by_an_older_version(library, 2)
        new = _check(library, [SHARED])
        assert _remove(library, old) == {"removed": 0, "kept": 1}
        assert _seen(library) == {"shared": 2}
        assert _remove(library, new) == {"removed": 1, "kept": 0}

    def test_last_seen_in_is_evidence_for_a_deleted_check(self, library):
        first = _check(library, [SHARED])
        deleted = _check(library, [SHARED])
        _as_written_by_an_older_version(library, 4)
        assert asyncio.run(library.delete_check(deleted))
        assert _remove(library, first) == {"removed": 0, "kept": 1}

    def test_a_row_without_a_doi_is_found_by_its_title(self, library):
        report = {"title": "Synthetic annual water quality survey", "authors": ["Bo Sample"], "year": 2019, "status": "unverified"}
        first = _check(library, [report])
        _check(library, [OTHER])
        _as_written_by_an_older_version(library, 2)
        assert _remove(library, first) == {"removed": 1, "kept": 0}
        assert _seen(library) == {"other": 2}

    @pytest.mark.parametrize("history_is_empty", [True, False])
    def test_a_row_older_than_every_known_check_was_seen_by_a_deleted_one(self, library, history_is_empty):
        deleted = _check(library, [SHARED])
        kept_check = None if history_is_empty else _check(library, [SHARED])
        assert asyncio.run(library.delete_check(deleted))
        with sqlite3.connect(library.db_path) as con:
            con.execute("UPDATE verified_reference_identity SET first_seen = '2020-01-01 10:00:00'")
        _as_written_by_an_older_version(library, 6)
        new = _check(library, [SHARED])
        for check_id in filter(None, (new, kept_check)):
            assert _preview(library, check_id) == _remove(library, check_id) == {"removed": 0, "kept": 1}

    def test_first_seen_moves_on_with_the_check_it_came_from(self, library):
        first, second = _check(library, [SHARED]), _check(library, [SHARED])
        with sqlite3.connect(library.db_path) as con:
            con.execute("UPDATE verified_reference_identity SET first_seen = '2020-01-01 10:00:05'")
            con.execute("UPDATE check_history SET timestamp = '2020-01-01 10:00:00' WHERE id = ?", (first,))
            con.execute("UPDATE check_history SET timestamp = '2021-01-01 10:00:00' WHERE id = ?", (second,))
        _as_written_by_an_older_version(library, 6)
        assert _remove(library, first) == {"removed": 0, "kept": 1}
        assert _row(library, "shared")["first_seen"] == "2021-01-01 10:00:00"
        assert _remove(library, second) == {"removed": 1, "kept": 0}

    def test_a_check_that_cannot_be_read_may_contain_the_row(self, library):
        first, second, broken = (_check(library, [SHARED]) for _ in range(3))
        with sqlite3.connect(library.db_path) as con:
            con.execute("UPDATE check_history SET results_json = '{not json' WHERE id = ?", (broken,))
            con.execute("UPDATE verified_reference_identity SET last_seen_check_id = ?", (first,))
        _as_written_by_an_older_version(library, 3)
        assert _remove(library, first) == {"removed": 0, "kept": 1}
        assert _remove(library, second) == {"removed": 0, "kept": 1}

    def test_a_reference_removed_from_another_check_was_still_seen_there(self, library):
        first, second = _check(library, [SHARED]), _check(library, [OTHER, SHARED])
        assert asyncio.run(library.remove_check_reference(second, None, lambda refs: 1))
        assert len(asyncio.run(library.get_check_by_id(second))["results"]) == 1
        with sqlite3.connect(library.db_path) as con:
            con.execute("UPDATE verified_reference_identity SET last_seen_check_id = ? WHERE doi = ?", (first, SHARED["doi"]))
        _as_written_by_an_older_version(library, 2)
        assert _remove(library, first) == {"removed": 0, "kept": 1}

    @pytest.mark.parametrize("newer_check", [False, True])
    def test_the_check_a_row_was_last_seen_in_stays_known(self, library, newer_check):
        """It is the only trace of a deleted check, whatever sees the row later."""
        first, deleted = _check(library, [SHARED]), _check(library, [SHARED])
        if not newer_check:  # deleted before the update, so no mark covers it
            assert asyncio.run(library.delete_check(deleted))
        _as_written_by_an_older_version(library, 6)
        if newer_check:
            assert asyncio.run(library.delete_check(deleted))
            assert _remove(library, _check(library, [SHARED])) == {"removed": 0, "kept": 1}
        assert _remove(library, first) == {"removed": 0, "kept": 1}

    def test_a_reference_edited_in_another_check_was_still_seen_there(self, library):
        first, second = _check(library, [SHARED]), _check(library, [SHARED])
        edited = asyncio.run(library.get_check_by_id(second))["results"]
        apply_manual_reference_edit(edited[0], {"doi": "10.5555/edited", "title": "Another synthetic title"})
        with sqlite3.connect(library.db_path) as con:
            con.execute("UPDATE check_history SET results_json = ? WHERE id = ?", (json.dumps(edited), second))
            con.execute("UPDATE verified_reference_identity SET last_seen_check_id = ?", (first,))
        _as_written_by_an_older_version(library, 2)
        assert _remove(library, first) == {"removed": 0, "kept": 1}

    def test_a_report_cited_without_its_number_belongs_to_the_numbered_row(self, library):
        bare = {"title": "Synthetic groundwater monitoring programme", "authors": ["Eva Muster"], "year": 2018, "status": "unverified"}
        numbered = {**bare, "cited_metadata": {**bare, "type": "techreport", "report_number": "12"}}
        first, second = _check(library, [numbered]), _check(library, [bare])
        with sqlite3.connect(library.db_path) as con:
            assert con.execute("SELECT COUNT(*) FROM verified_reference_identity").fetchone() == (1,)
            con.execute("UPDATE verified_reference_identity SET last_seen_check_id = ?", (first,))
        _as_written_by_an_older_version(library, 4)
        assert _remove(library, first) == {"removed": 0, "kept": 1}
        assert _remove(library, second) == {"removed": 1, "kept": 0}

    def test_a_damaged_reference_does_not_block_the_removal(self, library):
        first = _check(library, [ONLY])
        damaged = _check(library, [OTHER])
        with sqlite3.connect(library.db_path) as con:
            con.execute("UPDATE check_history SET results_json = ? WHERE id = ?",
                        (json.dumps([{"title": None, "authors": {"a": 1}}, "text", None, OTHER]), damaged))
        _as_written_by_an_older_version(library, 2)
        assert _remove(library, first) == {"removed": 1, "kept": 0}


@pytest.fixture
def api(library, monkeypatch):
    with sqlite3.connect(library.db_path) as con:
        con.executemany("INSERT INTO users (id, provider, provider_id, is_admin) VALUES (?, 'test', ?, ?)",
                        [(17, "synthetic-admin", True), (18, "synthetic-member", False)])
    monkeypatch.setattr(main, "db", library)
    monkeypatch.setattr("backend.database.db", library)
    monkeypatch.setattr(auth, "get_available_providers", lambda: ["test"])
    app = FastAPI()
    routes = [route for route in main.app.routes if isinstance(route, APIRoute) and route.path == PATH]
    assert {method for route in routes for method in route.methods} == {"GET", "DELETE"}
    app.router.routes.extend(routes)

    def client(user_id):
        cookies = {} if user_id is None else {auth.COOKIE_NAME: auth.create_access_token(user_id, None, None)}
        return TestClient(app, cookies=cookies)

    return client


@pytest.mark.parametrize("method", ["GET", "DELETE"])
@pytest.mark.parametrize("user_id,expected", [(18, 403), (None, 401)])
def test_only_an_admin_may_ask_or_remove(library, api, method, user_id, expected):
    check_id = _check(library, [ONLY], user_id=18)
    before = _dump(library)
    assert api(user_id).request(method, PATH.format(check_id=check_id)).status_code == expected
    assert _dump(library) == before


def test_an_admin_and_the_local_user_can_remove(library, api, monkeypatch):
    path = PATH.format(check_id=_check(library, [ONLY], user_id=17))
    assert api(17).get(path).json() == {"removed": 1, "kept": 0}
    assert api(17).delete(path).json() == {"removed": 1, "kept": 0}
    monkeypatch.setattr(auth, "get_available_providers", lambda: [])
    path = PATH.format(check_id=_check(library, [OTHER]))
    assert api(None).delete(path).json() == {"removed": 1, "kept": 0}


def test_a_foreign_or_unknown_check_is_not_found(library, api):
    foreign = _check(library, [ONLY], user_id=18)
    for check_id in (foreign, 9999):
        for method in ("GET", "DELETE"):
            assert api(17).request(method, PATH.format(check_id=check_id)).status_code == 404
    assert _seen(library) == {"only": 1}


def test_a_running_check_has_to_finish_first(library, api):
    path = PATH.format(check_id=_check(library, [ONLY], status="in_progress", user_id=17))
    for method in ("GET", "DELETE"):
        assert api(17).request(method, path).status_code == 409
    assert _seen(library) == {"only": 1}


@pytest.mark.parametrize("registry", ["active_checks", "active_reference_searches"])
def test_work_that_still_writes_to_the_library_has_to_finish_first(library, api, monkeypatch, registry):
    """A recheck leaves the check "completed" and stores its references again at the end."""
    busy, other = (_check(library, [ref], user_id=17) for ref in (ONLY, OTHER))
    monkeypatch.setattr(main, registry, {"synthetic-session": {"check_id": busy}})
    for method in ("GET", "DELETE"):
        response = api(17).request(method, PATH.format(check_id=busy))
        assert (response.status_code, response.json()["detail"]) == (409, "Wait for the check to finish, then try again.")
    assert _seen(library) == {"only": 1, "other": 1}
    assert api(17).delete(PATH.format(check_id=other)).json() == {"removed": 1, "kept": 0}


@pytest.mark.parametrize("path", [
    "/api/history/{check_id}/references/{ref_id}/verify",
    "/api/history/{check_id}/references/{ref_id}/investigate-suggestion",
])
def test_the_library_waits_for_requests_that_verify_one_reference(library, api, monkeypatch, path):
    """These answer in the request itself and store the reference at its end."""
    check_id = _check(library, [ONLY], user_id=17)
    during = []

    async def slow(*_args, **_kwargs):
        client = api(17)
        during.extend(await asyncio.to_thread(
            lambda: [client.request(method, PATH.format(check_id=check_id)).status_code for method in ("GET", "DELETE")]))
        raise main.HTTPException(status_code=418)

    # Both read the stored references first.
    monkeypatch.setattr(library, "get_check_references", slow)
    monkeypatch.setattr(main, "_verify_single_reference_impl", slow)
    app = FastAPI()
    app.router.routes.extend(r for r in main.app.routes if isinstance(r, APIRoute) and r.path == path)
    client = TestClient(app, cookies={auth.COOKIE_NAME: auth.create_access_token(17, None, None)})
    assert client.post(path.format(check_id=check_id, ref_id="1"), json={"title": "Synthetic"}).status_code == 418
    assert during == [409, 409]
    assert api(17).delete(PATH.format(check_id=check_id)).json() == {"removed": 1, "kept": 0}
