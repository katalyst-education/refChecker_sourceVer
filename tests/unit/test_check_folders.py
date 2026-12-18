import contextlib

import aiosqlite
import pytest

from backend import check_folders as cf


def override_current_user(monkeypatch, app, factory):
    """Override every live require_user: other tests reload backend.auth/main."""
    import sys

    from backend import folder_routes
    candidates = {sys.modules['backend.auth'].require_user, folder_routes.require_user,
                  getattr(sys.modules.get('backend.main'), 'require_user', None)}
    for dependency in candidates - {None}:
        monkeypatch.setitem(app.dependency_overrides, dependency, factory)

pytestmark = pytest.mark.anyio

SCHEMA = """
CREATE TABLE check_folders (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NULL,
  name TEXT NOT NULL, term TEXT NULL, note TEXT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE check_history (id INTEGER PRIMARY KEY, user_id INTEGER NULL, folder_id INTEGER NULL,
  status TEXT, paper_title TEXT, total_refs INTEGER, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  source_type TEXT, paper_source TEXT);
"""
CHECKS = [(1, 1, "completed"), (2, 1, "completed"), (3, 2, "completed"),
          (4, 1, "in_progress"), (5, None, "completed")]  # (id, user_id, status)


@contextlib.asynccontextmanager
async def make_db():
    async with aiosqlite.connect(":memory:") as db:
        await db.executescript(SCHEMA)
        await db.executemany(
            "INSERT INTO check_history (id, user_id, status, paper_title, total_refs) "
            "VALUES (?, ?, ?, 'paper', 3)", CHECKS)
        await db.commit()
        yield db


async def folder_of(db, check_id):
    async with db.execute("SELECT folder_id FROM check_history WHERE id = ?", (check_id,)) as cur:
        return (await cur.fetchone())[0]


async def test_move_is_all_or_nothing():
    async with make_db() as db:
        mine = (await cf.create_folder(db, 1, "Mine"))["id"]
        theirs = (await cf.create_folder(db, 2, "Theirs"))["id"]
        for bad in ([1, 3], [1, 4], [1, 999], [], list(range(1, 102))):
            with pytest.raises(cf.InvalidFolderChecks):
                await cf.move_checks(db, 1, mine, bad)
        with pytest.raises(cf.FolderNotFound):
            await cf.move_checks(db, 1, theirs, [1])
        assert await folder_of(db, 1) is None and await folder_of(db, 3) is None
        assert await cf.move_checks(db, 1, mine, [2, 1, 2]) == 2
        assert [c["id"] for c in await cf.list_folder_checks(db, 1, mine)] == [2, 1]


async def test_null_owner_is_exact_scope():
    async with make_db() as db:
        local = (await cf.create_folder(db, None, "Local"))["id"]
        await cf.create_folder(db, 1, "Mine")
        assert [f["name"] for f in await cf.list_folders(db, None)] == ["Local"]
        assert [f["name"] for f in await cf.list_folders(db, 1)] == ["Mine"]
        with pytest.raises(cf.FolderNotFound):
            await cf.move_checks(db, 1, local, [1])
        with pytest.raises(cf.FolderNotFound):
            await cf.rename_folder(db, 1, local, "x")
        with pytest.raises(cf.InvalidFolderChecks):
            await cf.move_checks(db, None, local, [1])
        assert await cf.move_checks(db, None, local, [5]) == 1
        assert (await cf.rename_folder(db, None, local, " Renamed "))["name"] == "Renamed"
        assert (await cf.list_folders(db, None))[0]["check_count"] == 1


async def test_check_lives_in_at_most_one_folder():
    async with make_db() as db:
        first = (await cf.create_folder(db, 1, "A"))["id"]
        second = (await cf.create_folder(db, 1, "B"))["id"]
        await cf.move_checks(db, 1, first, [1, 2])
        await cf.move_checks(db, 1, second, [1])
        assert [c["id"] for c in await cf.list_folder_checks(db, 1, first)] == [2]
        with pytest.raises(cf.InvalidFolderChecks):
            await cf.unlink_check(db, 1, first, 1)  # stale removal from the prior folder
        assert [c["id"] for c in await cf.list_folder_checks(db, 1, second)] == [1]


async def test_unlink_keeps_history_row():
    async with make_db() as db:
        folder = (await cf.create_folder(db, 1, "A"))["id"]
        await cf.move_checks(db, 1, folder, [1])
        with pytest.raises(cf.InvalidFolderChecks):
            await cf.unlink_check(db, 2, folder, 1)
        assert await folder_of(db, 1) == folder
        await cf.unlink_check(db, 1, folder, 1)
        assert await folder_of(db, 1) is None
        async with db.execute("SELECT COUNT(*) FROM check_history") as cur:
            assert (await cur.fetchone())[0] == len(CHECKS)
        assert await cf.list_folder_checks(db, 1, folder) == []


async def test_real_schema_and_folder_api_preserve_recent(tmp_path, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from backend.auth import UserInfo
    from backend.database import Database
    from backend.main import app
    from backend import main as api

    database = Database(str(tmp_path / "folders.db"))
    await database.init_db()
    first = await database.create_pending_check("Local", "local", "text", user_id=None)
    other = await database.create_pending_check("Foreign", "foreign", "text", user_id=42)
    async with aiosqlite.connect(database.db_path) as db:
        await db.execute("UPDATE check_history SET status = 'completed'")
        # Reconstruct a pre-feature schema while preserving pre-existing history rows.
        await db.execute("DROP INDEX idx_check_history_folder_id")
        await db.execute("ALTER TABLE check_history DROP COLUMN folder_id")
        await db.execute("DROP TABLE check_folders")
        await db.commit()
    await database.init_db()
    await database.init_db()
    async with aiosqlite.connect(database.db_path) as db:
        async with db.execute("SELECT id, folder_id FROM check_history ORDER BY id") as cur:
            assert await cur.fetchall() == [(first, None), (other, None)]
    monkeypatch.setattr(api, 'db', database)
    user_id = 0

    def user():
        return UserInfo(id=user_id, name="Fixture", provider="local")

    override_current_user(monkeypatch, app, user)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/folders", json={"name": "  "})).status_code == 422
        result = await client.post("/api/folders", json={"name": " Course ", "note": "Mine"})
        assert result.status_code == 201
        folder = result.json()
        assert folder["name"] == "Course"
        root = f"/api/folders/{folder['id']}"
        assert (await client.patch(root, json={"name": "New name"})).json()["name"] == "New name"
        assert (await client.put(root + "/checks", json={"check_ids": [first, other]})).status_code == 422
        assert (await client.get(root + "/checks")).json() == []
        assert (await client.put(root + "/checks", json={"check_ids": [first]})).json() == {"moved": 1}
        listing = await client.get("/api/folders")
        assert listing.json()[0]["check_count"] == 1
        assert listing.json()[0]["note"] == "Mine"
        detail = await database.get_check_by_id(first)
        assert "folder_id" not in detail
        assert (await client.get(f"/api/history/{first}")).status_code == 200
        assert "folder_id" not in (await client.get(f"/api/history/{first}")).json()
        assert "no-store" in listing.headers["cache-control"]
        assert "cookie" in listing.headers["vary"].lower()
        assert (await client.put(root + "/checks", json={"check_ids": [2**63]})).status_code == 422
        assert (await client.get(f"/api/folders/{2**63}/checks")).status_code == 422
        user_id = 42
        assert (await client.get(root + "/checks")).status_code == 404
        assert (await client.delete(f"{root}/checks/{first}")).status_code == 404
        user_id = 0
        assert (await client.delete(f"{root}/checks/{first}")).status_code == 204
        assert (await client.get(root + "/checks")).json() == []
        assert {item["id"] for item in await database.get_history()} == {first, other}


async def test_folder_report_exports_only_current_owner_members(tmp_path, monkeypatch):
    import io
    import zipfile

    from httpx import ASGITransport, AsyncClient

    from backend import export, main as api
    from backend.auth import UserInfo
    from backend.database import Database

    database = Database(str(tmp_path / "report.db"))
    await database.init_db()
    monkeypatch.setattr(api, "db", database)
    user_id = 0
    override_current_user(monkeypatch, api.app,
                          lambda: UserInfo(id=user_id, name="Fixture", provider="local"))
    own = await database.create_pending_check("Own completed paper", "local", "text")
    unfiled = await database.create_pending_check("Unfiled paper", "local", "text")
    foreign = await database.create_pending_check("Foreign paper", "local", "text", user_id=42)
    pending = await database.create_pending_check("Pending paper", "local", "text")
    async with aiosqlite.connect(database.db_path) as connection:
        folder_id = (await cf.create_folder(connection, None, "Course", "Private term", "Private note"))["id"]
        empty_id = (await cf.create_folder(connection, None, "Empty"))["id"]
        await connection.execute("UPDATE check_history SET status = 'completed' WHERE id != ?", (pending,))
        # Corrupt/cross-owner membership should not be exposed even if present.
        await connection.executemany("UPDATE check_history SET folder_id = ? WHERE id = ?",
                                     [(folder_id, own), (folder_id, foreign), (folder_id, pending)])
        await connection.commit()
    async with AsyncClient(transport=ASGITransport(app=api.app), base_url="http://test") as client:
        path = f"/api/folders/{folder_id}/export"
        assert (await client.get(path, params={"fmt": "csv"})).status_code == 422
        assert (await client.get(f"/api/folders/{empty_id}/export")).status_code == 404
        for fmt in ("html", "md", "docx"):
            report = await client.get(path, params={"fmt": fmt})
            assert report.status_code == 200
            assert report.headers["content-disposition"] == f'attachment; filename="Course.{fmt}"'
            assert "no-store" in report.headers["cache-control"]
            body = report.text if fmt != "docx" else zipfile.ZipFile(io.BytesIO(report.content)).read("word/document.xml").decode()
            assert "Own completed paper" in body
            assert not any(secret in body for secret in ("Foreign paper", "Pending paper", "Unfiled paper", "Private term", "Private note"))
        # The PDF engine is optional; the route must forward the format and the exact snapshot.
        def render_pdf(checks, **kwargs):
            assert [item["paper_title"] for item in checks] == ["Own completed paper"]
            return b"%PDF-test"
        monkeypatch.setattr(export, "render_batch_to_pdf", render_pdf)
        pdf = await client.get(path, params={"fmt": "pdf"})
        assert pdf.headers["content-type"] == "application/pdf"
        assert pdf.content == b"%PDF-test"
        user_id = 42
        assert (await client.get(path)).status_code == 404


async def test_folder_pdf_beyond_the_page_limit_is_refused_instead_of_cut_off(tmp_path, monkeypatch):
    import sys

    from httpx import ASGITransport, AsyncClient

    from backend import export, main as api
    from backend.auth import UserInfo
    from backend.database import Database
    from tests.unit.test_export_capabilities import paged_pdf_engine

    database = Database(str(tmp_path / "long-report.db"))
    await database.init_db()
    monkeypatch.setattr(api, "db", database)
    override_current_user(monkeypatch, api.app, lambda: UserInfo(id=0, name="Fixture", provider="local"))
    check_id = await database.create_pending_check("Long paper", "local", "text")
    async with aiosqlite.connect(database.db_path) as connection:
        folder_id = (await cf.create_folder(connection, None, "Course"))["id"]
        await connection.execute("UPDATE check_history SET status = 'completed', folder_id = ? WHERE id = ?",
                                 (folder_id, check_id))
        await connection.commit()
    async with AsyncClient(transport=ASGITransport(app=api.app), base_url="http://test") as client:
        path = f"/api/folders/{folder_id}/export"
        monkeypatch.setitem(sys.modules, "fitz", paged_pdf_engine(export.PDF_PAGE_LIMIT))
        complete = await client.get(path, params={"fmt": "pdf"})
        assert (complete.status_code, complete.content) == (200, b"page;" * export.PDF_PAGE_LIMIT)

        monkeypatch.setitem(sys.modules, "fitz", paged_pdf_engine(export.PDF_PAGE_LIMIT + 1))
        refused = await client.get(path, params={"fmt": "pdf"})
        assert refused.status_code == 422
        assert "content-disposition" not in refused.headers
        assert refused.json() == {"detail": (
            "This report is longer than the 200 pages a PDF export can hold. Choose HTML, Markdown or Word instead."
        )}
