"""A scan leaves a cited website alone while it asks for a pause (HTTP 429 with Retry-After).

Offline: the fixtures of test_scan_recheck_pass, no website is contacted.
"""

import asyncio
import json
import threading

import pytest
import requests

from backend import database
from backend import refchecker_wrapper as wrapper
from backend.database import Database
from backend.export import render_export
from backend.refchecker_wrapper import ProgressRefChecker
from backend.reference_status import is_source_unavailable
from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled
from refchecker.utils import provider_http
from tests.unit.test_scan_recheck_pass import (  # noqa: F401 (fixtures)
    _FIXTURE_ARXIV_URL, _FIXTURE_OR_URL, _FIXTURE_TITLE, _Response, _adapter_answer, _deny_transport, _finding, _frames_of, _limit_each_check,
    _scan_adapter, _scan_rows, _web_page, adapter_scan, clock,
)

NOT_REQUESTED = 'The cited page was not requested while its website limits requests (HTTP 429).'
DIRECT = 'https://site.example.org/post/1'  # verify_webpage_reference
LAST_STEP = 'https://ieeexplore.ieee.org/document/1'  # verify_raw_url_for_unverified_reference
OTHER_HOST = {DIRECT: 'https://other.example.net/post/1', LAST_STEP: 'https://dl.acm.org/doi/1'}
both_paths = pytest.mark.parametrize('url', [DIRECT, LAST_STEP], ids=['direct', 'last step'])
both_waits = pytest.mark.parametrize('retry_after, waited', [(4, 4), (3600, 0)])


def _limited(url, retry_after, status=429):
    page = _web_page(url, status)
    if retry_after is not None:
        page.headers['Retry-After'] = str(retry_after)
    return page


class _Site:
    """Websites that answer the first requests of an address as planned and then deliver the cited page."""

    def __init__(self, clock, plans=None):
        self.clock, self.plans = clock, {url: list(plan) for url, plan in (plans or {}).items()}
        self.sends = []

    def __call__(self, url, **kwargs):
        self.sends.append((url, self.clock.now))
        plan = self.plans.get(url)
        answer = plan.pop(0) if plan else None
        if isinstance(answer, Exception):
            raise answer
        return _web_page(url, 200, _FIXTURE_TITLE) if answer is None else answer

    @property
    def urls(self):
        return [url for url, _ in self.sends]


@pytest.fixture
def cite(clock, adapter_scan):
    """A scan checker behind the given website, and references that cite its pages; no database holds them."""
    def make(site, *urls, api=None, cancel_event=None):
        api = api or (lambda url, **_: _adapter_answer('openreview_title', 200))
        _, checker, ref = adapter_scan('openreview_title', api, send_web=site, cancel_event=cancel_event)
        if cancel_event:
            checker.cancel_event = cancel_event
        return checker, [{**ref, 'title': f'{_FIXTURE_TITLE} {number}' if number else _FIXTURE_TITLE,
                          'url': url, 'ref_uid': f'row{number}'} for number, url in enumerate(urls)]
    return make


def _fresh_cache(monkeypatch, tmp_path):
    cache = Database(str(tmp_path / 'fresh.db'))
    asyncio.run(cache.init_db())
    monkeypatch.setattr(database, 'db', cache)


def _not_requested(row):
    """The row says so, is open, names no source and claims nothing about the page."""
    finding = row['errors'][0]
    return (is_source_unavailable(row) and len(row['errors']) == 1 and finding['error_details'].startswith(NOT_REQUESTED)
            and 'sources_failed' not in finding and 'http_status' not in finding and 'URL' not in finding['error_details'])


def _limits_requests(row):
    return (row['status'] == 'unverified' and row['errors'][0]['http_status'] == 429
            and 'The website is limiting requests. Try again later' in row['errors'][0]['error_details'])


@both_paths
def test_a_short_pause_ends_like_a_scan_whose_page_answers(clock, cite, monkeypatch, tmp_path, url):
    checker, [ref] = cite(_Site(clock), url)
    expected, expected_counts, _ = _scan_adapter(checker, dict(ref))
    _fresh_cache(monkeypatch, tmp_path)

    site = _Site(clock, {url: [_limited(url, 4)]})
    checker, [ref] = cite(site, url)
    row, counts, frames = _scan_adapter(checker, ref)

    assert len(frames) == 2 and _limits_requests(frames[0])
    assert len(site.sends) == 2 and site.sends[1][1] - site.sends[0][1] == pytest.approx(4)
    assert expected['status'] != 'unverified'
    assert _finding(row) == _finding(expected) and counts == expected_counts


@both_paths
def test_a_pause_beyond_the_budget_is_not_waited_for(clock, cite, url):
    site = _Site(clock, {url: [_limited(url, 3600)]})
    checker, [ref] = cite(site, url)
    row, _, frames = _scan_adapter(checker, ref)

    assert len(site.sends) == len(frames) == 1 and clock.pauses == [] and _limits_requests(row)


@both_waits
@both_paths
def test_every_page_of_the_host_waits(clock, cite, url, retry_after, waited):
    host = url.split('/')[2]
    second = url.replace(host, f'{host.upper()}.:443').replace('/1', '/2')
    site = _Site(clock, {url: [_limited(url, retry_after)]})
    checker, refs = cite(site, url, second)
    started_at = clock.now
    rows = _scan_rows(checker, refs)

    assert _not_requested(_frames_of(checker, refs[1])[0])
    assert sum(clock.pauses) == pytest.approx(waited)
    if waited:
        assert site.sends == [(url, started_at), (url, pytest.approx(started_at + 4)), (second, pytest.approx(started_at + 4))]
        assert all(row['status'] != 'unverified' for row in rows)
    else:
        assert site.urls == [url] and _limits_requests(rows[0]) and _not_requested(rows[1])


@both_paths
def test_another_host_and_the_next_scan_are_not_affected(clock, cite, url):
    other = OTHER_HOST[url]
    site = _Site(clock, {url: [_limited(url, 3600)], other: [_limited(other, 5)]})
    checker, refs = cite(site, url, other)
    started_at = clock.now
    rows = _scan_rows(checker, refs)

    assert _limits_requests(rows[0]) and rows[1]['status'] != 'unverified'
    assert site.sends == [(url, started_at), (other, started_at), (other, pytest.approx(started_at + 5))]
    assert _scan_rows(checker, refs[:1])[0]['status'] != 'unverified' and site.urls[-1] == url


@both_paths
def test_cancelling_while_the_scan_waits_for_the_website_sends_nothing_more(clock, cite, url):
    cancel = threading.Event()
    clock.on_pause = cancel.set
    site = _Site(clock, {url: [_limited(url, 30)]})
    checker, [ref] = cite(site, url, cancel_event=cancel)
    with pytest.raises(asyncio.CancelledError):
        _scan_adapter(checker, ref)

    assert site.urls == [url] and clock.pauses == [wrapper._RECHECK_CANCEL_POLL_SECONDS]


@both_paths
def test_rows_the_user_changed_meanwhile_are_kept(clock, cite, url):
    second = url.replace('/1', '/2')
    site = _Site(clock, {url: [_limited(url, 4)]})
    checker, refs = cite(site, url, second)
    record = checker.progress_callback

    async def edit(event, data):
        await record(event, data)
        if event == 'reference_result':
            data['manual_edit'] = {'original': {'title': 'Extracted title'}}

    checker.progress_callback = edit
    rows = _scan_rows(checker, refs)

    assert site.urls == [url] and clock.pauses == []
    assert _limits_requests(rows[0]) and _not_requested(rows[1])


@both_paths
def test_open_rows_are_not_reused_and_show_no_trace_of_the_pause(clock, cite, url):
    second = url.replace('/1', '/2')
    site = _Site(clock, {url: [_limited(url, 3600), _web_page(url, 404)]})
    checker, refs = cite(site, url, second)
    rows = _scan_rows(checker, refs)
    cached = [asyncio.run(database.db.lookup_verified_reference(dict(ref)))['result'] for ref in refs]

    assert not any(ProgressRefChecker._can_reuse_cached_result(row) for row in cached)
    missing = _scan_rows(checker, refs[:1])[0]  # the next scan asks the page again
    assert missing['errors'][0]['http_status'] == 404
    for row in (*rows, *cached):
        assert set(row) <= set(missing) | {'warnings', 'infos'} and 'sources_failed' not in row['errors'][0]
        assert set(row['errors'][0]) <= set(missing['errors'][0])
    host = url.split('/')[2]
    findings = json.dumps([row['errors'] for row in rows]).replace(url, '')
    assert host not in findings and host not in checker.checker.get_performance_stats()
    check = {'id': 1, 'paper_title': 'Synthetic', 'status': 'completed', 'results': rows, 'total_refs': 2}
    report = render_export(check, 'markdown')[0]
    report = report if isinstance(report, str) else report.decode()
    assert host not in report.replace(url, '').replace(second, '')
    assert report.count('Source unavailable: a source did not answer.') == 1


@pytest.mark.parametrize('scan, status, retry_after', [
    (False, 429, 3600), (False, 503, 3600), (True, 429, None), (True, 429, 'soon'), (True, 503, 3600),
])
@both_paths
def test_without_an_explicit_pause_in_a_scan_nothing_changes(clock, cite, url, scan, status, retry_after):
    second = url.replace('/1', '/2')
    site = _Site(clock, {page: [_limited(page, retry_after, status)] for page in (url, second)})
    checker, refs = cite(site, url, second)
    started_at = clock.now
    if scan:
        rows = _scan_rows(checker, refs)
        assert len([event for event, _ in checker.events if event == 'reference_result']) == 2
        findings = [row['errors'][0] for row in rows]
    else:
        findings = [checker._verify_reference(ref)[1][0] for ref in refs]

    assert site.urls == [url, second] and clock.now == started_at and clock.pauses == []
    assert [(finding['verification_reason'], finding['http_status']) for finding in findings] == [
        ('url_access_failed', status)] * 2


@both_paths
def test_the_hint_stays_when_the_recheck_gets_no_answer(clock, cite, monkeypatch, url):
    """At the recheck the other page is limited again first, so this one is not requested."""
    first = url.replace('/1', '/2')
    site = _Site(clock, {first: [_limited(first, 4), _limited(first, 3600)], url: [_limited(url, 4)]})
    checker, refs = cite(site, first, url)
    # Both requests were under way when the first answer arrived.
    monkeypatch.setattr(provider_http, 'check_scan_cooldown',
                        lambda key, check=provider_http.check_scan_cooldown: len(site.sends) < 2 or check(key))
    rows = _scan_rows(checker, refs)

    assert site.urls == [first, url, first]
    assert all(_limits_requests(row) for row in rows) and len(_frames_of(checker, refs[1])) == 1


@pytest.mark.parametrize('failure', ['timeout', 'crash'])
@both_paths
def test_the_hint_stays_when_the_recheck_fails(clock, cite, url, failure):
    site = _Site(clock, {url: [_limited(url, 4)]})
    checker, [ref] = cite(site, url)
    verify, checks = checker._verify_reference, []

    def fail_later(reference):
        checks.append(reference)
        if len(checks) == 1:
            return verify(reference)
        raise asyncio.TimeoutError if failure == 'timeout' else RuntimeError('synthetic')

    checker._verify_reference = fail_later
    if failure == 'timeout':
        checker._check_reference_sync = lambda reference, index: checker._format_verification_result(
            reference, index, *fail_later(reference))
    row, _, frames = _scan_adapter(checker, ref)

    assert len(checks) == 1 + wrapper.RECHECK_MAX_ROUNDS and len(frames) == 1 and _limits_requests(row)


def test_a_row_a_database_confirmed_is_not_checked_again(clock, cite):
    """OpenReview holds the work of the second row only; both rows cite the limited website."""
    site = _Site(clock, {LAST_STEP: [_limited(LAST_STEP, 4)]})
    checker, refs = cite(site, LAST_STEP, LAST_STEP.replace('/1', '/2'),
                         api=lambda url, **_: _adapter_answer('openreview_title', 200, hit=True))
    refs[0]['title'], refs[1]['title'] = 'Unrelated proceedings of another year', _FIXTURE_TITLE
    rows = _scan_rows(checker, refs)

    assert rows[1]['status'] == 'verified' and rows[1]['matched_database'] == 'OpenReview'
    assert [len(_frames_of(checker, ref)) for ref in refs] == [2, 1] and site.urls == [LAST_STEP] * 2


@pytest.mark.parametrize('ends_by', ['deadline', 'cancellation'])
@both_paths
def test_the_page_is_not_requested_after_the_check_ended(clock, cite, url, ends_by):
    cancel = threading.Event()
    checker, [ref] = cite(_deny_transport, url, cancel_event=cancel)
    scope = provider_http.request_scope(deadline=clock.now if ends_by == 'deadline' else None)
    with provider_http.ScanRetryAfter().track(), scope:
        if ends_by == 'cancellation':
            cancel.set()
            with pytest.raises(VerificationCancelled):
                checker._verify_reference(ref)
            return
        data, findings, _ = checker._verify_reference(ref)
    assert data is None and [finding['verification_reason'] for finding in findings] == [
        'timeout' if url == DIRECT else 'provider_failure']


def test_a_direct_page_cut_short_by_the_deadline_is_checked_again(clock, cite, monkeypatch):
    def slow(url, *, timeout, **kwargs):
        timeouts.append(timeout)
        if len(timeouts) == 1:
            clock.now += timeout
            raise requests.exceptions.ReadTimeout('timed out')
        return _web_page(url, 200, _FIXTURE_TITLE)

    timeouts = []
    checker, [ref] = cite(slow, DIRECT)
    _limit_each_check(monkeypatch, clock, seconds=2)
    row, _, frames = _scan_adapter(checker, ref)

    assert timeouts == [2, 2] and is_source_unavailable(frames[0]) and row['status'] != 'unverified'
    assert frames[0]['errors'][0]['verification_reason'] == 'timeout'


@both_waits
@both_paths
def test_the_host_that_answers_after_a_redirect_is_the_one_that_waits(clock, cite, url, retry_after, waited):
    target = OTHER_HOST[url]
    neighbour = url.replace('/1', '/2')
    site = _Site(clock, {url: [_limited(target, retry_after)]})
    checker, refs = cite(site, url, neighbour, target)
    rows = _scan_rows(checker, refs)

    assert site.urls[:2] == [url, neighbour] and rows[1]['status'] != 'unverified'
    assert _not_requested(_frames_of(checker, refs[2])[0]) and sum(clock.pauses) == pytest.approx(waited)
    if waited:
        assert site.urls[2:] == [url, target] and all(row['status'] != 'unverified' for row in rows)
    else:
        assert site.urls[2:] == [] and _limits_requests(rows[0])


@pytest.mark.parametrize('finding', [
    {'verification_reason': 'provider_failure', 'sources_failed': ['openreview']}, {'verification_reason': 'timeout'},
], ids=['failed source', 'timeout'])
def test_the_pause_of_a_website_does_not_hold_a_row_open_for_another_reason(clock, cite, finding):
    """The row is checked again at once; the answer of OpenReview leaves only the page open."""
    second = LAST_STEP.replace('/1', '/2')
    checker, refs = cite(_Site(clock, {LAST_STEP: [_limited(LAST_STEP, 3600)]}), LAST_STEP, second)
    verify, failing = checker._verify_reference, ['row1']

    def route(reference):
        if reference['ref_uid'] in failing:
            failing.clear()
            return None, [{'error_type': 'unverified', 'error_details': 'synthetic', **finding}], None
        return verify(reference)

    checker._verify_reference = route
    rows = _scan_rows(checker, refs)
    assert clock.pauses == [] and len(_frames_of(checker, refs[1])) == 2 and _not_requested(rows[1])


@both_waits
def test_a_page_of_openreview_keeps_to_the_pause_of_its_source(clock, cite, retry_after, waited):
    asked = []

    def api(url, **kwargs):
        asked.append(clock.now)
        return _adapter_answer('openreview_title', 200)

    site = _Site(clock, {_FIXTURE_OR_URL: [_limited(_FIXTURE_OR_URL, retry_after)]})
    checker, [ref] = cite(site, _FIXTURE_OR_URL, api=api)
    ref['cited_url'] = ref.pop('url')
    started_at = clock.now
    row, _, frames = _scan_adapter(checker, ref)

    assert _limits_requests(frames[0]) and sum(clock.pauses) == pytest.approx(waited)
    assert not [at for at in asked if started_at < at < started_at + retry_after]
    assert row['status'] == ('verified' if waited else 'unverified') and len(site.sends) == (2 if waited else 1)


@pytest.mark.parametrize('status, source_pause, rounds', [
    pytest.param(500, None, 2, id='source stays down'),
    pytest.param(429, 3600, 1, id='source asks for more than the budget'),
])
@pytest.mark.parametrize('rows_citing_the_site', [1, 2])
def test_an_outage_of_a_source_does_not_cost_the_answer_of_a_limited_page(
        clock, cite, rows_citing_the_site, status, source_pause, rounds):
    """Without the pause the page confirms these rows in the first pass, whatever the source does."""
    urls = [LAST_STEP, LAST_STEP.replace('/1', '/2')][:rows_citing_the_site]
    site = _Site(clock, {LAST_STEP: [_limited(LAST_STEP, 4)]})
    checker, refs = cite(site, *urls, api=lambda url, **_: _adapter_answer('openreview_title', status, source_pause))
    started_at = clock.now
    checks, verify = [], checker._verify_reference
    checker._verify_reference = lambda reference: (checks.append(reference['ref_uid']), verify(reference))[1]
    rows = _scan_rows(checker, refs)

    assert [row['status'] for row in rows] == ['verified'] * len(refs)
    assert site.sends == [(LAST_STEP, started_at)] + [(url, pytest.approx(started_at + 4)) for url in urls]
    assert sum(clock.pauses) == pytest.approx(4) and len(checks) == len(refs) * (1 + rounds)


def test_a_cooldown_of_a_paced_source_beyond_the_budget_does_not_cost_the_answer_of_the_page(clock, cite):
    second = LAST_STEP.replace('/1', '/2')
    checker, refs = cite(_Site(clock, {LAST_STEP: [_limited(LAST_STEP, 4)]}), LAST_STEP, second)
    with pytest.raises(provider_http.RateLimited):
        provider_http.request('openalex', lambda _timeout: _Response(429, 3600), timeout=30, attempts=1, max_wait=0.0)
    rows = _scan_rows(checker, refs)

    assert [row['status'] for row in rows] == ['verified'] * 2 and sum(clock.pauses) == pytest.approx(4)


@pytest.mark.parametrize('refusals', [1, 2])
def test_a_page_beyond_the_budget_leaves_the_cooldown_of_the_source_in_charge(clock, cite, refusals):
    asked = []

    def api(url, **kwargs):
        asked.append(clock.now)
        return (_adapter_answer('openreview_title', 429, 90) if len(asked) <= refusals else
                _adapter_answer('openreview_title', 200, hit=True))

    checker, [ref] = cite(_Site(clock, {LAST_STEP: [_limited(LAST_STEP, 3600)]}), LAST_STEP, api=api)
    row, _, _ = _scan_adapter(checker, ref)

    assert row['status'] == 'verified' and row['matched_database'] == 'OpenReview'
    assert sum(clock.pauses) == pytest.approx(90 * refusals)


@pytest.mark.parametrize('second_answer, sends', [('missing', 2), ('limited again', 3)])
def test_a_page_is_asked_a_second_time_only_after_another_pause_when_the_source_is_out_of_reach(
        clock, cite, second_answer, sends):
    again = _web_page(LAST_STEP, 404) if second_answer == 'missing' else _limited(LAST_STEP, 5)
    site = _Site(clock, {LAST_STEP: [_limited(LAST_STEP, 4), again]})
    checker, [ref] = cite(site, LAST_STEP, api=lambda url, **_: _adapter_answer('openreview_title', 429, 3600))
    row, _, _ = _scan_adapter(checker, ref)

    assert len(site.sends) == sends and sum(clock.pauses) == pytest.approx(4 if sends == 2 else 9)
    assert row['status'] == ('unverified' if sends == 2 else 'verified')


@both_waits
@both_paths
def test_openreview_answering_after_a_redirect_opens_the_cooldown_of_its_source(clock, cite, url, retry_after, waited):
    asked = []

    def api(address, **kwargs):
        asked.append(clock.now)
        return _adapter_answer('openreview_title', 200, hit=True)

    site = _Site(clock, {url: [_limited(_FIXTURE_OR_URL, retry_after)]})
    checker, refs = cite(site, url, LAST_STEP.replace('/1', '/2'), api=api)
    refs[0]['title'], refs[1]['title'] = 'Unrelated proceedings of another year', _FIXTURE_TITLE
    started_at = clock.now
    rows = _scan_rows(checker, refs)

    first = _frames_of(checker, refs[1])[0]
    assert first['status'] == 'verified' and first['matched_database'] == 'Web page'  # OpenReview was not asked
    assert not [at for at in asked if started_at < at < started_at + retry_after]
    assert len(asked) == (url == LAST_STEP) * (2 if waited else 1)
    assert sum(clock.pauses) == pytest.approx(waited) and _limits_requests(_frames_of(checker, refs[0])[0])
    assert rows[1]['status'] == 'verified'


def test_the_pause_of_an_arxiv_page_and_that_of_the_arxiv_lookups_stay_apart(clock, adapter_scan):
    from refchecker.checkers.webpage_checker import WebPageChecker

    sends, web_sends = [], []

    def send(url, **kwargs):
        sends.append(url)
        return _adapter_answer('arxiv_id', 429 if len(sends) == 2 else 200, 3600, url=url)

    def send_web(url, **kwargs):
        web_sends.append(url)
        return _limited(url, 3600)

    hybrid, _, _ = adapter_scan('arxiv_id', send, send_web=send_web)
    pages = WebPageChecker(within_scope=True)
    for lookup_first in (False, True):
        sends[:], web_sends[:] = ['earlier request'] if lookup_first else [], []
        with provider_http.ScanRetryAfter().track():
            if lookup_first:
                hybrid.arxiv_citation.fetch_bibtex('2401.00009')
                assert provider_http.scan_retry_after_remaining(['arxiv_citation']) == 3600
            assert pages._respectful_request(_FIXTURE_ARXIV_URL).status_code == 429
            with pytest.raises(provider_http.RateLimited):
                pages._respectful_request(_FIXTURE_ARXIV_URL.replace('7', '8'))
            if not lookup_first:
                assert hybrid.arxiv_citation.fetch_bibtex('2401.00007')
                assert provider_http.scan_retry_after_remaining(['arxiv_citation']) == 0
        assert len(web_sends) == 1


@both_waits
@both_paths
def test_an_address_that_led_to_a_limited_site_is_not_followed_again(clock, cite, url, retry_after, waited):
    """Two rows cite the same address; its own host is free, the site behind it is not."""
    site = _Site(clock, {url: [_limited(OTHER_HOST[url], retry_after)]})
    checker, refs = cite(site, url, url)
    refs[1]['year'] = 2024
    rows = _scan_rows(checker, refs)

    assert _not_requested(_frames_of(checker, refs[1])[0]) and sum(clock.pauses) == pytest.approx(waited)
    assert len(site.sends) == (3 if waited else 1)
    assert all((row['status'] != 'unverified') == bool(waited) for row in rows)
