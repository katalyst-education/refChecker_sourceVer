"""Text extraction for uploaded OpenDocument text files."""

from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .document_xml import DOCUMENT_TEXT_XML_BYTES, read_unpacked_xml

_ODT_XML_BYTES = DOCUMENT_TEXT_XML_BYTES
_SPACES = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}c"
# Comments, deleted text, the mark of a footnote, and the data and alternative texts of images.
_SKIPPED = {"annotation", "tracked-changes", "note-citation", "binary-data", "desc"}


def extract_odt_text(path: Path) -> str:
    """One line for each paragraph of the bounded content.xml member that has text."""
    with ZipFile(path) as archive:
        xml = read_unpacked_xml(archive, "content.xml", _ODT_XML_BYTES, format_name="ODT")
    paragraphs: list[list[str]] = []
    _collect(ET.fromstring(xml), None, paragraphs)
    return "\n".join(text for text in map("".join, paragraphs) if text.strip())


def _collect(node: ET.Element, paragraph: list[str] | None, paragraphs: list[list[str]]) -> None:
    """Add text to the innermost paragraph; footnotes and text boxes have paragraphs of their own."""
    label: list[str] = []
    name = _name(node)
    if name in ("p", "h"):
        paragraph = []
        paragraphs.append(paragraph)
    if paragraph is not None:
        if name == "s":
            paragraph.append(" " * min(int(node.get(_SPACES) or 1), 100))
        elif name in ("tab", "line-break"):
            paragraph.append("\t" if name == "tab" else "\n")
        paragraph.append(_spaces(node.text))
    for child in node:
        if _name(child) == "number":
            # The printed number of a heading, or of the list item that follows.
            label = [_spaces(child.text), " "]
            if paragraph is not None:
                paragraph += label
                label = []
        elif _name(child) not in _SKIPPED and not child.tag.endswith("svg-compatible:1.0}title"):
            before = len(paragraphs)
            _collect(child, paragraph, paragraphs)
            if label and len(paragraphs) > before:
                paragraphs[before][:0] = label
                label = []
        if paragraph is not None:
            paragraph.append(_spaces(child.tail))


def _name(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _spaces(text: str | None) -> str:
    return re.sub(r"[ \t\r\n]+", " ", text or "")
