"""Text extraction for uploaded Word documents."""

import re
from io import BytesIO
from pathlib import Path
from posixpath import join, normpath
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .document_xml import DOCUMENT_TEXT_XML_BYTES, read_unpacked_xml

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_SUPERSCRIPT_DIGITS = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_DOCUMENT = "word/document.xml"
_RAISED_POSITION = re.compile(r"\+?([0-9]+(?:\.[0-9]+)?)(?:mm|cm|in|pt|pc|pi)?")
# A small archive can unpack to far more than its upload size. Normal
# conversion reads only document.xml; the optional audit also reads styles.
_TEXT_XML_BYTES = DOCUMENT_TEXT_XML_BYTES
_AUDIT_PART_BYTES = _TEXT_XML_BYTES
_AUDIT_TOTAL_BYTES = 64 * 1024 * 1024


class _UnpackedBudget:
    """Counts unpacked bytes as they are read; the sizes in the archive header are not trusted."""

    def __init__(self):
        self.remaining = _AUDIT_TOTAL_BYTES

    def read(self, archive: ZipFile, part: str) -> bytes:
        limit = min(_AUDIT_PART_BYTES, self.remaining)
        data = read_unpacked_xml(archive, part, limit, format_name="DOCX")
        self.remaining -= len(data)
        return data


def extract_docx_text(path: Path) -> str:
    """Keep the plain-text view used for reference extraction and contexts."""
    return _paragraph_text(ET.fromstring(_read_document_bytes(path)))


def extract_docx_preview_text(path: Path) -> str:
    """Read the body and table paragraphs, retaining tabs and manual line breaks."""
    spacing = {"tab": "\t", "br": "\n", "cr": "\n"}
    paragraphs: list[list[str]] = []
    open_paragraphs: list[list[str]] = []

    # Text boxes can contain paragraphs inside paragraphs. Each text token
    # belongs only to the innermost open paragraph.
    with BytesIO(_read_document_bytes(path)) as xml:
        for event, node in ET.iterparse(xml, events=("start", "end")):
            tag = node.tag.rsplit("}", 1)[-1]
            if event == "start":
                if tag == "p":
                    paragraph: list[str] = []
                    paragraphs.append(paragraph)
                    open_paragraphs.append(paragraph)
                continue
            if tag == "p":
                open_paragraphs.pop()
            elif open_paragraphs:
                text = node.text if tag == "t" else spacing.get(tag)
                if text:
                    open_paragraphs[-1].append(text)
            node.clear()

    return "\n".join("".join(paragraph) for paragraph in paragraphs).strip()


def _read_document_bytes(path: Path) -> bytes:
    with ZipFile(path) as archive:
        return read_unpacked_xml(archive, _DOCUMENT, _TEXT_XML_BYTES, format_name="DOCX")


def extract_docx_citation_text(path: Path) -> tuple[str, bool]:
    """Return audit text and whether Word styles could hide raised digits."""
    budget = _UnpackedBudget()
    with ZipFile(path) as archive:
        root = _read_xml(archive, _DOCUMENT, budget)
        styles_may_superscript = _styles_may_superscript(archive, root, budget)
    for run in root.iter(f"{_W}r"):
        align = run.find(f"{_W}rPr/{_W}vertAlign")
        if align is not None and align.get(f"{_W}val") == "superscript":
            for node in run.findall(f"{_W}t"):
                if node.text:
                    node.text = node.text.translate(_SUPERSCRIPT_DIGITS)
    return _paragraph_text(root), styles_may_superscript


def _read_xml(archive: ZipFile, part: str, budget: _UnpackedBudget) -> ET.Element:
    return ET.fromstring(budget.read(archive, part))


def _styles_may_superscript(archive: ZipFile, document: ET.Element, budget: _UnpackedBudget) -> bool:
    names = set(archive.namelist())
    parts = {"word/styles.xml"} & names
    relationships = "word/_rels/document.xml.rels"
    if relationships in names:
        for relation in _read_xml(archive, relationships, budget).iter(f"{_REL}Relationship"):
            if relation.get("Type", "").rsplit("/", 1)[-1] in {"styles", "stylesWithEffects"}:
                target = relation.get("Target")
                if relation.get("TargetMode") == "External" or not target:
                    return True
                parts.add(normpath(join("word", unquote(target))).lstrip("/"))
    # Check reachable rules, not Word's effective cascade: a possible raise
    # suffices to abstain even if another rule might override it.
    pending = {ref.get(f"{_W}val") for tag in ("rStyle", "pStyle", "tblStyle")
               for ref in document.iter(f"{_W}{tag}")}
    styles = {}
    for part in sorted(parts):
        root = _read_xml(archive, part, budget)
        if any(_has_superscript_rule(default) for default in root.iter(f"{_W}docDefaults")):
            return True
        for style in root.iter(f"{_W}style"):
            style_id = style.get(f"{_W}styleId")
            styles.setdefault(style_id, []).append(style)
            if style.get(f"{_W}default") in {"1", "true", "on"}:
                pending.add(style_id)

    seen = set()
    while pending:
        style_id = pending.pop()
        if style_id in seen:
            continue
        if style_id is None or style_id not in styles:
            return True
        seen.add(style_id)
        for style in styles[style_id]:
            if _has_superscript_rule(style):
                return True
            pending.update(ref.get(f"{_W}val") for ref in style.findall(f"{_W}basedOn"))
    return False


def _has_superscript_rule(root: ET.Element) -> bool:
    if any(align.get(f"{_W}val") == "superscript" for align in root.iter(f"{_W}vertAlign")):
        return True
    # Positive half-point offsets (or explicit units) also raise a glyph.
    for node in root.iter(f"{_W}position"):
        match = _RAISED_POSITION.fullmatch(node.get(f"{_W}val", ""))
        if match and float(match[1]) > 0:
            return True
    return False


def _paragraph_text(root: ET.Element) -> str:
    return "\n".join(
        "".join(node.text or "" for node in paragraph.iter(f"{_W}t"))
        for paragraph in root.iter(f"{_W}p")
    )
