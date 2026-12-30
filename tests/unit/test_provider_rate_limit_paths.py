"""OpenAlex, Semantic Scholar and Crossref lookups under HTTP 429.

Fake transport and a fake clock only; no provider is contacted.
"""

import threading
from unittest.mock import patch

import pytest
import requests

from refchecker.checkers import crossref as crossref_module
from refchecker.checkers import openalex as openalex_module
from refchecker.checkers import provider_retry
from refchecker.checkers import semantic_scholar as s2_module
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker, VerificationCancelled
from refchecker.utils import provider_http

PROVIDERS = ('openalex', 'crossref', 'semantic_scholar')


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def time(self):
        return 1_800_000_000

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    for module in (provider_http, provider_retry, openalex_module, crossref_module, s2_module):
        monkeypatch.setattr(module, 'time', fake)
    monkeypatch.setattr(provider_http.random, 'uniform', lambda low, high: 1.0)  # no jitter
    monkeypatch.setattr(crossref_module.CrossRefReferenceChecker, '_select_rejected', False)
    return fake


class _Response:
    text = url = ''

    def __init__(self, status, payload=None, retry_after=None):
        self.status_code = status
        self.payload = payload if payload is not None else {}
        self.headers = {} if retry_after is None else {'Retry-After': retry_after}

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            error = requests.exceptions.HTTPError(f'{self.status_code} error')
            error.response = self
            raise error


class _Transport:
    """The fake HTTP of a provider: answers in order, the last one repeats."""

    def __init__(self, clock, answers):
        self.clock = clock
        self.answers = list(answers)
        self.sent_at = []
        self.endpoints = []

    def get(self, endpoint, **_kwargs):
        self.sent_at.append(round(self.clock.now, 6))
        self.endpoints.append(endpoint)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def connect(monkeypatch, clock):
    """connect(provider, *answers) -> (factory of checkers, the fake transport they all use)."""
    def connect(name, *answers):
        transport = _Transport(clock, answers)
        if name == 'semantic_scholar':
            def new_checker():
                checker = s2_module.NonArxivReferenceChecker()
                monkeypatch.setattr(checker._session, 'get', transport.get)
                return checker
            return new_checker, transport
        monkeypatch.setattr(requests, 'get', transport.get)
        classes = {'openalex': openalex_module.OpenAlexReferenceChecker,
                   'crossref': crossref_module.CrossRefReferenceChecker}
        return classes[name], transport
    return connect


# (lookup, answer of the provider, what the lookup returns for it)
SEARCH = {
    'openalex': (lambda checker: checker._search_works_uncached('A cited title', 2020),
                 {'results': [{'id': 'W1'}]}, [{'id': 'W1'}]),
    'crossref': (lambda checker: checker._search_works_uncached('A cited title', 2020),
                 {'message': {'items': [{'DOI': '10.1000/xyz'}]}}, [{'DOI': '10.1000/xyz'}]),
    'semantic_scholar': (lambda checker: checker._search_paper_uncached('A cited title'),
                         {'data': [{'paperId': 'p1'}]}, [{'paperId': 'p1'}]),
}
DOI_LOOKUP = {
    'openalex': (lambda checker: checker._get_work_by_doi_uncached('10.1000/xyz'), {'id': 'W1'}, {'id': 'W1'}),
    'crossref': (lambda checker: checker._get_work_by_doi_uncached('10.1000/xyz'),
                 {'message': {'DOI': '10.1000/xyz'}}, {'DOI': '10.1000/xyz'}),
    'semantic_scholar': (lambda checker: checker._get_paper_by_doi_uncached('10.1000/xyz'),
                         {'paperId': 'p1'}, {'paperId': 'p1'}),
}


def _assert_search_fails(name, checker, match=None):
    """A failed search stays what it was: an error for the registries, a flagged miss for Semantic Scholar."""
    search = SEARCH[name][0]
    if name == 'semantic_scholar':
        assert search(checker) == []
        assert checker._api_failed and checker._failure_reason == 'rate_limited_or_timeout'
    else:
        with pytest.raises(requests.exceptions.RequestException, match=match):
            search(checker)


# --- Searches ----------------------------------------------------------------------------

@pytest.mark.parametrize('name', PROVIDERS)
def test_a_refused_search_is_sent_again_when_retry_after_allows(connect, name):
    search, answer, found = SEARCH[name]
    new_checker, transport = connect(name, _Response(429, retry_after='2'), _Response(200, answer))

    assert search(new_checker()) == found
    assert transport.sent_at == [1000.0, 1002.0]


@pytest.mark.parametrize('name', PROVIDERS)
def test_a_search_refused_three_times_is_a_failure(connect, name):
    new_checker, transport = connect(name, _Response(429))

    _assert_search_fails(name, new_checker(), match='429')
    assert transport.sent_at == [1000.0, 1001.0, 1003.0]


@pytest.mark.parametrize('name', PROVIDERS)
def test_no_checker_sends_to_a_provider_during_its_cooldown(connect, clock, name):
    search, answer, found = SEARCH[name]
    new_checker, transport = connect(name, _Response(429, retry_after='60'), _Response(200, answer))

    _assert_search_fails(name, new_checker())
    _assert_search_fails(name, new_checker())  # another reference, another checker
    assert transport.sent_at == [1000.0] and clock.now == 1000.0

    clock.now += 60
    assert search(new_checker()) == found
    assert transport.sent_at == [1000.0, 1060.0]


@pytest.mark.parametrize('name', PROVIDERS)
def test_repeating_a_refused_search_does_not_multiply_the_requests(connect, name):
    """The hybrid checker repeats a throttled database, Semantic Scholar up to
    three times; with three requests per try that made twelve for a reference."""
    new_checker, transport = connect(name, _Response(429))
    checker = new_checker()

    for _ in range(4):
        _assert_search_fails(name, checker)

    assert transport.sent_at == [1000.0, 1001.0, 1003.0, 1007.0]


def test_a_cooldown_of_crossref_does_not_stop_openalex(monkeypatch, clock):
    sent = []

    def get(endpoint, **_kwargs):
        sent.append(endpoint.split('/')[2])
        if 'crossref' in endpoint:
            return _Response(429, retry_after='600')
        return _Response(200, {'results': [{'id': 'W1'}]})

    monkeypatch.setattr(requests, 'get', get)

    _assert_search_fails('crossref', crossref_module.CrossRefReferenceChecker())
    assert SEARCH['openalex'][0](openalex_module.OpenAlexReferenceChecker()) == [{'id': 'W1'}]
    assert sent == ['api.crossref.org', 'api.openalex.org'] and clock.now == 1000.0


@pytest.mark.parametrize('name, interval', [('openalex', 0.1), ('crossref', 0.05)])
def test_searches_of_all_checkers_start_a_minimum_interval_apart(connect, name, interval):
    search, answer, _found = SEARCH[name]
    new_checker, transport = connect(name, _Response(200, answer))

    for _ in range(3):
        search(new_checker())

    assert transport.sent_at == pytest.approx([1000.0, 1000.0 + interval, 1000.0 + 2 * interval])


@pytest.mark.parametrize('name', PROVIDERS)
@pytest.mark.parametrize('answer', [_Response(503), requests.exceptions.ConnectionError('connection reset'),
                                    requests.exceptions.Timeout('read timed out')],
                         ids=['http_503', 'connection_error', 'transport_timeout'])
def test_other_failures_keep_their_three_attempts(connect, name, answer):
    new_checker, transport = connect(name, answer)

    _assert_search_fails(name, new_checker(), match='after 3 attempts')
    assert len(transport.sent_at) == 3


# --- Lookups by identifier ---------------------------------------------------------------

@pytest.mark.parametrize('name', PROVIDERS)
def test_a_refused_doi_lookup_is_sent_again_when_retry_after_allows(connect, name):
    lookup, answer, found = DOI_LOOKUP[name]
    new_checker, transport = connect(name, _Response(429, retry_after='2'), _Response(200, answer))

    assert lookup(new_checker()) == found
    assert transport.sent_at == [1000.0, 1002.0]


@pytest.mark.parametrize('name', PROVIDERS)
def test_a_doi_lookup_refused_three_times_finds_nothing(connect, name):
    lookup = DOI_LOOKUP[name][0]
    new_checker, transport = connect(name, _Response(429))
    checker = new_checker()

    assert lookup(checker) is None
    assert transport.sent_at == [1000.0, 1001.0, 1003.0]
    if name == 'semantic_scholar':
        assert checker._api_failed and checker._failure_reason == 'rate_limited_or_timeout'


def test_crossref_doi_lookup_reads_a_retry_after_date(connect):
    """int() of an HTTP date raised ValueError out of the lookup."""
    new_checker, transport = connect(
        'crossref', _Response(429, retry_after='Fri, 15 Jan 2027 08:00:03 GMT'),
        _Response(200, {'message': {'DOI': '10.1000/xyz'}}),
    )

    assert new_checker()._get_work_by_doi_uncached('10.1000/xyz') == {'DOI': '10.1000/xyz'}
    assert transport.sent_at == [1000.0, 1003.0]


def test_crossref_doi_lookup_does_not_sleep_through_a_long_retry_after(connect, clock):
    """The lookup slept for as long as the header said: an hour for 3600."""
    new_checker, transport = connect('crossref', _Response(429, retry_after='3600'))

    assert new_checker()._get_work_by_doi_uncached('10.1000/xyz') is None
    assert transport.sent_at == [1000.0] and clock.now == 1000.0


@pytest.mark.parametrize('lookup', [
    lambda checker: checker._match_paper_by_title_uncached('A cited title'),
    lambda checker: checker._get_paper_by_arxiv_id_uncached('1706.03762'),
    lambda checker: checker._get_paper_by_id_uncached('p1'),
    lambda checker: checker._search_paper_uncached('arXiv:1706.03762') or None,
], ids=['title_match', 'arxiv_id', 'paper_id', 'arxiv_search'])
def test_semantic_scholar_quick_lookups_send_twice_at_most(connect, lookup):
    new_checker, transport = connect('semantic_scholar', _Response(429))

    assert lookup(new_checker()) is None
    assert transport.sent_at == [1000.0, 1001.0]


def test_a_refused_semantic_scholar_reference_is_reported_as_an_api_failure_after_few_requests(connect):
    new_checker, transport = connect('semantic_scholar', _Response(429))
    reference = {'title': 'A cited title about nothing in particular', 'authors': ['A. Author'], 'year': 2020,
                 'url': 'https://api.semanticscholar.org/CorpusID:123',
                 'raw_text': 'A. Author. A cited title about nothing in particular. 2020.'}

    verified, errors, url = new_checker().verify_reference(reference)

    assert verified is None and url is None
    assert [error['error_type'] for error in errors] == ['api_failure']
    assert all('api.semanticscholar.org' in endpoint for endpoint in transport.endpoints)
    assert transport.endpoints[0].endswith('/paper/CorpusId:123')
    # 1 s, 2 s and 4 s apart, then the cooldown is longer than a lookup waits.
    assert transport.sent_at == [1000.0, 1001.0, 1003.0, 1007.0]


# --- Cancellation and deadline of the check ----------------------------------------------

def test_cancelling_a_check_ends_the_wait_for_a_cooldown(monkeypatch, clock):
    cancel = threading.Event()
    sent = []

    class Database:
        def verify_reference(self, _reference):
            def send(_timeout):
                sent.append(clock.now)
                return _Response(429, retry_after='2')
            provider_http.request('openalex', send, timeout=30)

    def sleep_until_cancelled(seconds):
        clock.now += seconds
        cancel.set()

    monkeypatch.setattr(clock, 'sleep', sleep_until_cancelled)
    with patch.object(EnhancedHybridReferenceChecker, '_initialize_checker', return_value=None):
        hybrid = EnhancedHybridReferenceChecker(enable_openalex=False, enable_crossref=False,
                                                enable_arxiv_citation=False, cancel_event=cancel)

    with pytest.raises(VerificationCancelled):
        hybrid._try_api_live('openalex', Database(), {'title': 'A cited title'})

    assert sent == [1000.0] and clock.now < 1000.5


@pytest.mark.parametrize('name', PROVIDERS)
def test_a_search_past_the_deadline_ends_at_once(connect, clock, caplog, name):
    """The retry loop took the deadline for a transport failure and slept on."""
    caplog.set_level('DEBUG')
    new_checker, transport = connect(name, _Response(200, SEARCH[name][1]))
    checker = new_checker()

    with provider_http.request_scope(deadline=clock.now - 1):
        if name == 'semantic_scholar':
            _assert_search_fails(name, checker)
        else:
            with pytest.raises(requests.exceptions.Timeout, match='deadline of this check'):
                SEARCH[name][0](checker)

    assert transport.sent_at == [] and clock.now == 1000.0
    assert '[PROVIDER_FAILURE]' not in caplog.text and 'Retrying' not in caplog.text


@pytest.mark.parametrize('name', PROVIDERS)
def test_a_doi_lookup_past_the_deadline_ends_at_once(connect, clock, caplog, name):
    caplog.set_level('DEBUG')
    new_checker, transport = connect(name, _Response(200, DOI_LOOKUP[name][1]))

    with provider_http.request_scope(deadline=clock.now - 1):
        assert DOI_LOOKUP[name][0](new_checker()) is None

    assert transport.sent_at == [] and clock.now == 1000.0
    assert '[PROVIDER_FAILURE]' not in caplog.text and 'Retrying' not in caplog.text


@pytest.mark.parametrize('lookup', [
    lambda checker: checker._match_paper_by_title_uncached('A cited title'),
    lambda checker: checker._get_paper_by_arxiv_id_uncached('1706.03762'),
    lambda checker: checker._get_paper_by_id_uncached('p1'),
], ids=['title_match', 'arxiv_id', 'paper_id'])
def test_semantic_scholar_quick_lookups_past_the_deadline_end_at_once(connect, clock, lookup):
    new_checker, transport = connect('semantic_scholar', _Response(200, {'paperId': 'p1'}))

    with provider_http.request_scope(deadline=clock.now - 1):
        assert lookup(new_checker()) is None

    assert transport.sent_at == [] and clock.now == 1000.0


def test_a_semantic_scholar_reference_past_the_deadline_neither_sends_nor_sleeps(connect, clock):
    new_checker, transport = connect('semantic_scholar', _Response(200, {'paperId': 'p1'}))
    reference = {'title': 'A cited title about nothing in particular', 'authors': ['A. Author'], 'year': 2020,
                 'url': 'https://api.semanticscholar.org/CorpusID:123',
                 'raw_text': 'A. Author. A cited title about nothing in particular. 2020.'}

    with provider_http.request_scope(deadline=clock.now - 1):
        verified, _errors, _url = new_checker().verify_reference(reference)

    assert verified is None
    assert transport.sent_at == [] and clock.now == 1000.0


@pytest.mark.parametrize('name', PROVIDERS)
@pytest.mark.parametrize('lookups', [SEARCH, DOI_LOOKUP], ids=['search', 'doi_lookup'])
def test_a_cancelled_lookup_ends_at_once(connect, clock, name, lookups):
    def check_cancelled():
        raise VerificationCancelled('cancelled')

    new_checker, transport = connect(name, _Response(200, lookups[name][1]))

    with provider_http.request_scope(check_cancelled=check_cancelled), pytest.raises(VerificationCancelled):
        lookups[name][0](new_checker())

    assert transport.sent_at == [] and clock.now == 1000.0
