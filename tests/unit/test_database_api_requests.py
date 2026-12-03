"""Documented DBLP SPARQL and OpenReview search routes for scans and probes."""

import json
from types import SimpleNamespace

import pytest
import requests

from refchecker.checkers.dblp import DBLPReferenceChecker
from refchecker.checkers.openreview_checker import OpenReviewReferenceChecker
from refchecker.checkers.provider_retry import ProviderRetryPolicy
from refchecker.utils import provider_health as health


def response(payload, status=200):
    result = requests.Response()
    result.status_code = status
    result.headers['Content-Type'] = 'application/json'
    result._content = json.dumps(payload).encode()
    result._content_consumed = True
    result.iter_content = lambda chunk_size: iter([result.content])
    return result


def dblp_payload():
    return {'results': {'bindings': [{
        'publ': {'type': 'uri', 'value': 'https://dblp.org/rec/conf/nips/VaswaniSPUJGKP17'},
        'title': {'value': 'Attention is All you Need.'},
        'year': {'value': '2017'}, 'venue': {'value': 'NIPS'},
        'author': {'value': author}, 'ordinal': {'value': str(index)},
    } for index, author in enumerate(['Ashish Vaswani', 'Noam Shazeer'], 1)]}}


@pytest.fixture(autouse=True)
def isolated_health():
    health.clear_health_cache()
    yield
    health.clear_health_cache()


def test_dblp_scan_and_health_share_query_and_complete_author_parser(monkeypatch):
    checker = DBLPReferenceChecker()
    monkeypatch.setattr(checker, '_throttle', lambda: None)
    monkeypatch.setattr(checker, '_retry_policy', ProviderRetryPolicy())
    calls = []
    def fetch(url, **kwargs):
        calls.append((url, kwargs['params']))
        return response(dblp_payload())
    monkeypatch.setattr(checker.session, 'get', fetch)
    data, findings, _ = checker.verify_reference({'title': 'Attention Is All You Need', 'authors': ['Ashish Vaswani']})
    assert data['authors'] == ['Ashish Vaswani', 'Noam Shazeer']
    assert data['venue'] == 'NIPS'
    assert findings == []
    monkeypatch.setattr(health, '_request', lambda instance, name, url, params, deadline: fetch(url, params=params))
    row, = health.check_providers(SimpleNamespace(dblp=checker), force=True)
    assert row['status'] == 'ok'
    assert all(url == 'https://sparql.dblp.org/sparql' for url, _ in calls)
    # Candidate count is the only difference between the two title queries.
    assert calls[0][1]['query'].replace('LIMIT 5', 'LIMIT 3') == calls[1][1]['query']


def test_dblp_regex_escapes_title_separators_and_query_syntax():
    checker = DBLPReferenceChecker()
    _, params = checker.search_request('A "quoted" title } UNION { ?s ?p ?o', 1)
    assert '"quoted" title } UNION {' not in params['query']
    assert 'LIMIT 1' in params['query']
    assert '\\\\W+' in params['query']


@pytest.mark.parametrize('payload', [{}, {'results': None}, {'results': {'bindings': None}}, {'results': {'bindings': [None]}},
    {'results': {'bindings': [{'publ': {'value': 'https://example.org/rec/wrong'}, 'title': {'value': 'Title'}}]}}])
def test_dblp_invalid_sparql_is_a_failure(payload):
    with pytest.raises(ValueError):
        DBLPReferenceChecker.parse_search_response(response(payload))


def note_payload(paper_id='a68SUt6zFt'):
    return {'notes': [{'id': paper_id, 'content': {
        'title': {'value': 'DINOv2: Learning Robust Visual Features without Supervision'},
        'authors': {'value': ['Maxime Oquab']},
    }}]}


def test_openreview_scan_and_health_use_same_exact_id_post(monkeypatch):
    checker = OpenReviewReferenceChecker(request_delay=0)
    calls = []
    def post(url, **kwargs):
        calls.append((url, kwargs['json']))
        return response(note_payload())
    monkeypatch.setattr(checker.session, 'post', post)
    data, findings, _ = checker.verify_reference({'url': 'https://openreview.net/forum?id=a68SUt6zFt'})
    assert data['authors'] == ['Maxime Oquab']
    assert findings == []
    class Transport:
        def __init__(self):
            self.headers, self.params, self.cookies = {}, {}, requests.cookies.RequestsCookieJar()
        def post(self, url, **kwargs):
            return post(url, **kwargs)
        def get(self, *args, **kwargs):
            pytest.fail('The exact-ID health request must use POST')
        def close(self):
            pass
    monkeypatch.setattr(health.requests, 'Session', Transport)
    row, = health.check_providers(SimpleNamespace(openreview=checker), force=True)
    assert row['status'] == 'ok'
    assert calls == [('https://api2.openreview.net/notes/search', {'ids': ['a68SUt6zFt'], 'limit': 1})] * 2


def test_openreview_legacy_record_fallback_keeps_exact_identity(monkeypatch):
    checker = OpenReviewReferenceChecker(request_delay=0)
    calls = []
    def fetch(url, **kwargs):
        calls.append(url)
        if kwargs.get('method') == 'post':
            return response(note_payload('wrong-id'))
        if url.startswith(checker.api_url):
            return response({'notes': [{'id': 'legacy', 'content': {'title': 'Legacy paper'}}]})
        return response({'notes': []})
    monkeypatch.setattr(checker, '_respectful_request', fetch)
    data = checker.get_paper_metadata('legacy')
    assert data['title'] == 'Legacy paper'
    assert data['id'] == 'legacy'
    assert any(url.startswith(checker.api_url) for url in calls)


def test_openreview_title_search_accepts_v2_value_wrapped_titles(monkeypatch):
    checker = OpenReviewReferenceChecker(request_delay=0)
    def fetch(url, **kwargs):
        assert url == 'https://api2.openreview.net/notes/search'
        assert kwargs['params']['content'] == 'title'
        return response(note_payload())
    monkeypatch.setattr(checker, '_respectful_request', fetch)
    results = checker.search_by_title('DINOv2: Learning Robust Visual Features without Supervision')
    assert results[0]['id'] == 'a68SUt6zFt'


def test_openreview_bulk_listing_uses_search_api_pagination(monkeypatch):
    checker = OpenReviewReferenceChecker(request_delay=0)
    calls = []
    def fetch(url, **kwargs):
        assert url == 'https://api2.openreview.net/notes/search'
        assert kwargs['method'] == 'post'
        calls.append(kwargs['json'])
        return response({'notes': [{'id': 'first'}, {'id': 'second'}] if len(calls) == 1 else []})
    monkeypatch.setattr(checker, '_respectful_request', fetch)
    assert len(checker._fetch_all_notes({'invitation': 'ICLR.cc/2026/Conference/-/Submission'}, page_size=2)) == 2
    assert [payload['offset'] for payload in calls] == [0, 2]


def test_openreview_challenge_is_a_failure_in_scan_and_health(monkeypatch):
    checker = OpenReviewReferenceChecker(request_delay=0)
    def blocked(*args, **kwargs):
        return response({'name': 'ChallengeRequiredError', 'message': 'SECRET'}, status=403)
    monkeypatch.setattr(checker, '_respectful_request', blocked)
    data, findings, _ = checker.verify_reference({'url': 'https://openreview.net/forum?id=a68SUt6zFt'})
    assert data is None
    assert findings[0]['error_type'] == 'api_failure'
    monkeypatch.setattr(health, '_request', blocked)
    row, = health.check_providers(SimpleNamespace(openreview=checker), force=True)
    assert row['reason'] == 'access_restricted'
    assert 'SECRET' not in json.dumps([row, findings])
