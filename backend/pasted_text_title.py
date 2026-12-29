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
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from backend.database import get_data_dir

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
_ENTRY_START_RE = re.compile(r"^(\[\d{1,4}\]|\d{1,4}[.)]\s|\\bibitem)")
# LaTeX clean-up for titles (B12b). Deliberately conservative: only clear-cut
# LaTeX is rewritten, anything ambiguous (quote escapes such as C:\"abc" or
# \"hi\", plain braces like {x | x>0}, unknown commands) is left as typed.
_ACCENT_LETTER = r"(\\[ij](?![A-Za-z]) ?|[A-Za-z])"  # \i / \j: dotless i/j
# Braced forms are unambiguous: {\"u}, {\"\i}, \"{u}, \"{\i}.
_LATEX_BRACED_ACCENT_RE = re.compile(
    r"(?<!\\)\{\s*\\([\"'`^~])\s*" + _ACCENT_LETTER + r"\s*\}"
    r"|(?<!\\)\\([\"'`^~])\{\s*" + _ACCENT_LETTER + r"\s*\}"
)
# Bare form \"u: unescaped backslash, letter directly after the mark; skipped
# when the same mark closes again in that word (quote escape, not an accent).
_LATEX_BARE_ACCENT_RE = re.compile(r"(?<!\\)\\([\"'`^~])" + _ACCENT_LETTER)
_LATEX_COMBINING = {'"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303"}
_LATEX_FORMAT_CMD_RE = re.compile(
    r"(?<!\\)\\(?:textit|textbf|textsc|texttt|textrm|textsf|textsl|textup|textnormal|emph|underline)"
    r"\s*\{([^{}]*)\}"
)
_LATEX_FORMAT_DECL_RE = re.compile(
    r"(?<!\\)\{\s*\\(?:em|it|bf|sc|tt|rm|sf|sl|itshape|bfseries|scshape)(?![A-Za-z])\s*([^{}]*)\}"
)
_LATEX_ESCAPE_RE = re.compile(r"(?<!\\)\\([&%$#_])")
# Case-protection braces ({VerifAI}, {{BERT}}, Deep{N}ets, {Open-Source Search}):
# only plain word content (letters, digits, spaces, - ' . +) is unwrapped. Command
# arguments (\foo{Bar}), escaped braces (\{), math sub/superscripts (x_{i}) and
# symbolic content ({x | x>0}) are left as typed.
_PROTECTED_GROUP_RE = re.compile(r"\{([^\W_](?:[^\W_]|[\-'.+ ])*)\}")
_COMMAND_TAIL_RE = re.compile(r"\\[A-Za-z]*$")
_WORD_REST_RE = re.compile(r"\S*")


def _shorten(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    cut = text[: max_len - 1]
    space = cut.rfind(" ")
    if space > max_len // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:.-") + "\u2026"


def _accent(mark: str, letter: str) -> str:
    base = letter.strip().lstrip("\\")  # \i -> i, \j -> j
    return unicodedata.normalize("NFC", base + _LATEX_COMBINING[mark])


def _unwrap_formatting(text: str) -> str:
    for _ in range(5):  # unwrap nested \textbf{\emph{X}} from the inside out
        unwrapped = _LATEX_FORMAT_DECL_RE.sub(r"\1", _LATEX_FORMAT_CMD_RE.sub(r"\1", text))
        if unwrapped == text:
            break
        text = unwrapped
    return text


def _strip_protection_braces(text: str) -> str:
    def unwrap(m: "re.Match[str]") -> str:
        before = m.string[max(0, m.start() - 64):m.start()]
        if before.endswith(("_", "^")) or _COMMAND_TAIL_RE.search(before):
            return m.group(0)
        return m.group(1)

    for _ in range(5):  # {{X}} -> {X} -> X
        stripped = _PROTECTED_GROUP_RE.sub(unwrap, text)
        if stripped == text:
            break
        text = stripped
    return text


def _normalize_latex(text: str) -> str:
    """Resolve clear-cut LaTeX accents, formatting commands and escapes."""
    # Formatting first (\emph{\'E}tude), then accents, then formatting again (\emph{Caf\'{e}}).
    text = _unwrap_formatting(text)
    text = _LATEX_BRACED_ACCENT_RE.sub(
        lambda m: _accent(m.group(1) or m.group(3), m.group(2) or m.group(4)), text)

    def bare(m: "re.Match[str]") -> str:
        rest = _WORD_REST_RE.match(m.string, m.end()).group()
        return m.group(0) if m.group(1) in rest else _accent(m.group(1), m.group(2))

    text = _unwrap_formatting(_LATEX_BARE_ACCENT_RE.sub(bare, text))
    # Case-protection last; formatting once more for \textit{{VerifAI} Search}.
    text = _unwrap_formatting(_strip_protection_braces(text))
    return _LATEX_ESCAPE_RE.sub(r"\1", text)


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
    # BibTeX titles: resolve LaTeX first, then drop the case-protection braces.
    value = _normalize_latex(value).replace("{", "").replace("}", "")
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


def _reference_list_title(text: str) -> Optional[str]:
    """"Pasted text · N references" for a paste that starts with a references heading (V10).

    Such a paste is only a reference list, and its first entry is no name for
    it. Entries are counted as numbered/\\bibitem lines, otherwise as blocks
    separated by blank lines when there are several, otherwise as lines.
    """
    lines = [_WS_RE.sub(" ", raw).strip() for raw in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line), None)
    if start is None or not _HEADING_RE.match(lines[start]):
        return None
    body = lines[start + 1:]
    entries = [line for line in body if any(ch.isalnum() for ch in line)]
    if not entries:
        return None
    numbered = sum(1 for line in entries if _ENTRY_START_RE.match(line))
    blocks = sum(1 for i, line in enumerate(body) if line and (i == 0 or not body[i - 1]))
    count = numbered or (blocks if blocks > 1 else len(entries))
    return f"Pasted text \u00b7 {count} reference{'' if count == 1 else 's'}"


def derive_pasted_text_title(text: Optional[str], max_len: int = TITLE_MAX_LEN) -> str:
    """Short, human-readable title for a pasted body; fallback "Pasted Text"."""
    head = (text or "")[:_SCAN_CHARS]
    if not _BIBTEX_ENTRY_RE.search(head):
        listed = _reference_list_title(text or "")
        if listed:
            return listed
    candidate = _bibtex_title(head)
    if not candidate:
        line = _first_meaningful_line(head)
        candidate = _WS_RE.sub(" ", _normalize_latex(line)).strip() if line else None
    if not candidate:
        return PASTED_TEXT_TITLE
    return _shorten(candidate, max_len)


def paste_dir() -> Path:
    """Where pasted texts are stored: with the uploads, inside the persistent data folder."""
    return get_data_dir() / "uploads" / "texts"


def _former_paste_dir() -> Path:
    """Checks from before the move still name a file in here."""
    return Path(tempfile.gettempdir()) / "refchecker_texts"


def _is_paste_in(folder: Path, resolved: Path) -> bool:
    """Only server-written paste files, never arbitrary paths."""
    return resolved.parent == folder.resolve() and resolved.suffix == ".txt"


def is_former_paste(resolved: Path) -> bool:
    """A paste in the former folder. Anyone can create that one, so a link in its place does not count."""
    folder = _former_paste_dir()
    return not folder.is_symlink() and _is_paste_in(folder, resolved)


def _read_legacy_paste(paper_source: str) -> Optional[str]:
    try:
        is_file = os.path.isfile(paper_source)
    except (OSError, ValueError):
        is_file = False
    if is_file:
        try:
            resolved = Path(paper_source).resolve()
            if not any(_is_paste_in(folder, resolved) for folder in (paste_dir(), _former_paste_dir())):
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


def apply_display_titles(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Set the display title on every row of a check list (team list, folders)."""
    for row in rows:
        row["paper_title"] = display_pasted_text_title(row)
    return rows
