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

    def request(path="/api/references/seen", user_id=None, method="GET", **params):
        cookies = {} if user_id is None else {auth.COOKIE_NAME: auth.create_access_token(user_id, None, None)}
        return TestClient(app, cookies=cookies).request(method, path, params=params)

    return request


def _check(database, numbers, title="Synthetic paper", status="completed", user_id=None, bad=()):
    async def run():
        refs = [_ref(n, "unverified" if n in bad else "verified") for n in numbers]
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
        con.execute("UPDATE verified_reference_identity SET times_seen = 6")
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
    assert _stays(body) == {"1": False, "2": False, "3": True}
    assert body["check"] == {"removed": 2, "kept": 1} == get(f"/api/check/{first}/library-references").json()
    assert (body["total"], body["matched"], body["counts"]) == (4, 3, {"all": 3, "verified": 2, "unverified": 1})

    get(f"/api/check/{first}/library-references", method="DELETE")
    body = get(check_id=first).json()
    assert (body["items"], body["check"], body["total"]) == ([], {"removed": 0, "kept": 0}, 2)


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
