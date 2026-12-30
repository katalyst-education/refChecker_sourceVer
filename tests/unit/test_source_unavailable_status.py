"""Which unverified rows count as "source unavailable", and where the reason comes from.

Offline: fake clock, fake checkers, no provider is contacted.
"""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

from backend import database
from backend import refchecker_wrapper as wrapper
from backend.refchecker_wrapper import ProgressRefChecker
from backend.reference_result import project_verification_result
from backend.reference_status import is_source_unavailable, sanitize_errors
from refchecker.utils import provider_http

CASES = json.loads((Path(__file__).parents[1] / 'fixtures' / 'source_unavailable_cases.json').read_text())
REFERENCE = {'title': 'A cited title', 'authors': ['A. Author'], 'year': 2020}


@pytest.mark.parametrize('case', CASES, ids=[case['name'] for case in CASES])
def test_source_unavailable_is_derived_from_status_and_reason(case):
    # web-ui/src/utils/referenceStatus.test.js reads the same cases.
    assert is_source_unavailable(case['reference']) is case['unavailable']


class _Clock:
    now = 1000.0

    def monotonic(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(provider_http, 'time', fake)
    provider_http.reset()
    yield fake
    provider_http.reset()


def test_cooldown_remaining_names_every_provider(clock):
    assert provider_http.cooldown_remaining() == {'openalex': 0.0, 'semantic_scholar': 0.0, 'crossref': 0.0}


def test_cooldown_remaining_counts_down_to_zero(clock):
    provider_http._STATES['crossref'].cooldown_until = clock.now + 12.5

    assert provider_http.cooldown_remaining()['crossref'] == 12.5
    clock.now += 10
    assert provider_http.cooldown_remaining() == {'openalex': 0.0, 'semantic_scholar': 0.0, 'crossref': 2.5}
    clock.now += 10
    assert provider_http.cooldown_remaining()['crossref'] == 0.0


async def _timeout(*_args):
    raise asyncio.TimeoutError


@pytest.fixture
def no_cached_results(monkeypatch):
    monkeypatch.setattr(database, 'db', Mock(lookup_verified_reference=AsyncMock(return_value=None),
                                             find_verified_by_fuzzy=AsyncMock(return_value=None)))


def test_a_scanned_reference_that_timed_out_carries_the_reason(monkeypatch, no_cached_results):
    monkeypatch.setattr(wrapper, '_run_reference_check', _timeout)
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker._check_cancelled = AsyncMock()
    checker.emit_progress = AsyncMock()
    checker._add_citation_comparisons = AsyncMock(side_effect=lambda _reference, result: result)

    async def scan():
        return await checker._check_single_reference_with_limit(
            dict(REFERENCE), 0, 1, asyncio.get_running_loop(), limiter=asyncio.Semaphore(1))

    result = asyncio.run(scan())

    assert result['status'] == 'unverified'
    assert result['errors'] == [{'error_type': 'unverified', 'error_details': 'Verification timed out',
                                 'verification_reason': 'timeout'}]
    assert is_source_unavailable(result)


def test_a_recheck_that_timed_out_carries_the_reason(monkeypatch, no_cached_results):
    monkeypatch.setattr(wrapper, '_run_reference_check', _timeout)
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker.enrich_enabled = False

    result = asyncio.run(checker._check_reference(dict(REFERENCE), 1))

    assert result['status'] == 'unverified'
    assert result['errors'][0]['verification_reason'] == 'timeout'
    assert is_source_unavailable(result)


def test_failed_sources_reach_the_saved_row():
    raw = [{'error_type': 'unverified', 'error_details': 'x', 'verification_reason': 'provider_failure',
            'sources_failed': ['crossref']}]

    assert sanitize_errors(raw)[0]['sources_failed'] == ['crossref']
    row = project_verification_result(dict(REFERENCE), None, raw, None, index=1, enrich_enabled=False)
    assert row['errors'][0]['sources_failed'] == ['crossref']


@patch('refchecker.checkers.enhanced_hybrid_checker.time.sleep', return_value=None)
def test_the_hybrid_checker_names_the_sources_that_failed(_sleep):
    from tests.unit.test_enhanced_hybrid_checker import _build_checker

    _data, errors, _url = _build_checker().verify_reference({
        'title': 'Few-shot learning for personalized facial expression recognition',
        'authors': ['Anan Yao', 'Sheng Zhang', 'Ruisha Quif'],
        'venue': 'Proceedings of the 29th ACM International Conference on Multimedia',
        'year': 2021,
    })

    assert errors[0]['verification_reason'] == 'provider_failure'
    assert errors[0]['sources_failed'] == ['crossref']
