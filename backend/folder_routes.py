"""Private check folder endpoints; sharing and check deletion stay separate."""

from contextlib import asynccontextmanager
from typing import Annotated

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, Field, StrictInt, StringConstraints

from . import check_folders
from .auth import UserInfo, get_user_id_filter, require_user

FolderName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
SQLiteId = Annotated[int, Path(gt=0, le=check_folders.MAX_SQLITE_ID)]
CheckId = Annotated[StrictInt, Field(gt=0, le=check_folders.MAX_SQLITE_ID)]
CurrentUser = Annotated[UserInfo, Depends(require_user)]


class FolderRename(BaseModel):
    name: FolderName


class FolderCreate(FolderRename):
    term: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=1000)


class FolderMove(BaseModel):
    check_ids: list[CheckId] = Field(min_length=1, max_length=check_folders.MAX_MOVE_IDS)


def folder_router(get_database):
    router = APIRouter(prefix="/api/folders")

    @asynccontextmanager
    async def connection():
        async with aiosqlite.connect(get_database().db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            yield db

    async def run(operation, user, *args, write=False):
        async with connection() as db:
            try:
                result = await operation(db, get_user_id_filter(user), *args)
                if write:
                    await db.commit()
                return result
            except check_folders.FolderNotFound as exc:
                raise HTTPException(404, "Folder not found") from exc
            except check_folders.InvalidFolderChecks as exc:
                status = 404 if operation is check_folders.unlink_check else 422
                raise HTTPException(status, "Checks must be owned and completed" if status == 422 else "Check not found") from exc

    @router.get("")
    async def list_folders(user: CurrentUser):
        return await run(check_folders.list_folders, user)

    @router.post("", status_code=201)
    async def create_folder(body: FolderCreate, user: CurrentUser):
        return await run(check_folders.create_folder, user, body.name, body.term, body.note, write=True)

    @router.patch("/{folder_id}")
    async def rename_folder(folder_id: SQLiteId, body: FolderRename, user: CurrentUser):
        return await run(check_folders.rename_folder, user, folder_id, body.name, write=True)

    @router.get("/{folder_id}/checks")
    async def list_checks(folder_id: SQLiteId, user: CurrentUser):
        return await run(check_folders.list_folder_checks, user, folder_id)

    @router.put("/{folder_id}/checks")
    async def move_checks(folder_id: SQLiteId, body: FolderMove, user: CurrentUser):
        return {"moved": await run(check_folders.move_checks, user, folder_id, body.check_ids, write=True)}

    @router.delete("/{folder_id}/checks/{check_id}", status_code=204)
    async def unlink_check(folder_id: SQLiteId, check_id: SQLiteId, user: CurrentUser):
        await run(check_folders.unlink_check, user, folder_id, check_id, write=True)
        return Response(status_code=204)

    return router
