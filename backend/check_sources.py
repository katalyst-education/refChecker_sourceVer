"""Deleting the document of a deleted check: the upload or pasted text and what was made from it.

In doubt a file stays. Only a file that the server stored itself is deleted, and only once
no other check names it. Nothing here looks for files left behind by earlier versions.
"""

import asyncio
import logging
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import aiosqlite

from refchecker.utils.cache_utils import cache_key_for_spec

from .database import get_data_dir
from .pasted_text_title import former_paste_dir

logger = logging.getLogger(__name__)

# Uploads whose text is stored next to them, as "<upload>.<ext>.txt".
CONVERTIBLE_SUFFIXES = {".docx", ".odt", ".rtf", ".md", ".markdown", ".html", ".htm"}
_PASTE = re.compile(r"pasted_[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\.txt")
_IMAGES = {r"(thumbnail|preview|page_\d{4,})\.png": None}


def _is_converted(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in CONVERTIBLE_SUFFIXES


def _upload(path: str) -> str:
    """The upload itself if this is the text converted from it, otherwise the same path."""
    stem, suffix = os.path.splitext(path)
    return stem if suffix.lower() == ".txt" and _is_converted(stem) else path


def _real(path: str) -> str:
    try:
        return os.path.realpath(path)
    except (OSError, ValueError):
        return ""


def _identity(path: str) -> set:
    """Two paths that share an entry are taken for the same document.

    Stored names are unique, so the name alone is enough, wherever the folder was.
    """
    return {unicodedata.normalize("NFC", _upload(name)).casefold() for name in (os.path.basename(path), _real(path) or path)}


def _stored_file(path: str, source_type: str) -> Optional[Path]:
    """The file if the server stored it: never a user's own file or a folder.

    The path must name it directly. Only the data or temp folder itself may be reached
    through a link; below that, a link or ".." makes the resolved path differ.
    """
    try:
        for folder in (get_data_dir() / "uploads", former_paste_dir()):
            root = folder.parent.resolve()
            for spelling in (folder.parent, root):
                if not Path(path).is_relative_to(spelling / folder.name):
                    continue
                inside = Path(path).relative_to(spelling)
                if folder.name == "uploads":
                    # Reference files are shared and deleted by check_attachments.
                    ours = len(inside.parts) > 1 and inside.parts[1].casefold() != "attachments"
                else:  # Anyone can put files here.
                    ours = source_type == "text" and len(inside.parts) == 2 and _PASTE.fullmatch(inside.name)
                stored = root / inside
                if ours and stored.is_file() and Path(path).resolve(strict=True) == stored:
                    return stored
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _delete(checks: List[Mapping[str, Any]], named: List[str], protected: List[Path], own_cache: bool) -> Dict[str, Any]:
    used = set().union(*map(_identity, named))
    databases = {path.resolve() for path in protected}
    numbers = "|".join(str(check["id"]) for check in checks)
    made = {"paper_text": {rf"({numbers})(\.txt|\.txt\.tmp|\.gen\.pdf)": None},
            "annotated": {rf"({numbers})-(corrections|highlighted)\.pdf": None}} if own_cache else {}
    entries = []
    for check in checks:
        # A link never names a file of the server.
        document = check["paper_source"] if check["source_type"] in ("file", "text") else None
        for source in filter(None, (document, check["bibliography_source_path"])):
            if _identity(source) & used:
                continue
            upload = _upload(source)
            for path in {source, upload, upload + ".txt"} if _is_converted(upload) else {source}:
                stored = _stored_file(path, check["source_type"])
                if not stored or stored in databases:
                    continue
                entry = cache_key_for_spec(path)  # Differs once the file is gone.
                if entry.startswith("file_"):
                    entries.append(re.escape(entry))
                try:
                    stored.unlink()
                except OSError as exc:  # Its text would name the file.
                    logger.warning("Could not delete a stored file of check %s: %s", check["id"], type(exc).__name__)
    if entries:
        made["|".join(entries)] = _IMAGES
    return made


async def delete_unused(
    db_path: str, checks: List[Mapping[str, Any]], protected: List[Path], own_cache: bool,
) -> Tuple[Dict[str, Any], List[Path]]:
    """Delete the stored documents of these deleted checks that no check uses any more.

    Returns the texts and images made from them, as a layout for scan_cache_dir(), and the documents still used.
    """
    async with aiosqlite.connect(db_path) as db:
        await db.execute("PRAGMA busy_timeout=5000")
        # Neither a link nor a text stored in the row itself is a path.
        async with db.execute(
            "SELECT paper_source FROM check_history WHERE length(paper_source) <= 4096 "
            "AND paper_source NOT LIKE 'http://%' AND paper_source NOT LIKE 'https://%' "
            "UNION SELECT bibliography_source_path FROM check_history WHERE bibliography_source_path <> ''"
        ) as cursor:
            named = [row[0] for row in await cursor.fetchall()]
    made = await asyncio.to_thread(_delete, checks, named, protected, own_cache)
    return made, [Path(real) for real in map(_real, named) if real]
