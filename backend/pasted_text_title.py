"""Display titles for pasted-text checks (B12).

Pasted-text checks used to be titled with the literal "Pasted Text", so the
history could not tell several of them apart. The title is derived from the
pasted body instead: the BibTeX `title` field when the paste is BibTeX,
otherwise the first meaningful line, whitespace-normalised and shortened.
Empty or markup-only input keeps the generic fallback.

The derived title is a display label only. Analytics identity and usage events
keep the generic placeholder, so no pasted content reaches the usage log.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Mapping, Optional

PASTED_TEXT_TITLE = "Pasted Text"
TITLE_MAX_LEN = 60

# Only the head of a paste is inspected; titles come from the first lines.
_SCAN_CHARS = 16_000
_LEGACY_INLINE_MIN_LEN = 200  # same convention as the document-text endpoints

_WS_RE = re.compile(r"\s+")
_BIBTEX_ENTRY_RE = re.compile(r"@\s*[A-Za-z]+\s*[{(]")
_BIBTEX_TITLE_RE = re.compile(r"(?<![A-Za-z])title\s*=\s*", re.IGNORECASE)
_BIBTEX_FIELD_RE = re.compile(r"^[A-Za-z_-]+\s*=")
_HEADING_RE = re.compile(
    r"^(references|bibliography|literatur(verzeichnis)?|works cited|sources)\s*:?$",
    re.IGNORECASE,
)
_SKIP_PREFIXES = ("\\begin", "\\end", "%", "@")
_BIBITEM_RE = re.compile(r"^\\bibitem\s*(\[[^\]]*\])?\s*\{[^}]*\}\s*")
_ENUM_RE = re.compile(r"^(\[\d{1,4}\]|\d{1,4}[.)])\s+")


def _shorten(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    cut = text[: max_len - 1]
    space = cut.rfind(" ")
    if space > max_len // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:.-") + "\u2026"


def _bibtex_title(text: str) -> Optional[str]:
    if not _BIBTEX_ENTRY_RE.search(text):
        return None
    match = _BIBTEX_TITLE_RE.search(text)
    if not match:
        return None
    rest = text[match.end():]
    if rest.startswith("{"):
        depth, end = 0, len(rest)
        for i, ch in enumerate(rest):
            depth += ch == "{"
            depth -= ch == "}"
            if depth == 0:
                end = i
                break
        value = rest[1:end]
    elif rest.startswith('"'):
        end = rest.find('"', 1)
        value = rest[1:end if end > 0 else len(rest)]
    else:
        value = re.split(r"[,}\n]", rest, maxsplit=1)[0]
    value = value.replace("{", "").replace("}", "")
    return _WS_RE.sub(" ", value).strip() or None


def _first_meaningful_line(text: str) -> Optional[str]:
    for raw in text.splitlines():
        line = _WS_RE.sub(" ", raw).strip()
        if (not line or line.startswith(_SKIP_PREFIXES) or _HEADING_RE.match(line)
                or _BIBTEX_FIELD_RE.match(line) or line in ("}", ")")):
            continue
        line = _ENUM_RE.sub("", _BIBITEM_RE.sub("", line)).strip()
        if any(ch.isalnum() for ch in line):
            return line
    return None


def derive_pasted_text_title(text: Optional[str], max_len: int = TITLE_MAX_LEN) -> str:
    """Short, human-readable title for a pasted body; fallback "Pasted Text"."""
    head = (text or "")[:_SCAN_CHARS]
    candidate = _bibtex_title(head) or _first_meaningful_line(head)
    if not candidate:
        return PASTED_TEXT_TITLE
    return _shorten(_WS_RE.sub(" ", candidate).strip(), max_len)


def _paste_dir() -> Path:
    return (Path(tempfile.gettempdir()) / "refchecker_texts").resolve()


def _read_legacy_paste(paper_source: str) -> Optional[str]:
    try:
        is_file = os.path.isfile(paper_source)
    except (OSError, ValueError):
        is_file = False
    if is_file:
        try:
            resolved = Path(paper_source).resolve()
            # Only server-written paste files, never arbitrary paths.
            if resolved.parent != _paste_dir() or resolved.suffix != ".txt":
                return None
            with open(resolved, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read(_SCAN_CHARS)
        except (OSError, ValueError):
            return None
    if len(paper_source) > _LEGACY_INLINE_MIN_LEN and ("\n" in paper_source or " " in paper_source):
        return paper_source  # legacy: body stored inline in the record
    return None


def display_pasted_text_title(check: Mapping[str, Any]) -> Optional[str]:
    """Title to show for a stored check.

    Legacy pasted-text rows still titled "Pasted Text" get the derived label at
    read time (no migration); every other row keeps its stored title.
    """
    title = check.get("paper_title")
    if check.get("source_type") != "text" or title != PASTED_TEXT_TITLE:
        return title
    body = _read_legacy_paste(str(check.get("paper_source") or ""))
    return derive_pasted_text_title(body) if body else title
