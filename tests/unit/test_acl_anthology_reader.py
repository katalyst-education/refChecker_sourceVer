"""The reader of the ACL Anthology's XML files (small made-up collections, no network)."""
import gzip
import io
import json
import os
import tarfile
import time

import pytest
import requests

from refchecker.utils import acl_anthology_index as index_module
from refchecker.utils import acl_anthology_reader as reader
from refchecker.utils.acl_anthology_index import AnthologyIndex, AnthologyUnavailable

VENUES = json.dumps({'cl': {'acronym': 'CL', 'name': 'Computational Linguistics'}})
MODERN = r'''<?xml version='1.0' encoding='UTF-8'?>
<collection id="2099.demo">
  <volume id="main" type="proceedings">
    <!-- a comment -->
    <meta>
      <booktitle>Proceedings of the <fixed-case>D</fixed-case>emo
        Workshop</booktitle>
      <year>2099</year><venue>demo</venue>
    </meta>
    <paper id="0" type="frontmatter"><title>Front</title></paper>
    <paper id="1">
      <title><fixed-case>Ü</fixed-case>ber  <i>große</i>
        Modelle: <tex-math>\mathcal{R}^{2}</tex-math> &amp; <url>https://example.org</url> </title>
      <author id="zoe"><first>Zoé</first><last>Müller</last><variant script="hani"><first>某</first><last>甲</last></variant></author>
      <author><last>Mausam</last></author>
      <author><first/><last>Madonna</last></author>
      <editor><first>Not</first><last>Author</last></editor>
      <doi>10.1000/demo.1</doi>
    </paper>
    <paper id="2"><title>Withdrawn</title><retracted date="2099-01-01">why</retracted></paper>
    <paper id="3"><title>Deleted</title><removed date="2099-01-01">why</removed></paper>
    <paper id="4" type="backmatter"><title>Index</title></paper>
  </volume>
  <event id="demo-2099"><meta><title>Event</title></meta></event>
</collection>'''


def volume(collection='J99', volume_id='1', kind='journal', meta='', paper='', paper_id='7'):
    return (f'<collection id="{collection}"><volume id="{volume_id}" type="{kind}"><meta>'
            f'<booktitle>Volume title</booktitle>{meta}</meta><frontmatter><url>x</url></frontmatter>'
            f'<paper id="{paper_id}"><title>T</title>{paper}</paper></volume></collection>')


def archive(files, links=(), venues=VENUES):
    """A tar archive as GitHub builds it: everything below one top folder."""
    target = io.BytesIO()
    if venues is not None:
        files = {**files, 'data/json/venues.json': venues}
    with tarfile.open(fileobj=target, mode='w:gz') as tar:
        for name, content in files.items():
            data = content if isinstance(content, bytes) else content.encode('utf-8')
            member = tarfile.TarInfo(f'acl-anthology-abc/{name}')
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
        for name, goal in links:
            member = tarfile.TarInfo(f'acl-anthology-abc/{name}')
            member.type, member.linkname = tarfile.SYMTYPE, goal
            tar.addfile(member)
    target.seek(0)
    return target


def read(*collections):
    return reader.read_archive(archive({f'data/xml/{number}.xml': xml for number, xml in enumerate(collections)}))


# --- Records -------------------------------------------------------------------------------

def test_all_fields_of_a_paper_and_no_front_matter_or_deleted_papers():
    venue = 'Proceedings of the Demo Workshop'
    assert read(MODERN) == [
        ['2099.demo-main.1', 'Über große Modelle: ℛ2 & https://example.org', ['Zoé Müller', 'Mausam', 'Madonna'],
         2099, venue, 'https://aclanthology.org/2099.demo-main.1/', '10.1000/demo.1'],
        ['2099.demo-main.4', 'Index', [], 2099, venue, 'https://aclanthology.org/2099.demo-main.4/', None],
    ]


@pytest.mark.parametrize(('collection', 'volume_id', 'paper_id', 'expected'), [
    ('P18', '1', '7', 'P18-1007'), ('W18', '63', '10', 'W18-6310'), ('W03', '4', '2', 'W03-0402'),
    ('C69', '1', '1', 'C69-0101'), ('D19', '1', '1', 'D19-1001'), ('D19', '57', '2', 'D19-5702'),
    ('2022.acl', 'long', '42', '2022.acl-long.42'),
])
def test_old_and_new_identifiers(collection, volume_id, paper_id, expected):
    [record] = read(volume(collection, volume_id, paper_id=paper_id))
    assert (record[0], record[5]) == (expected, f'https://aclanthology.org/{expected}/')


@pytest.mark.parametrize(('kind', 'meta', 'paper', 'expected'), [
    ('journal', '<venue>cl</venue>', '', 'Computational Linguistics'),
    ('journal', '<venue>cl</venue><journal-title>Own Journal</journal-title>', '', 'Own Journal'),
    ('journal', '<venue>cl</venue>', '<journal>Paper Journal</journal>', 'Paper Journal'),
    ('journal', '<venue>unknown</venue>', '', 'Volume title'),
    ('proceedings', '<venue>cl</venue>', '<journal>Paper Journal</journal>', 'Volume title'),
])
def test_journal_papers_name_the_journal_and_others_the_volume(kind, meta, paper, expected):
    assert read(volume(kind=kind, meta=meta, paper=paper))[0][4] == expected


def test_a_volume_without_a_usable_year_still_lists_its_papers():
    assert [read(volume(meta=meta))[0][3] for meta in ('', '<year/>', '<year>1999</year>')] == [None, None, 1999]


@pytest.mark.parametrize(('formula', 'expected'), [
    ('O(n^2)', 'O(n2)'), ('^{\\circ}', '∘'), ('\\ell_{1}', 'ℓ1'), ('\\log \\pi', 'log 𝜋'), ('\\Delta', '𝛥'),
    ('\\mathbf{A-SEA}^3\\mathbf{L}', 'A-SEA3𝐋'), ('\\mathbb{S}\\mathbb{R}', '𝕊ℝ'), ('\\mathfrak{C}', 'ℭ'),
    ('\\mathrm{Wojood^{Relations}}', 'WojoodRelations'), ('{\\it Graph}', ' Graph'), ('L\\_2', 'L_2'),
    ('\\frac{1}{2}', '1⁄2'), ('50\\%', '50%'), ('\\left(x\\right)', '(x)'),
    ('\\unknown{a^2} x', '\\unknown{a^2} x'), ('', ''),
])
def test_formulas_become_unicode_and_unknown_commands_stay(formula, expected):
    assert reader.tex_to_text(formula) == expected


# --- Untrusted or damaged data -------------------------------------------------------------

@pytest.mark.parametrize('encoding', ['utf-8', 'utf-16'])
def test_a_file_that_declares_entities_is_refused(encoding, tmp_path):
    secret = tmp_path / 'secret'
    secret.write_text('secret')
    hostile = (f'<?xml version="1.0" encoding="{encoding}"?><!DOCTYPE collection [<!ENTITY a "aaaa">'
               f'<!ENTITY b "&a;&a;"><!ENTITY file SYSTEM "{secret.as_uri()}">]>'
               + volume('P01', paper='<doi>&b;&file;</doi>')).encode(encoding)
    with pytest.raises(ValueError, match='document type declarations'):
        read(hostile, volume('P02'))


def test_a_broken_paper_costs_only_itself():
    broken_paper = volume('P02').replace('</volume>', '<paper id="x"><title>Bad id</title></paper></volume>')
    assert [record[0] for record in read(volume('P01'), broken_paper)] == ['P01-1007', 'P02-1007']


def test_only_the_metadata_files_are_read():
    files = {'data/xml/a.xml': volume('P01'), 'data/xml/schema.rnc': 'x', 'data/xml/sub/b.xml': volume('P02'),
             'python/tests/data/xml/c.xml': volume('P03')}
    links = [('data/xml/link.xml', '/etc/passwd')]
    assert [record[0] for record in reader.read_archive(archive(files, links))] == ['P01-1007']


def test_an_archive_without_papers_or_beyond_the_size_limits_is_refused(monkeypatch):
    with pytest.raises(ValueError, match='no papers'):
        reader.read_archive(archive({'README.md': 'moved'}))
    monkeypatch.setattr(reader, 'MAX_UNPACKED_BYTES', 1000)
    with pytest.raises(ValueError, match='larger than'):
        reader.read_archive(archive({'data/xml/a.xml': volume(), 'other.bin': b'0' * 1000}))


# --- Download ------------------------------------------------------------------------------

class Response:
    def __init__(self, content=b'', status=200):
        self.content, self.status = content, status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def raise_for_status(self):
        if self.status != 200:
            raise requests.HTTPError(f'{self.status} error')

    def iter_content(self, size):
        for start in range(0, len(self.content), size):
            yield self.content[start:start + size]


@pytest.fixture
def directory(monkeypatch, tmp_path):
    """The real loader (conftest.py blocks it) with an empty data directory."""
    monkeypatch.setattr(index_module, '_downloaded_records', DOWNLOADED_RECORDS)
    monkeypatch.setattr(index_module, '_checkout_records', CHECKOUT_RECORDS)
    monkeypatch.setenv(index_module.DIR_ENV, str(tmp_path))
    return tmp_path


DOWNLOADED_RECORDS, CHECKOUT_RECORDS = index_module._downloaded_records, index_module._checkout_records


def serve(monkeypatch, answer):
    calls = []

    def get(url, **options):
        calls.append((url, options))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(reader.requests, 'get', get)
    return calls


def old_checkout(directory, collection='P05'):
    folder = directory / 'git' / 'data' / 'xml'
    folder.mkdir(parents=True)
    (folder / f'{collection}.xml').write_text(volume(collection), encoding='utf-8')
    (directory / 'git' / 'data' / 'json').mkdir()
    (directory / 'git' / reader.VENUES_FILE).write_text(VENUES, encoding='utf-8')


def test_the_download_becomes_the_index_and_leaves_no_other_file(monkeypatch, directory):
    calls = serve(monkeypatch, Response(archive({'data/xml/a.xml': volume('P01')}).getvalue()))
    assert AnthologyIndex.get().records[0][0] == 'P01-1007'
    assert [path.name for path in directory.iterdir()] == [index_module.INDEX_FILE]
    [(url, options)] = calls
    assert url.startswith('https://github.com/acl-org/acl-anthology/') and options['stream'] and options['timeout']


def damaged():
    return Response(archive({'data/xml/a.xml': os.urandom(5000)}).getvalue()[:-2000])


@pytest.mark.parametrize('answer', [
    requests.ConnectionError('offline'), requests.exceptions.ProxyError('proxy'), requests.Timeout('slow'),
    Response(status=503), Response(b'<html>login</html>'), damaged(),
], ids=['offline', 'proxy', 'timeout', 'http', 'no archive', 'cut off'])
def test_a_failed_download_is_unavailable_or_falls_back_to_the_old_checkout(monkeypatch, directory, answer):
    serve(monkeypatch, answer)
    with pytest.raises(AnthologyUnavailable, match='could not be downloaded'):
        AnthologyIndex.get()
    assert list(directory.iterdir()) == []
    AnthologyIndex.reset()
    old_checkout(directory)
    assert [record[0] for record in AnthologyIndex.get().records] == ['P05-1007']


def incomplete(end):
    """An archive of two collections whose unpacked form ends early, packed without a fault."""
    unpacked = gzip.decompress(archive({'data/xml/a.xml': volume('P01'), 'data/xml/b.xml': volume('P02')}).getvalue())
    return gzip.compress(unpacked[:end])


COMPLETE = archive({'data/xml/a.xml': volume('P01'), 'data/xml/b.xml': volume('P02')}).getvalue()


@pytest.mark.parametrize('content', [
    COMPLETE[:-1], COMPLETE[:-8], COMPLETE[:-12], COMPLETE[:-8] + bytes(8),
    incomplete(1024), incomplete(1024 + 100), incomplete(1536 + 50), incomplete(2048), incomplete(2560),
    *(archive({'data/xml/a.xml': volume('P01')}, venues=venues).getvalue() for venues in (
        '[]', '{"cl": []}', '{"cl": {"name": {"en": "CL"}}}', '{"cl": {"name": null}}', '{"cl": {"name": " "}}',
        '{"cl": {}}', '{}', '{"cl": ', None)),
    *(archive({'data/xml/a.xml': volume('P01'), 'data/xml/b.xml': xml}).getvalue() for xml in (
        '<collection id="P02"><volume>', '', '<html/>', '<collection/>', '<?xml version="1.0" encoding="x"?><collection id="P02"/>')),
], ids=['gzip length', 'gzip checksum', 'gzip data', 'wrong checksum', 'after an entry', 'in a header', 'in a file',
        'no end mark', 'half an end mark', 'venues are a list', 'a venue is a list', 'a name is an object',
        'a name is null', 'a name is empty', 'a venue without a name', 'no venue', 'venues are cut off',
        'no venues file', 'a collection is cut off', 'a collection is empty', 'a web page as a collection',
        'a collection without an ID', 'an unknown encoding'])
def test_an_incomplete_or_malformed_archive_never_replaces_the_index(monkeypatch, directory, content):
    serve(monkeypatch, Response(content))
    with pytest.raises(AnthologyUnavailable, match='could not be downloaded'):
        AnthologyIndex.get()
    assert list(directory.iterdir()) == []

    AnthologyIndex.reset()
    path = directory / index_module.INDEX_FILE
    stored = [['P09-1001', 'Complete', [], 2009, 'ACL', 'https://aclanthology.org/P09-1001/', None]]
    path.write_text(json.dumps({'format': index_module.INDEX_FORMAT, 'papers': stored}), encoding='utf-8')
    os.utime(path, (time.time() - 30 * 86400,) * 2)
    before = path.read_bytes()
    assert AnthologyIndex.get().records == stored
    assert path.read_bytes() == before


def test_the_complete_archive_is_accepted():
    assert [record[0] for record in reader.read_archive(io.BytesIO(COMPLETE))] == ['P01-1007', 'P02-1007']


@pytest.mark.parametrize('collections, expected', [(8, 10), (9, 9), (12, 12)])
def test_an_update_that_lost_many_papers_does_not_replace_the_index(monkeypatch, directory, collections, expected):
    def content(count):
        return Response(archive({f'data/xml/{n}.xml': volume(f'P{n:02}') for n in range(1, count + 1)}).getvalue())

    monkeypatch.setattr(index_module, '_refresh_seconds', lambda: 0)
    serve(monkeypatch, content(10))
    before = len(AnthologyIndex.get().records)
    AnthologyIndex.reset()
    serve(monkeypatch, content(collections))

    assert len(AnthologyIndex.get().records) * 10 == expected * before


def test_a_half_finished_checkout_is_no_data(monkeypatch, directory):
    serve(monkeypatch, requests.ConnectionError('offline'))
    (directory / 'git' / '.git').mkdir(parents=True)
    with pytest.raises(AnthologyUnavailable, match='offline'):
        AnthologyIndex.get()


def test_the_stored_index_is_newer_than_the_old_checkout(monkeypatch, directory):
    serve(monkeypatch, requests.ConnectionError('offline'))
    old_checkout(directory)
    path = directory / index_module.INDEX_FILE
    stored = ['P09-1001', 'Newer', [], 2009, 'ACL', 'https://aclanthology.org/P09-1001/', None]
    path.write_text(json.dumps({'format': index_module.INDEX_FORMAT, 'papers': [stored]}), encoding='utf-8')
    os.utime(path, (time.time() - 30 * 86400,) * 2)
    assert AnthologyIndex.get().records == [stored]


def test_size_and_time_of_a_download_are_limited(monkeypatch):
    serve(monkeypatch, Response(b'0' * 300_000))
    monkeypatch.setattr(reader, 'MAX_ARCHIVE_BYTES', 200_000)
    with pytest.raises(ValueError, match='larger than'):
        reader.download_archive(io.BytesIO())
    monkeypatch.setattr(reader, 'MAX_ARCHIVE_BYTES', 400_000)
    monkeypatch.setattr(reader, 'DOWNLOAD_SECONDS', -1)
    with pytest.raises(TimeoutError):
        reader.download_archive(io.BytesIO())
