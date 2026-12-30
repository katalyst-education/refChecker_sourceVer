"""Endpoints for the reference files of a check. Only its owner and admins may use them.

A check shared with a team does not share its files: they are usually
copyrighted texts that only their owner may keep.
"""

from pathlib import Path
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import check_attachments
from .auth import UserInfo, get_user_id_filter, require_user

CurrentUser = Annotated[UserInfo, Depends(require_user)]


class Assignment(BaseModel):
    ref_uid: Optional[str]


def limits() -> dict:
    """What the page tells the user; null means no limit."""
    return {"files": check_attachments.MAX_FILES or None, "file_bytes": check_attachments.MAX_FILE_BYTES or None,
            "total_bytes": check_attachments.MAX_TOTAL_BYTES or None}


def attachment_router(get_database, get_folder):
    router = APIRouter(prefix="/api/check/{check_id}/attachments")

    async def owned_check(check_id: int, user: UserInfo) -> dict:
        owner = None if user.is_admin else get_user_id_filter(user)
        check = await get_database().get_check_by_id(check_id, user_id=owner)
        if not check:
            raise HTTPException(404, "Check not found")
        return check

    async def owned_file(check_id: int, attachment_id: int, user: UserInfo) -> tuple[dict, dict]:
        check = await owned_check(check_id, user)
        row = await check_attachments.get(get_database().db_path, check_id, attachment_id)
        if not row:
            raise HTTPException(404, "File not found")
        return check, row

    @router.get("")
    async def list_files(check_id: int, user: CurrentUser):
        check = await owned_check(check_id, user)
        return {"files": await check_attachments.describe(get_database().db_path, get_folder(), check), "limits": limits()}

    @router.post("")
    async def add_files(check_id: int, user: CurrentUser, reference_files: Annotated[list[UploadFile], File()],
                        reference_skip: Annotated[Optional[str], Form()] = None):
        await owned_check(check_id, user)
        path = get_database().db_path
        try:
            skip = check_attachments.parse_skip(reference_skip)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        received = await check_attachments.receive(reference_files, skip, get_folder(), await check_attachments.room_for(path, check_id))
        try:
            return await check_attachments.attach(path, check_id, received)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        finally:
            received.discard()

    @router.delete("/{attachment_id}", status_code=204)
    async def remove_file(check_id: int, attachment_id: int, user: CurrentUser):
        await owned_file(check_id, attachment_id, user)
        await check_attachments.remove(get_database().db_path, get_folder(), check_id, attachment_id)
        return Response(status_code=204)

    @router.put("/{attachment_id}/reference")
    async def assign_file(check_id: int, attachment_id: int, body: Assignment, user: CurrentUser):
        check, _ = await owned_file(check_id, attachment_id, user)
        if check.get("status") == "in_progress":
            raise HTTPException(409, "Files can be assigned when the check is finished.")
        try:
            described = await check_attachments.choose(get_database().db_path, check, attachment_id, body.ref_uid)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not described:
            raise HTTPException(404, "File not found")
        return described

    @router.get("/{attachment_id}/file")
    async def read_file(check_id: int, attachment_id: int, user: CurrentUser, download: bool = False):
        _, row = await owned_file(check_id, attachment_id, user)
        path = Path(get_folder()) / row["stored_name"]
        if not path.is_file():
            raise HTTPException(404, "File no longer exists")
        # Foreign HTML must not run in the app, so only a PDF is ever shown.
        shown = row["kind"] == "pdf" and not download
        return FileResponse(
            path, filename=row["filename"], content_disposition_type="inline" if shown else "attachment",
            media_type="application/pdf" if row["kind"] == "pdf" else "application/octet-stream",
            headers={"Cache-Control": "private, no-store, max-age=0", "Vary": "Cookie", "X-Content-Type-Options": "nosniff"})

    return router
