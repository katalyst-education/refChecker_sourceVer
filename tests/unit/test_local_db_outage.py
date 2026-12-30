"""A local database that cannot be read is a source that did not answer, not a miss.

Offline: temporary SQLite files that are really locked, damaged or incomplete,
and fake online sources that count what they are asked.
"""

import asyncio
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend import database
from backend import refchecker_wrapper as wrapper
from backend.database import Database
from backend.refchecker_wrapper import ProgressRefChecker
from backend.reference_status import is_source_unavailable
from refchecker.checkers import local_semantic_scholar
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.utils import provider_http
from refchecker.utils.database_config import DATABASE_LOOKUP_ORDER

HELD = {'title': 'Attention is all you need', 'authors': ['Ashish Vaswani'], 'year': 2017}
MISSING = {'title': 'A paper no database has ever held', 'authors': ['Nobody Known'], 'year': 2021}
MISSING_WITH_DOI = {**MISSING, 'doi': '10.1234/never.registered'}
ONLINE = (
    'arxiv_citation', 'semantic_scholar', 'openalex', 'crossref', 'datacite', 'springer_nature', 'open_library',
    'econbiz', 'dnb', 'tib', 'zdb', 'google_books', 'openreview', 'dblp', 'acl_anthology', 'paperclip',
)


def _create_database(path, *, complete=False):
    with sqlite3.connect(path) as connection:
        connection.executescript('''
            CREATE TABLE papers (
                paperId TEXT PRIMARY KEY, title TEXT, normalized_paper_title TEXT, year INTEGER, authors TEXT,
                venue TEXT, externalIds_DOI TEXT, externalIds_ArXiv TEXT, url TEXT, source_url TEXT);
            CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT);
            CREATE INDEX idx_papers_normalized_title ON papers(normalized_paper_title);
            CREATE INDEX idx_papers_doi ON papers(externalIds_DOI);
            CREATE INDEX idx_papers_arxiv ON papers(externalIds_ArXiv);
        ''')
        connection.execute(
            'INSERT INTO papers (paperId, title, normalized_paper_title, year, authors) VALUES (?, ?, ?, ?, ?)',
            ('held', HELD['title'], 'attentionisallyouneed', 2017, json.dumps([{'name': 'Ashish Vaswani'}])))
        if complete:
            connection.execute("INSERT INTO metadata VALUES ('last_release_id', '2026-12-01')")
    connection.close()


class _Online:
    """An online source: finds the works it holds and counts its lookups."""

    def __init__(self, *held):
        self.held = {reference['title'] for reference in held}
        self.lookups = []

    def verify_reference(self, reference):
        self.lookups.append(reference['title'])
        if reference['title'] not in self.held:
            return None, [], None
        return ({'title': reference['title'], 'authors': [{'name': name} for name in reference['authors']],
                 'year': reference['year']}, [], 'https://example.test/work')


@pytest.fixture
def hybrid(tmp_path):
    opened = []

    def build(*names, complete=False, **online):
        paths = {}
        for name in names:
            paths[name] = str(tmp_path / f'{name}.db')
            _create_database(paths[name], complete=complete)
        checker = EnhancedHybridReferenceChecker(db_paths=paths)
        assert len(checker.local_db_checkers) == len(names)
        for name in ONLINE:
            setattr(checker, name, online.get(name))
        checker.retry_base_delay = 0
        opened.append(checker)
        return checker

    yield build
    for checker in opened:
        for _key, _label, local in checker.local_db_checkers:
            local.close()


def _local(checker, name):
    return next(local for key, _label, local in checker.local_db_checkers if key == f'local_{name}')


def _lock(local):
    # A rollback-journal database: in WAL mode a writer does not block readers.
    local.conn.execute('PRAGMA journal_mode=DELETE')
    local.conn.execute('PRAGMA busy_timeout=20')
    writer = sqlite3.connect(local.db_path, check_same_thread=False)
    writer.execute('BEGIN EXCLUSIVE')
    return writer.close


def _drop_table(local):
    with sqlite3.connect(local.db_path) as other:
        other.execute('DROP TABLE papers')
    other.close()


def _overwrite(local, first_page, pages=None):
    page_size = local.conn.execute('PRAGMA page_size').fetchone()[0]
    count = local.conn.execute('PRAGMA page_count').fetchone()[0]
    with open(local.db_path, 'r+b') as file:
        file.seek((first_page - 1) * page_size)
        file.write(b'\xa5' * page_size * (pages or count - first_page + 1))


def _damage_file(local):
    _overwrite(local, 2)


def _damage_title_index(local):
    """Only the title lookup fails; DOI lookups are still answered."""
    root = local.conn.execute(
        "SELECT rootpage FROM sqlite_master WHERE name = 'idx_papers_normalized_title'").fetchone()[0]
    _overwrite(local, root, 1)


OUTAGES = {'locked': _lock, 'table missing': _drop_table, 'file damaged': _damage_file,
           'only the title lookup fails': _damage_title_index}
outages = pytest.mark.parametrize('fail', OUTAGES.values(), ids=OUTAGES.keys())


@outages
@pytest.mark.parametrize('reference', [MISSING, MISSING_WITH_DOI], ids=['title', 'DOI'])
def test_a_local_outage_is_reported_as_an_unavailable_source(hybrid, fail, reference):
    online = _Online()
    checker = hybrid('s2', openalex=online)
    release = fail(_local(checker, 's2'))

    data, findings, _url = checker.verify_reference(dict(reference))

    assert data is None
    assert findings[0]['verification_reason'] == 'provider_failure'
    assert findings[0]['sources_failed'] == ['local_s2']
    assert findings[0]['sources_negative'] == 1
    assert 'checker failures: local Semantic Scholar DB: ' in findings[0]['error_details']
    assert is_source_unavailable({'status': 'unverified', 'errors': findings})
    assert not any(key.startswith('_') for key in findings[0])
    assert online.lookups == [MISSING['title']]
    if release:
        release()


@pytest.mark.parametrize('name', DATABASE_LOOKUP_ORDER)
def test_every_local_database_reports_its_outage(hybrid, name):
    checker = hybrid(*DATABASE_LOOKUP_ORDER)
    _damage_title_index(_local(checker, name))

    _data, findings, _url = checker.verify_reference(dict(MISSING))

    assert findings[0]['sources_failed'] == [f'local_{name}']
    assert findings[0]['sources_negative'] == len(DATABASE_LOOKUP_ORDER) - 1


@outages
def test_another_source_still_verifies_the_work_during_the_outage(hybrid, fail):
    expected = hybrid(semantic_scholar=_Online(HELD)).verify_reference(dict(HELD))
    online = _Online(HELD)
    checker = hybrid('s2', complete=True, semantic_scholar=online)
    release = fail(_local(checker, 's2'))

    assert checker.verify_reference(dict(HELD)) == expected
    assert expected[0]['title'] == HELD['title'] and expected[1] == []
    assert online.lookups == [HELD['title']]
    if release:
        release()


class _ArXivWithoutAnswer(_Online):
    def is_arxiv_reference(self, reference):
        return 'arxiv.org' in (reference.get('url') or '')

    def extract_arxiv_id(self, reference):
        return '1706.03762', None


def test_semantic_scholar_is_still_asked_for_an_arxiv_reference(hybrid):
    online = _Online(HELD)
    checker = hybrid('s2', semantic_scholar=online, arxiv_citation=_ArXivWithoutAnswer())
    _damage_title_index(_local(checker, 's2'))

    data, _findings, _url = checker.verify_reference({**HELD, 'url': 'https://arxiv.org/abs/1706.03762'})

    assert online.lookups == [HELD['title']]
    assert data['title'] == HELD['title']


def test_another_local_database_still_verifies_the_work(hybrid):
    checker = hybrid('s2', 'openalex')
    _damage_title_index(_local(checker, 's2'))

    data, findings, _url = checker.verify_reference(dict(HELD))

    assert data['_matched_checker'] == 'local_openalex'
    assert not [finding for finding in findings if finding.get('error_type')]


@pytest.mark.parametrize('complete', [False, True], ids=['partial', 'complete snapshot'])
def test_an_answered_lookup_without_match_stays_a_miss(hybrid, complete):
    online = _Online()
    checker = hybrid('s2', complete=complete, semantic_scholar=online)

    for _round in range(2):
        _data, findings, _url = checker.verify_reference(dict(MISSING))
        assert findings[0]['verification_reason'] == 'no_match'
        assert 'sources_failed' not in findings[0]
    # A miss in a complete snapshot answers for Semantic Scholar online as well.
    assert len(online.lookups) == (0 if complete else 2)


def test_a_database_that_is_not_there_is_no_outage(tmp_path):
    checker = EnhancedHybridReferenceChecker(db_paths={'s2': str(tmp_path / 'absent.db')})
    for name in ONLINE:
        setattr(checker, name, None)
    checker.openalex = _Online()

    _data, findings, _url = checker.verify_reference(dict(MISSING))

    assert findings[0]['verification_reason'] == 'no_match'
    assert 'sources_failed' not in findings[0]


@pytest.mark.parametrize('reference', [MISSING, MISSING_WITH_DOI], ids=['title', 'DOI'])
def test_checks_at_the_same_time_all_see_the_outage(hybrid, reference):
    """SQLite keeps the last error per connection, and the checks share one."""
    checker = hybrid('s2', openalex=_Online())
    _damage_file(_local(checker, 's2'))
    references = [{**reference, 'title': f'Unknown synthetic study {number}'} for number in range(300)]

    with ThreadPoolExecutor(6) as pool:
        reasons = list(pool.map(lambda cited: checker.verify_reference(cited)[1][0]['verification_reason'], references))

    assert reasons.count('provider_failure') == len(references)


def _open_hybrid(tmp_path, content, name='s2', **online):
    """A checker for a local file with this content, None for a database that is locked when it is opened."""
    path = tmp_path / f'{name}.db'
    release = lambda: None
    if content is None:
        _create_database(path)
        writer = sqlite3.connect(path, check_same_thread=False)
        writer.execute('BEGIN EXCLUSIVE')
        release = writer.close
    else:
        path.write_bytes(content)
    checker = EnhancedHybridReferenceChecker(db_paths={name: str(path)})
    release()
    for source in ONLINE:
        setattr(checker, source, online.get(source))
    checker.retry_base_delay = 0
    return checker


@pytest.fixture
def no_wait_to_open(monkeypatch):
    connect = sqlite3.connect
    monkeypatch.setattr(local_semantic_scholar.sqlite3, 'connect', lambda *args, **kwargs: connect(
        *args, **{'timeout': 0.02, **kwargs}))


@pytest.mark.parametrize('content', [b'not a database at all ' * 200, None], ids=['damaged', 'locked'])
@pytest.mark.parametrize('name', DATABASE_LOOKUP_ORDER)
def test_a_database_that_cannot_be_opened_is_an_unavailable_source(tmp_path, no_wait_to_open, content, name):
    semantic_scholar = _Online(HELD)
    checker = _open_hybrid(tmp_path, content, name, openalex=_Online(), semantic_scholar=semantic_scholar)

    _data, findings, _url = checker.verify_reference(dict(MISSING))
    found, _findings, _url = checker.verify_reference(dict(HELD))

    assert findings[0]['verification_reason'] == 'provider_failure'
    assert findings[0]['sources_failed'] == [f'local_{name}']
    assert found['title'] == HELD['title']
    assert semantic_scholar.lookups == [MISSING['title'], HELD['title']]


def test_a_file_without_records_table_is_not_set_up_yet(tmp_path):
    """The server fills a new database in the background."""
    checker = _open_hybrid(tmp_path, b'', openalex=_Online())

    assert checker.local_db_checkers == []
    assert checker.verify_reference(dict(MISSING))[1][0]['verification_reason'] == 'no_match'


@pytest.mark.parametrize('column, look_up', [
    ('externalIds_DOI', 'get_paper_by_doi'), ('externalIds_ArXiv', 'get_paper_by_arxiv_id')])
def test_an_unreadable_duplicate_does_not_hide_the_first_record(hybrid, column, look_up):
    local = _local(hybrid('s2'), 's2')
    local.conn.execute(f"UPDATE papers SET {column} = '10.1234/twice'")
    local.conn.execute(
        f"INSERT INTO papers (paperId, title, {column}) VALUES ('second', CAST(X'FF' AS TEXT), '10.1234/twice')")

    assert getattr(local, look_up)('10.1234/twice')['title'] == HELD['title']


# --- the recheck pass of a scan ---------------------------------------------------------------


@pytest.fixture
def scan(monkeypatch, tmp_path):
    empty_cache = Database(str(tmp_path / 'scan.db'))
    asyncio.run(empty_cache.init_db())
    monkeypatch.setattr(database, 'db', empty_cache)
    monkeypatch.setattr(wrapper, 'create_limiter', lambda: asyncio.Semaphore(1))
    provider_http.reset()

    def run(checker, *references, before_recheck=None):
        progress = ProgressRefChecker.__new__(ProgressRefChecker)
        progress.enrich_enabled = False
        progress.check_id = None
        progress.cancel_event = threading.Event()
        progress._add_citation_comparisons = AsyncMock(side_effect=lambda _reference, result: result)
        progress.progress_callback = AsyncMock()
        checked = []

        verify_as_in_a_scan = progress._verify_reference

        def verify(reference):
            if len(checked) == len(references) and before_recheck:
                before_recheck()
            checked.append(reference['title'])
            return verify_as_in_a_scan(reference)

        progress.checker = checker
        progress._verify_reference = verify
        rows = [{**reference, 'ref_uid': f'row-{index}'} for index, reference in enumerate(references)]
        results, *_counters = asyncio.run(progress._check_references_parallel(rows, len(rows)))
        return SimpleNamespace(rows=results, checked=checked)

    yield run
    provider_http.reset()


@outages
def test_a_row_stays_unavailable_during_a_lasting_outage(hybrid, scan, fail):
    openalex, semantic_scholar = _Online(HELD), _Online(HELD)
    checker = hybrid('s2', openalex=openalex, semantic_scholar=semantic_scholar)
    release = fail(_local(checker, 's2'))

    result = scan(checker, MISSING_WITH_DOI, HELD)

    missing, held = result.rows
    assert is_source_unavailable(missing) and held['status'] == 'verified'
    assert missing['errors'][0]['sources_failed'] == ['local_s2']
    assert result.checked.count(MISSING['title']) == 1 + wrapper.RECHECK_MAX_ROUNDS
    if release:
        release()


def test_a_database_that_answers_again_settles_the_row(hybrid, scan):
    online = _Online()
    checker = hybrid('s2', openalex=online)
    release = _lock(_local(checker, 's2'))

    result = scan(checker, HELD, MISSING, before_recheck=release)

    held, missing = result.rows
    assert held['status'] == 'verified'
    assert missing['errors'][0]['verification_reason'] == 'no_match'
    assert not is_source_unavailable(missing)


def test_an_online_source_that_failed_too_is_asked_again(hybrid, scan):
    class Flaky(_Online):
        def verify_reference(self, reference):
            self.failed, failed = True, getattr(self, 'failed', False)
            if not failed:
                self.lookups.append(reference['title'])
                raise RuntimeError('connection lost')
            return super().verify_reference(reference)

    online = Flaky(HELD)
    checker = hybrid('s2', openalex=online)
    _damage_title_index(_local(checker, 's2'))

    result = scan(checker, HELD)

    assert result.rows[0]['status'] == 'verified'
    assert online.lookups == [HELD['title']] * 2


@pytest.mark.parametrize('unanswered', ['not asked', 'HTTP 503'])
def test_a_cited_page_without_an_answer_is_asked_again_in_the_recheck(hybrid, scan, monkeypatch, unanswered):
    from refchecker.checkers.webpage_checker import WebPageChecker
    page_requests = []

    def page(_self, reference):
        page_requests.append(reference['title'])
        if len(page_requests) == 1:
            if unanswered == 'not asked':
                raise provider_http.RateLimited('openreview', 1)
            return None, [{'error_type': 'unverified', 'error_details': 'Page unavailable', 'http_status': 503,
                           'verification_reason': 'url_access_failed', 'access_failure_type': 'server_error'}], None
        return {'title': reference['title'], 'authors': [], 'year': 2021}, [], reference['url']

    monkeypatch.setattr(WebPageChecker, 'verify_raw_url_for_unverified_reference', page)
    checker = hybrid('s2', openalex=_Online())
    _damage_title_index(_local(checker, 's2'))

    result = scan(checker, {**MISSING, 'url': 'https://ieeexplore.ieee.org/document/1234567'})

    assert len(page_requests) == 2
    assert not is_source_unavailable(result.rows[0])
