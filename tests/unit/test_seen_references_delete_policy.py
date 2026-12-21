import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend import auth, main
from backend.database import Database


REFERENCE = {"title": "Synthetic shared reference", "doi": "10.9999/shared", "status": "verified"}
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

    async def seed_library():
        await database.init_db()
        team = await database.create_team("Synthetic team", team_owner.id)
        check_id = await database.create_pending_check(
            paper_title="Synthetic team check", paper_source="fixture",
            source_type="text", user_id=team_owner.id,
        )
        assert await database.set_check_team(check_id, team["id"])
        await database.upsert_verified_reference(REFERENCE, check_id=check_id)
        await database.upsert_verified_reference({**REFERENCE, "doi": "10.9999/other"})

    asyncio.run(seed_library())
    monkeypatch.setattr(main, "db", database)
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


@pytest.mark.parametrize("method,path,kwargs,removed", DELETE_OPERATIONS)
def test_team_check_owner_cannot_delete_from_shared_cache(library, monkeypatch, method, path, kwargs, removed):
    app, database, team_owner = library
    app.dependency_overrides[main.require_user] = lambda: team_owner
    writes = []
    for operation in ("clear_verified_references", "delete_verified_reference"):
        write = AsyncMock(wraps=getattr(database, operation))
        monkeypatch.setattr(database, operation, write)
        writes.append(write)

    response = TestClient(app).request(method, path, **kwargs)

    assert response.status_code == 403
    for write in writes:
        write.assert_not_called()
    assert asyncio.run(database.count_verified_references()) == 2


@pytest.mark.parametrize("method,path,kwargs,removed", DELETE_OPERATIONS)
@pytest.mark.parametrize("role", ["admin", "local"])
def test_admin_and_single_user_can_delete_from_shared_cache(library, monkeypatch, method, path, kwargs, removed, role):
    app, database, _ = library
    if role == "admin":
        app.dependency_overrides[main.require_user] = lambda: main.UserInfo(id=17, provider="test", is_admin=True)
    else:
        monkeypatch.setattr(auth, "get_available_providers", lambda: [])

    response = TestClient(app).request(method, path, **kwargs)

    assert response.status_code == 200
    assert response.json()["removed"] == removed
    remaining = asyncio.run(database.list_verified_references())
    assert {row["doi"] for row in remaining} == ({"10.9999/other"} if removed is True else set())
