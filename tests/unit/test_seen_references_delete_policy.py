import asyncio
import sqlite3
from unittest.mock import AsyncMock

import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend import auth, database as database_module, main
from backend.database import Database


REFERENCE = {"title": "Synthetic shared reference", "authors": ["Ada Example"], "year": 2020,
             "doi": "10.9999/shared", "status": "verified"}
DELETE_OPERATIONS = [
    pytest.param("DELETE", "/api/references/seen", {}, 2, id="clear"),
    pytest.param("DELETE", "/api/references/seen/doi:10.9999/shared", {}, True, id="by-key"),
    pytest.param("POST", "/api/references/seen/remove", {"json": {"reference": REFERENCE}}, True, id="by-reference"),
]


def test_shared_cache_delete_policy_accepts_server_admin():
    admin = main.UserInfo(id=17, provider="test", is_admin=True)
    asyncio.run(main._require_seen_reference_delete_admin(admin))


def test_shared_cache_delete_policy_denies_non_admin():
    member = main.UserInfo(id=18, provider="test", is_admin=False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main._require_seen_reference_delete_admin(member))
    assert exc.value.status_code == 403


@pytest.fixture
def library(tmp_path, monkeypatch):
    database = Database(str(tmp_path / "synthetic-library.db"))
    team_owner = main.UserInfo(id=18, provider="test", is_admin=False)

    asyncio.run(database.init_db())
    with sqlite3.connect(database.db_path) as connection:
        connection.executemany(
            "INSERT INTO users (id, provider, provider_id, is_admin) VALUES (?, 'test', ?, ?)",
            [(17, "synthetic-admin", True), (team_owner.id, "synthetic-team-owner", False)],
        )

    async def seed_references():
        team = await database.create_team("Synthetic team", team_owner.id)
        check_id = await database.create_pending_check(
            paper_title="Synthetic team check", paper_source="fixture",
            source_type="text", user_id=team_owner.id,
        )
        assert await database.set_check_team(check_id, team["id"])
        await database.upsert_verified_reference(REFERENCE, check_id=check_id)
        await database.upsert_verified_reference({**REFERENCE, "doi": "10.9999/other"})

    asyncio.run(seed_references())
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setattr(database_module, "db", database)
    monkeypatch.setattr(auth, "get_available_providers", lambda: ["test"])
    # Mount only the real library delete routes; no app startup, middleware or network.
    paths = {"/api/references/seen", "/api/references/seen/{identity_key:path}", "/api/references/seen/remove"}
    router = APIRouter()
    router.routes.extend(
        route for route in main.app.routes
        if isinstance(route, APIRoute) and route.path in paths and route.methods.intersection({"DELETE", "POST"})
    )
    app = FastAPI()
    app.include_router(router)
    return app, database, team_owner


def _client_for_user(app, user_id):
    if user_id is None:
        return TestClient(app)
    token = auth.create_access_token(user_id, None, None)
    return TestClient(app, cookies={auth.COOKIE_NAME: token})


@pytest.mark.parametrize("method,path,kwargs,removed", DELETE_OPERATIONS)
@pytest.mark.parametrize("role,expected_status", [("team-owner", 403), ("unauthenticated", 401)])
def test_unprivileged_delete_has_no_side_effects(library, monkeypatch, method, path, kwargs, removed, role, expected_status):
    app, database, team_owner = library
    writes = []
    for operation in ("clear_verified_references", "delete_verified_reference"):
        write = AsyncMock(wraps=getattr(database, operation))
        monkeypatch.setattr(database, operation, write)
        writes.append(write)

    client = _client_for_user(app, team_owner.id if role == "team-owner" else None)
    response = client.request(method, path, **kwargs)

    assert response.status_code == expected_status
    for write in writes:
        write.assert_not_called()
    assert asyncio.run(database.count_verified_references()) == 2


@pytest.mark.parametrize("method,path,kwargs,removed", DELETE_OPERATIONS)
@pytest.mark.parametrize("role", ["admin", "local"])
def test_admin_and_single_user_can_delete_from_shared_cache(library, monkeypatch, method, path, kwargs, removed, role):
    app, database, _ = library
    if role == "local":
        monkeypatch.setattr(auth, "get_available_providers", lambda: [])

    response = _client_for_user(app, 17 if role == "admin" else None).request(method, path, **kwargs)

    assert response.status_code == 200
    assert response.json()["removed"] == removed
    remaining = asyncio.run(database.list_verified_references())
    assert {row["doi"] for row in remaining} == ({"10.9999/other"} if removed is True else set())


@pytest.mark.parametrize("by_body", [False, True], ids=["by-key", "by-body"])
@pytest.mark.parametrize("alias_kind", ["title", "hash", "doi", "arxiv"])
def test_delete_alias_uses_only_strong_keys_or_real_rows(library, by_body, alias_kind):
    app, database, _ = library
    target = Database.reference_identity_key(REFERENCE)
    ref = {field: value for field, value in REFERENCE.items() if field != "doi"}
    if alias_kind == "hash":
        ref = {"id": "synthetic-manual-id", "authors": ref["authors"]}
    elif alias_kind == "doi":
        ref["doi"] = "https://doi.org/" + REFERENCE["doi"]
    elif alias_kind == "arxiv":
        # Use a legacy arXiv spelling and its canonical arXiv target.
        ref["arxiv_id"] = "arxiv:2001.00001"
        target = asyncio.run(database.upsert_verified_reference({**ref, "arxiv_id": "2001.00001"}))
    alias = Database.reference_identity_key(ref)
    assert alias.startswith(alias_kind + ":")
    with sqlite3.connect(database.db_path) as con:
        con.execute("INSERT INTO verified_reference_identity_alias VALUES (?, ?, ?)", (alias, target, "test"))

    client = _client_for_user(app, 17)

    def remove():
        if by_body:
            return client.post("/api/references/seen/remove", json={"reference": ref})
        return client.delete(f"/api/references/seen/{alias}")

    strong = alias_kind in ("doi", "arxiv")
    response = remove()
    assert response.status_code == 200 and response.json()["removed"] is strong
    remaining = asyncio.run(database.list_verified_references())
    assert (target in {row["identity_key"] for row in remaining}) is not strong
    if strong:
        return

    local_key = asyncio.run(database.upsert_verified_reference(ref))
    assert local_key not in (alias, target)
    local_response = remove() if by_body else client.delete(f"/api/references/seen/{local_key}")
    assert local_response.status_code == 200 and local_response.json()["removed"] is True

    # A real row at the weak key can still be removed without touching its alias target.
    with sqlite3.connect(database.db_path) as con:
        con.execute(
            "INSERT INTO verified_reference_identity (identity_key, title, status, result_json) "
            "VALUES (?, ?, 'error', '{}')",
            (alias, ref.get("title")),
        )
    assert remove().json()["removed"] is True
    remaining = asyncio.run(database.list_verified_references())
    assert {row["identity_key"] for row in remaining} == {target, "doi:10.9999/other"}
