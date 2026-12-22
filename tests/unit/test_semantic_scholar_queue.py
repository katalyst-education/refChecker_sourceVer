"""Semantic Scholar: which requests are spaced, and which are not sent at all.

In the 262-reference run of 1 Dec 2026, 283 of 414 live requests were answered
HTTP 429 although a delay of 1.1 s was configured: the title match, the first
request for every reference, never waited in the shared limiter.
"""
import inspect
import re
import threading
import types

import pytest

from refchecker.checkers import semantic_scholar as s2_module
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.checkers.semantic_scholar import NonArxivReferenceChecker
from refchecker.utils import semantic_scholar_rate_limiter as limiter_module
from refchecker.utils.semantic_scholar_rate_limiter import SemanticScholarRateLimiter


class _Clock:
    """monotonic() and sleep() without waiting."""

    def __init__(self):
        self.now = 100.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(limiter_module.time, 'monotonic', fake.monotonic)
    monkeypatch.setattr(limiter_module.time, 'sleep', fake.sleep)
    return fake


class _Response:
    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}
        self.text = ''

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


# --- The queue ---------------------------------------------------------------------------

def test_requests_leave_the_queue_one_delay_apart(clock):
    limiter = SemanticScholarRateLimiter(delay=1.1)
    starts = []
    for _ in range(4):
        limiter.wait()
        starts.append(round(clock.now, 3))
    assert [round(b - a, 3) for a, b in zip(starts, starts[1:])] == [1.1, 1.1, 1.1]


def test_time_spent_on_other_work_counts_towards_the_delay(clock):
    limiter = SemanticScholarRateLimiter(delay=1.1)
    limiter.wait()
    clock.now += 5
    assert limiter.wait() == 0.0


def test_configured_delay_cannot_go_below_one_second(clock):
    limiter = SemanticScholarRateLimiter()
    limiter.set_delay(0.2)
    limiter.wait()
    before = clock.now
    limiter.wait()
    assert round(clock.now - before, 3) == 1.0


# --- Which requests of the checker wait --------------------------------------------------

def _checker(monkeypatch, responder):
    checker = NonArxivReferenceChecker()
    events = []
    checker._ss_limiter = types.SimpleNamespace(wait=lambda: events.append('wait'))
    monkeypatch.setattr(checker._session, 'get', lambda endpoint, **_kw: (
        events.append('GET ' + endpoint.rsplit('/graph/v1/', 1)[-1]) or responder(endpoint)))
    monkeypatch.setattr(s2_module.time, 'sleep', lambda _seconds: None)
    return checker, events


@pytest.mark.parametrize('call, path', [
    (lambda c: c._match_paper_by_title_uncached('Cadwitztafz determination of cemnoip lifetime'), 'paper/search/match'),
    (lambda c: c._get_paper_by_arxiv_id_uncached('1706.03554'), 'paper/ARXIV:1706.03554'),
    (lambda c: c._get_paper_by_id_uncached('abc123'), 'paper/abc123'),
    (lambda c: c._get_paper_by_doi_uncached('10.1063/1.117723'), 'paper/DOI:10.1063/1.117723'),
    (lambda c: c._search_paper_uncached('cemnoip lifetime'), 'paper/search'),
])
def test_every_request_of_the_checker_waits_for_its_turn(monkeypatch, call, path):
    """Semantic Scholar: "1 request per second, cumulative across all endpoints".
    The title match, the first request for each reference, used to go out
    directly, so references checked together sent several within a second."""
    checker, events = _checker(monkeypatch, lambda _endpoint: _Response(200, {'data': []}))
    call(checker)
    assert events[:2] == ['wait', 'GET ' + path]


def test_a_rejected_request_is_retried_through_the_queue(monkeypatch):
    answers = iter([_Response(429), _Response(200, {'data': [{'paperId': 'p1', 'title': 'T'}]})])
    checker, events = _checker(monkeypatch, lambda _endpoint: next(answers))
    checker._match_paper_by_title_uncached('T')
    assert events == ['wait', 'GET paper/search/match', 'wait', 'GET paper/search/match']


def test_rate_limit_answer_does_not_pause_other_callers(clock):
    """Scan 34 (1 Dec 2026): a 5 s pause for all callers after each HTTP 429 let
    requests wait up to 160 s, past the 120 s limit of a reference.

    The queue still knows no pause. The cooldown after HTTP 429 is kept by
    provider_http, where a lookup waits MAX_WAIT_SECONDS at most and then gives
    up (test_a_lookup_never_waits_longer_than_its_budget)."""
    limiter = SemanticScholarRateLimiter(delay=1.1)
    assert not hasattr(limiter, 'cool_down') and not hasattr(limiter, 'note_response')
    limiter.wait()
    before = clock.now
    limiter.wait()
    assert round(clock.now - before, 3) == 1.1


# --- Fewer requests ------------------------------------------------------------------------

REFERENCE = {'title': 'On apparent surface rupihmidiniuh parameters',
             'authors': ['K. R. McIzcisj', 'L. E. Brown'], 'year': 2014,
             'raw_text': 'K. R. McIzcisj and L. E. Brown, On apparent surface rupihmidiniuh parameters, 2014.'}


def _cascade(monkeypatch, settled):
    checker = NonArxivReferenceChecker()
    asked = []
    monkeypatch.setattr(checker, 'match_paper_by_title', lambda title: asked.append('title_match') or None)
    monkeypatch.setattr(checker, 'search_paper', lambda query, year=None: asked.append('search') or [])
    if settled is not None:
        checker._thread_state.settled_elsewhere = lambda: settled
    checker.verify_reference(dict(REFERENCE))
    return asked


def test_follow_up_searches_are_skipped_once_other_databases_agree(monkeypatch):
    assert _cascade(monkeypatch, settled=True) == ['title_match']


def test_follow_up_searches_run_while_the_work_is_still_open(monkeypatch):
    for settled in (False, None):
        asked = _cascade(monkeypatch, settled)
        assert asked[0] == 'title_match' and asked.count('search') >= 2


def test_settled_flag_of_one_thread_does_not_reach_another(monkeypatch):
    checker = NonArxivReferenceChecker()
    checker._thread_state.settled_elsewhere = lambda: True
    seen = []
    worker = threading.Thread(target=lambda: seen.append(checker._followups_unneeded('raw_text')))
    worker.start()
    worker.join()
    assert seen == [False] and checker._followups_unneeded('raw_text') is True


def _guided(monkeypatch, *, hint_doi, doi_lookup_succeeds=True, wait=0.05):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, 'S2_DOI_HINT_WAIT_SECONDS', wait)
    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    asked = []

    def try_api(name, _instance, reference, is_retry=False):
        asked.append(reference.get('doi'))
        if reference.get('doi') and not doi_lookup_succeeds:
            return None, [], None, False, 'not_found', ''
        return {'title': 'T', 'doi': reference.get('doi')}, [], 'u', True, 'none', ''

    monkeypatch.setattr(checker, '_try_api', try_api)
    hint = {'event': threading.Event(), 'doi': hint_doi, 'pending': 1}
    if hint_doi:
        hint['event'].set()
    instance = types.SimpleNamespace(_thread_state=threading.local())
    settled = threading.Event()
    result = checker._try_semantic_scholar_guided(instance, {'title': 'T'}, hint, settled)
    return result, asked, instance


def test_semantic_scholar_is_asked_by_doi_once_openalex_identified_the_work(monkeypatch):
    result, asked, _ = _guided(monkeypatch, hint_doi='10.1063/1.4886595')
    assert asked == ['10.1063/1.4886595'] and result[0]['_doi_followup'] is True


def test_semantic_scholar_searches_as_before_without_a_doi_or_when_the_lookup_misses(monkeypatch):
    result, asked, _ = _guided(monkeypatch, hint_doi=None)
    assert asked == [None] and '_doi_followup' not in result[0]
    result, asked, _ = _guided(monkeypatch, hint_doi='10.1/unknown', doi_lookup_succeeds=False)
    assert asked == ['10.1/unknown', None] and result[3] is True


def test_guided_call_hands_the_settled_flag_to_the_checker_and_clears_it(monkeypatch):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, 'S2_DOI_HINT_WAIT_SECONDS', 0.01)
    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    instance = types.SimpleNamespace(_thread_state=threading.local())
    settled = threading.Event()
    settled.set()
    during = []
    monkeypatch.setattr(checker, '_try_api', lambda *_a, **_k: (
        during.append(instance._thread_state.settled_elsewhere()) or (None, [], None, False, 'not_found', '')))
    checker._try_semantic_scholar_guided(instance, {'title': 'T'}, None, settled)
    assert during == [True] and instance._thread_state.settled_elsewhere is None


# --- Asked only when needed ----------------------------------------------------------------

def _verify(monkeypatch, *, others=('crossref', 'openalex'), findings=(), matched=True,
            s2_takes_part=True, force_all=False):
    """Run verify_reference with a core that asks ``others`` and, unless told to
    leave it out, Semantic Scholar. Returns the live requests in order."""
    hybrid = EnhancedHybridReferenceChecker
    checker = hybrid.__new__(hybrid)
    checker.semantic_scholar = object()
    asked, seen_by_databases, runs = [], set(), []

    def live(name, _instance, reference, is_retry=False):
        asked.append(name)
        seen_by_databases.update(reference)
        return {'title': 'T'}, [], 'u', True, 'none', ''

    def once(reference, force_all_databases=False, call_state=None):
        runs.append(force_all_databases)
        reference = {**reference, **(call_state or {})}  # the working copy of this run
        for name in others:
            checker._try_api(name, object(), reference)
        if s2_takes_part and reference.get(hybrid._WITHOUT_S2_KEY):
            checker._answers_of_call(reference)[hybrid._S2_SUPPRESSED] = True
        elif s2_takes_part:
            checker._try_api('semantic_scholar', object(), reference)
        if not matched and s2_takes_part and reference.get(hybrid._WITHOUT_S2_KEY):
            raise hybrid._SemanticScholarNeeded()  # as the database group does
        return ({'title': 'T'} if matched else None), list(findings), 'u'

    monkeypatch.setattr(checker, '_try_api_live', live)
    monkeypatch.setattr(checker, '_verify_reference_once', once)
    reference = {'title': 'T', 'authors': ['A'], 'year': 2000}
    checker.verify_reference(reference, force_all_databases=force_all)
    assert not [key for key in reference if key.startswith('_')], 'private entries must not stay'
    assert not [key for key in seen_by_databases if key.startswith('_')], 'databases must not see them'
    assert not hybrid._call_answers, 'the answers of a finished call are released'
    return asked, runs


def test_semantic_scholar_is_not_asked_when_two_other_databases_verify_cleanly(monkeypatch):
    """Scan 35 (1 Dec 2026): 322 of 474 requests were answered HTTP 429. On its
    recording this rule asks for 104 of 251 references and changes no result."""
    asked, runs = _verify(monkeypatch)
    assert asked == ['crossref', 'openalex'] and len(runs) == 1


def test_an_informational_note_does_not_call_for_semantic_scholar(monkeypatch):
    asked, _ = _verify(monkeypatch, findings=[{'info_type': 'metadata_conflict', 'info_details': 'x'}])
    assert 'semantic_scholar' not in asked


@pytest.mark.parametrize('case', [
    dict(findings=[{'warning_type': 'issue', 'warning_details': 'Issue mismatch'}]),
    dict(findings=[{'error_type': 'author', 'error_details': 'Author list differences'}]),
    dict(others=('openalex',)),
    dict(others=()),
    dict(matched=False),
])
def test_semantic_scholar_is_asked_as_before_in_every_other_case(monkeypatch, case):
    """Without it a lone database decides, and its weaker details produced
    false warnings for entries 32, 92, 135, 232 and 234 of the dissertation."""
    asked, runs = _verify(monkeypatch, **case)
    others = list(case.get('others', ('crossref', 'openalex')))
    assert asked == others + ['semantic_scholar'], 'other databases are asked once, then Semantic Scholar'
    assert len(runs) == 2


def test_references_semantic_scholar_has_no_part_in_are_verified_once(monkeypatch):
    asked, runs = _verify(monkeypatch, s2_takes_part=False, others=(), matched=False)
    assert asked == [] and len(runs) == 1


def test_search_all_databases_asks_semantic_scholar_directly(monkeypatch):
    asked, runs = _verify(monkeypatch, force_all=True)
    assert asked == ['crossref', 'openalex', 'semantic_scholar'] and runs == [True]


def test_a_retry_after_a_failure_asks_the_database_again(monkeypatch):
    hybrid = EnhancedHybridReferenceChecker
    checker = hybrid.__new__(hybrid)
    calls = []
    monkeypatch.setattr(checker, '_try_api_live', lambda name, *_a: calls.append(name) or (None, [], None, False, 'timeout', ''))
    monkeypatch.setitem(hybrid._call_answers, 'call-test', {})
    reference = {'title': 'T', hybrid._CALL_KEY: 'call-test'}
    checker._try_api('tib', object(), reference)
    checker._try_api('tib', object(), reference)
    checker._try_api('tib', object(), reference, is_retry=True)
    assert calls == ['tib', 'tib']


# --- Lookups after a match: same key, same queue -------------------------------------------

def test_a_caller_that_would_wait_too_long_takes_no_turn(clock):
    limiter = SemanticScholarRateLimiter(delay=1.1)
    assert limiter.wait() == 0.0
    assert limiter.wait(max_wait=0.5) is None, 'the next turn is 1.1 s away'
    before = clock.now
    assert round(limiter.wait(), 3) == 1.1 and round(clock.now - before, 3) == 1.1, 'no turn was used up'


def test_turns_are_handed_out_in_order_to_callers_waiting_at_once(monkeypatch):
    limiter = SemanticScholarRateLimiter(delay=1.1)
    slept = []
    monkeypatch.setattr(limiter_module.time, 'monotonic', lambda: 100.0)
    monkeypatch.setattr(limiter_module.time, 'sleep', slept.append)
    for _ in range(3):  # three threads arriving in the same instant
        limiter.wait()
    assert [round(x, 3) for x in slept] == [1.1, 2.2]


def _lookup(monkeypatch, call, *, key='secret-key', turn=True):
    import requests
    sent, turns = [], []
    monkeypatch.setattr(limiter_module, 'semantic_scholar_turn', lambda *a, **k: turns.append(1) or turn)
    monkeypatch.setattr(requests, 'get', lambda url, **kw: sent.append((url, kw.get('headers'))) or _Response(
        200, {'citationCount': 3, 'year': 1996}))
    with limiter_module.use_semantic_scholar_key(key):
        result = call()
    return result, sent, turns


def test_card_detail_lookup_uses_the_key_and_the_queue(monkeypatch):
    """It was sent without the key and outside the queue: one more request per
    matched reference that the key's limit of one per second did not know of."""
    from refchecker.utils import enrichment
    result, sent, turns = _lookup(monkeypatch, lambda: enrichment._fetch_s2_by_doi('10.1063/1.117723'))
    assert result == {'citationCount': 3}
    assert turns == [1] and sent[0][1] == {'x-api-key': 'secret-key'}
    assert 'api.semanticscholar.org' in sent[0][0]


def test_publication_year_lookup_uses_the_key_and_the_queue(monkeypatch):
    from refchecker.utils import publication_years
    result, sent, turns = _lookup(monkeypatch, lambda: publication_years._semantic_scholar_year('10.1063/1.117723'))
    assert result == 1996 and turns == [1] and sent[0][1] == {'x-api-key': 'secret-key'}


def test_lookups_are_left_out_when_the_queue_is_long(monkeypatch):
    """They add detail to a finished result and must not hold a reference up."""
    from refchecker.utils import enrichment, publication_years
    for call in (lambda: enrichment._fetch_s2_by_doi('10.1/a'), lambda: publication_years._semantic_scholar_year('10.1/a')):
        result, sent, _ = _lookup(monkeypatch, call, turn=False)
        assert not result and sent == []


def test_lookup_without_a_key_sends_none(monkeypatch):
    from refchecker.utils import enrichment
    _, sent, turns = _lookup(monkeypatch, lambda: enrichment._fetch_s2_by_doi('10.1/a'), key=None)
    assert sent[0][1] is None and turns == [1]


def test_year_lookup_in_a_worker_thread_gets_the_key_of_the_check(monkeypatch):
    from refchecker.utils import publication_years
    seen = []
    monkeypatch.setattr(publication_years, '_semantic_scholar_year', lambda doi, key=None: seen.append(key) or 1996)
    monkeypatch.setattr(publication_years, '_crossref_year', lambda doi: None)
    monkeypatch.setattr(publication_years, '_openalex_year', lambda doi: None)
    monkeypatch.setattr(publication_years, '_pubmed_id_for_doi', lambda doi: None)
    monkeypatch.setattr(publication_years, '_CACHE', {})
    with limiter_module.use_semantic_scholar_key('secret-key'):
        publication_years.fetch_publication_years({'doi': '10.1063/1.117723'}, {})
    assert seen == ['secret-key'] and limiter_module.current_semantic_scholar_key() is None


def test_key_is_read_from_the_checker_that_runs_the_check():
    checker = NonArxivReferenceChecker(api_key='secret-key')
    hybrid = types.SimpleNamespace(semantic_scholar=checker)
    assert limiter_module.key_of_checker(hybrid) == 'secret-key'
    assert limiter_module.key_of_checker(types.SimpleNamespace(semantic_scholar=NonArxivReferenceChecker())) is None
    assert limiter_module.key_of_checker(None) is None


# --- DBLP: one queue -----------------------------------------------------------------------

def test_parallel_dblp_checkers_share_one_queue(monkeypatch):
    """The spacing was kept per checker object, so parallel references sent together."""
    from refchecker.checkers import dblp
    clock = _Clock()
    monkeypatch.setattr(dblp.time, 'monotonic', clock.monotonic)
    monkeypatch.delenv(dblp.DBLPReferenceChecker.DELAY_ENV, raising=False)
    monkeypatch.setattr(dblp.DBLPReferenceChecker, '_next_request_at', 0.0)
    starts = []
    checkers = [dblp.DBLPReferenceChecker(wait=clock.sleep) for _ in range(3)]
    for checker in checkers:
        monkeypatch.setattr(checker.session, 'get', lambda *_a, **_k: (
            starts.append(round(clock.now, 3)) or _Response(200, {'results': {'bindings': []}})))
    for checker in checkers:  # three checkers, as three references checked at once
        checker._search_uncached('attention is all you need')
    assert [round(b - a, 3) for a, b in zip(starts, starts[1:])] == [10.0, 10.0]


def test_dblp_delay_follows_the_setting_at_once(monkeypatch):
    """The service's ten-second floor applies to existing settings immediately."""
    from refchecker.checkers.dblp import DBLPReferenceChecker
    checker = DBLPReferenceChecker()
    monkeypatch.delenv(DBLPReferenceChecker.DELAY_ENV, raising=False)
    assert checker.MIN_REQUEST_INTERVAL == 10.0
    monkeypatch.setenv(DBLPReferenceChecker.DELAY_ENV, '0.5')
    assert checker.MIN_REQUEST_INTERVAL == 10.0
    monkeypatch.setenv(DBLPReferenceChecker.DELAY_ENV, '20')
    assert checker.MIN_REQUEST_INTERVAL == 20.0
    monkeypatch.setenv(DBLPReferenceChecker.DELAY_ENV, '99')
    assert checker.MIN_REQUEST_INTERVAL == 60.0
    monkeypatch.setenv(DBLPReferenceChecker.DELAY_ENV, 'fast')
    assert checker.MIN_REQUEST_INTERVAL == 10.0

