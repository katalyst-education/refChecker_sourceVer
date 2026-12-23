"""Bounded XML member reads for uploaded office documents."""

from zipfile import ZipFile

DOCUMENT_TEXT_XML_BYTES = 32 * 1024 * 1024


class DocumentXmlBudgetExceeded(ValueError):
    """An unpacked office XML part exceeds the reader's budget."""


def read_unpacked_xml(archive: ZipFile, part: str, limit: int, *, format_name: str) -> bytes:
    member = archive.getinfo(part)
    if member.file_size <= limit:
        # Metadata can reject early but does not replace a bounded read.
        with archive.open(member) as xml:
            data = xml.read(limit + 1)
        if len(data) <= limit:
            return data
    raise DocumentXmlBudgetExceeded(f"{format_name} unpacked XML exceeds the size limit ({part}).")
