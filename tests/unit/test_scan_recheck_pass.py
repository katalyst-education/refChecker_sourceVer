"""A scan checks the references whose sources did not answer once more before it completes.

Offline: fake sources behind the shared HTTP 429 handling, a fake clock, a
temporary database. Nothing sleeps and no provider is contacted.
"""

import asyncio
import copy
import threading
import time
from unittest.mock import AsyncMock

import pytest
import requests

from backend import database
from backend import refchecker_wrapper as wrapper
from backend.database import Database
from backend.refchecker_wrapper import ProgressRefChecker
from backend.reference_status import is_source_unavailable
from refchecker.checkers import provider_retry
from refchecker.utils import provider_http

FOUND = {'title': 'Attention is all you need', 'authors': ['Ashish Vaswani'], 'year': 2017}
WRONG_YEAR = {'title': 'Deep residual learning for image recognition', 'authors': ['Kaiming He'], 'year': 2019}
WARNED = {'title': 'Adam a method for stochastic optimization', 'authors': ['Diederik Kingma'], 'year': 2015}
MISSING = {'title': 'A paper no database has ever held', 'authors': ['Nobody Known'], 'year': 2021}
NO_DOI = {'title': 'Learning representations by back-propagating errors', 'authors': ['David Rumelhart'], 'year': 1986}
REFERENCES = [FOUND, WRONG_YEAR, WARNED, MISSING, FOUND]  # the last one is a duplicate

NOT_FOUND = [{'error_type': 'unverified', 'error_details': 'Paper not found by any checker',
              'verification_reason': 'no_match', 'sources_checked': 1, 'sources_negative': 1}]
SOURCE_FAILED = [{'error_type': 'unverified', 'error_details': 'checker failures: OpenAlex: rate limited',
                  'verification_reason': 'provider_failure', 'sources_checked': 1, 'sources_negative': 0,
                  'sources_failed': ['openalex']}]


def _paper(reference, number, **changes):
    return {'title': reference['title'], 'authors': [{'name': name} for name in reference['authors']],
            'year': reference['year'], '_matched_database': 'OpenAlex',
            'externalIds': {'DOI': f'10.1000/{number}'}, **changes}


CATALOGUE = {
    FOUND['title']: (_paper(FOUND, 1), [], 'https://openalex.org/W1'),
    WRONG_YEAR['title']: (_paper(WRONG_YEAR, 2, year=2016),
                          [{'error_type': 'year', 'error_details': 'Year mismatch', 'ref_year_correct': 2016}],
                          'https://openalex.org/W2'),
    WARNED['title']: (_paper(WARNED, 3),
                      [{'warning_type': 'venue', 'warning_details': 'Venue missing', 'ref_venue_correct': 'ICLR'}],
                      'https://openalex.org/W3'),
    MISSING['title']: (None, NOT_FOUND, None),
    NO_DOI['title']: ({'title': NO_DOI['title'], 'authors': [{'name': 'David Rumelhart'}], 'year': 1986},
                      [], 'https://openalex.org/W5'),
}


class _Clock:
    def __init__(self):
        self.now = 1000.0
        self.pauses = []  # waits of the recheck pass
        self.on_pause = None

    def monotonic(self):
        return self.now

    def time(self):
        return 1_800_000_000 + self.now

    def sleep(self, seconds):
        self.now += seconds

    async def pause(self, seconds):
        self.pauses.append(seconds)
        self.now += seconds
        if self.on_pause:
            self.on_pause()


class _TimedOut(BaseException):
    """Stands for the 120 s limit of one reference check."""


class _Response:
    def __init__(self, status, retry_after=None):
        self.status_code = status
        self.headers = {} if retry_after is None else {'Retry-After': str(retry_after)}


class _Source:
    """Fake provider routing reached through the shared HTTP 429 handling.

    ``failures`` lists, per title, what the first lookups run into: 'timeout'
    or the Retry-After seconds of an HTTP 429. ``down`` answers every lookup
    with HTTP 429 and that Retry-After. A lookup takes ``seconds_per_lookup``
    on the fake clock, whatever its outcome.
    """

    def __init__(self, clock, failures=None, *, down=None, seconds_per_lookup=0.0, routes=None):
        self.clock, self.down, self.seconds_per_lookup = clock, down, seconds_per_lookup
        self.failures = {title: list(plan) for title, plan in (failures or {}).items()}
        self.routes = routes or {}
        self.lookups = []

    def verify(self, reference):
        title = reference['title']
        self.lookups.append(title)
        try:
            return self._look_up(title)
        finally:
            self.clock.now += self.seconds_per_lookup

    def _look_up(self, title):
        plan = self.failures.get(title)
        failure = plan.pop(0) if plan else self.down
        if failure == 'timeout':
            raise _TimedOut
        provider, label = self.routes.get(title, ('openalex', 'OpenAlex'))
        answer = _Response(200) if failure is None else _Response(429, failure)
        try:
            provider_http.request(provider, lambda _timeout: answer, timeout=30, attempts=1, max_wait=0.0)
        except requests.exceptions.RequestException:  # HTTP 429, or the deadline of the check
            return None, [{**SOURCE_FAILED[0], 'sources_failed': [provider],
                           'error_details': f'checker failures: {label}: rate limited'}], None
        paper, findings, url = copy.deepcopy(CATALOGUE[title])
        if paper and provider != 'openalex':
            paper['_matched_database'] = label
            url = f'https://{provider}.example.test/{url.rsplit("/", 1)[-1]}'
        return paper, findings, url


async def _run_inline(check, *args):
    try:
        return check(*args)
    except _TimedOut:
        raise asyncio.TimeoutError


@pytest.fixture
def clock(monkeypatch, tmp_path):
    fake = _Clock()
    monkeypatch.setattr(provider_http, 'time', fake)
    monkeypatch.setattr(provider_retry, 'time', fake)
    monkeypatch.setattr(provider_http.random, 'uniform', lambda low, high: 1.0)
    monkeypatch.setattr(wrapper, 'time', fake)
    monkeypatch.setattr(wrapper, '_run_reference_check', _run_inline)
    monkeypatch.setattr(wrapper, '_recheck_sleep', fake.pause, raising=False)
    monkeypatch.setattr(wrapper, 'create_limiter', lambda: asyncio.Semaphore(1))  # one check at a time
    provider_http.reset()
    empty_cache = Database(str(tmp_path / 'scan.db'))
    asyncio.run(empty_cache.init_db())
    monkeypatch.setattr(database, 'db', empty_cache)
    yield fake
    provider_http.reset()


def _numbered(references):
    seen, rows = {}, []
    for reference in references:
        seen[reference['title']] = seen.get(reference['title'], 0) + 1
        rows.append({**reference, 'ref_uid': f"{reference['title'][:9]}#{seen[reference['title']]}"})
    return rows


def _checker(source, cancel_event=None):
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker.enrich_enabled = False
    checker.check_id = None
    checker.cancel_event = cancel_event or threading.Event()
    checker._verify_reference = source.verify
    checker._add_citation_comparisons = AsyncMock(side_effect=lambda _reference, result: result)
    checker.events = []

    async def record(event, data):
        checker.events.append((event, copy.deepcopy(data)))

    checker.progress_callback = record
    return checker


def _scan(source, references, cancel_event=None):
    checker = _checker(source, cancel_event)
    rows = _numbered(references)
    results, *counters = asyncio.run(checker._check_references_parallel(rows, len(rows)))
    return {row['ref_uid']: row for row in results}, counters, checker.events


def _finding(row):
    return (
        row['status'],
        row.get('errors') or [],
        row.get('warnings') or [],
        row.get('suggestions') or [],
        row.get('matched_database'),
        row.get('verified_url'),
        row.get('authoritative_urls') or [],
    )


def _last_summary(events):
    return [data for event, data in events if event == 'summary_update'][-1]


ORDERS = {
    'document order': REFERENCES,
    'reversed': REFERENCES[::-1],
    'duplicate first': [FOUND, FOUND, MISSING, WARNED, WRONG_YEAR],
    'missing first': [MISSING, WRONG_YEAR, FOUND, WARNED, FOUND],
}
FAILURES = {
    'one 429 pauses the source for all': lambda order: {order[0]['title']: [20]},
    'timeouts and a 429': lambda order: {WRONG_YEAR['title']: ['timeout'], MISSING['title']: [3],
                                         FOUND['title']: ['timeout']},
    'two failures in a row': lambda order: {WARNED['title']: ['timeout', 2], FOUND['title']: [4]},
}
MIXED_ROUTES = {
    WRONG_YEAR['title']: ('crossref', 'CrossRef'),
    WARNED['title']: ('semantic_scholar', 'Semantic Scholar'),
    MISSING['title']: ('crossref', 'CrossRef'),
}


@pytest.mark.parametrize('order', ORDERS.values(), ids=ORDERS.keys())
@pytest.mark.parametrize('failures', FAILURES.values(), ids=FAILURES.keys())
@pytest.mark.parametrize('routes', [{}, MIXED_ROUTES], ids=['one source', 'three sources'])
def test_a_scan_with_failing_sources_ends_like_one_where_every_source_answers(clock, tmp_path, monkeypatch, order, failures, routes):
    expected, expected_counters, _events = _scan(_Source(clock, routes=routes), order)
    assert {uid: row['status'] for uid, row in expected.items()} == {
        'Attention#1': 'verified', 'Attention#2': 'verified', 'Deep resi#1': 'error',
        'Adam a me#1': 'warning', 'A paper n#1': 'unverified',
    }
    assert expected['Attention#1']['matched_database'] == 'OpenAlex'
    assert expected['Attention#1']['verified_url'] == 'https://openalex.org/W1'
    if routes:
        assert expected['Deep resi#1']['matched_database'] == 'CrossRef'
        assert expected['Adam a me#1']['matched_database'] == 'Semantic Scholar'

    provider_http.reset()
    empty_cache = Database(str(tmp_path / 'second.db'))
    asyncio.run(empty_cache.init_db())
    monkeypatch.setattr(database, 'db', empty_cache)
    source = _Source(clock, failures(order), routes=routes)
    rows, counters, events = _scan(source, order)

    provisional = [data for event, data in events if event == 'reference_result' and is_source_unavailable(data)]
    assert provisional, 'the injected failures must have left provisional results'
    assert list(rows) == list(expected) == [row['ref_uid'] for row in _numbered(order)]
    assert {uid: _finding(row) for uid, row in rows.items()} == {uid: _finding(row) for uid, row in expected.items()}
    assert counters == expected_counters
    assert not any(is_source_unavailable(row) for row in rows.values())
    assert _finding(rows['Attention#1']) == _finding(rows['Attention#2'])

    summary = _last_summary(events)
    assert summary['processed_refs'] == summary['total_refs'] == len(order)
    names = ('errors_count', 'warnings_count', 'suggestions_count', 'unverified_count', 'verified_count',
             'refs_with_errors', 'refs_with_warnings_only', 'refs_with_suggestions_only', 'refs_verified')
    assert [summary[name] for name in names] == expected_counters


def test_only_references_whose_source_did_not_answer_are_checked_again(clock):
    source = _Source(clock, {WARNED['title']: ['timeout']})

    rows, _counters, events = _scan(source, [FOUND, WRONG_YEAR, WARNED, MISSING])

    assert source.lookups.count(WARNED['title']) == 2
    assert [source.lookups.count(ref['title']) for ref in (FOUND, WRONG_YEAR, MISSING)] == [1, 1, 1]
    assert rows['Adam a me#1']['status'] == 'warning'
    assert clock.pauses == []  # no cooldown is open after a timeout

    emitted = [data['ref_uid'] for event, data in events if event == 'reference_result']
    assert emitted == ['Attention#1', 'Deep resi#1', 'Adam a me#1', 'A paper n#1', 'Adam a me#1']
    announced = [data['ref_uid'] for event, data in events if event == 'checking_reference']
    assert announced.count('Adam a me#1') == 1  # the row keeps its provisional result while it is checked again


def test_the_pass_waits_for_the_cooldown_to_end(clock):
    source = _Source(clock, {FOUND['title']: [20]})

    rows, _counters, _events = _scan(source, [FOUND])

    assert rows['Attention#1']['status'] == 'verified'
    assert sum(clock.pauses) == pytest.approx(20)
    assert source.lookups == [FOUND['title']] * 2


def test_a_source_that_stays_down_is_asked_in_two_rounds_at_most(clock):
    source = _Source(clock, down=5)

    rows, counters, _events = _scan(source, [FOUND, MISSING])

    assert source.lookups.count(FOUND['title']) == 3 and source.lookups.count(MISSING['title']) == 3
    for row in rows.values():
        assert row['status'] == 'unverified' and is_source_unavailable(row)
        assert row['errors'][0]['verification_reason'] == 'provider_failure'
    assert counters[3] == 2  # unverified_count: the bucket stays the same


def test_no_second_round_once_the_budget_is_used_up(clock):
    source = _Source(clock, down=5, seconds_per_lookup=wrapper.RECHECK_BUDGET_SECONDS + 100)

    rows, _counters, _events = _scan(source, [FOUND])

    assert len(source.lookups) == 2  # the scan and the first round
    assert is_source_unavailable(rows['Attention#1'])


def test_no_check_starts_after_the_budget_ended_within_a_round(clock):
    source = _Source(clock, {FOUND['title']: ['timeout'], MISSING['title']: ['timeout']},
                     seconds_per_lookup=wrapper.RECHECK_BUDGET_SECONDS + 100)

    rows, _counters, _events = _scan(source, [FOUND, MISSING])

    assert source.lookups == [FOUND['title'], MISSING['title'], FOUND['title']]
    assert is_source_unavailable(rows['Attention#1'])  # the answer arrived after the budget
    assert is_source_unavailable(rows['A paper n#1'])


def test_a_long_retry_after_ends_the_pass_without_waiting(clock):
    source = _Source(clock, down=3600)

    rows, _counters, _events = _scan(source, [FOUND])

    assert clock.pauses == []
    assert source.lookups == [FOUND['title']]
    assert is_source_unavailable(rows['Attention#1'])


def test_a_longer_cooldown_during_the_wait_ends_the_pass_at_the_next_poll(clock):
    def extend_cooldown():
        with pytest.raises(requests.exceptions.RequestException):
            provider_http.request('crossref', lambda _: _Response(429, 3600), timeout=30, attempts=1)

    clock.on_pause = extend_cooldown
    source = _Source(clock, down=30)
    rows, _counters, _events = _scan(source, [FOUND])

    assert clock.pauses == [wrapper._RECHECK_CANCEL_POLL_SECONDS]
    assert source.lookups == [FOUND['title']]
    assert is_source_unavailable(rows['Attention#1'])


def test_cancelling_while_the_pass_waits_ends_the_scan(clock):
    cancel_event = threading.Event()
    clock.on_pause = cancel_event.set
    source = _Source(clock, down=30)

    with pytest.raises(asyncio.CancelledError):
        _scan(source, [FOUND], cancel_event)

    assert len(clock.pauses) == 1 and clock.pauses[0] < 30  # waits in steps, asks after each
    assert source.lookups == [FOUND['title']]


@pytest.mark.parametrize('cancel', [False, True])
def test_in_flight_recheck_ends_at_the_budget_or_on_cancellation(clock, monkeypatch, cancel):
    monkeypatch.setattr(wrapper, 'time', time)
    monkeypatch.setattr(wrapper, 'RECHECK_BUDGET_SECONDS', 0.05)
    monkeypatch.setattr(wrapper, '_RECHECK_CANCEL_POLL_SECONDS', 0.01)
    checker = _checker(_Source(clock))
    row = {'ref_uid': 'u1', 'status': 'unverified', 'errors': copy.deepcopy(SOURCE_FAILED)}
    results = {0: row}
    finished = False

    async def stalled_check(*args, **kwargs):
        nonlocal finished
        if cancel:
            checker.cancel_event.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished = True

    monkeypatch.setattr(checker, '_check_single_reference_with_limit', stalled_check)

    async def run():
        recheck = checker._recheck_unavailable_references([{**FOUND, 'ref_uid': 'u1'}], results, 1, {})
        if cancel:
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(recheck, timeout=1)
        else:
            await asyncio.wait_for(recheck, timeout=1)
        assert finished and results[0] is row and checker.events == []

    asyncio.run(run())


@pytest.mark.parametrize('field,value', [
    ('user_verdict', {'verdict': 'correct'}), ('review_list', 'list-1'), ('correction_applied', True),
    ('manual_edit', {'original': {'title': 'Extracted title'}}), ('review_revision', 'user-change'),
])
def test_a_row_the_user_changed_is_not_checked_again(clock, field, value):
    source = _Source(clock)
    checker = _checker(source)
    row = {'ref_uid': 'u1', 'index': 1, 'status': 'unverified', 'errors': copy.deepcopy(SOURCE_FAILED), field: value}
    results = {0: row}

    asyncio.run(checker._recheck_unavailable_references([{**FOUND, 'ref_uid': 'u1'}], results, 1, {}))

    assert source.lookups == [] and results[0] is row and checker.events == []


def test_a_recheck_does_not_replace_a_row_changed_while_it_waits(clock, monkeypatch):
    checker = _checker(_Source(clock))
    row = {'ref_uid': 'u1', 'status': 'unverified', 'errors': copy.deepcopy(SOURCE_FAILED)}
    changed = {**row, 'title': 'Edited title', 'review_list': 'list-1'}
    results = {0: row}

    async def verify(*args, **kwargs):
        results[0] = changed
        return {'ref_uid': 'u1', 'status': 'verified'}

    monkeypatch.setattr(checker, '_check_single_reference_with_limit', verify)
    asyncio.run(checker._recheck_unavailable_references([{**FOUND, 'ref_uid': 'u1'}], results, 1, {}))

    assert results == {0: changed} and checker.events == []


def test_a_rechecked_result_replaces_the_cached_provisional_one(clock):
    _scan(_Source(clock, {NO_DOI['title']: [5]}), [NO_DOI])

    cached = asyncio.run(database.db.lookup_verified_reference(dict(NO_DOI)))
    assert cached['result']['status'] == 'verified'
    assert ProgressRefChecker._can_reuse_cached_result(cached['result'])


def test_duplicates_end_alike_and_the_provisional_result_is_not_reused(clock):
    rows, _counters, _events = _scan(_Source(clock, {FOUND['title']: [5]}), [FOUND, FOUND])

    assert rows['Attention#1']['status'] == 'verified'
    assert _finding(rows['Attention#1']) == _finding(rows['Attention#2'])
    # The result found a DOI and is cached under it. The entry under the cited
    # title is still the provisional one, which no later check reuses.
    by_title = asyncio.run(database.db.lookup_verified_reference(dict(FOUND)))
    assert not ProgressRefChecker._can_reuse_cached_result(by_title['result'])
    by_doi = asyncio.run(database.db.lookup_verified_reference({**FOUND, 'doi': '10.1000/1'}))
    assert by_doi['result']['status'] == 'verified'


def test_a_result_that_stays_unavailable_is_never_reused_from_the_cache(clock):
    _scan(_Source(clock, down=5), [FOUND])

    cached = asyncio.run(database.db.lookup_verified_reference(dict(FOUND)))
    assert not (cached and ProgressRefChecker._can_reuse_cached_result(cached['result']))
