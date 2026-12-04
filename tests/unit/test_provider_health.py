"""Known-reference availability, scoped refreshes and read-only local probes."""

import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests

from refchecker.checkers.crossref import CrossRefReferenceChecker
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.checkers.paperclip import PaperclipReferenceChecker
from refchecker.checkers.provider_retry import ProviderRetryPolicy
from refchecker.database.local_database_updater import LOCAL_DB_REQUIRED_COLUMNS
from refchecker.utils import provider_health as health
from refchecker.utils.acl_anthology_index import AnthologyIndex


@pytest.fixture(autouse=True)
def isolated_observations():
    health.clear_health_cache()
    yield
    health.clear_health_cache()


def response(payload=None, *, status=200, content=None, headers=None):
    result = requests.Response()
    result.status_code = status
    result._content = content.encode() if isinstance(content, str) else content if content is not None else json.dumps(payload).encode()
    result._content_consumed = True
    result.headers.update(headers or {})
    return result


def fixture(name):
    return next(reference for key, _label, reference in health.PROVIDERS if key == name)


def sru_xml(name):
    reference = fixture(name)
    identifier = ('022', '0028-0836') if name == 'zdb' else ('020', '3-540-42849-6')
    return '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/"><numberOfRecords>1</numberOfRecords><records><record><recordData><record xmlns="http://www.loc.gov/MARC21/slim"><controlfield tag="001">fixture</controlfield><datafield tag="245"><subfield code="a">'+reference['title']+'</subfield></datafield><datafield tag="'+identifier[0]+'"><subfield code="a">'+identifier[1]+'</subfield></datafield></record></recordData></record></records></searchRetrieveResponse>'


def provider_response(name):
    reference = fixture(name)
    title = reference['title']
    if name == 'crossref':
        return response({'message': {'DOI': reference['doi'], 'title': [title]}})
    if name == 'openalex':
        return response({'id': 'https://openalex.org/W123', 'doi': 'https://doi.org/'+reference['doi'], 'display_name': title})
    if name == 'semantic_scholar':
        return response({'paperId': 'known', 'title': title, 'externalIds': {'ArXiv': reference['arxiv_id']}})
    if name == 'dblp':
        return response({'results': {'bindings': [{
            'publ': {'type': 'uri', 'value': 'https://dblp.org/rec/'+reference['dblp_key']},
            'title': {'type': 'literal', 'value': title+'.'},
        }]}})
    if name == 'springer_nature':
        return response({'records': [{'title': title, 'doi': reference['doi']}]})
    if name in {'dnb', 'tib', 'zdb'}:
        return response(content=sru_xml(name))
    if name == 'open_library':
        return response({'docs': [{'key': reference['open_library_key'], 'title': title}]})
    if name == 'arxiv_citation':
        return response(content='@misc{vaswani2017attention,title={Attention Is All You Need},author={Ashish Vaswani},year={2017},eprint={1706.03762},archivePrefix={arXiv}}')
    if name == 'econbiz':
        return response({'hits': {'hits': [{'id': reference['econbiz_id'], 'title': title}]}})
    if name == 'google_books':
        return response({'totalItems': 1, 'items': [{'volumeInfo': {'title': title, 'industryIdentifiers': [{'identifier': reference['isbn'], 'type': 'ISBN_13'}]}}]})
    if name == 'openreview':
        return response({'notes': [{'id': reference['openreview_id'], 'content': {'title': title, 'authors': ['Alexey Dosovitskiy']}}]})
    if name == 'datacite':
        return response({'data': {'attributes': {'doi': reference['doi'], 'titles': [{'title': title}]}}})
    raise AssertionError(name)


def one_provider(instance, name='crossref'):
    return SimpleNamespace(**{name: instance})


def test_default_config_probes_every_enabled_source_and_lists_optional_sources(monkeypatch):
    calls = []
    acl = fixture('acl_anthology')
    index = AnthologyIndex([[
        acl['acl_id'], acl['title'], ['Kishore Papineni'], 2002, 'ACL',
        f"https://aclanthology.org/{acl['acl_id']}/", acl['doi'],
    ]])
    monkeypatch.setattr(AnthologyIndex, 'get', lambda: index)
    monkeypatch.setattr(health, '_request', lambda instance, name, url, params, deadline: calls.append((name, url, params)) or provider_response(name))
    results = health.check_configured_providers({
        'enable_paperclip': False, 'enable_google_books': False, 'enable_springer_nature': False,
    })
    online = {row['provider']: row for row in results if row['kind'] == 'remote'}
    assert len(online) == 16
    assert len([row for row in results if row['kind'] == 'local']) == 5
    assert all(online[name]['status'] == 'ok' for name in set(online) - {'paperclip', 'google_books', 'springer_nature'})
    assert {name for name, _url, _params in calls} == set(online) - {
        'paperclip', 'google_books', 'springer_nature', 'acl_anthology',
    }
    assert all(row['probe']['identifier'] for row in online.values())
    assert next((url, params) for name, url, params in calls if name == 'openreview') == (
        'https://api2.openreview.net/notes/search', {'ids': [fixture('openreview')['openreview_id']], 'limit': 1},
    )
    assert all(row['checked_at'] and row['expires_at'] for row in online.values())


def test_expected_identifier_is_required_even_when_title_matches(monkeypatch):
    checker = CrossRefReferenceChecker()
    monkeypatch.setattr(health, '_request', lambda *args: response({'message': {'DOI': '10.1000/wrong', 'title': ['Deep learning']}}))
    row = health.check_providers(one_provider(checker))[0]
    assert row['status'] == 'no_match'
    assert row['probe_found'] is False
    assert 'expected test reference' in row['detail']


@pytest.mark.parametrize('status,expected', [(429, 'rate_limited'), (401, 'credentials'), (403, 'failed'), (404, 'no_match'), (503, 'failed')])
def test_http_outcomes_are_distinct_and_response_bodies_stay_private(monkeypatch, status, expected):
    checker = CrossRefReferenceChecker()
    monkeypatch.setattr(health, '_request', lambda *args: response(status=status, content='key=SECRET user@example.org', headers={'Retry-After': '120'}))
    row = health.check_providers(one_provider(checker))[0]
    assert row['status'] == expected
    assert row['http_status'] == status
    assert 'SECRET' not in json.dumps(row)
    assert 'user@example.org' not in json.dumps(row)
    if status == 429:
        assert row['retry_after_seconds'] == 120
        assert row['retry_at']


@pytest.mark.parametrize('provider', ['springer_nature', 'dblp', 'openreview', 'google_books', 'open_library', 'econbiz', 'dnb', 'tib', 'zdb'])
def test_search_endpoint_404_is_a_failure(provider):
    row = health._http_failure(response(status=404), provider=provider)
    assert row['status'] == 'failed'
    assert row['reason'] == 'endpoint_unavailable'


@pytest.mark.parametrize('reason,expected', [
    ('API_KEY_INVALID', 'invalid_api_key'),
    ('API_KEY_EXPIRED', 'invalid_api_key'),
    ('SERVICE_DISABLED', 'api_disabled'),
    ('API_KEY_SERVICE_BLOCKED', 'key_restrictions'),
])
def test_google_books_configuration_errors_are_safe_and_actionable(monkeypatch, reason, expected):
    from refchecker.checkers.google_books import GoogleBooksReferenceChecker
    payload = {'error': {'message': 'SECRET user@example.org', 'details': [
        {'reason': reason, 'metadata': {'key': 'SECRET'}},
    ]}}
    monkeypatch.setattr(health, '_request', lambda *args: response(payload, status=400))
    row = health.check_providers(one_provider(GoogleBooksReferenceChecker(api_key='SECRET'), 'google_books'))[0]
    assert row['status'] == 'credentials'
    assert row['reason'] == expected
    assert row['http_status'] == 400
    assert 'SECRET' not in json.dumps(row)
    assert 'user@example.org' not in json.dumps(row)


@pytest.mark.parametrize('payload', [None, [], {'error': None}, {'error': {'details': None}},
                                     {'error': {'details': [{'reason': 'SECRET'}]}}])
def test_google_books_unknown_errors_keep_http_classification(payload):
    row = health._http_failure(response(payload, status=400), provider='google_books')
    assert row['status'] == 'failed'
    assert row['reason'] == 'request_error'
    assert 'SECRET' not in json.dumps(row)


@pytest.mark.parametrize('oversized', [False, True])
def test_google_books_transport_bounds_error_body_and_closes_response(monkeypatch, oversized):
    result = response(status=400)
    body = json.dumps({'error': {'details': [{'reason': 'API_KEY_INVALID'}]}}).encode()
    result._content = False
    result._content_consumed = False
    result.iter_content = lambda chunk_size: iter([b'x' * 65537] if oversized else [body])
    closed = []
    result.close = lambda: closed.append('response')
    class Transport:
        def __init__(self):
            self.headers = {}
        def get(self, *args, **kwargs):
            return result
        def close(self):
            closed.append('session')
    monkeypatch.setattr(health.requests, 'Session', Transport)
    health._request(SimpleNamespace(), 'google_books', 'https://example.test', None, time.monotonic()+10)
    row = health._http_failure(result, provider='google_books')
    assert row['status'] == ('failed' if oversized else 'credentials')
    assert closed == ['response', 'session']


def test_refresh_reuses_cooldown_and_ordinary_checks_reuse_fresh_observation(monkeypatch):
    checker = CrossRefReferenceChecker()
    calls = []
    monkeypatch.setattr(health, '_request', lambda *args: calls.append(1) or provider_response('crossref'))
    first = health.check_providers(one_provider(checker))[0]
    second = health.check_providers(one_provider(CrossRefReferenceChecker()))[0]
    assert first['status'] == second['status'] == 'ok'
    assert len(calls) == 1 and second['cached']
    health.check_providers(one_provider(checker), force=True)
    assert len(calls) == 2
    health.clear_health_cache()
    monkeypatch.setattr(health, '_request', lambda *args: calls.append(1) or response(status=429, headers={'Retry-After': '120'}))
    limited = health.check_providers(one_provider(checker), force=True)[0]
    repeated = health.check_providers(one_provider(checker), force=True)[0]
    assert len(calls) == 3
    assert repeated['cached'] and repeated['retry_at'] == limited['retry_at']
    assert repeated['retry_after_seconds'] == limited['retry_after_seconds']


def age_observations(seconds):
    for scope, (observed, result) in list(health._CACHE.items()):
        health._CACHE[scope] = (observed - seconds, result)


def test_availability_view_reuses_stored_observation_for_24_hours_and_scans_refresh_it(monkeypatch):
    calls = []
    monkeypatch.setattr(health, '_request', lambda *args: calls.append(1) or provider_response('crossref'))
    view = health.STORED_OBSERVATION_TTL_SECONDS
    health.check_providers(one_provider(CrossRefReferenceChecker()), max_age=view)
    age_observations(23 * 3600)
    # Another user's view (new adapter, same connection) reuses it.
    assert health.check_providers(one_provider(CrossRefReferenceChecker()), max_age=view)[0]['cached']
    assert len(calls) == 1
    # A scan wants an observation at most a minute old and stores its newer one,
    # which every view then shows.
    scan = health.check_providers(one_provider(CrossRefReferenceChecker()))[0]
    assert not scan['cached'] and len(calls) == 2
    shown = health.check_providers(one_provider(CrossRefReferenceChecker()), max_age=view)[0]
    assert shown['cached'] and shown['checked_at'] == scan['checked_at']
    age_observations(24 * 3600)
    assert not health.check_providers(one_provider(CrossRefReferenceChecker()), max_age=view)[0]['cached']
    assert len(calls) == 3
    # "Check again" probes even when the stored observation is fresh.
    health.check_providers(one_provider(CrossRefReferenceChecker()), max_age=view, force=True)
    assert len(calls) == 4


def test_stored_observations_survive_restart_without_credentials(monkeypatch, tmp_path):
    from refchecker.checkers.semantic_scholar import NonArxivReferenceChecker
    store = tmp_path / 'provider_health.json'
    calls = []
    monkeypatch.setattr(health, '_request', lambda instance, name, *args: calls.append(name) or provider_response(name))
    view = health.STORED_OBSERVATION_TTL_SECONDS
    try:
        health.configure_persistence(store)
        health.check_providers(one_provider(NonArxivReferenceChecker(api_key='SECRET-KEY'), 'semantic_scholar'), max_age=view)
        assert 'SECRET-KEY' not in store.read_text(encoding='utf-8')
        with health._LOCK:
            health._CACHE.clear()  # a restart loses the memory, not the file
        health.configure_persistence(store)
        row = health.check_providers(one_provider(NonArxivReferenceChecker(api_key='SECRET-KEY'), 'semantic_scholar'), max_age=view)[0]
        assert row['cached'] and calls == ['semantic_scholar']
        # Another key is another connection: it is probed, not restored.
        health.check_providers(one_provider(NonArxivReferenceChecker(api_key='OTHER'), 'semantic_scholar'), max_age=view)
        assert calls == ['semantic_scholar', 'semantic_scholar']
    finally:
        health.configure_persistence(None)


def test_expired_or_damaged_store_is_not_restored(tmp_path):
    store = tmp_path / 'provider_health.json'
    old = time.time() - health.STORED_OBSERVATION_TTL_SECONDS - 1
    store.write_text(json.dumps({'observations': {
        'expired': {'observed': old, 'result': {'status': 'ok'}},
        'broken': {'observed': 'never'},
        'current': {'observed': time.time(), 'result': {'status': 'ok'}},
    }}), encoding='utf-8')
    try:
        health.configure_persistence(store)
        assert set(health._CACHE) == {'current'}
        health.clear_health_cache()
        store.write_text('{not json', encoding='utf-8')
        health.configure_persistence(store)
        assert health._CACHE == {}
    finally:
        health.configure_persistence(None)


def test_distinct_credentials_have_independent_observations(monkeypatch):
    from refchecker.checkers.semantic_scholar import NonArxivReferenceChecker
    calls = []
    monkeypatch.setattr(health, '_request', lambda instance, name, *args: calls.append(instance.headers['x-api-key']) or provider_response(name))
    health.check_providers(one_provider(NonArxivReferenceChecker(api_key='first'), 'semantic_scholar'))
    health.check_providers(one_provider(NonArxivReferenceChecker(api_key='second'), 'semantic_scholar'))
    assert calls == ['first', 'second']


def test_parallel_requests_share_one_inflight_probe(monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []
    def fetch(*args):
        calls.append(1)
        started.set()
        release.wait(2)
        return provider_response('crossref')
    monkeypatch.setattr(health, '_request', fetch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(health.check_providers, one_provider(CrossRefReferenceChecker()))
        assert started.wait(1)
        second = pool.submit(health.check_providers, one_provider(CrossRefReferenceChecker()))
        time.sleep(0.02)
        release.set()
        assert first.result()[0]['status'] == second.result()[0]['status'] == 'ok'
    assert len(calls) == 1


def create_local(path, *, full_schema=True, snapshot='2020-01-01'):
    columns = LOCAL_DB_REQUIRED_COLUMNS if full_schema else {'title'}
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE papers ('+', '.join('"'+column+'" TEXT' for column in sorted(columns))+')')
        connection.execute('CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)')
        connection.execute('INSERT INTO metadata VALUES (?, ?)', ('last_release_id', snapshot))


def test_local_checks_use_read_only_schema_and_keep_age_separate(tmp_path):
    path = tmp_path / 's2.db'
    create_local(path)
    before = path.read_bytes()
    row = health._local_health('s2', str(path), time.monotonic()+1)
    assert row['status'] == 'ok'
    assert row['freshness'] == 'stale' and row['snapshot_age_days'] > 90
    assert row['snapshot_release'] == '2020-01-01'
    assert path.read_bytes() == before
    assert not list(tmp_path.glob('*-wal'))
    invalid = tmp_path / 'title-only.db'
    create_local(invalid, full_schema=False)
    assert health._local_health('s2', str(invalid), time.monotonic()+1)['reason'] == 'schema'
    missing = tmp_path / 'missing.db'
    assert health._local_health('s2', str(missing), time.monotonic()+1)['reason'] == 'missing_file'
    assert not missing.exists()


def test_remote_timeout_preserves_local_availability_and_intended_paths(monkeypatch, tmp_path):
    path = tmp_path / 's2.db'
    create_local(path)
    hybrid = one_provider(CrossRefReferenceChecker())
    hybrid.db_paths = {}
    hybrid.health_db_paths = {'s2': str(path)}
    release = threading.Event()
    monkeypatch.setattr(health, '_request', lambda *args: release.wait(1) or provider_response('crossref'))
    try:
        results = {row['provider']: row for row in health.check_providers(hybrid, timeout=0.1)}
        assert results['crossref']['status'] == 'timeout'
        assert results['local_s2']['status'] == 'ok'
    finally:
        release.set()


def test_sru_diagnostic_and_html_success_are_invalid_responses(monkeypatch):
    from refchecker.checkers.dnb_sru import DnbSruReferenceChecker
    checker = DnbSruReferenceChecker()
    diagnostic = '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/"><diagnostics><diagnostic xmlns="http://www.loc.gov/zing/srw/diagnostic/"><message>Invalid request</message></diagnostic></diagnostics></searchRetrieveResponse>'
    monkeypatch.setattr(health, '_request', lambda *args: response(content=diagnostic))
    row = health.check_providers(one_provider(checker, 'dnb'))[0]
    assert row['status'] == 'failed' and row['reason'] == 'invalid_response'
    health.clear_health_cache()
    monkeypatch.setattr(health, '_request', lambda *args: response(content='<html>Maintenance</html>'))
    assert health.check_providers(one_provider(checker, 'dnb'))[0]['status'] == 'failed'


def test_preflight_leaves_local_initialization_to_read_only_health(monkeypatch, tmp_path):
    missing = tmp_path / 'missing.db'
    captured = {}
    original = EnhancedHybridReferenceChecker.__init__
    def initialize(self, *args, **kwargs):
        captured.update(kwargs)
        original(self, *args, **kwargs)
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '__init__', initialize)
    monkeypatch.setattr(health, '_request', lambda instance, name, *args: provider_response(name))
    results = health.check_configured_providers({'db_paths': {'s2': str(missing)}, 'enable_paperclip': False, 'enable_google_books': False, 'enable_springer_nature': False})
    assert captured['db_paths'] == {} and captured['db_path'] is None
    assert next(row for row in results if row['provider'] == 'local_s2')['reason'] == 'missing_file'
    assert not missing.exists()


def paperclip_client(lookup, *, fingerprint='first'):
    checker = PaperclipReferenceChecker.__new__(PaperclipReferenceChecker)
    checker.enabled = True
    checker.client = SimpleNamespace(lookup=lookup)
    checker.sources = ['arxiv']
    checker._health_credential_fingerprint = fingerprint
    return checker


def test_paperclip_timeout_and_cache_scope_follow_credentials(monkeypatch):
    calls = []
    def lookup(field, value, *, limit, timeout):
        calls.append((field, value, limit, timeout))
        return SimpleNamespace(papers=[{'id': 'arx_1706.03762v7'}])
    first = health.check_providers(one_provider(paperclip_client(lookup), 'paperclip'))[0]
    second = health.check_providers(one_provider(paperclip_client(lookup), 'paperclip'))[0]
    assert first['status'] == second['status'] == 'ok'
    assert len(calls) == 1 and 0 < calls[0][3] <= 5
    assert calls[0][:3] == ('arxiv', '1706.03762', 1)
    health.check_providers(one_provider(paperclip_client(lookup, fingerprint='second'), 'paperclip'))
    assert len(calls) == 2


@pytest.mark.parametrize('output,tool_error,expected', [
    ('Found 1 paper:\n1. Attention Is All You Need\n   [arx_1706.03762v7]', False, 'ok'),
    ('Found 1 paper:\n1. Different paper\n   [arx_1706.03763]', False, 'no_match'),
    ('Found 0 papers', False, 'no_match'),
    ('Lookup details unavailable', False, 'failed'),
    ('Found 1 paper:\n[arx_1706.03762]', True, 'failed'),
])
def test_paperclip_api_key_lookup_uses_exact_formatted_record(output, tool_error, expected):
    def lookup(*args, timeout=None, **kwargs):
        return SimpleNamespace(papers=[], output=output, raw={'result': {'isError': tool_error}})

    row = health.check_providers(one_provider(paperclip_client(lookup), 'paperclip'))[0]
    assert row['status'] == expected


def test_paperclip_failed_execution_cannot_be_a_positive_health_result():
    def lookup(*args, timeout=None, **kwargs):
        return SimpleNamespace(
            exit_code=1, papers=[{'id': '1706.03762', 'title': 'Attention Is All You Need'}],
            output='SECRET', raw={},
        )
    row = health.check_providers(one_provider(paperclip_client(lookup), 'paperclip'))[0]
    assert row['status'] == 'failed'
    assert 'SECRET' not in json.dumps(row)


@pytest.mark.parametrize('error_name,expected', [('AuthError','credentials'),('RateLimitError','rate_limited'),('RequestTimeoutError','timeout')])
def test_paperclip_typed_errors_remain_distinct(error_name, expected):
    error = type(error_name, (Exception,), {})
    def lookup(*args, timeout=None, **kwargs):
        raise error('SECRET must stay private')
    row = health.check_providers(one_provider(paperclip_client(lookup), 'paperclip'))[0]
    assert row['status'] == expected
    assert 'SECRET' not in json.dumps(row)


def test_advisory_message_ignores_optional_unconfigured_sources():
    assert health.health_message([{'provider':'x','label':'Optional','status':'unconfigured','enabled':False}]) is None
    assert health.health_message([{'provider':'x','label':'Main','status':'no_match','detail':'Test record missing'}]).startswith('Database check: Main')


def test_service_retry_after_is_respected_by_explicit_refresh(monkeypatch):
    calls = []
    monkeypatch.setattr(health, '_request', lambda *args: calls.append(1) or response(status=503, headers={'Retry-After':'90'}))
    checker = one_provider(CrossRefReferenceChecker())
    first = health.check_providers(checker, force=True)[0]
    second = health.check_providers(checker, force=True)[0]
    assert first['status'] == 'failed' and first['reason'] == 'service_error'
    assert first['retry_after_seconds'] == 90
    assert second['retry_at'] == first['retry_at'] and second['cached']
    assert len(calls) == 1


def test_isolated_transport_copies_effective_settings_and_closes_response(monkeypatch):
    source = requests.Session()
    source.headers['X-API-Key'] = 'PRIVATE'
    source.params['tenant'] = 'example'
    source.proxies['https'] = 'http://proxy.example'
    source.cookies.set('session', 'private-cookie')
    source.verify = '/custom/ca.pem'
    result = provider_response('crossref')
    closed = []
    result.iter_content = lambda chunk_size: iter([result.content])
    result.close = lambda: closed.append('response')
    class Transport:
        def __init__(self):
            self.headers = {}
            self.params = {}
            self.cookies = requests.cookies.RequestsCookieJar()
        def get(self, url, **kwargs):
            assert self.headers['X-API-Key'] == 'PRIVATE'
            assert self.params == {'tenant':'example'}
            assert self.proxies == source.proxies and self.proxies is not source.proxies
            assert self.cookies.get('session') == 'private-cookie'
            assert self.verify == '/custom/ca.pem'
            assert kwargs['timeout'][0] <= 3.05 and kwargs['timeout'][1] <= 5
            assert kwargs['stream'] is True and kwargs['allow_redirects'] is False
            return result
        def close(self):
            closed.append('session')
    monkeypatch.setattr(health.requests, 'Session', Transport)
    transport_owner = SimpleNamespace(session=source, headers={})
    assert health._request(transport_owner, 'crossref', 'https://example.test/known', None, time.monotonic()+10) is result
    assert closed == ['response', 'session']
    assert source.headers['X-API-Key'] == 'PRIVATE'


def test_authentication_cookies_scope_health_cache():
    from refchecker.checkers.openreview_checker import OpenReviewReferenceChecker
    first, second = OpenReviewReferenceChecker(), OpenReviewReferenceChecker()
    first.session.cookies.set('auth', 'first')
    second.session.cookies.set('auth', 'second')
    assert health._scope_key('openreview', first) != health._scope_key('openreview', second)


@pytest.mark.parametrize('name,status,headers', [
    ('openreview',302,{'Location':'https://openreview.net/challenge?redirect=/notes'}),
    ('dblp',202,{'Content-Type':'text/html; charset=utf-8'}),
])
def test_browser_verification_responses_are_access_restricted(name, status, headers):
    row = health._http_failure(response(status=status, headers=headers), provider=name, has_credentials=False)
    assert row['status'] == 'failed' and row['reason'] == 'access_restricted'
    assert row['http_status'] == status


def test_probe_details_show_database_native_identity():
    assert health._probe_info(fixture('dblp'), 'dblp')['identifier'] == fixture('dblp')['dblp_key']
