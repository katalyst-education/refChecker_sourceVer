"""Two checks of the same reference at the same time do not disturb each other.

The thread of a check that timed out runs on while the scan checks the
reference again (see _run_reference_check). Offline: fake databases, and events
instead of waiting decide which thread is where.
"""

import asyncio
import threading
from unittest.mock import AsyncMock

import pytest

from backend import database
from backend import refchecker_wrapper as wrapper
from backend.database import Database
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker, VerificationCancelled
from refchecker.utils import provider_http

SLOW = 'A slow reference about catalysis'
OTHER = 'Another reference about adsorption'
WAIT = 20  # seconds until a broken test gives up; never reached otherwise
DATABASES = (
    'arxiv_citation', 'crossref', 'datacite', 'springer_nature', 'openalex', 'semantic_scholar', 'open_library',
    'econbiz', 'dnb', 'tib', 'zdb', 'google_books', 'dblp', 'openreview', 'acl_anthology', 'paperclip',
)


def _reference(title):
    return {'title': title, 'authors': ['Ana Example'], 'year': 2020, 'ref_uid': title}


class _Database:
    """Answers every title it holds; the first request for ``blocked`` waits for ``release``."""

    def __init__(self, holds=(), blocked=None):
        self.holds, self.blocked = holds, blocked
        self.asked = []
        self.entered, self.release = threading.Event(), threading.Event()

    def verify_reference(self, reference):
        title = reference['title']
        assert not [key for key in reference if key in ('_verification_call', '_without_semantic_scholar')]
        self.asked.append(title)
        if title == self.blocked and self.asked.count(title) == 1:
            self.entered.set()
            assert self.release.wait(WAIT)
        if title not in self.holds:
            return None, [], None
        return {'title': title, 'authors': [{'name': 'Ana Example'}], 'year': 2020}, [], 'https://example.test/1'


@pytest.fixture
def hybrid(monkeypatch):
    checker = EnhancedHybridReferenceChecker(enable_openalex=False, enable_arxiv_citation=False)
    for name in DATABASES:
        monkeypatch.setattr(checker, name, None, raising=False)
    monkeypatch.setattr(checker, '_cross_verify_secondary', lambda *_: None)
    return checker


@pytest.fixture
def scan(monkeypatch, tmp_path, hybrid):
    cache = Database(str(tmp_path / 'scan.db'))
    asyncio.run(cache.init_db())
    monkeypatch.setattr(database, 'db', cache)
    monkeypatch.setattr(wrapper, 'create_limiter', lambda: asyncio.Semaphore(6))
    monkeypatch.setattr('refchecker.checkers.webpage_checker.WebPageChecker.verify_raw_url_for_unverified_reference',
                        lambda *_: (None, [], None))
    provider_http.reset()

    def run(titles, on_result=lambda row: None, verify=None, on_end=lambda: None):
        checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
        checker.enrich_enabled, checker.check_id, checker.checker = False, None, hybrid
        checker.cancel_event = threading.Event()
        checker._add_citation_comparisons = AsyncMock(side_effect=lambda _reference, result: result)
        if verify:
            checker._verify_reference = verify

        async def progress(event, data):
            if event == 'reference_result':
                on_result(data)

        checker.progress_callback = progress

        async def whole_scan():
            try:
                return await checker._check_references_parallel([_reference(title) for title in titles], len(titles))
            finally:
                on_end()  # before asyncio.run waits for threads that still run

        rows, *_ = asyncio.run(whole_scan())
        return {row['ref_uid']: row for row in rows}

    yield run
    provider_http.reset()


@pytest.mark.parametrize('confirmed_by', ['semantic_scholar', None])
def test_a_scan_survives_the_recheck_of_a_reference_whose_first_check_still_runs(
        scan, hybrid, monkeypatch, confirmed_by):
    """The recheck ended the whole scan with the internal signal of the first check."""
    hybrid.openalex = _Database(holds=(OTHER,), blocked=SLOW)
    hybrid.semantic_scholar = _Database(holds=(OTHER, SLOW) if confirmed_by else (OTHER,))
    monkeypatch.setattr(wrapper, 'REFERENCE_TIMEOUT_SECONDS', 1.0)
    reasons = []

    def on_result(row):
        if row['ref_uid'] == SLOW:
            reasons.append((row.get('errors') or [{}])[0].get('verification_reason'))
            assert hybrid.openalex.entered.wait(WAIT)  # the first thread is asking OpenAlex
            wrapper.REFERENCE_TIMEOUT_SECONDS = WAIT

    rows = scan([OTHER, SLOW], on_result, on_end=hybrid.openalex.release.set)
    assert reasons[0] == 'timeout' and len(reasons) == 2
    assert rows[OTHER]['status'] == 'verified'
    assert (rows[SLOW]['status'] == 'verified') is bool(confirmed_by)
    if not confirmed_by:
        assert rows[SLOW]['errors'][0]['verification_reason'] == 'no_match'


def _in_thread(call):
    outcome = []

    def run():
        try:
            outcome.append(call())
        except BaseException as error:
            outcome.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


@pytest.mark.parametrize('first_ends', ['after the second', 'during the second'])
def test_overlapping_checks_each_ask_every_database_once(hybrid, first_ends):
    """Neither uses, suppresses or releases what the other one was answered."""
    hybrid.openalex = _Database(blocked=SLOW)
    hybrid.semantic_scholar = _Database(holds=(SLOW,))
    reference = _reference(SLOW)
    first, first_outcome = _in_thread(lambda: hybrid.verify_reference(reference))
    assert hybrid.openalex.entered.wait(WAIT)
    if first_ends == 'during the second':
        ask = hybrid.openalex.verify_reference

        def second_request(asked):
            hybrid.openalex.verify_reference = ask
            hybrid.openalex.release.set()
            first.join(WAIT)
            return ask(asked)

        hybrid.openalex.verify_reference = second_request
    second, second_outcome = _in_thread(lambda: hybrid.verify_reference(reference))
    second.join(WAIT)
    hybrid.openalex.release.set()
    first.join(WAIT)
    for (data, _findings, _url), in (first_outcome, second_outcome):
        assert data['title'] == SLOW
    assert hybrid.openalex.asked == [SLOW] * 2 and hybrid.semantic_scholar.asked == [SLOW] * 2
    assert not hybrid._call_answers


def test_a_running_check_leaves_no_private_entry_in_the_reference(hybrid):
    """A copy taken meanwhile would otherwise carry the state of a foreign check."""
    hybrid.openalex = _Database(blocked=SLOW)
    hybrid.semantic_scholar = _Database(holds=(SLOW,))
    reference = _reference(SLOW)
    thread, _ = _in_thread(lambda: hybrid.verify_reference(reference))
    assert hybrid.openalex.entered.wait(WAIT)
    during = dict(reference)
    hybrid.openalex.release.set()
    thread.join(WAIT)
    assert during == _reference(SLOW)


class _Unexpected(BaseException):
    """An error no ``except Exception`` sees."""


@pytest.mark.parametrize('fails_in', ['scan', 'recheck'])
def test_an_unexpected_error_of_one_reference_does_not_end_the_scan(scan, fails_in):
    calls = []

    def verify(reference):
        calls.append(reference['title'])
        if reference['title'] == SLOW:
            if fails_in == 'recheck' and calls.count(SLOW) == 1:
                return None, [{'error_type': 'unverified', 'error_details': 'OpenAlex: timed out',
                               'verification_reason': 'provider_failure', 'sources_failed': ['openalex']}], None
            raise _Unexpected('boom')
        return {'title': OTHER, 'authors': [{'name': 'Ana Example'}], 'year': 2020}, [], 'https://example.test/1'

    rows = scan([SLOW, OTHER], verify=verify)
    assert rows[OTHER]['status'] == 'verified'
    assert rows[SLOW]['status'] == 'error' and '_Unexpected' in rows[SLOW]['errors'][0]['error_details']


@pytest.mark.parametrize('stop', [asyncio.CancelledError, KeyboardInterrupt, SystemExit, VerificationCancelled])
def test_a_request_to_stop_still_passes_through(stop):
    def check():
        raise stop()

    with pytest.raises(stop):
        asyncio.run(wrapper._run_reference_check(check))
