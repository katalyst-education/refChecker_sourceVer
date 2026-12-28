from contextlib import nullcontext
from io import BytesIO
from unittest.mock import Mock
from zipfile import ZIP_BZIP2, ZIP_LZMA, ZipFile, ZipInfo

import pytest

from backend.document_xml import DocumentXmlBudgetExceeded, read_unpacked_xml


def test_xml_reader_bounds_the_stream_read_regardless_of_metadata():
    member = ZipInfo('content.xml')
    member.file_size = 3
    stream = Mock(wraps=BytesIO(b'<p>Hello</p>'))
    archive = Mock(spec=ZipFile)
    archive.getinfo.return_value = member
    archive.open.return_value = nullcontext(stream)

    with pytest.raises(DocumentXmlBudgetExceeded, match='ODT unpacked XML'):
        read_unpacked_xml(archive, 'content.xml', 4, format_name='ODT')

    stream.read.assert_called_once_with(5)


@pytest.mark.parametrize('compression', [ZIP_BZIP2, ZIP_LZMA])
def test_xml_reader_refuses_a_compression_that_unpacks_without_a_limit(compression):
    content = BytesIO()
    with ZipFile(content, 'w', compression) as archive:
        archive.writestr('content.xml', '<p>Hello</p>')
    with ZipFile(content) as archive, pytest.raises(DocumentXmlBudgetExceeded, match='compressed in a way'):
        read_unpacked_xml(archive, 'content.xml', 100, format_name='ODT')
