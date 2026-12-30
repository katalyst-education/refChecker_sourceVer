"""Lookups outside the checkers share a provider's cooldown after HTTP 429.

They add detail to a result that already exists (card details, publication
year, open-access link, retraction flag), so they neither wait for a cooldown
nor send again after HTTP 429. Fake transport and a fake clock only.
"""

from unittest.mock import Mock

import pytest
import requests

from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core import bulk_pipeline, retraction
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils import enrichment, provider_http, publication_years, reference_fulltext
from refchecker.utils.provider_http import RateLimited

URLS = {
    'openalex': 'https://api.openalex.org/works/doi:10.1%2Fx',
    'crossref': 'https://api.crossref.org/works/10.1%2Fx',
    'semantic_scholar': 'https://api.semanticscholar.org/graph/v1/paper/DOI:10.1%2Fx',
}


class _Clock:
    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class _Response:
    def __init__(self, status, payload=None, retry_after=None):
        self.status_code = status
        self.payload = payload if payload is not None else {}
        self.headers = {} if retry_after is None else {'Retry-After': retry_after}

    def json(self):
        return self.payload


class _Web:
    """Fake requests.get and requests.post: notes the host of every request."""

    def __init__(self):
        self.sent = []
        self.status = 200

    def request(self, url, **_kwargs):
        self.sent.append(url.split('/')[2])
        return _Response(self.status)


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(provider_http, 'time', fake)
    monkeypatch.setattr(provider_http.random, 'uniform', lambda low, high: 1.0)
    return fake


@pytest.fixture
def web(monkeypatch, clock):
    fake = _Web()
    monkeypatch.setattr(requests, 'get', fake.request)
    monkeypatch.setattr(requests, 'post', fake.request)
    return fake


def _open_cooldown(provider, retry_after='3'):
    """A checker of the provider is refused; three seconds a checker would wait out."""
    with pytest.raises(RateLimited):
        provider_http.request(provider, lambda _timeout: _Response(429, retry_after=retry_after),
                              timeout=30, attempts=1)


# --- provider_http.get -------------------------------------------------------------------

def test_get_fetches_other_hosts_directly(web, clock):
    for provider in URLS:
        _open_cooldown(provider)

    assert provider_http.get('https://api.unpaywall.org/v2/10.1/x', timeout=5).status_code == 200
    assert web.sent == ['api.unpaywall.org']


@pytest.mark.parametrize('provider', URLS)
def test_get_sends_nothing_during_a_cooldown_and_does_not_wait_for_it(web, clock, provider):
    _open_cooldown(provider)

    with pytest.raises(RateLimited):
        provider_http.get(URLS[provider], timeout=5)

    assert web.sent == [] and clock.slept == []


@pytest.mark.parametrize('provider', URLS)
def test_get_is_not_sent_again_after_429_and_opens_the_cooldown(web, clock, provider):
    web.status = 429

    for _ in range(2):
        with pytest.raises(RateLimited):
            provider_http.get(URLS[provider], timeout=5)

    assert len(web.sent) == 1 and clock.slept == []


def test_get_waits_for_its_turn_between_checker_requests(web, clock):
    provider_http.request('openalex', lambda _timeout: _Response(200), timeout=30, min_interval=0.1)

    assert provider_http.get(URLS['openalex'], timeout=5).status_code == 200
    assert clock.slept == pytest.approx([0.1])


# --- The lookups -------------------------------------------------------------------------

def _paper_checker():
    checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    checker.cache_dir = None
    checker._api_performance = {'semantic_scholar': {'success': 0, 'failed': 0, 'rate_limited': 0}}
    return checker


LOOKUPS = [
    ('openalex', lambda: enrichment._fetch_openalex_by_doi('10.1/x')),
    ('crossref', lambda: enrichment._fetch_crossref_by_doi('10.1/x')),
    ('semantic_scholar', lambda: enrichment._fetch_s2_by_doi('10.1/x')),
    ('openalex', lambda: publication_years._openalex_year('10.1/x')),
    ('crossref', lambda: publication_years._crossref_year('10.1/x')),
    ('semantic_scholar', lambda: publication_years._semantic_scholar_year('10.1/x')),
    ('openalex', lambda: reference_fulltext._oa_pdf_url_from_openalex('10.1/x')),
    ('openalex', lambda: retraction._default_fetch(['10.1/x'])),
    ('semantic_scholar', lambda: _paper_checker().get_paper_metadata_from_semantic_scholar('1706.03762')),
]
LOOKUP_IDS = ['card_openalex', 'card_crossref', 'card_semantic_scholar', 'year_openalex', 'year_crossref',
              'year_semantic_scholar', 'fulltext_openalex', 'retraction_openalex', 'paper_semantic_scholar']


@pytest.mark.parametrize('provider, lookup', LOOKUPS, ids=LOOKUP_IDS)
def test_a_lookup_sends_nothing_during_the_cooldown_of_its_provider(web, clock, provider, lookup):
    _open_cooldown(provider)

    assert not lookup()  # what each lookup returns when it learns nothing
    assert web.sent == [] and clock.slept == []


@pytest.mark.parametrize('provider, lookup', LOOKUPS, ids=LOOKUP_IDS)
def test_a_refused_lookup_is_sent_once_and_keeps_the_checkers_away(web, clock, provider, lookup):
    web.status = 429

    assert not lookup()
    assert len(web.sent) == 1 and clock.slept == []

    with pytest.raises(RateLimited):  # a checker of the same provider, right after
        provider_http.request(provider, web.request, timeout=30, max_wait=0)
    assert len(web.sent) == 1


@pytest.mark.parametrize('provider, lookup', LOOKUPS, ids=LOOKUP_IDS)
def test_a_lookup_is_sent_when_nothing_is_refused(web, clock, provider, lookup):
    lookup()

    assert len(web.sent) == 1 and provider.replace('_', '') in web.sent[0]


def test_retraction_lookup_stops_at_the_first_429(web, clock):
    web.status = 429

    assert retraction._default_fetch([f'10.1/{number}' for number in range(90)]) == {}
    assert web.sent == ['api.openalex.org']  # three requests of 40 DOIs were due


def test_paper_metadata_lookup_counts_a_cooldown_as_rate_limited(web, clock):
    checker = _paper_checker()
    _open_cooldown('semantic_scholar')

    assert checker.get_paper_metadata_from_semantic_scholar('1706.03762') is None
    assert checker._api_performance['semantic_scholar'] == {'success': 0, 'failed': 0, 'rate_limited': 1}


def test_batch_prefetch_sends_nothing_during_a_cooldown(monkeypatch, web, clock):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    hybrid = EnhancedHybridReferenceChecker()
    hybrid.semantic_scholar = Mock(database_label='Semantic Scholar')
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel, cli.db_path = hybrid, False, None
    reference = {'title': 'Thin film crystallization in silicon', 'authors': ['John Smith'], 'year': 2020,
                 'venue': 'Segoh Research', 'doi': '10.1000/original', 'volume': '12', 'pages': '123-129'}

    assert bulk_pipeline._batch_prefetch_ss_metadata([dict(reference)], cli, BulkVerificationCache()) == 0
    assert web.sent == ['api.semanticscholar.org']  # the reference is one the batch asks for

    _open_cooldown('semantic_scholar')
    assert bulk_pipeline._batch_prefetch_ss_metadata([dict(reference)], cli, BulkVerificationCache()) == 0
    assert web.sent == ['api.semanticscholar.org']
