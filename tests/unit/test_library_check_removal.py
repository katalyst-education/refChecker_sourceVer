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


def _as_written_by_an_older_version(database, times_seen=None):
    """Remove direct sightings; optionally simulate an inaccurate legacy counter."""
    with sqlite3.connect(database.db_path) as con:
        con.execute("DROP TABLE verified_reference_sighting")
        if times_seen is not None:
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


def _set(database, statement, *values):
    with sqlite3.connect(database.db_path) as con:
        con.execute(statement, values)


def _bare_report():
    return {"title": "Synthetic groundwater monitoring programme", "authors": ["Eva Muster"], "year": 2018, "status": "unverified"}


def _numbered_report(number):
    return {**_bare_report(), "cited_metadata": {**_bare_report(), "type": "techreport", "report_number": number}}


UNCLEAR = {"removed": 0, "kept": 0, "skipped": 1}


class TestRowsFromBeforeTheSightings:
    """Older versions recorded only a counter and the last check. Nothing else proves who saw a row."""

    def _assert_unclear(self, library, *checks):
        before = _dump(library)
        for check_id in checks:
            assert _preview(library, check_id) == _remove(library, check_id) == UNCLEAR
        assert _dump(library) == before

    def test_a_row_written_once_belongs_to_the_check_it_was_last_seen_in(self, library):
        first, second = _check(library, [ONLY]), _check(library, [OTHER])
        _as_written_by_an_older_version(library)
        assert _preview(library, first) == _remove(library, first) == {"removed": 1, "kept": 0}
        assert _seen(library) == {"other": 1}
        assert _remove(library, first) == {"removed": 0, "kept": 0}
        asyncio.run(library.backfill_seen_references())
        assert _seen(library) == {"only": 1, "other": 1}
        assert _remove(library, second) == {"removed": 1, "kept": 0}

    def test_a_row_written_once_is_shared_with_a_later_check(self, library):
        old = _check(library, [SHARED])
        _as_written_by_an_older_version(library)
        new = _check(library, [SHARED])
        assert _seen(library) == {"shared": 2}
        assert _remove(library, old) == {"removed": 0, "kept": 1}
        assert _remove(library, new) == {"removed": 1, "kept": 0}

    @pytest.mark.parametrize("times_seen", [2, 3, 6])
    def test_a_row_written_more_often_stays_as_it_is(self, library, times_seen):
        """The counter grew several times per check, and also without any check."""
        checks = [_check(library, [SHARED]) for _ in range(2)]
        _as_written_by_an_older_version(library, times_seen)
        self._assert_unclear(library, *checks)
        self._assert_unclear(library, *reversed(checks))

    @pytest.mark.parametrize("results", [None, "", "{not json", "[null]", "[]"])
    def test_a_check_without_usable_results_may_have_seen_the_row(self, library, results):
        first, lost, last = (_check(library, [SHARED]) for _ in range(3))
        _set(library, "UPDATE check_history SET results_json = ? WHERE id = ?", results, lost)
        _as_written_by_an_older_version(library)
        self._assert_unclear(library, first, last)
        assert _remove(library, lost)["removed"] == _remove(library, lost)["kept"] == 0
        assert _seen(library) == {"shared": 3}

    def test_a_failed_check_without_results_reports_the_rows_it_may_have_stored(self, library):
        _check(library, [ONLY])
        failed = _check(library, [ONLY], status="in_progress")
        assert asyncio.run(library.update_check_status(failed, "error"))
        _as_written_by_an_older_version(library)
        self._assert_unclear(library, failed)

    @pytest.mark.parametrize("recreated_by_clear", [True, False])
    def test_a_recreated_row_does_not_belong_to_the_checks_of_its_predecessor(self, library, recreated_by_clear):
        earlier = _check(library, [SHARED])
        if recreated_by_clear:
            asyncio.run(library.clear_verified_references())
        else:
            assert asyncio.run(library.delete_verified_reference("doi:" + SHARED["doi"]))
        later = _check(library, [SHARED])
        _as_written_by_an_older_version(library, 2)  # stored with its result and again at the end of the check
        self._assert_unclear(library, earlier, later)

    def test_an_unnumbered_report_is_not_assigned_to_the_row_that_is_left(self, library):
        first, bare = _check(library, [_numbered_report("12")]), _check(library, [_bare_report()])
        rows = asyncio.run(library.list_verified_references())
        assert len(rows) == 1
        assert asyncio.run(library.delete_verified_reference(rows[0]["identity_key"]))
        assert asyncio.run(library.delete_check(first))
        numbered = _check(library, [_numbered_report("13")])
        _as_written_by_an_older_version(library, 2)
        self._assert_unclear(library, bare, numbered)
        self._assert_unclear(library, numbered, bare)

    @pytest.mark.parametrize("edited", [False, True])
    def test_an_unchecked_citation_may_have_been_stored_by_a_scan_of_earlier_checks(self, library, edited):
        first, other = _check(library, [ONLY]), _check(library, [OTHER])
        refs = asyncio.run(library.get_check_references(other))
        added = {**ONLY, "id": "manual-123", "status": "pending"}
        if edited:
            apply_manual_reference_edit(added, {"title": "An edited title", "doi": "10.5555/edited"})
        assert asyncio.run(library.replace_check_references(other, [*refs, added]))
        _as_written_by_an_older_version(library)
        _set(library, "UPDATE verified_reference_identity SET times_seen = 2 WHERE doi = ?", ONLY["doi"])
        _as_written_by_an_older_version(library)
        self._assert_unclear(library, first)
        assert _preview(library, other) == {"removed": 1, "kept": 0, "skipped": 1}

    def test_a_new_check_gives_back_only_its_own_sighting(self, library):
        old = _check(library, [SHARED])
        _as_written_by_an_older_version(library, 2)
        new = _check(library, [SHARED, ONLY])
        assert _seen(library) == {"shared": 3, "only": 1}
        self._assert_unclear(library, old)
        assert _preview(library, new) == _remove(library, new) == {"removed": 1, "kept": 1}
        assert _seen(library) == {"shared": 2}
        assert _row(library, "shared")["last_seen_check_id"] == old
        self._assert_unclear(library, old)

    def test_an_old_check_that_sees_the_row_again_proves_nothing_about_the_others(self, library):
        """A run without a check wrote the row; rechecking an old check must not make it that check's own."""
        check_id = _check(library, [OTHER])
        asyncio.run(library.upsert_verified_reference(SHARED))
        _as_written_by_an_older_version(library)
        assert asyncio.run(library.replace_check_references(check_id, [SHARED]))
        asyncio.run(library.upsert_verified_reference(SHARED, check_id=check_id))
        asyncio.run(library.init_db())
        assert _preview(library, check_id) == _remove(library, check_id) == {"removed": 1, "kept": 0, "skipped": 1}
        assert _seen(library) == {"shared": 1}

    def test_a_database_that_already_has_only_marks_keeps_its_old_rows(self, library):
        """The first version with sightings marked every old row, also those written once."""
        check_id = _check(library, [SHARED])
        _set(library, "DELETE FROM verified_reference_sighting")
        _set(library, "INSERT INTO verified_reference_sighting SELECT identity_key, ? FROM verified_reference_identity", -check_id)
        asyncio.run(library.init_db())
        self._assert_unclear(library, check_id)

    def test_sightings_the_previous_version_inferred_are_not_evidence(self, library):
        """Its removal replaced the mark by zero and by every check whose saved results cite the row."""
        cited_an_earlier_row, second, removed = (_check(library, [SHARED]) for _ in range(3))
        _set(library, "DELETE FROM verified_reference_sighting WHERE check_id = ?", removed)
        _set(library, "INSERT INTO verified_reference_sighting VALUES (?, 0)", "doi:" + SHARED["doi"])
        _set(library, "DELETE FROM schema_meta WHERE key = 'library_sightings_v'")
        asyncio.run(library.init_db())
        self._assert_unclear(library, cited_an_earlier_row, second)
        new = _check(library, [SHARED])
        asyncio.run(library.init_db())  # The repair runs once and does not cover checks made since.
        assert _remove(library, new) == {"removed": 0, "kept": 1}

    @pytest.mark.parametrize("stored_without_a_check", [False, True])
    def test_after_a_repeated_rebuild_no_older_sighting_is_evidence(self, library, stored_without_a_check):
        """The rebuild of a very old library failed at the first start, which recorded sightings nevertheless."""
        first, second = _check(library, [SHARED]), _check(library, [SHARED])
        unread = [first, second] if stored_without_a_check else [first]
        for check_id in unread:  # the repeated rebuild does not find the reference in these checks
            _set(library, "UPDATE check_history SET results_json = '[]' WHERE id = ?", check_id)
        _set(library, "DELETE FROM verified_reference_sighting")
        if stored_without_a_check:
            # Written once by a run without a check, seen again by an old check, and not replaced by the rebuild.
            _set(library, "INSERT INTO verified_reference_sighting SELECT identity_key, ? FROM verified_reference_identity", -second)
            _set(library, "UPDATE verified_reference_identity SET status = 'unverified'")
        else:
            _set(library, "INSERT INTO verified_reference_sighting SELECT identity_key, ? FROM verified_reference_identity", first)
        _set(library, "UPDATE verified_reference_identity SET times_seen = 1, last_seen_check_id = ?", first)
        _set(library, "UPDATE schema_meta SET value = '2' WHERE key = 'seen_refs_v'")
        asyncio.run(library.init_db())
        assert _seen(library) == {"shared": 1}
        self._assert_unclear(library, first, second)
        new = _check(library, [SHARED])
        asyncio.run(library.init_db())
        assert _remove(library, new) == {"removed": 0, "kept": 1}

    def test_starting_again_changes_nothing(self, library):
        _check(library, [SHARED, ONLY])
        _as_written_by_an_older_version(library, 2)
        before = _dump(library)
        asyncio.run(library.init_db())
        assert _dump(library) == before

    def test_clearing_and_scanning_earlier_checks_makes_old_rows_certain(self, library):
        first, second = _check(library, [ONLY, SHARED]), _check(library, [SHARED])
        _as_written_by_an_older_version(library, 4)
        asyncio.run(library.clear_verified_references())
        asyncio.run(library.backfill_seen_references())
        assert _remove(library, first) == {"removed": 1, "kept": 1}
        assert _remove(library, second) == {"removed": 1, "kept": 0}


def test_a_row_stored_without_a_check_does_not_inherit_sightings(library):
    check_id = _check(library, [ONLY])
    _set(library, "DELETE FROM verified_reference_identity")  # for example, a merge that was rolled back
    asyncio.run(library.upsert_verified_reference(ONLY))
    assert _remove(library, check_id) == {"removed": 0, "kept": 0}
    assert _seen(library) == {"only": 1}


def test_a_counter_below_the_recorded_sightings_is_not_trusted(library):
    checks = [_check(library, [SHARED]) for _ in range(3)]
    _set(library, "UPDATE verified_reference_identity SET times_seen = 1")
    before = _dump(library)
    for check_id in checks:
        assert _preview(library, check_id) == _remove(library, check_id) == UNCLEAR
    assert _dump(library) == before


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


def _approved_delete(client, path):
    token = client.get(path).headers["ETag"]
    return client.delete(path, headers={"If-Match": token})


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
    assert _approved_delete(api(17), path).json() == {"removed": 1, "kept": 0}
    monkeypatch.setattr(auth, "get_available_providers", lambda: [])
    path = PATH.format(check_id=_check(library, [OTHER]))
    assert _approved_delete(api(None), path).json() == {"removed": 1, "kept": 0}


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
    assert _approved_delete(api(17), PATH.format(check_id=other)).json() == {"removed": 1, "kept": 0}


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
    assert _approved_delete(api(17), PATH.format(check_id=check_id)).json() == {"removed": 1, "kept": 0}


@pytest.mark.parametrize("action", ["verify", "verify-async", "investigate-suggestion", "search-all"])
def test_reference_work_cannot_start_during_removal(library, api, monkeypatch, action):
    check_id = _check(library, [ONLY], user_id=17)
    path = f"/api/history/{{check_id}}/references/{{ref_id}}/{action}"
    app = FastAPI()
    app.router.routes.extend(r for r in main.app.routes if isinstance(r, APIRoute) and r.path == path)
    client = TestClient(app, cookies={auth.COOKIE_NAME: auth.create_access_token(17, None, None)})
    original = library_check_removal.remove

    async def paused(*args, **kwargs):
        response = await asyncio.to_thread(client.post, path.format(check_id=check_id, ref_id="1"), json={})
        assert response.status_code == 409, response.text
        return await original(*args, **kwargs)

    monkeypatch.setattr(library_check_removal, "remove", paused)
    assert _approved_delete(api(17), PATH.format(check_id=check_id)).json() == {"removed": 1, "kept": 0}


@pytest.mark.parametrize("change,expected", [
    ("DELETE FROM check_history WHERE id = ?", 404),
    ("UPDATE check_history SET user_id = 18 WHERE id = ?", 404),
    ("UPDATE check_history SET status = 'in_progress' WHERE id = ?", 409),
])
def test_the_check_is_verified_again_in_the_transaction_that_deletes(library, api, monkeypatch, change, expected):
    check_id = _check(library, [ONLY], user_id=17)
    path = PATH.format(check_id=check_id)
    token = api(17).get(path).headers["ETag"]
    idle = main._require_idle_check

    async def changed_right_after(*args):
        await idle(*args)
        _set(library, change, check_id)

    monkeypatch.setattr(main, "_require_idle_check", changed_right_after)
    assert api(17).delete(path, headers={"If-Match": token}).status_code == expected
    assert _seen(library) == {"only": 1}
