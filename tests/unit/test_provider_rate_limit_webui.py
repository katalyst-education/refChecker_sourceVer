"""WebUI orchestration under provider rate limits; fake transport only."""

import asyncio
import time
from unittest.mock import AsyncMock, Mock

import pytest
import requests

from backend import database
from backend import refchecker_wrapper as wrapper
from backend.refchecker_wrapper import ProgressRefChecker
from refchecker.utils import provider_http

REFERENCE = {'title': 'A cited title', 'authors': ['A. Author'], 'year': 2020}
TIMED_OUT = [{'error_type': 'unverified', 'error_details': 'Verification timed out',
              'verification_reason': 'timeout'}]


class _Response:
    def __init__(self, status=200, retry_after=None):
        self.status_code = status
        self.headers = {} if retry_after is None else {'Retry-After': retry_after}

    def json(self):
        return {}


class _Check:
    """A reference check that asks OpenAlex once it has run for ``seconds``."""

    def __init__(self, result, seconds):
        self.result, self.seconds = result, seconds
        self.sent, self.outcome = [], []

    def __call__(self, *_args):
        time.sleep(self.seconds)
        try:
            provider_http.request('openalex', lambda _timeout: self.sent.append(1) or _Response(), timeout=30)
            self.outcome.append('sent')
        except requests.exceptions.Timeout:
            self.outcome.append('deadline')
        return self.result


@pytest.fixture
def no_cached_results(monkeypatch):
    monkeypatch.setattr(database, 'db', Mock(lookup_verified_reference=AsyncMock(return_value=None),
                                             find_verified_by_fuzzy=AsyncMock(return_value=None)))


def _recheck(check):
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker._verify_reference = check
    checker._format_verification_result = lambda reference, index, data, errors, url: errors
    return asyncio.run(checker._check_reference(dict(REFERENCE), 1))


def _scan(check):
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker._check_cancelled = AsyncMock()
    checker.emit_progress = AsyncMock()
    checker._add_citation_comparisons = AsyncMock(side_effect=lambda _reference, result: result)
    checker._check_reference_sync = check

    async def scan():
        return await checker._check_single_reference_with_limit(
            dict(REFERENCE), 0, 1, asyncio.get_running_loop(), limiter=asyncio.Semaphore(1))

    return asyncio.run(scan())  # returns once the worker thread has ended


def test_a_recheck_that_timed_out_sends_no_more_provider_requests(monkeypatch, no_cached_results):
    monkeypatch.setattr(wrapper, 'REFERENCE_TIMEOUT_SECONDS', 0.05, raising=False)
    check = _Check((None, [], None), seconds=0.25)  # still running when the WebUI has given up

    assert _recheck(check) == TIMED_OUT
    assert check.outcome == ['deadline'] and check.sent == []


def test_a_scanned_reference_that_timed_out_sends_no_more_provider_requests(monkeypatch, no_cached_results):
    monkeypatch.setattr(wrapper, 'REFERENCE_TIMEOUT_SECONDS', 0.05, raising=False)
    check = _Check({'status': 'verified'}, seconds=0.25)

    result = _scan(check)

    assert result['status'] == 'unverified' and result['errors'] == TIMED_OUT
    assert check.outcome == ['deadline'] and check.sent == []


def test_reference_checks_within_their_time_reach_the_providers(no_cached_results):
    recheck, scan = _Check((None, [], None), seconds=0), _Check({'status': 'verified'}, seconds=0)

    assert _recheck(recheck) == []
    assert _scan(scan)['status'] == 'verified'
    assert recheck.outcome == scan.outcome == ['sent']


def test_pdf_link_lookup_leaves_crossref_alone_during_its_cooldown(monkeypatch):
    sent = []
    monkeypatch.setattr(requests, 'get', lambda url, **_kwargs: sent.append(url.split('/')[2]) or _Response())
    with pytest.raises(provider_http.RateLimited):
        provider_http.request('crossref', lambda _timeout: _Response(429, '60'), timeout=30, attempts=1)

    urls = asyncio.run(ProgressRefChecker.__new__(ProgressRefChecker)._resolve_doi_to_pdf_urls('10.1000/182'))

    assert urls == [] and sent == ['api.unpaywall.org']
