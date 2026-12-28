"""Reference files attached to a check: receiving, storing, assigning and deleting them.

The files lie under random names in one folder; the database holds everything
else. A re-check shares the stored files, so a file is deleted only once no
check uses it. The verification never reads any of this.

An assignment by the system is not stored but derived from the file and the
current references whenever the list is read, so it cannot go stale. Only the
user's own choice is stored, and it always wins.
"""

import asyncio
import json
import logging
import math
import os
import re
import shutil
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiosqlite

from .document_xml import unpacks_in_steps
from .reference_file_matching import EVIDENCE_VERSION, comparable, file_evidence, match_reference, same_reference, unreadable_evidence

logger = logging.getLogger(__name__)

_MB = 1024 * 1024
# Limits that an operator can set; 0 means none.
MAX_FILE_BYTES = int(os.environ.get("MAX_REFERENCE_FILE_BYTES", "0"))
MAX_FILES = int(os.environ.get("MAX_REFERENCE_FILES_PER_CHECK", "0"))
MAX_TOTAL_BYTES = int(os.environ.get("MAX_REFERENCE_UPLOAD_TOTAL_BYTES", "0"))
MAX_ARCHIVE_BYTES = int(os.environ.get("MAX_REFERENCE_ARCHIVE_BYTES", "0"))
# These protect the server and are far from what real files need.
MAX_DIRECTORY_BYTES = 2 * _MB
MIN_FREE_BYTES = 1024 * _MB
MAX_EXPANSION = 200  # Times the size of the ZIP, once it unpacks to more than this:
EXPANSION_FROM_BYTES = 200 * _MB
KINDS = {".pdf": "pdf", ".docx": "docx", ".html": "html", ".htm": "html"}

_CHUNK = _MB
_READ_SECONDS = 60
_TURN_SECONDS = 600
_ABANDONED_SECONDS = 24 * 3600
_STAGED = ".part"
_SNAPSHOT_FIELDS = ("title", "authors", "year", "doi", "cited_url")
_UNSUPPORTED = "Only PDF, DOCX and HTML files can be attached."


async def create_schema(db: aiosqlite.Connection) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS check_attachment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            check_id INTEGER NOT NULL REFERENCES check_history(id),
            stored_name TEXT NOT NULL,
            filename TEXT NOT NULL,
            kind TEXT NOT NULL,
            size INTEGER NOT NULL,
            archive_name TEXT,
            added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            evidence_json TEXT,
            user_choice INTEGER NOT NULL DEFAULT 0,
            ref_uid TEXT,
            ref_json TEXT
        )
    """)
    await db.execute("CREATE INDEX IF NOT EXISTS idx_check_attachment_check ON check_attachment(check_id)")
    # Every way of deleting a check takes its rows along; remove_unused_files() then deletes the files.
    await db.execute("""
        CREATE TRIGGER IF NOT EXISTS delete_check_attachments AFTER DELETE ON check_history
        BEGIN DELETE FROM check_attachment WHERE check_id = OLD.id; END
    """)


@asynccontextmanager
async def _connection(db_path: str, *, write: bool = False):
    async with aiosqlite.connect(db_path) as db:
        await db.execute("PRAGMA busy_timeout=5000")
        db.row_factory = aiosqlite.Row
        if write:
            await db.execute("BEGIN IMMEDIATE")
        yield db
        if write:
            await db.commit()


async def _fetch(db: aiosqlite.Connection, statement: str, *params) -> List[aiosqlite.Row]:
    async with db.execute(statement, params) as cursor:
        return list(await cursor.fetchall())


# ---- receiving an upload -----------------------------------------------


class _Refused(Exception):
    """One file cannot be attached; the message is shown to the user."""


@dataclass
class _Staged:
    path: Path
    filename: str
    kind: str
    size: int
    archive: Optional[str]


@dataclass
class Received:
    """Files written to disk that belong to no check yet, and those that were refused."""

    folder: Path
    room: float
    staged: List[_Staged] = field(default_factory=list)
    rejected: List[Dict[str, Optional[str]]] = field(default_factory=list)
    total: int = 0

    def refuse(self, name: str, reason: str, archive: Optional[str] = None) -> None:
        self.rejected.append({"name": name, "archive": archive, "reason": reason})

    def new_path(self) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        return self.folder / (uuid.uuid4().hex + _STAGED)

    def keep(self, path: Path, filename: str, kind: str, size: int, archive: Optional[str]) -> None:
        _require_valid(path, kind)
        self.staged.append(_Staged(path, filename, kind, size, archive))
        self.total += size

    def require_room(self) -> None:
        if len(self.staged) >= self.room:
            raise _Refused(_too_many())

    def require_size(self, size: int) -> None:
        if MAX_FILE_BYTES and size > MAX_FILE_BYTES:
            raise _Refused(f"The file is larger than {MAX_FILE_BYTES // _MB} MB.")
        if MAX_TOTAL_BYTES and self.total + size > MAX_TOTAL_BYTES:
            raise _Refused(f"More than {MAX_TOTAL_BYTES // _MB} MB in one upload are not possible.")

    def require_space(self, more: int) -> None:
        if shutil.disk_usage(self.folder).free - more < MIN_FREE_BYTES:
            raise _Refused("There is not enough space left on the server.")

    def discard(self) -> None:
        """Delete what was not attached. Attached files have been renamed and stay."""
        for staged in self.staged:
            staged.path.unlink(missing_ok=True)


def _too_many() -> str:
    return f"A check can have at most {MAX_FILES} reference files."


def parse_skip(value: Optional[str]) -> Dict[int, set]:
    """``{"1": [0, 2]}``: entries 0 and 2 of the second uploaded file, a ZIP, were removed before the upload."""
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        return {int(upload): {int(entry) for entry in entries} for upload, entries in parsed.items()}
    except (AttributeError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError("The selection of files could not be read.") from exc


def _display_name(name: Optional[str]) -> str:
    base = re.split(r"[/\\]", name or "")[-1]
    return "".join(char for char in base if char.isprintable())[-255:] or "file"


def _kind(name: str) -> Optional[str]:
    return KINDS.get(Path(name).suffix.lower())


def _has_huge_directory(path: Path) -> bool:
    """ZipFile() reads the whole directory into memory, which takes far more than its size in the file."""
    with open(path, "rb") as source:
        end = zipfile._EndRecData(source)  # As ZipFile() itself finds it, including ZIP64.
    return bool(end) and end[zipfile._ECD_SIZE] > MAX_DIRECTORY_BYTES


def _require_valid(path: Path, kind: str) -> None:
    with open(path, "rb") as source:
        start = source.read(4096)
    if not start:
        raise _Refused("The file is empty.")
    if kind == "pdf":
        valid = b"%PDF-" in start[:1024]
    elif kind == "html":
        valid = b"\0" not in start or start[:2] in (b"\xff\xfe", b"\xfe\xff")
    else:
        try:
            if _has_huge_directory(path):
                raise zipfile.BadZipFile("Too many entries")
            with zipfile.ZipFile(path) as document:
                valid = "word/document.xml" in document.namelist()
        except (zipfile.BadZipFile, NotImplementedError, ValueError, OSError):
            valid = False
    if not valid:
        raise _Refused(f"The file is not a valid {kind.upper()} file.")


async def receive(uploads: List[Any], skip: Dict[int, set], folder: Path, room: float) -> Received:
    """Write the uploaded files to disk. The caller attaches them or discards them."""
    received = Received(folder, room)
    path = None
    try:
        for number, upload in enumerate(uploads):
            name = _display_name(upload.filename)
            path = None
            try:
                if name.lower().endswith(".zip"):
                    path = received.new_path()
                    await _write(upload, path, received, _require_archive_size)
                    await asyncio.to_thread(_unpack, received, path, name, skip.get(number, set()))
                    path.unlink()
                    continue
                kind = _kind(name)
                if not kind:
                    raise _Refused(_UNSUPPORTED)
                received.require_room()
                path = received.new_path()
                size = await _write(upload, path, received, received.require_size)
                await asyncio.to_thread(received.keep, path, name, kind, size, None)
            except _Refused as exc:
                if path:
                    path.unlink(missing_ok=True)
                received.refuse(name, str(exc))
    except BaseException:
        if path:
            path.unlink(missing_ok=True)
        received.discard()
        raise
    return received


def _require_archive_size(size: int) -> None:
    if MAX_ARCHIVE_BYTES and size > MAX_ARCHIVE_BYTES:
        raise _Refused(f"The ZIP archive is larger than {MAX_ARCHIVE_BYTES // _MB} MB.")


async def _write(upload: Any, path: Path, received: Received, require_size) -> int:
    size = 0
    with open(path, "wb") as target:
        while chunk := await upload.read(_CHUNK):
            size += len(chunk)
            require_size(size)
            received.require_space(len(chunk))
            target.write(chunk)
    return size


def _unpack(received: Received, path: Path, archive: str, skip: set) -> None:
    try:
        if _has_huge_directory(path):
            raise _Refused("The ZIP archive has too many entries.")
        with zipfile.ZipFile(path) as source:
            members = source.infolist()
            most = received.total + max(EXPANSION_FROM_BYTES, MAX_EXPANSION * path.stat().st_size)
            wanted = [member for index, member in enumerate(members) if index not in skip and not _is_clutter(member)]
            if not wanted and not skip:
                raise _Refused("The ZIP archive has no files.")
            for member in wanted:
                try:
                    if received.total + member.file_size > most:
                        raise _Refused("The ZIP archive unpacks to far more than its size.")
                    _unpack_member(received, source, member, archive)
                except _Refused as exc:
                    received.refuse(_display_name(_member_name(member)), str(exc), archive)
    except (zipfile.BadZipFile, NotImplementedError, ValueError, OSError) as exc:
        raise _Refused("The ZIP archive could not be read.") from exc


def _member_name(member: zipfile.ZipInfo) -> str:
    """Many programs write UTF-8 names without saying so; zipfile then reads them as cp437."""
    if member.flag_bits & 0x800:
        return member.orig_filename
    try:
        return member.orig_filename.encode("cp437").decode("utf-8")
    except UnicodeError:
        return member.orig_filename


def _is_clutter(member: zipfile.ZipInfo) -> bool:
    """Folders and what operating systems add on their own."""
    parts = re.split(r"[/\\]", member.filename)
    return member.is_dir() or "__MACOSX" in parts or parts[-1] in {".DS_Store", "Thumbs.db", "desktop.ini"}


def _unpack_member(received: Received, source: zipfile.ZipFile, member: zipfile.ZipInfo, archive: str) -> None:
    # Files are stored under random names, so such a path could not write anywhere; it is refused all the same.
    name = _member_name(member)
    if name.startswith(("/", "\\")) or re.match(r"[A-Za-z]:", name) or ".." in re.split(r"[/\\]", name):
        raise _Refused("The path points outside the archive.")
    filename = _display_name(name)
    kind = _kind(filename)
    if not kind:
        raise _Refused(_UNSUPPORTED)
    if member.flag_bits & 0x1:
        raise _Refused("The file is password-protected.")
    if not unpacks_in_steps(member):
        raise _Refused("The file is compressed in a way that is not supported.")
    received.require_room()
    received.require_size(member.file_size)
    path = received.new_path()
    received.require_space(member.file_size)
    size = 0
    try:
        with source.open(member) as content, open(path, "wb") as target:
            # zipfile reads no more than the size checked above; a header that lies about it fails the checksum.
            while chunk := content.read(_CHUNK):
                size += len(chunk)
                target.write(chunk)
        received.keep(path, filename, kind, size, archive)
    except _Refused:
        path.unlink(missing_ok=True)
        raise
    except Exception as exc:  # Damaged or unsupported compression of this one entry.
        path.unlink(missing_ok=True)
        raise _Refused("The file could not be unpacked.") from exc


# ---- storing -----------------------------------------------------------


async def room_for(db_path: str, check_id: int) -> float:
    if not MAX_FILES:
        return math.inf
    async with _connection(db_path) as db:
        [row] = await _fetch(db, "SELECT COUNT(*) FROM check_attachment WHERE check_id = ?", check_id)
    return max(0, MAX_FILES - row[0])


async def attach(db_path: str, check_id: int, received: Received) -> Dict[str, Any]:
    """Give the received files to the check. Raises LookupError if it was deleted meanwhile."""
    added = 0
    if received.staged:
        async with _connection(db_path, write=True) as db:
            if not await _fetch(db, "SELECT 1 FROM check_history WHERE id = ?", check_id):
                raise LookupError("Check not found")
            [row] = await _fetch(db, "SELECT COUNT(*) FROM check_attachment WHERE check_id = ?", check_id)
            for staged in received.staged:
                if MAX_FILES and row[0] + added >= MAX_FILES:  # Another upload was faster.
                    received.refuse(staged.filename, _too_many(), staged.archive)
                    continue
                stored = staged.path.with_suffix("")
                await db.execute(
                    "INSERT INTO check_attachment (check_id, stored_name, filename, kind, size, archive_name) VALUES (?, ?, ?, ?, ?, ?)",
                    (check_id, stored.name, staged.filename, staged.kind, staged.size, staged.archive))
                # Within the transaction: remove_unused_files() waits for it and then finds the row.
                staged.path.rename(stored)
                added += 1
    return {"added": added, "rejected": received.rejected}


async def copy(db_path: str, from_check: int, to_check: int) -> None:
    """A re-check uses the same stored files and keeps the user's choices."""
    columns = "stored_name, filename, kind, size, archive_name, added_at, evidence_json, user_choice, ref_uid, ref_json"
    async with _connection(db_path, write=True) as db:
        await db.execute(f"INSERT INTO check_attachment (check_id, {columns}) SELECT ?, {columns} FROM check_attachment "
                         "WHERE check_id = ? ORDER BY id", (to_check, from_check))


async def get(db_path: str, check_id: int, attachment_id: int) -> Optional[Dict[str, Any]]:
    async with _connection(db_path) as db:
        rows = await _fetch(db, "SELECT * FROM check_attachment WHERE id = ? AND check_id = ?", attachment_id, check_id)
    return dict(rows[0]) if rows else None


async def remove(db_path: str, folder: Path, check_id: int, attachment_id: int) -> bool:
    async with _connection(db_path, write=True) as db:
        cursor = await db.execute("DELETE FROM check_attachment WHERE id = ? AND check_id = ?", (attachment_id, check_id))
        removed = cursor.rowcount > 0
    if removed:
        try:
            await remove_unused_files(db_path, folder)
        except (OSError, aiosqlite.Error) as exc:
            logger.warning("The file is removed from the check, but not deleted yet: %s", exc)
    return removed


async def remove_unused_files(db_path: str, folder: Path) -> None:
    """Delete stored files that no check uses any more, and uploads that were never finished."""
    if not folder.is_dir():
        return
    async with _connection(db_path, write=True) as db:
        used = {row[0] for row in await _fetch(db, "SELECT DISTINCT stored_name FROM check_attachment")}
        for path in list(folder.iterdir()):
            try:
                unfinished = path.suffix == _STAGED
                if path.name not in used and (not unfinished or time.time() - path.stat().st_mtime > _ABANDONED_SECONDS):
                    path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Could not delete the unused reference file %s: %s", path.name, exc)


# ---- reading the files -------------------------------------------------


def _new_reader() -> ThreadPoolExecutor:
    # One at a time: a small DOCX can need hundreds of MB while it is read.
    return ThreadPoolExecutor(max_workers=1, thread_name_prefix="reference-file")


_reader = _new_reader()
_reading: Dict[tuple, asyncio.Task] = {}


def read_in_background(db_path: str, folder: Path, check_id: int) -> None:
    key = (db_path, check_id)
    if key not in _reading:
        task = _reading[key] = asyncio.create_task(_read_files(db_path, folder, check_id))
        task.add_done_callback(lambda _: _reading.pop(key, None))


async def _read_files(db_path: str, folder: Path, check_id: int) -> None:
    try:
        async with _connection(db_path) as db:
            rows = await _fetch(db, "SELECT stored_name, kind, filename, evidence_json FROM check_attachment WHERE check_id = ?", check_id)
        rows = [row for row in rows if _stored_evidence(row) is None]
        for row in rows:
            evidence = await _evidence(folder / row["stored_name"], row["kind"], row["filename"])
            async with _connection(db_path, write=True) as db:
                await db.execute("UPDATE check_attachment SET evidence_json = ? WHERE stored_name = ?",
                                 (json.dumps(evidence), row["stored_name"]))
    except Exception as exc:
        logger.warning("Reading the reference files of check %s stopped: %s", check_id, exc)


async def _evidence(path: Path, kind: str, filename: str) -> Dict[str, Any]:
    """Read one file. Raises TimeoutError if it did not get its turn; it is then read another time."""
    global _reader
    loop, begun, pool = asyncio.get_running_loop(), asyncio.Event(), _reader

    def read() -> Dict[str, Any]:
        loop.call_soon_threadsafe(begun.set)
        return file_evidence(path, kind, filename)

    result = loop.run_in_executor(pool, read)
    turn = asyncio.ensure_future(begun.wait())
    await asyncio.wait({turn, result}, timeout=_TURN_SECONDS, return_when=asyncio.FIRST_COMPLETED)
    turn.cancel()
    if not begun.is_set():
        result.cancel()
        raise TimeoutError("The file did not get its turn")
    try:
        return await asyncio.wait_for(result, _READ_SECONDS)
    except TimeoutError:
        # The thread cannot be stopped; a new pool keeps the next files going.
        logger.warning("A reference file took longer than %s s to read", _READ_SECONDS)
        if _reader is pool:
            pool.shutdown(wait=False, cancel_futures=True)
            _reader = _new_reader()
        return unreadable_evidence(kind)


def _stored_evidence(row: Any) -> Optional[Dict[str, Any]]:
    """What was read from the file, or None if that is still to be done."""
    evidence = json.loads(row["evidence_json"] or "null")
    return evidence if evidence and evidence.get("version") == EVIDENCE_VERSION else None


# ---- assignment --------------------------------------------------------

_NO_LONGER_LISTED = "Its reference is no longer in the list."


async def describe(db_path: str, folder: Path, check: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The attached files of a check with the reference that each belongs to."""
    async with _connection(db_path) as db:
        rows = [dict(row) for row in await _fetch(db, "SELECT * FROM check_attachment WHERE check_id = ? ORDER BY id", check["id"])]
    if any(_stored_evidence(row) is None for row in rows):
        read_in_background(db_path, folder, check["id"])

    def described() -> List[Dict[str, Any]]:
        references, removed = comparable(_references(check)), comparable(_removed_references(check))
        return [_described(row, check, references, removed) for row in rows]

    return await asyncio.to_thread(described) if rows else []


def _described(row: Dict[str, Any], check: Dict[str, Any], references: List[Any], removed: List[Any]) -> Dict[str, Any]:
    match = _match(row, check, references, removed)
    return {
        "id": row["id"], "name": row["filename"], "type": row["kind"].upper(), "size": row["size"],
        "archive": row["archive_name"], "added_at": row["added_at"],
        "reference": match["candidates"][0] if match["state"] in {"assigned", "chosen"} else None, "match": match,
    }


def _match(row: Dict[str, Any], check: Dict[str, Any], references: List[Any], removed: List[Any]) -> Dict[str, Any]:
    """What the user chose, or how the file fits the references in the list and the removed ones, both comparable."""
    def result(state: str, reason: str, *candidates: str) -> Dict[str, Any]:
        return {"state": state, "reason": reason, "candidates": list(candidates)}

    if check.get("status") == "in_progress":
        return result("waiting", "The file is assigned when the check is finished.")
    if row["user_choice"]:
        if row["ref_uid"] is None:
            return result("cleared", "You removed the assignment.")
        uid = _chosen_reference(row, _references(check), check)
        return result("chosen", "You assigned this file.", uid) if uid else result("none", _NO_LONGER_LISTED)
    evidence = _stored_evidence(row)
    if evidence is None:
        return result("reading", "The file is being read.")
    if removed:  # Its file must not move to another version of the same work.
        best = match_reference(evidence, [*references, *removed])
        if best["state"] == "assigned" and best["candidates"][0] in {reference.uid for reference in removed}:
            return result("none", _NO_LONGER_LISTED)
    return match_reference(evidence, references)


def _references(check: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [ref for ref in check.get("results") or [] if isinstance(ref, dict) and ref.get("ref_uid")]


def _removed_references(check: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [removed["reference"] for removed in check.get("removed_references") or []]


def _chosen_reference(row: Dict[str, Any], references: List[Dict[str, Any]], check: Dict[str, Any]) -> Optional[str]:
    if any(ref["ref_uid"] == row["ref_uid"] for ref in references):
        return row["ref_uid"]
    if any(removed.get("ref_uid") == row["ref_uid"] for removed in _removed_references(check)):
        return None
    return same_reference(json.loads(row["ref_json"] or "{}"), comparable(references))


async def choose(db_path: str, check: Dict[str, Any], attachment_id: int, ref_uid: Optional[str]) -> Optional[Dict[str, Any]]:
    """Store the user's choice; None clears the assignment. Raises ValueError for an unknown reference."""
    reference = next((ref for ref in _references(check) if ref["ref_uid"] == ref_uid), None)
    if ref_uid is not None and reference is None:
        raise ValueError("This reference is not in the list of the check.")
    snapshot = json.dumps({key: reference.get(key) for key in _SNAPSHOT_FIELDS}) if reference else None
    async with _connection(db_path, write=True) as db:
        await db.execute("UPDATE check_attachment SET user_choice = 1, ref_uid = ?, ref_json = ? WHERE id = ? AND check_id = ?",
                         (ref_uid, snapshot, attachment_id, check["id"]))
    row = await get(db_path, check["id"], attachment_id)
    return _described(row, check, [], []) if row else None  # The user has chosen, nothing is compared.
