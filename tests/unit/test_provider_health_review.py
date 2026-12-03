"""Functional probe regressions using real adapter parsers and source identities."""

import json
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest
import requests

from refchecker.checkers.acl_anthology import ACLAnthologyReferenceChecker
from refchecker.checkers.arxiv_citation import ArXivCitationChecker
from refchecker.checkers.dblp import DBLPReferenceChecker
from refchecker.checkers.dnb_sru import DnbSruReferenceChecker
from refchecker.checkers.open_library import OpenLibraryReferenceChecker
from refchecker.database.local_database_updater import _ensure_common_schema
from refchecker.utils import provider_health


@pytest.fixture(autouse=True)
def isolated_health_cache():
    provider_health.clear_health_cache()
    yield
    provider_health.clear_health_cache()


def _response(body, content_type='application/json'):
    response = requests.Response()
    response.status_code = 200
    response.headers['Content-Type'] = content_type
    response._content = (json.dumps(body) if isinstance(body, dict) else body).encode()
    response._content_consumed = True
    return response


def _check(monkeypatch, provider, instance, response):
    monkeypatch.setattr(provider_health, '_request', lambda *args: response)
    results = provider_health.check_providers(SimpleNamespace(**{provider: instance}), timeout=2, force=True)
    return next(row for row in results if row['provider'] == provider)


def test_arxiv_probe_accepts_real_bibtex_parser_identifier(monkeypatch):
    bibtex = '''@misc{vaswani2017attention,
      title={Attention Is All You Need}, author={Vaswani, Ashish},
      year={2017}, eprint={1706.03762}, archivePrefix={arXiv}
    }'''
    result = _check(monkeypatch, 'arxiv_citation', ArXivCitationChecker(), _response(bibtex, 'application/x-bibtex'))
    assert result['status'] == 'ok'


def test_open_library_probe_uses_canonical_work_after_catalogue_merge(monkeypatch):
    # OL262758W redirects to OL27482W on Open Library; search returns this canonical ID.
    payload = {'docs': [{'key': '/works/OL27482W', 'title': 'The Hobbit'}]}
    result = _check(monkeypatch, 'open_library', OpenLibraryReferenceChecker(), _response(payload))
    assert result['status'] == 'ok'


def test_dblp_probe_rejects_a_different_record_with_the_same_title(monkeypatch):
    payload = {'results': {'bindings': [{
        'publ': {'value': 'https://dblp.org/rec/journals/example/different-work'},
        'title': {'value': 'Attention Is All You Need'},
    }]}}
    result = _check(monkeypatch, 'dblp', DBLPReferenceChecker(), _response(payload))
    assert result['status'] == 'no_match'


@pytest.mark.parametrize(('paper_id', 'expected'), [('P02-1040', 'ok'), ('P01-9999', 'no_match')])
def test_acl_probe_uses_scan_index_and_checks_record_identity(monkeypatch, paper_id, expected):
    from refchecker.utils.acl_anthology_index import AnthologyIndex

    index = AnthologyIndex([[
        paper_id, 'Bleu: a Method for Automatic Evaluation of Machine Translation',
        ['Kishore Papineni'], 2002, 'ACL', f'https://aclanthology.org/{paper_id}/',
        '10.3115/1073083.1073135',
    ]])
    monkeypatch.setattr(AnthologyIndex, 'get', lambda: index)

    def no_http(*args):
        pytest.fail('The ACL health probe should use the scan index, not the website')

    monkeypatch.setattr(provider_health, '_request', no_http)
    results = provider_health.check_providers(
        SimpleNamespace(acl_anthology=ACLAnthologyReferenceChecker()), timeout=2, force=True,
    )
    assert results[0]['status'] == expected


def test_acl_cold_start_caches_completed_lookup_not_caller_timeout(monkeypatch):
    from refchecker.utils.acl_anthology_index import AnthologyIndex

    index = AnthologyIndex([[
        'P02-1040', 'Bleu: a Method for Automatic Evaluation of Machine Translation',
        ['Kishore Papineni'], 2002, 'ACL', 'https://aclanthology.org/P02-1040/',
        '10.3115/1073083.1073135',
    ]])
    release = Event()
    finished = Event()

    def load_index():
        assert release.wait(5)
        return index

    monkeypatch.setattr(AnthologyIndex, 'get', load_index)
    checker = ACLAnthologyReferenceChecker()
    hybrid = SimpleNamespace(acl_anthology=checker)
    try:
        row, = provider_health.check_providers(hybrid, timeout=0.02)
        assert row['status'] == 'timeout'
        scope = provider_health._scope_key('acl_anthology', checker)
        provider_health._IN_FLIGHT[scope].add_done_callback(lambda _: finished.set())
    finally:
        release.set()
    assert finished.wait(5)
    row, = provider_health.check_providers(hybrid, timeout=1)
    assert row['status'] == 'ok'
    assert row['cached']


def test_sru_diagnostic_document_is_a_failed_functional_lookup(monkeypatch):
    xml = '''<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
      <diagnostics><diagnostic xmlns="http://www.loc.gov/zing/srw/diagnostic/">
        <uri>info:srw/diagnostic/1/16</uri><message>Unsupported index</message>
      </diagnostic></diagnostics>
    </searchRetrieveResponse>'''
    result = _check(monkeypatch, 'dnb', DnbSruReferenceChecker(), _response(xml, 'application/xml'))
    assert result['status'] == 'failed'
    assert result['reason'] == 'invalid_response'


@pytest.mark.parametrize('definition', [
    'CREATE TABLE papers (title TEXT)',
    "CREATE VIEW papers AS SELECT 'A title' AS title",
])
def test_local_probe_rejects_schema_that_verification_cannot_query(tmp_path, definition):
    path = tmp_path / 'local.db'
    with sqlite3.connect(path) as connection:
        connection.execute(definition)
    results = provider_health.check_providers(SimpleNamespace(db_paths={'s2': str(path)}), timeout=1)
    result = next(row for row in results if row['provider'] == 'local_s2')
    assert result['status'] == 'failed'
    assert result['reason'] == 'schema'


def test_local_probe_reads_standard_schema_without_modifying_snapshot(tmp_path):
    path = tmp_path / 'local.db'
    with sqlite3.connect(path) as connection:
        _ensure_common_schema(connection)
        connection.execute("INSERT INTO papers (paperId, title) VALUES ('known', 'Known local record')")
    original_bytes = path.read_bytes()
    original_time = path.stat().st_mtime_ns
    results = provider_health.check_providers(SimpleNamespace(db_paths={'s2': str(path)}), timeout=1)
    result = next(row for row in results if row['provider'] == 'local_s2')
    assert result['status'] == 'ok'
    assert path.read_bytes() == original_bytes
    assert path.stat().st_mtime_ns == original_time
