"""A scan checks the references whose sources did not answer once more before it completes.

Offline: fake sources behind the shared HTTP 429 handling, a fake clock, a
temporary database. Nothing sleeps and no provider is contacted.
"""

import asyncio
import copy
import threading
import time
from types import SimpleNamespace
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


def test_checks_that_finish_together_are_reported_in_document_order(clock):
    checker = _checker(_Source(clock))
    rows = _numbered(REFERENCES * 2)
    record, reported = checker.progress_callback, []

    async def record_slowly(event, data):
        await record(event, data)
        if event == 'reference_result':
            reported.append(data['ref_uid'])
            if len(reported) == 1:  # every other check finishes while this result is still being sent
                await asyncio.wait([task for task in asyncio.all_tasks() if task.get_name().startswith('ref-check-')])

    checker.progress_callback = record_slowly
    asyncio.run(checker._check_references_parallel(rows, len(rows)))

    assert reported == [row['ref_uid'] for row in rows]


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


_RATE_LIMITED_ADAPTERS = ('openreview_id', 'openreview_title', 'dnb', 'tib', 'zdb', 'open_library', 'econbiz')
_ARXIV_LOOKUPS = ('arxiv_id',)
_FIXTURE_TITLE = 'Synthetic bibliographic record for offline review'
_FIXTURE_OR_URL = 'https://openreview.net/forum?id=sourceFixture7'
_FIXTURE_ARXIV_URL = 'https://arxiv.org/abs/2401.00007'
_OTHER_PAGE = 'https://ieeexplore.ieee.org/document/1234567'  # a scholarly host without an adapter of its own


class _UnmockedTransport(BaseException):
    pass


def _deny_transport(*args, **kwargs):
    raise _UnmockedTransport('unmocked HTTP transport')


@pytest.fixture
def adapter_scan(clock, monkeypatch):
    from refchecker import authenticated_browser
    from refchecker.checkers import (
        arxiv_citation, dnb_sru, econbiz, enhanced_hybrid_checker, open_library, openreview_checker, webpage_checker)
    from refchecker.utils import arxiv_rate_limiter

    Hybrid = enhanced_hybrid_checker.EnhancedHybridReferenceChecker
    initialize = Hybrid._initialize_checker
    WebPageChecker = webpage_checker.WebPageChecker
    verify_raw_url = WebPageChecker.verify_raw_url_for_unverified_reference
    for module in (arxiv_citation, arxiv_rate_limiter, dnb_sru, econbiz, enhanced_hybrid_checker, open_library,
                   openreview_checker, webpage_checker):
        monkeypatch.setattr(module, 'time', clock)
    monkeypatch.setattr(arxiv_rate_limiter.ArXivRateLimiter, '_instance', None)
    monkeypatch.setattr(requests.sessions.Session, 'request', _deny_transport)
    monkeypatch.setattr(requests, 'get', _deny_transport)
    monkeypatch.setattr(authenticated_browser, 'current_authenticated_browser_profile', lambda: None)

    def make(name, send, *, cancel_event=None, send_web=None):
        monkeypatch.setattr(webpage_checker, 'get_public_url', send_web or _deny_transport)
        monkeypatch.setattr(WebPageChecker, 'verify_raw_url_for_unverified_reference',
                            verify_raw_url if send_web else lambda *_: (None, [], None))
        target = ('OpenReviewReferenceChecker' if name.startswith('openreview_') else
                  'OpenLibraryReferenceChecker' if name == 'open_library' else
                  'EconBizReferenceChecker' if name == 'econbiz' else
                  'ArXivCitationChecker' if name in _ARXIV_LOOKUPS else
                  f'{name.title()}SruReferenceChecker')

        def initialize_only_target(self, module_name, class_name, *args, **kwargs):
            if class_name == target:
                return initialize(self, module_name, class_name, *args, **kwargs)

        monkeypatch.setattr(Hybrid, '_initialize_checker', initialize_only_target)
        monkeypatch.setattr(arxiv_rate_limiter, '_arxiv_cache', arxiv_rate_limiter._ArxivCache())
        hybrid = Hybrid(enable_openalex=False, enable_arxiv_citation=name in _ARXIV_LOOKUPS, cancel_event=cancel_event)
        monkeypatch.setattr(hybrid, '_cross_verify_secondary', lambda *_: None)
        ref = {'title': _FIXTURE_TITLE, 'authors': ['Ana Example'], 'ref_uid': name}
        if name.startswith('openreview_'):
            adapter = hybrid.openreview
            adapter.request_delay = 0
            adapter.session.get = adapter.session.post = send
            if name == 'openreview_title':
                ref['venue'] = 'ICLR'
            else:
                ref['url'] = _FIXTURE_OR_URL
        elif name in _ARXIV_LOOKUPS:
            adapter = hybrid.arxiv_citation
            monkeypatch.setattr(requests, 'get', send)
            ref['year'] = 2024
            if name == 'arxiv_id':
                ref['url'] = _FIXTURE_ARXIV_URL
        else:
            adapter = getattr(hybrid, name)
            monkeypatch.setattr(adapter, '_wait_for_slot', lambda: None)
            monkeypatch.setattr(requests, 'get', send)
            ref['type'] = 'journal' if name == 'zdb' else 'book'
        adapter.cache_dir = None
        checker = _checker(SimpleNamespace(verify=hybrid.verify_reference))
        if name.startswith('openreview_'):
            del checker._verify_reference
            checker.checker = hybrid
        return hybrid, checker, ref

    return make


def _adapter_answer(name, status, retry_after=None, *, hit=False, url=''):
    response = requests.Response()
    response.status_code = status
    if retry_after is not None:
        response.headers['Retry-After'] = str(retry_after)
    if name.startswith('openreview_'):
        note = {'id': 'sourceFixture7', 'content': {'title': {'value': _FIXTURE_TITLE},
                                                   'authors': {'value': ['Ana Example']}}}
        response.json = lambda: {'notes': [note] if hit else []}
    elif name == 'open_library':
        record = {'key': '/works/OL100007W', 'title': _FIXTURE_TITLE,
                  'author_name': ['Ana Example'], 'first_publish_year': 2024}
        response.json = lambda: {'docs': [record] if hit else []}
    elif name == 'econbiz':
        record = {'id': '10000000007', 'title': _FIXTURE_TITLE, 'creator': ['Example, Ana'], 'date': ['2024']}
        response.json = lambda: {'hits': {'hits': [record] if hit else []}}
    elif name in _ARXIV_LOOKUPS and '/bibtex/' in url:
        response._content = (f'@misc{{example2024, title={{{_FIXTURE_TITLE}}}, author={{Ana Example}}, '
                             f'year={{2024}}, eprint={{2401.00007}}}}').encode()
    elif name in _ARXIV_LOOKUPS:
        entry = (f'<entry><id>{_FIXTURE_ARXIV_URL}v1</id><title>{_FIXTURE_TITLE}</title>'
                 '<author><name>Ana Example</name></author></entry>') if hit else ''
        response._content = f'<feed xmlns="http://www.w3.org/2005/Atom">{entry}</feed>'.encode()
    else:
        response._content = (b'<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">'
                             b'<numberOfRecords>0</numberOfRecords><records/></searchRetrieveResponse>')
    return response


def _web_page(url, status, title=''):
    response = requests.Response()
    response.status_code = status
    response.url = url
    response._content = f'<html><title>{title}</title><h1>{title}</h1></html>'.encode()
    return response


def _limit_each_check(monkeypatch, clock, *, seconds):
    """Give every check of a reference the deadline the scan gives it, on the fake clock."""
    monkeypatch.setattr(wrapper, 'REFERENCE_TIMEOUT_SECONDS', seconds)

    async def scoped_inline(check, *args):
        with provider_http.request_scope(deadline=clock.now + wrapper.REFERENCE_TIMEOUT_SECONDS):
            return check(*args)

    monkeypatch.setattr(wrapper, '_run_reference_check', scoped_inline)


def _scan_adapter(checker, reference):
    rows, *counts = asyncio.run(checker._check_references_parallel([reference], 1))
    frames = [row for event, row in checker.events if event == 'reference_result']
    return rows[0], counts, frames


@pytest.mark.parametrize('name', _RATE_LIMITED_ADAPTERS)
def test_real_adapter_long_retry_after_skips_followup_without_sleeping(clock, adapter_scan, name):
    sends = []

    def send(url, **kwargs):
        sends.append(url)
        return _adapter_answer(name, 429, 3600)

    _hybrid, checker, ref = adapter_scan(name, send, send_web=send)
    started_at = clock.now
    row, _, frames = _scan_adapter(checker, ref)

    assert len(sends) == 1, sends
    assert clock.now == started_at and clock.pauses == []
    assert len(frames) == 1 and is_source_unavailable(row)
    assert row['errors'][0]['sources_negative'] == 0


@pytest.mark.parametrize('name', _RATE_LIMITED_ADAPTERS)
def test_real_adapter_short_retry_after_recovers_like_full_scan(clock, adapter_scan, monkeypatch, tmp_path, name):
    sends = []
    down = False
    hit = name.startswith('openreview_') or name in ('open_library', 'econbiz', *_ARXIV_LOOKUPS)

    def send(url, **kwargs):
        sends.append(clock.now)
        return _adapter_answer(name, 429, 4) if down else _adapter_answer(name, 200, hit=hit, url=url)

    _, nominal, ref = adapter_scan(name, send, send_web=send if name == 'openreview_id' else None)
    expected, expected_counts, _ = _scan_adapter(nominal, ref)
    empty_cache = Database(str(tmp_path / 'recovery.db'))
    asyncio.run(empty_cache.init_db())
    monkeypatch.setattr(database, 'db', empty_cache)
    _, checker, ref = adapter_scan(name, send, send_web=send if name == 'openreview_id' else None)
    sends.clear()
    down = True
    _limit_each_check(monkeypatch, clock, seconds=2)
    record = checker.progress_callback

    async def recover(event, data):
        nonlocal down
        await record(event, data)
        if event == 'reference_result' and is_source_unavailable(data):
            down = False

    checker.progress_callback = recover
    row, counts, frames = _scan_adapter(checker, ref)

    assert len(frames) == 2 and is_source_unavailable(frames[0])
    assert frames[0]['errors'][0]['sources_negative'] == 0
    assert len(sends) > 1 and sends[1] - sends[0] == pytest.approx(4)
    if name == 'openreview_id':
        assert len(sends) == 2
    assert sum(clock.pauses) == pytest.approx(4)
    assert _finding(row) == _finding(expected) and counts == expected_counts


@pytest.mark.parametrize('name', ('openreview_id', 'openreview_title'))
def test_real_hybrid_openreview_rechecks_cancel_after_wait_and_before_send(adapter_scan, name):
    from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled

    sends = []

    class CancelJustAfterWait:
        cancelled = False

        def is_set(self):
            return self.cancelled

        def wait(self, _seconds):
            self.cancelled = True
            return False  # cancel arrives just after the wait reports a timeout

    def send(url, **kwargs):
        sends.append(url)
        return _adapter_answer(name, 429, 1)

    hybrid, _, reference = adapter_scan(name, send, cancel_event=CancelJustAfterWait())

    with pytest.raises(VerificationCancelled):
        hybrid.verify_reference(reference)
    assert len(sends) == 1


@pytest.mark.parametrize('name', ('openreview_id', 'openreview_title'))
def test_real_hybrid_openreview_deadline_is_not_a_nonmatch(clock, adapter_scan, name):
    sends = []

    def send(url, **kwargs):
        sends.append(kwargs['timeout'])
        return _adapter_answer(name, 429, 7)

    hybrid, _, reference = adapter_scan(name, send)
    start = clock.now
    with provider_http.request_scope(deadline=start + 2):
        data, findings, _ = hybrid.verify_reference(reference)

    assert sends == [2]
    assert clock.now == start
    assert data is None and findings[0]['verification_reason'] == 'provider_failure'
    assert findings[0]['sources_failed'] == ['openreview'] and findings[0]['sources_negative'] == 0



@pytest.mark.parametrize('api_duration, web_timeouts', [(2, []), (0.25, [0.75])])
def test_openreview_page_obeys_the_budget_of_the_recheck_pass(clock, adapter_scan, api_duration, web_timeouts):
    api_sends, web_sends = [], []
    start = clock.now

    def send(url, *, timeout, **kwargs):
        api_sends.append((url, clock.now - start, timeout))
        if len(api_sends) == 1:
            clock.now += api_duration
        return _adapter_answer('openreview_id', 503)

    def send_web(url, *, timeout, **kwargs):
        web_sends.append((url, clock.now - start, timeout))
        return _adapter_answer('openreview_id', 429, 3600)

    _, checker, ref = adapter_scan('openreview_id', send, send_web=send_web)
    provisional = {'status': 'unverified', 'errors': [{**SOURCE_FAILED[0], 'sources_failed': ['openreview']}]}
    rows = {0: provisional}
    budget = wrapper.RECHECK_BUDGET_SECONDS
    scope = provider_http.ScanRetryAfter()
    scope.note('openreview', budget - 1)  # the recheck starts one second before its budget ends
    with scope.track():
        asyncio.run(checker._recheck_unavailable_references([ref], rows, 1, {}))

    # One lookup only: it starts with the search, and no request outlasts the budget.
    assert [sent[1:] for sent in api_sends if sent[0].endswith('/notes/search')] == [(budget - 1, 1)]
    assert all(sent_at + timeout <= budget for _, sent_at, timeout in api_sends + web_sends)
    if api_duration > 1:
        assert rows[0] is provisional and not checker.events
    else:
        assert rows[0] is not provisional and is_source_unavailable(rows[0])
    assert web_sends == [(_FIXTURE_OR_URL, budget - 1 + api_duration, timeout) for timeout in web_timeouts]


def test_openreview_page_is_not_requested_after_the_deadline_of_the_check(clock, adapter_scan, monkeypatch):
    """The row stays unavailable instead; the only later request is the scan's recheck of it."""
    api_sends, web_sends = [], []
    start = clock.now

    def send(url, *, timeout, **kwargs):
        api_sends.append((clock.now - start, timeout))
        if len(api_sends) > 1:
            return _adapter_answer('openreview_id', 429, 3600)
        clock.now += 2  # the answer arrives as the deadline of the check ends
        return _adapter_answer('openreview_id', 200)

    def send_web(url, *, timeout, **kwargs):
        web_sends.append((clock.now - start, timeout))
        return _adapter_answer('openreview_id', 429, 3600)

    _, checker, ref = adapter_scan('openreview_id', send, send_web=send_web)
    _limit_each_check(monkeypatch, clock, seconds=2)
    row, _, frames = _scan_adapter(checker, ref)

    assert web_sends == []
    assert api_sends == [(0, 2), (2, 2)]
    assert len(frames) == 2 and all(is_source_unavailable(frame) for frame in frames)
    assert row['errors'][0]['sources_failed'] == ['openreview']


@pytest.mark.parametrize('web_url', [_FIXTURE_OR_URL, _OTHER_PAGE])
@pytest.mark.parametrize('cancelled_during', ['lookup', 'page_route'])
def test_cited_page_is_not_requested_after_cancellation(adapter_scan, monkeypatch, cancelled_during, web_url):
    from refchecker import authenticated_browser
    from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled

    cancel = threading.Event()
    sends = []

    def send(url, **kwargs):
        sends.append('api')
        if cancelled_during == 'lookup':
            cancel.set()
        return _adapter_answer('openreview_id', 503)

    def send_web(url, **kwargs):
        sends.append('page')
        return _adapter_answer('openreview_id', 429, 3600)

    hybrid, _, ref = adapter_scan('openreview_id', send, cancel_event=cancel, send_web=send_web)
    ref.update(openreview_url=ref['url'], url=web_url)
    if cancelled_during == 'page_route':
        # The lookup has failed; the cancellation arrives while the page's route is chosen.
        monkeypatch.setattr(authenticated_browser, 'current_authenticated_browser_profile', lambda: cancel.set())
    with provider_http.ScanRetryAfter().track(), pytest.raises(VerificationCancelled):
        hybrid.verify_reference(ref)
    assert sends and set(sends) == {'api'}


@pytest.mark.parametrize('web_status, page_title', [
    (429, ''), (404, ''), (401, ''), (200, 'A completely different page'),
])
def test_openreview_page_does_not_replace_an_api_outage(adapter_scan, web_status, page_title):
    """Without a match the row stays unavailable, so the scan checks it again."""
    def send(url, **kwargs):
        return _adapter_answer('openreview_id', 503)

    def send_web(url, **kwargs):
        return _web_page(url, web_status, page_title)

    _, checker, ref = adapter_scan('openreview_id', send, send_web=send_web)
    row, _, frames = _scan_adapter(checker, ref)

    assert len(frames) > 1 and all(is_source_unavailable(frame) for frame in frames)
    assert [finding['verification_reason'] for finding in row['errors']] == ['provider_failure']
    assert row['errors'][0]['sources_failed'] == ['openreview'] and row['errors'][0]['sources_negative'] == 0


@pytest.mark.parametrize('web_url', [_FIXTURE_OR_URL, _OTHER_PAGE])
@pytest.mark.parametrize('web_status', [401, 403, 404])
def test_an_outage_keeps_the_hint_that_the_cited_page_denied_access(adapter_scan, web_status, web_url):
    """The outage stays the reason; that the page asks for a login or blocks access is additional."""
    _, checker, ref = adapter_scan('openreview_id', lambda url, **_: _adapter_answer('openreview_id', 503),
                                   send_web=lambda url, **_: _web_page(url, web_status))
    ref.update(openreview_url=ref['url'], url=web_url)
    row, _, frames = _scan_adapter(checker, ref)

    assert len(frames) > 1 and all(is_source_unavailable(frame) for frame in frames)
    assert [finding['verification_reason'] for finding in row['errors']] == ['provider_failure']
    assert [(hint['requires_authentication'], hint['authentication_url']) for hint in row['warnings']] == (
        [(True, web_url)] if web_status == 401 else [])
    assert ('(HTTP 503). The website blocked access to the cited page (HTTP 403).'
            in row['errors'][0]['error_details']) is (web_status == 403)


@pytest.mark.parametrize('venue', [None, 'ICLR'])
def test_openreview_page_still_verifies_a_reference_during_an_api_outage(adapter_scan, venue):
    """A page naming the paper verifies the row, with a venue through "URL references paper"."""
    def send(url, **kwargs):
        return _adapter_answer('openreview_id', 503)

    def send_web(url, **kwargs):
        return _web_page(url, 200, _FIXTURE_TITLE)

    hybrid, checker, ref = adapter_scan('openreview_id', send, send_web=send_web)
    if venue:
        ref['venue'] = venue
    with provider_http.ScanRetryAfter().track():
        data, findings, _ = hybrid.verify_reference(dict(ref))
    row, _, frames = _scan_adapter(checker, ref)

    assert len(frames) == 1 and row['status'] == 'verified'
    if venue:
        assert data is None and [finding.get('verification_reason') for finding in findings] == ['provider_failure', None]
        assert 'URL references paper' in findings[1]['error_details']
    else:
        assert data['_matched_database'] == 'Web Page'


@pytest.mark.parametrize('page_retry_after, waited', [(4, 4), (3600, 0)])
def test_retry_after_of_the_openreview_page_holds_the_recheck(clock, adapter_scan, page_retry_after, waited):
    api_sends, web_sends = [], []

    def send(url, **kwargs):
        api_sends.append(clock.now)
        return _adapter_answer('openreview_id', 200 if web_sends else 503, hit=True)

    def send_web(url, **kwargs):
        web_sends.append(clock.now)
        return _adapter_answer('openreview_id', 429, page_retry_after)

    _, checker, ref = adapter_scan('openreview_id', send, send_web=send_web)
    row, _, frames = _scan_adapter(checker, ref)

    assert len(web_sends) == 1 and sum(clock.pauses) == pytest.approx(waited)
    assert is_source_unavailable(frames[0])
    if waited:
        assert row['status'] == 'verified' and api_sends[-1] - web_sends[0] == pytest.approx(waited)
    else:
        assert len(frames) == 1 and max(api_sends) <= web_sends[0]


def test_openreview_page_keeps_its_url_finding_after_an_answered_search(adapter_scan):
    web_sends = []

    def send(url, **kwargs):
        return _adapter_answer('openreview_title', 200)

    def send_web(url, *, timeout, **kwargs):
        web_sends.append((url, timeout))
        return _web_page(url, 404)

    _, checker, ref = adapter_scan('openreview_title', send, send_web=send_web)
    ref['cited_url'] = _FIXTURE_OR_URL
    row, _, frames = _scan_adapter(checker, ref)

    assert web_sends == [(_FIXTURE_OR_URL, 15)]
    assert len(frames) == 1 and not is_source_unavailable(row)
    assert row['errors'][0]['verification_reason'] == 'url_access_failed'
    assert row['errors'][0]['http_status'] == 404


@pytest.mark.parametrize('page', [403, 404, 429, 401, 200, 'unreachable'])
def test_another_hosts_page_does_not_replace_a_provider_outage(clock, adapter_scan, tmp_path, monkeypatch, page):
    """The row is checked again and ends like in a scan whose sources all answer."""
    web_sends = []
    down = False

    def send(url, **kwargs):
        return _adapter_answer('openreview_title', 503) if down and not web_sends else (
            _adapter_answer('openreview_title', 200, hit=True))

    def send_web(url, *, timeout, **kwargs):
        web_sends.append((url, timeout))
        if page == 'unreachable':
            raise requests.exceptions.ConnectionError('refused')
        return _web_page(url, page, 'A completely different page')

    _, nominal, ref = adapter_scan('openreview_title', send, send_web=send_web)
    ref['url'] = _OTHER_PAGE
    expected, expected_counts, _ = _scan_adapter(nominal, dict(ref))
    assert expected['status'] == 'verified' and web_sends == []
    empty_cache = Database(str(tmp_path / 'outage.db'))
    asyncio.run(empty_cache.init_db())
    monkeypatch.setattr(database, 'db', empty_cache)
    nominal.events.clear()
    down = True
    row, counts, frames = _scan_adapter(nominal, dict(ref))

    assert web_sends == [(_OTHER_PAGE, 15)]
    assert len(frames) == 2 and is_source_unavailable(frames[0])
    assert [finding['verification_reason'] for finding in frames[0]['errors']] == ['provider_failure']
    assert frames[0]['errors'][0]['sources_failed'] == ['openreview']
    assert _finding(row) == _finding(expected) and counts == expected_counts


@pytest.mark.parametrize('venue', [None, 'ICLR'])
def test_another_hosts_page_still_verifies_a_reference_during_an_outage(adapter_scan, venue):
    _, checker, ref = adapter_scan('openreview_id', lambda url, **_: _adapter_answer('openreview_id', 503),
                                   send_web=lambda url, **_: _web_page(url, 200, _FIXTURE_TITLE))
    ref.update(openreview_url=ref['url'], url=_OTHER_PAGE)
    if venue:
        ref['venue'] = venue
    row, _, frames = _scan_adapter(checker, ref)

    assert len(frames) == 1 and row['status'] == 'verified'


def test_another_hosts_page_keeps_its_url_finding_when_every_source_answered(adapter_scan):
    _, checker, ref = adapter_scan('openreview_title', lambda url, **_: _adapter_answer('openreview_title', 200),
                                   send_web=lambda url, **_: _web_page(url, 404))
    ref['url'] = _OTHER_PAGE
    row, _, frames = _scan_adapter(checker, ref)

    assert len(frames) == 1 and not is_source_unavailable(row)
    assert row['errors'][0]['verification_reason'] == 'url_access_failed'
    assert row['errors'][0]['http_status'] == 404


@pytest.mark.parametrize('api_status, reason', [(503, 'provider_failure'), (200, 'timeout')])
@pytest.mark.parametrize('api_duration, page_sends', [(2, 0), (0.25, 1)])
def test_another_hosts_page_ends_with_the_deadline_of_the_check(
        clock, adapter_scan, api_duration, page_sends, api_status, reason):
    """A page not asked, or cut short, because of the deadline is no finding about the cited URL."""
    api_sends, web_sends = [], []

    def send(url, **kwargs):
        api_sends.append(url)
        if len(api_sends) == 1:
            clock.now += api_duration
        return _adapter_answer('openreview_title', api_status)

    def send_web(url, *, timeout, **kwargs):
        web_sends.append((url, clock.now + timeout))
        clock.now += timeout
        raise requests.exceptions.ReadTimeout('timed out')

    hybrid, _, ref = adapter_scan('openreview_title', send, send_web=send_web)
    ref['url'] = _OTHER_PAGE
    deadline = clock.now + 2
    with provider_http.ScanRetryAfter().track(), provider_http.request_scope(deadline=deadline):
        data, findings, _ = hybrid.verify_reference(ref)

    assert web_sends == [(_OTHER_PAGE, pytest.approx(deadline))] * page_sends
    assert data is None and [finding['verification_reason'] for finding in findings] == [reason]


def test_a_row_whose_page_was_not_asked_before_the_deadline_is_checked_again(clock, adapter_scan, monkeypatch):
    """Every source answered, but the page that confirms the paper did not get its turn."""
    api_sends, web_sends = [], []

    def send(url, **kwargs):
        api_sends.append(url)
        if len(api_sends) == 1:
            clock.now += 2
        return _adapter_answer('openreview_title', 200)

    def send_web(url, **kwargs):
        web_sends.append(clock.now)
        return _web_page(url, 200, _FIXTURE_TITLE)

    _, checker, ref = adapter_scan('openreview_title', send, send_web=send_web)
    ref['url'] = _OTHER_PAGE
    _limit_each_check(monkeypatch, clock, seconds=2)
    row, _, frames = _scan_adapter(checker, ref)

    assert len(frames) == 2 and is_source_unavailable(frames[0])
    assert frames[0]['errors'][0]['verification_reason'] == 'timeout'
    assert row['status'] == 'verified' and len(web_sends) == 1


@pytest.mark.parametrize('scan, web_url', [
    (False, _FIXTURE_OR_URL),
    (False, _OTHER_PAGE),
    (True, 'https://example.org/article'),
    (True, 'https://openreview.net.example.org/forum?id=sourceFixture7'),
])
def test_only_a_scan_lets_a_provider_outage_outrank_the_page(adapter_scan, scan, web_url):
    """HTTP 429 from another host opens no cooldown of OpenReview, and its page is asked during one."""
    def send(url, **kwargs):
        return _adapter_answer('openreview_id', 429, 3600)

    sent = []

    def send_web(url, *, timeout, **kwargs):
        sent.append((url, timeout))
        return _adapter_answer('openreview_id', 429, 3600)

    hybrid, _, ref = adapter_scan('openreview_id', send, send_web=send_web)
    ref.update(openreview_url=ref['url'], url=web_url)
    if scan:
        with provider_http.ScanRetryAfter().track():
            data, findings, _ = hybrid.verify_reference(ref)
    else:
        data, findings, _ = hybrid.verify_reference(ref)
    assert sent == [(web_url, 15)]
    assert data is None and len(findings) == 1
    assert findings[0]['verification_reason'] == ('provider_failure' if scan else 'url_access_failed')


def _cite_only_as_cited_url(reference, *, in_source_text):
    """Carry the OpenReview link as manually added or extracted references do; the adapter sends nothing for it."""
    link = reference.pop('url')
    reference['cited_url'] = link
    if in_source_text:  # selects the adapter, which finds no link in the fields it reads
        reference['raw_text'] = f'Ana Example. {_FIXTURE_TITLE}. {link}'


def _frames_of(checker, reference):
    return [row for event, row in checker.events
            if event == 'reference_result' and row['ref_uid'] == reference['ref_uid']]


@pytest.mark.parametrize('in_source_text', [False, True])
@pytest.mark.parametrize('retry_after, waited', [(90, 90), (3600, 0)])
def test_a_cited_page_refused_by_the_cooldown_leaves_the_row_open(
        clock, adapter_scan, retry_after, waited, in_source_text):
    """Another row opened the cooldown, so the page that names the paper was not asked."""
    sends, web_sends = [], []

    def send(url, **kwargs):
        sends.append(clock.now)
        return _adapter_answer('openreview_id', 429, retry_after) if len(sends) == 1 else (
            _adapter_answer('openreview_id', 200))

    def send_web(url, **kwargs):
        web_sends.append(clock.now)
        return _web_page(url, 200, _FIXTURE_TITLE)

    _, checker, ref = adapter_scan('openreview_id', send, send_web=send_web)
    _cite_only_as_cited_url(ref, in_source_text=in_source_text)
    limited = {**MISSING, 'venue': 'ICLR', 'ref_uid': 'limited'}
    started_at = clock.now
    rows, *_ = asyncio.run(checker._check_references_parallel([limited, ref], 2))
    first = _frames_of(checker, ref)[0]

    assert is_source_unavailable(first) and first['errors'][0]['verification_reason'] == 'provider_failure'
    assert first['errors'][0]['sources_failed'] == ['openreview'] and first['errors'][0]['sources_negative'] == 0
    assert 'no match in OpenReview' not in first['errors'][0]['error_details']
    assert sum(clock.pauses) == pytest.approx(waited)
    if waited:
        assert rows[1]['status'] == 'verified' and web_sends == [pytest.approx(started_at + retry_after)]
    else:
        assert is_source_unavailable(rows[1]) and len(sends) == 1 and web_sends == []


@pytest.mark.parametrize('in_source_text', [False, True])
def test_a_cited_page_refused_by_the_deadline_leaves_the_row_open(clock, adapter_scan, monkeypatch, in_source_text):
    web_sends = []

    def send_web(url, **kwargs):
        web_sends.append(clock.now)
        return _web_page(url, 200, _FIXTURE_TITLE)

    hybrid, checker, ref = adapter_scan('openreview_id', _deny_transport, send_web=send_web)
    _cite_only_as_cited_url(ref, in_source_text=in_source_text)
    _limit_each_check(monkeypatch, clock, seconds=2)
    earlier_sources = [2, 0]  # seconds they take in the scan and in the recheck
    monkeypatch.setattr(hybrid, '_try_arxiv_title_search', lambda *_: clock.sleep(earlier_sources.pop(0)))
    started_at = clock.now
    row, _, frames = _scan_adapter(checker, ref)

    assert len(frames) == 2 and is_source_unavailable(frames[0])
    assert frames[0]['errors'][0]['verification_reason'] == 'timeout'
    assert frames[0]['errors'][0]['sources_failed'] == ['openreview']
    assert frames[0]['errors'][0]['sources_negative'] == 0
    assert 'no match in OpenReview' not in frames[0]['errors'][0]['error_details']
    assert row['status'] == 'verified' and web_sends == [started_at + 2]


def test_a_cited_page_refused_by_a_cancellation_is_no_result(adapter_scan, monkeypatch):
    from refchecker import authenticated_browser
    from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled

    cancel = threading.Event()
    hybrid, _, ref = adapter_scan('openreview_id', _deny_transport, cancel_event=cancel, send_web=_deny_transport)
    _cite_only_as_cited_url(ref, in_source_text=True)
    monkeypatch.setattr(authenticated_browser, 'current_authenticated_browser_profile', lambda: cancel.set())
    with provider_http.ScanRetryAfter().track(), pytest.raises(VerificationCancelled):
        hybrid.verify_reference(ref)


@pytest.mark.parametrize('page_title, status', [
    (_FIXTURE_TITLE, 'verified'), ('A completely different page', 'error'),
])
def test_a_cooldown_opened_between_lookup_and_page_leaves_the_row_open(clock, adapter_scan, page_title, status):
    """The ID belongs to another work; a neighbouring row is rate limited before the page is asked."""
    unrelated = _openreview_holding('Unrelated proceedings')
    limits = [30]

    def send(url, **kwargs):
        if limits:
            provider_http.note_scan_retry_after('openreview', _adapter_answer('openreview_id', 429, limits.pop()))
        return unrelated(url, **kwargs)

    web_sends = []

    def send_web(url, **kwargs):
        web_sends.append(url)
        return _web_page(url, 200, page_title)

    _, checker, ref = adapter_scan('openreview_id', send, send_web=send_web)
    row, _, frames = _scan_adapter(checker, ref)

    assert len(frames) == 2 and is_source_unavailable(frames[0]) and sum(clock.pauses) == pytest.approx(30)
    assert frames[0]['errors'][0]['sources_failed'] == ['openreview']
    assert frames[0]['errors'][0]['sources_negative'] == 0
    assert web_sends == [_FIXTURE_OR_URL] and row['status'] == status and not is_source_unavailable(row)


@pytest.mark.parametrize('in_source_text', [False, True])
def test_an_answered_page_that_does_not_match_ends_the_search(adapter_scan, in_source_text):
    web_sends = []

    def send_web(url, **kwargs):
        web_sends.append(url)
        return _web_page(url, 200, 'A completely different page')

    _, checker, ref = adapter_scan('openreview_id', _deny_transport, send_web=send_web)
    _cite_only_as_cited_url(ref, in_source_text=in_source_text)
    row, _, frames = _scan_adapter(checker, ref)

    assert web_sends == [_FIXTURE_OR_URL] and len(frames) == 1 and not is_source_unavailable(row)
    assert row['errors'][0]['verification_reason'] == 'no_match'


def test_a_refused_page_does_not_delay_the_recheck_of_another_failed_source(clock, adapter_scan):
    """DNB is asked again at once, although the page of OpenReview stays closed for an hour."""
    sends, web_sends = [], []

    def send(url, **kwargs):
        sends.append(clock.now)
        if len(sends) == 1:
            provider_http.note_scan_retry_after('openreview', _adapter_answer('openreview_id', 429, 3600))
        return _adapter_answer('dnb', 200 if frames_seen() else 503)

    _, checker, ref = adapter_scan('dnb', send, send_web=lambda url, **_: web_sends.append(url))
    frames_seen = lambda: _frames_of(checker, ref)
    ref['cited_url'] = _FIXTURE_OR_URL
    row, _, frames = _scan_adapter(checker, ref)

    assert frames[0]['errors'][0]['sources_failed'] == ['dnb'] and clock.pauses == [] and web_sends == []
    assert len(frames) == 2 and is_source_unavailable(row)
    assert row['errors'][0]['sources_failed'] == ['openreview'] and row['errors'][0]['sources_negative'] == 1
    assert 'no match in DNB' in row['errors'][0]['error_details']


def _verify_by(route, checker, reference):
    """The row a reference ends with in a scan, in a single check or in "Search all databases"."""
    if route == 'scan':
        return _scan_adapter(checker, reference)[0]
    if route == 'single':
        return checker._check_reference_sync(dict(reference), 0)
    shared = wrapper.ArxivReferenceChecker.__new__(wrapper.ArxivReferenceChecker)
    shared.non_arxiv_checker = checker.checker
    findings, url, data = shared.verify_reference_standard(None, dict(reference), force_all_databases=True)
    return checker._format_verification_result(dict(reference), 0, data, findings, url)


def _openreview_holding(work_at_link=None):
    """OpenReview lists the cited work under another ID; ``work_at_link`` is the title behind the cited one."""
    def send(url, **kwargs):
        if url.startswith('https://openreview.net/'):
            return _web_page(url, 404)
        answer = _adapter_answer('openreview_id', 200)
        by_id = 'ids' in (kwargs.get('json') or {}) or 'id' in (kwargs.get('params') or {})
        title = work_at_link if by_id else _FIXTURE_TITLE
        author = 'Ana Example' if title == _FIXTURE_TITLE else 'Someone Else'
        notes = [{'id': 'sourceFixture7' if by_id else 'otherFixture9',
                  'content': {'title': {'value': title}, 'authors': {'value': [author]}}}] if title else []
        answer.json = lambda: {'notes': notes}
        return answer

    return send


@pytest.mark.parametrize('route', ['scan', 'single', 'search_all'])
@pytest.mark.parametrize('link, venue, work_at_link, page, database_name', [
    pytest.param(_FIXTURE_OR_URL, 'ICLR', None, 404, 'OpenReview', id='unknown-id-work-under-another-id'),
    pytest.param(_FIXTURE_OR_URL, 'ICLR', 'Unrelated proceedings', 404, 'OpenReview', id='id-of-another-work'),
    pytest.param(_FIXTURE_OR_URL, None, None, 200, 'Web Page', id='unknown-id-page-names-the-work'),
    pytest.param('https://openreview.net/group?id=ICLR.cc/2024/Conference', None, None, 200, 'Web Page', id='group-page'),
    pytest.param('https://openreview.net/about', None, None, 200, 'Web Page', id='about-page'),
])
def test_a_wrong_openreview_link_in_cited_url_does_not_end_the_search(
        adapter_scan, route, link, venue, work_at_link, page, database_name):
    """Manually added rows carry only ``cited_url``: the title search and the cited page still decide."""
    _, checker, ref = adapter_scan('openreview_id', _openreview_holding(work_at_link),
                                   send_web=lambda url, **_: _web_page(url, page, _FIXTURE_TITLE))
    del ref['url']
    ref['cited_url'] = link
    if venue:
        ref['venue'] = venue
    row = _verify_by(route, checker, ref)

    assert row['status'] == 'verified' and row['matched_database'] == database_name


@pytest.mark.parametrize('route, link, expected', [
    ('scan', 'https://web.archive.org/web/2024/' + _FIXTURE_OR_URL, 'unverified'),
    ('single', 'https://web.archive.org/web/2024/' + _FIXTURE_OR_URL, 'unverified'),
    ('search_all', 'https://web.archive.org/web/2024/' + _FIXTURE_OR_URL, 'verified'),
    ('scan', 'https://doi.org/10.1234/openreview.net/forum?id=sourceFixture7', 'verified'),
    ('single', 'https://doi.org/10.1234/openreview.net/forum?id=sourceFixture7', 'verified'),
    ('search_all', 'https://doi.org/10.1234/openreview.net/forum?id=sourceFixture7', 'verified'),
])
def test_an_openreview_link_inside_another_url_is_looked_up_by_id(adapter_scan, route, link, expected):
    """The page is gone. A web archive's link is left to its page unless every database is searched."""
    _, checker, ref = adapter_scan('openreview_id', _openreview_holding(_FIXTURE_TITLE),
                                   send_web=lambda url, **_: _web_page(url, 404))
    ref['url'] = link
    row = _verify_by(route, checker, ref)

    assert row['status'] == expected
    if expected == 'verified':
        assert row['matched_database'] == 'OpenReview'
    else:
        assert row['errors'][0]['verification_reason'] == 'url_access_failed'


@pytest.mark.parametrize('url, expected', [
    (_FIXTURE_OR_URL, 'openreview'),
    ('http://OpenReview.net./pdf?id=sourceFixture7', 'openreview'),
    ('https://api2.openreview.net/notes?id=sourceFixture7', 'openreview'),
    ('https://openreview.net.example.org/forum?id=sourceFixture7', 'openreview.net.example.org'),
    ('https://Example.org:8080/?source=openreview.net', 'example.org'),
    ('https://notopenreview.net./forum?id=sourceFixture7', 'notopenreview.net'),
    (_FIXTURE_ARXIV_URL, 'arxiv.org'),
    ('http://[not-an-address/forum', None),
    ('no address', None),
    ('', None),
])
def test_a_page_shares_the_cooldown_of_openreview_or_has_that_of_its_host(url, expected):
    assert provider_http.page_provider(url) == expected


def test_real_adapter_cooldown_does_not_block_an_unrelated_row_or_new_scan(clock, adapter_scan):
    openreview_sends = []
    down = True

    def send(url, **kwargs):
        openreview_sends.append(clock.now)
        return (_adapter_answer('openreview_title', 429, 3600) if down else
                _adapter_answer('openreview_title', 200, hit=True))

    hybrid, checker, openreview_ref = adapter_scan('openreview_title', send)
    other = _Source(clock, {FOUND['title']: ['timeout']})
    checker._verify_reference = lambda ref: (
        hybrid.verify_reference(ref) if ref['ref_uid'] == 'openreview_title' else other.verify(ref))

    rows, *_ = asyncio.run(checker._check_references_parallel(
        [openreview_ref, {**FOUND, 'ref_uid': 'other'}], 2))
    assert is_source_unavailable(rows[0]) and rows[1]['status'] == 'verified'
    assert openreview_sends == [clock.now] and clock.pauses == []
    assert other.lookups == [FOUND['title']] * 2

    down = False
    row, _, frames = _scan_adapter(checker, openreview_ref)
    assert row['status'] == 'verified'
    assert len(openreview_sends) == 3 and not is_source_unavailable(frames[-1])


@pytest.mark.parametrize('name', _RATE_LIMITED_ADAPTERS)
def test_real_adapter_short_retry_after_can_recover_in_same_lookup(clock, adapter_scan, name):
    sends = []

    def send(url, **kwargs):
        sends.append(clock.now)
        return (_adapter_answer(name, 429, 1) if len(sends) == 1 else
                _adapter_answer(name, 200))

    _, checker, ref = adapter_scan(name, send)
    row, _, frames = _scan_adapter(checker, ref)

    assert sends[1] - sends[0] == pytest.approx(1)
    assert len(frames) == 1 and not is_source_unavailable(row)
    assert clock.pauses == []
    if name == 'openreview_id':
        assert row['errors'][0]['error_details'] == 'Paper not found on OpenReview'
    else:
        assert row['errors'][0]['verification_reason'] == 'no_match'


def _scan_rows(checker, references):
    rows, *_ = asyncio.run(checker._check_references_parallel(references, len(references)))
    return rows


@pytest.mark.parametrize('name, source', [
    ('econbiz', 'econbiz'),
])
def test_a_long_cooldown_holds_its_source_only_and_ends_with_the_scan(clock, adapter_scan, name, source):
    """One request for two rows of the source; a row of another source and the next scan go on."""
    sends = []
    down = True

    def send(url, **kwargs):
        sends.append(url)
        return _adapter_answer(name, 429, 3600) if down else _adapter_answer(name, 200, hit=True, url=url)

    hybrid, checker, ref = adapter_scan(name, send, send_web=send)
    other = _Source(clock, {FOUND['title']: ['timeout']})
    checker._verify_reference = lambda cited: (
        other.verify(cited) if cited['ref_uid'] == 'other' else hybrid.verify_reference(cited))
    rows = _scan_rows(checker, [ref, {**ref, 'year': 2024, 'ref_uid': 'same source'}, {**FOUND, 'ref_uid': 'other'}])

    assert len(sends) == 1 and clock.pauses == []
    for row in rows[:2]:
        assert is_source_unavailable(row) and row['errors'][0]['sources_failed'] == [source]
        assert row['errors'][0]['sources_negative'] == 0
    assert rows[2]['status'] == 'verified' and other.lookups == [FOUND['title']] * 2

    down = False
    assert _scan_rows(checker, [ref])[0]['status'] == 'verified'


def test_the_cooldowns_of_two_sources_are_waited_out_separately():
    clock, scan = _Clock(), provider_http.ScanRetryAfter()
    with pytest.MonkeyPatch.context() as patch, scan.track():
        patch.setattr(provider_http, 'time', clock)
        provider_http.note_scan_retry_after('econbiz', _Response(429, 5))
        provider_http.note_scan_retry_after('arxiv_citation', _Response(429, 90))
        waits = [wrapper._scan_cooldown_for_row({'errors': [{'sources_failed': [source]}]})
                 for source in ('econbiz', 'arxiv_citation', 'dnb')]
    assert waits == [5, 90, 0]


@pytest.mark.parametrize('name', ['econbiz'])
def test_cancelling_while_the_scan_waits_for_the_source_sends_nothing_more(clock, adapter_scan, name):
    cancel, sends = threading.Event(), []
    clock.on_pause = cancel.set

    def send(url, **kwargs):
        sends.append(url)
        return _adapter_answer(name, 429, 30)

    _, checker, ref = adapter_scan(name, send, send_web=send)
    checker.cancel_event = cancel
    with pytest.raises(asyncio.CancelledError):
        _scan_adapter(checker, ref)

    assert len(sends) == 1 and clock.pauses == [wrapper._RECHECK_CANCEL_POLL_SECONDS]


@pytest.mark.parametrize('scan, status, retry_after', [
    (False, 429, 3600), (False, 429, None), (False, 503, None), (True, 429, None), (True, 503, None), (True, 503, 3600),
])
def test_econbiz_keeps_its_own_retries_without_a_cooldown_of_the_scan(clock, adapter_scan, scan, status, retry_after):
    sends = []

    def send(url, *, timeout, **kwargs):
        sends.append((clock.now, timeout))
        return _adapter_answer('econbiz', status, retry_after)

    hybrid, _, _ = adapter_scan('econbiz', send)
    start = clock.now
    with provider_http.ScanRetryAfter().track() if scan else provider_http.request_scope(deadline=start + 2):
        with pytest.raises(requests.exceptions.HTTPError):
            hybrid.econbiz.search('title:(anything)')

    assert sends == [(start, 30), (start + 1, 30), (start + 3, 30)] and clock.now == start + 3


@pytest.mark.parametrize('retry_after, waited', [(4, 4), (90, 90), (3600, 0)])
def test_the_recheck_waits_for_the_retry_after_of_arxiv(clock, adapter_scan, retry_after, waited):
    """The first pass asks as often as without Retry-After; only the recheck waits, if the budget allows it."""
    sends = []

    def send(url, **kwargs):
        sends.append(clock.now)
        if clock.now < sends[0] + retry_after:
            return _adapter_answer('arxiv_id', 429, retry_after - (clock.now - sends[0]))
        return _adapter_answer('arxiv_id', 200, url=url)

    _, checker, ref = adapter_scan('arxiv_id', send)
    row, _, frames = _scan_adapter(checker, ref)

    assert is_source_unavailable(frames[0]) and frames[0]['errors'][0]['sources_failed'] == ['arxiv_citation']
    asked_early = [at for at in sends if at < sends[0] + retry_after]
    assert len(asked_early) == 2 and sum(clock.pauses) == pytest.approx(max(0, waited - (asked_early[1] - sends[0])))
    assert row['status'] == ('verified' if waited else 'unverified') and len(frames) == (2 if waited else 1)


@pytest.mark.parametrize('lookup', ['record', 'title search', 'Semantic Scholar'])
@pytest.mark.parametrize('scan, status, retry_after, noted', [
    (True, 429, 3600, 3600), (True, 429, None, 0), (True, 503, 3600, 0), (False, 429, 3600, 0),
])
def test_only_an_explicit_retry_after_of_arxiv_is_noted_and_holds_no_request(
        clock, adapter_scan, lookup, scan, status, retry_after, noted):
    from refchecker.checkers.semantic_scholar import NonArxivReferenceChecker

    sends = []

    def send(url, **kwargs):
        sends.append(url)
        return _adapter_answer('arxiv_id', status, retry_after)

    hybrid, _, _ = adapter_scan('arxiv_id', send)
    semantic_scholar = NonArxivReferenceChecker.__new__(NonArxivReferenceChecker)
    ask = {'record': lambda: hybrid.arxiv_citation.fetch_bibtex('2401.00007'),
           'title search': lambda: hybrid.arxiv_citation.find_arxiv_id_by_title(_FIXTURE_TITLE),
           'Semantic Scholar': lambda: semantic_scholar._get_paper_from_arxiv_api('2401.00007')}[lookup]
    with provider_http.ScanRetryAfter().track() if scan else provider_http.request_scope():
        assert ask() is None
        assert provider_http.scan_retry_after_remaining(['arxiv_citation']) == noted
        assert ask() is None
    assert len(sends) == 2


_DRAFT = {'title': 'Early draft about sparse attention kernels', 'authors': ['Ana Example', 'Ben Sample'], 'year': 2023}
_FINAL = {'title': 'Sparse attention kernels revisited for long documents',
          'authors': ['Ana Example', 'Ben Sample', 'Cid Third'], 'year': 2024}
_UNRELATED = {'title': 'Totally unrelated work on marine biology surveys', 'authors': ['Zoe Ocean'], 'year': 2024}


def _arxiv_with_versions(answered):
    """arXiv holds a paper in two versions and an unrelated one; ``answered(kind)`` is called after each answer."""
    papers = {'2401.00007': [_DRAFT, _FINAL], '2402.00008': [_UNRELATED]}

    def send(url, **kwargs):
        page = _web_page(url, 200)
        if 'export.arxiv.org' in url:
            kind, page = 'search', _adapter_answer('arxiv_id', 200)
        else:
            arxiv_id, _, version = url.rsplit('/', 1)[-1].partition('v')
            versions = papers[arxiv_id]
            paper = versions[int(version or len(versions)) - 1]
            kind = 'record' if '/bibtex/' in url else 'version' if version else 'page'
            if kind == 'record':
                page._content = (f'@misc{{x, title={{{paper["title"]}}}, author={{{" and ".join(paper["authors"])}}}, '
                                 f'year={{{paper["year"]}}}, eprint={{{arxiv_id}}}}}').encode()
            else:
                authors = ''.join(f'<meta name="citation_author" content="{name}">' for name in paper['authors'])
                history = ''.join(f'<b>[v{number}]</b> Mon, 1 Jan {held["year"]} 10:00:00 UTC (10 KB)'
                                  for number, held in enumerate(versions, 1))
                page._content = (f'<meta name="citation_title" content="{paper["title"]}">{authors}'
                                 f'<h1>{paper["title"]}</h1><div class="submission-history">{history}</div>').encode()
        return answered(kind) or page

    return send


@pytest.mark.parametrize('retry_after', [4, 3600])
@pytest.mark.parametrize('cited, arxiv_id, limited, status', [
    pytest.param(_DRAFT, '2401.00007', 'record', 'warning', id='older version, pause after its record'),
    pytest.param(_DRAFT, '2401.00007', 'page', 'warning', id='older version, pause after its page'),
    pytest.param({**_FINAL, 'year': 2023}, '2401.00007', 'record', 'verified', id='year of the first version'),
    pytest.param(_FINAL, '2402.00008', 'search', 'error', id='wrong ID, title known to Semantic Scholar'),
])
def test_the_cooldown_another_row_opens_at_arxiv_changes_no_finding(
        clock, adapter_scan, monkeypatch, tmp_path, cited, arxiv_id, limited, status, retry_after):
    def scan(pause):
        def answered(kind):
            if pause and kind == limited:
                provider_http.note_scan_retry_after('arxiv_citation', _Response(429, retry_after))
                if kind == 'search':  # the other row itself is refused
                    return _adapter_answer('arxiv_id', 429, retry_after)

        def semantic_scholar(reference):
            if reference['title'] != _FINAL['title']:
                return None, [], None
            return {**_FINAL, 'authors': [{'name': name} for name in _FINAL['authors']], 'externalIds': {},
                    'url': 'https://www.semanticscholar.org/paper/p'}, [], 'https://www.semanticscholar.org/paper/p'

        cache = Database(str(tmp_path / f'{pause}.db'))
        asyncio.run(cache.init_db())
        monkeypatch.setattr(database, 'db', cache)
        hybrid, checker, _ = adapter_scan('arxiv_id', _arxiv_with_versions(answered))
        hybrid.semantic_scholar = SimpleNamespace(verify_reference=semantic_scholar, database_label='Semantic Scholar')
        rows = _scan_rows(checker, [{**MISSING, 'ref_uid': 'other row'},
                                    {**cited, 'url': f'https://arxiv.org/abs/{arxiv_id}', 'ref_uid': 'cited'}])
        return rows, len([event for event, _ in checker.events if event == 'reference_result'])

    rows, results = scan(pause=True)
    assert rows[1]['status'] == status
    assert (rows, results) == scan(pause=False) and clock.pauses == []


def test_an_arxiv_failure_is_repeated_during_the_cooldown_of_another_row(clock, adapter_scan):
    sends = []

    def send(url, **kwargs):
        sends.append(url)
        provider_http.note_scan_retry_after('arxiv_citation', _Response(429, 3600))
        return _adapter_answer('arxiv_id', 503 if len(sends) == 1 else 200, url=url)

    _, checker, ref = adapter_scan('arxiv_id', send)
    row, _, frames = _scan_adapter(checker, ref)

    assert row['status'] == 'verified' and len(frames) == 1 and clock.pauses == []


@pytest.mark.parametrize('retry_after, waited', [(90, 90), (3600, 0)])
def test_a_cooldown_of_arxiv_beyond_the_budget_does_not_cost_the_answer_of_another_source(clock, retry_after, waited):
    source, noted = _Source(clock), []

    def verify(reference):
        if noted:
            return source.verify(reference)
        noted.append(provider_http.note_scan_retry_after('arxiv_citation', _Response(429, retry_after)))
        return None, [{**SOURCE_FAILED[0], 'sources_failed': ['arxiv_citation', 'openalex']}], None

    rows, _, _ = _scan(SimpleNamespace(verify=verify), [FOUND])

    assert [row['status'] for row in rows.values()] == ['verified'] and sum(clock.pauses) == pytest.approx(waited)
