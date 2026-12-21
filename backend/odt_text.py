"""Text extraction for uploaded OpenDocument text files."""

from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .document_xml import DOCUMENT_TEXT_XML_BYTES, read_unpacked_xml

_ODT_XML_BYTES = DOCUMENT_TEXT_XML_BYTES


def extract_odt_text(path: Path) -> str:
    """Extract non-empty text nodes from the bounded content.xml member."""
    with ZipFile(path) as archive:
        xml = read_unpacked_xml(archive, "content.xml", _ODT_XML_BYTES, format_name="ODT")
    return "\n".join(el.text for el in ET.fromstring(xml).iter() if el.text and el.text.strip())
