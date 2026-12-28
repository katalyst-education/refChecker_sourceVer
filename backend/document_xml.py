"""Bounded XML member reads for uploaded office documents."""

from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

DOCUMENT_TEXT_XML_BYTES = 32 * 1024 * 1024


class DocumentXmlBudgetExceeded(ValueError):
    """An unpacked office XML part exceeds the reader's budget."""


def unpacks_in_steps(member: ZipInfo) -> bool:
    """zipfile unpacks BZIP2 and LZMA without a limit per read: a few hundred bytes can fill the memory."""
    return member.compress_type in (ZIP_STORED, ZIP_DEFLATED)


def read_unpacked_xml(archive: ZipFile, part: str, limit: int, *, format_name: str) -> bytes:
    member = archive.getinfo(part)
    if not unpacks_in_steps(member):
        raise DocumentXmlBudgetExceeded(f"The {format_name} file is compressed in a way that is not supported ({part}).")
    if member.file_size <= limit:
        # Metadata can reject early but does not replace a bounded read.
        with archive.open(member) as xml:
            data = xml.read(limit + 1)
        if len(data) <= limit:
            return data
    raise DocumentXmlBudgetExceeded(f"{format_name} unpacked XML exceeds the size limit ({part}).")
