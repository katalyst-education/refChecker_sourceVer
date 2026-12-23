"""The library filtered by one check shows exactly the rows its removal would touch."""

import asyncio
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend import auth, library_check_removal, main
from backend.database import Database

PATHS = {"/api/references/seen", "/api/references/seen/checks", "/api/check/{check_id}/library-references"}


def _ref(number, status="verified"):
    return {"title": f"Synthetic study number {number}", "authors": ["Ada Example"], "year": 2021,
            "doi": f"10.5555/{number}", "status": status}


def _report(number=None):
    bare = {"title": "Synthetic groundwater monitoring programme", "authors": ["Eva Muster"],
            "year": 2018, "status": "unverified"}
    return bare if number is None else {**bare, "cited_metadata": {**bare, "type": "techreport", "report_number": str(number)}}


@pytest.fixture
def library(tmp_path, monkeypatch):
    database = Database(str(tmp_path / "library.db"))
    asyncio.run(database.init_db())
    with sqlite3.connect(database.db_path) as con:
        con.executemany("INSERT INTO users (id, provider, provider_id, is_admin) VALUES (?, 'test', ?, ?)",
                        [(17, "synthetic-admin", True), (18, "synthetic-member", False)])
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setattr("backend.database.db", database)
    monkeypatch.setattr(auth, "get_available_providers", lambda: [])
    return database


@pytest.fixture
def get(library):
    app = FastAPI()
    app.router.routes.extend(r for r in main.app.routes if isinstance(r, APIRoute) and r.path in PATHS)

    def request(path="/api/references/seen", user_id=None, method="GET", headers=None, **params):
        cookies = {} if user_id is None else {auth.COOKIE_NAME: auth.create_access_token(user_id, None, None)}
        client = TestClient(app, cookies=cookies)
        if method == "DELETE" and headers is None:
            headers = {"If-Match": client.get(path).headers.get("ETag", '"missing"')}
        return client.request(method, path, params=params, headers=headers)

    return request


def _check(database, numbers, title="Synthetic paper", status="completed", user_id=None, bad=(), reports=()):
    async def run():
        refs = [_ref(n, "unverified" if n in bad else "verified") for n in numbers]
        refs += list(reports)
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


def _from_an_older_version(database):
    with sqlite3.connect(database.db_path) as con:
        con.execute("DROP TABLE verified_reference_sighting")
    asyncio.run(database.init_db())


def _stays(body):
    return {item["doi"].removeprefix("10.5555/"): item["stays"] for item in body["items"]}


@pytest.mark.parametrize("older_version", [False, True])
def test_the_rows_of_a_check_say_whether_they_stay(library, get, older_version):
    first = _check(library, [1, 2, 3], bad=[1])
    _check(library, [3, 4])
    if older_version:
        _from_an_older_version(library)
    body = get(check_id=first).json()
    # An older version recorded one check per row, so who shares a row written twice is unknown.
    rows, numbers = ({}, {"kept": 0, "skipped": 1}) if older_version else ({"3": True}, {"kept": 1})
    assert _stays(body) == {"1": False, "2": False, **rows}
    assert body["check"] == {"removed": 2, **numbers} == get(f"/api/check/{first}/library-references").json()
    shown = 2 + len(rows)
    assert (body["total"], body["matched"], body["counts"]) == (4, shown, {"all": shown, "verified": shown - 1, "unverified": 1})

    get(f"/api/check/{first}/library-references", method="DELETE")
    body = get(check_id=first).json()
    left = {"removed": 0, "kept": 0, **({"skipped": 1} if older_version else {})}
    assert (body["items"], body["check"], body["total"]) == ([], left, 2)


def test_search_status_and_paging_work_within_the_check(library, get):
    check_id = _check(library, range(1, 8), bad=[2, 5])
    _check(library, [8, 9], bad=[8])
    unverified = get(check_id=check_id, status="unverified").json()
    assert set(_stays(unverified)) == {"2", "5"} and unverified["matched"] == 2
    found = get(check_id=check_id, q="number 5").json()
    assert set(_stays(found)) == {"5"} and found["counts"] == {"all": 1, "verified": 0, "unverified": 1}
    assert get(check_id=check_id, q="number 8").json()["items"] == []
    pages = [get(check_id=check_id, limit=3, offset=offset).json() for offset in (0, 3, 6)]
    assert [len(page["items"]) for page in pages] == [3, 3, 1]
    assert set().union(*map(_stays, pages)) == {str(n) for n in range(1, 8)}
    # The numbers of the check do not depend on what the table shows of it.
    assert all(page["check"] == {"removed": 7, "kept": 0} for page in (unverified, found, *pages))


def test_the_unfiltered_library_is_as_before(library, get):
    _check(library, [1, 2])
    body = get().json()
    assert "check" not in body and all("stays" not in item for item in body["items"])
    assert (body["total"], body["matched"]) == (2, 2)


def test_only_an_accessible_check_can_be_asked_for(library, get, monkeypatch):
    monkeypatch.setattr(auth, "get_available_providers", lambda: ["test"])
    own, foreign = _check(library, [1], user_id=18), _check(library, [2], user_id=17)
    assert set(_stays(get(user_id=18, check_id=own).json())) == {"1"}
    assert get(user_id=18, check_id=foreign).status_code == 404
    assert get(user_id=18, check_id=999).status_code == 404
    assert get(check_id=own).status_code == 401
    assert [check["id"] for check in get("/api/references/seen/checks", user_id=18).json()["checks"]] == [own]
    assert get("/api/references/seen/checks").status_code == 401


def test_a_check_shared_with_the_team_is_offered_too(library, get, monkeypatch):
    monkeypatch.setattr(auth, "get_available_providers", lambda: ["test"])
    shared = _check(library, [1], user_id=17)

    async def share():
        team = await library.create_team("Synthetic team", 17)
        with sqlite3.connect(library.db_path) as con:
            con.execute("INSERT INTO team_members (team_id, user_id) VALUES (?, 18)", (team["id"],))
        assert await library.set_check_team(shared, team["id"])

    asyncio.run(share())
    assert [check["id"] for check in get("/api/references/seen/checks", user_id=18).json()["checks"]] == [shared]
    assert set(_stays(get(user_id=18, check_id=shared).json())) == {"1"}


def test_every_finished_check_with_references_is_offered_newest_first(library, get):
    ids = [_check(library, [n], title=f"Paper {n}") for n in range(1, 61)]
    _check(library, [70], status="in_progress")
    _check(library, [])
    cancelled = _check(library, [71], title="Cancelled paper", status="cancelled")
    assert asyncio.run(library.update_check_label(ids[0], "My label"))
    checks = get("/api/references/seen/checks").json()["checks"]
    assert [check["id"] for check in checks] == [cancelled, *reversed(ids)]
    assert (checks[0]["title"], checks[-1]["title"], checks[-2]["title"]) == ("Cancelled paper", "My label", "Paper 2")
    assert set(checks[0]) == {"id", "title", "timestamp"}


def test_the_removal_and_the_filter_use_the_same_rows(library):
    first = _check(library, [1, 2, 3])
    _check(library, [3])
    rows = asyncio.run(library_check_removal.rows_of_check(library, first))
    assert sorted(rows.values()) == [False, False, True]
    assert asyncio.run(library_check_removal.preview(library, first)) == {"removed": 2, "kept": 1}


@pytest.mark.parametrize("remove_numbered, competing_row_exists, skipped", [
    # One of them is the shared reference 3. Report 13 was written once, so it is known not to be a candidate.
    (True, True, 2), (False, True, 2), (True, False, 2), (False, False, 2),
])
def test_legacy_reports_with_uncertain_sightings_are_never_changed(library, get, remove_numbered, competing_row_exists, skipped):
    numbered = _check(library, [1, 3], reports=[_report(12)])
    unnumbered = _check(library, [2, 3], reports=[_report()])  # At the time this was counted on report 12.
    _check(library, [], reports=[_report(13)])
    last_numbered = _check(library, [], reports=[_report(12)])  # Overwrites direct evidence of the bare sighting.
    _from_an_older_version(library)
    if not competing_row_exists:
        # A previous cleanup erased report 13 from the library, not from its saved check.
        with sqlite3.connect(library.db_path) as con:
            con.execute("DELETE FROM verified_reference_sighting WHERE identity_key LIKE '%:13'")
            con.execute("DELETE FROM verified_reference_identity WHERE identity_key LIKE '%:13'")
    selected, exclusive = (numbered, "1") if remove_numbered else (unnumbered, "2")
    endpoint = f"/api/check/{selected}/library-references"

    def state():
        with sqlite3.connect(library.db_path) as con:
            rows = con.execute("""
                SELECT r.*, s.check_id FROM verified_reference_identity r
                LEFT JOIN verified_reference_sighting s USING (identity_key)
                WHERE r.doi IS NULL OR r.doi IN ('', '10.5555/3') ORDER BY r.identity_key, s.check_id
            """).fetchall()
            return rows, con.execute("SELECT * FROM check_history ORDER BY id").fetchall()

    unchanged = state()
    assert len({row[0] for row in unchanged[0]}) == (3 if competing_row_exists else 2)
    last_endpoint = f"/api/check/{last_numbered}/library-references"
    only_uncertain = {"removed": 0, "kept": 0, "skipped": 1}
    assert get(last_endpoint).json() == get(last_endpoint, method="DELETE").json() == only_uncertain
    assert state() == unchanged
    body = get(check_id=selected).json()
    assert _stays(body) == {exclusive: False}
    expected = {"removed": 1, "kept": 0, "skipped": skipped}
    assert body["check"] == get(endpoint).json() == expected
    assert state() == unchanged
    assert get(endpoint, method="DELETE").json() == expected
    assert state() == unchanged  # Including counters and every sighting, not just row count.
    assert get(check_id=selected).json()["check"] == {"removed": 0, "kept": 0, "skipped": skipped}


def test_reports_with_recorded_sightings_can_be_removed_whatever_their_number(library, get):
    first = _check(library, [], reports=[_report(12)])
    _check(library, [], reports=[_report(13)])
    shared = _check(library, [], reports=[_report(12)])
    _check(library, [], reports=[_report()])
    for selected, expected in [(first, {"removed": 0, "kept": 1}), (shared, {"removed": 1, "kept": 0})]:
        endpoint = f"/api/check/{selected}/library-references"
        item, = (body := get(check_id=selected).json())["items"]
        assert item["stays"] == bool(expected["kept"])
        assert body["check"] == get(endpoint).json() == get(endpoint, method="DELETE").json() == expected


def test_an_old_report_written_once_can_be_removed(library, get):
    first = _check(library, [], reports=[_report(12)])
    _check(library, [], reports=[_report(13)])
    _from_an_older_version(library)
    endpoint = f"/api/check/{first}/library-references"
    assert get(endpoint).json() == get(endpoint, method="DELETE").json() == {"removed": 1, "kept": 0}
    assert get().json()["total"] == 1


def test_confirmation_rejects_changed_rows_even_when_the_counts_match(library, get):
    selected = _check(library, [1])
    endpoint = f"/api/check/{selected}/library-references"
    shown = get(endpoint)
    assert shown.json() == {"removed": 1, "kept": 0}

    async def replace():
        await library.clear_verified_references()
        await library.upsert_verified_reference(_ref(2), check_id=selected)

    asyncio.run(replace())
    fresh = get(endpoint)
    assert fresh.json() == shown.json()
    assert get(endpoint, method="DELETE", headers={}).status_code == 428
    assert get(endpoint, method="DELETE", headers={"If-Match": shown.headers.get("ETag", '"original"')}).status_code == 412
    assert _stays(get(check_id=selected).json()) == {"2": False}
    assert get(endpoint, method="DELETE", headers={"If-Match": fresh.headers["ETag"]}).json() == fresh.json()


def test_a_check_with_sightings_does_not_need_readable_results_to_be_filtered(library, get):
    check_id = _check(library, [1])
    with sqlite3.connect(library.db_path) as con:
        con.execute("UPDATE check_history SET total_refs = 0, status = 'error', results_json = '{' WHERE id = ?", (check_id,))
    assert [row["id"] for row in get("/api/references/seen/checks").json()["checks"]] == [check_id]
    assert _stays(get(check_id=check_id).json()) == {"1": False}
    endpoint = f"/api/check/{check_id}/library-references"
    assert get(endpoint).json() == get(endpoint, method="DELETE").json() == {"removed": 1, "kept": 0}


def test_filter_page_and_plan_share_one_read_snapshot(library, get, monkeypatch):
    check_id = _check(library, [1])
    original = library_check_removal._plan
    once = True

    async def plan_then_clear(*args):
        nonlocal once
        plan = await original(*args)
        if once:
            once = False
            await library.clear_verified_references()  # A separate writer commits between the reads.
        return plan

    monkeypatch.setattr(library_check_removal, "_plan", plan_then_clear)
    body = get(check_id=check_id).json()
    assert _stays(body) == {"1": False}
    assert body["check"] == {"removed": 1, "kept": 0}
    assert (body["matched"], body["total"]) == (1, 1)
    assert get(check_id=check_id).json()["check"] == {"removed": 0, "kept": 0}
