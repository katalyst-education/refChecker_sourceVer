"""Shared handling of HTTP 429 for OpenAlex, Semantic Scholar and Crossref.

The checkers used to answer HTTP 429 in their own retry loops: a short sleep,
Retry-After mostly ignored, and nothing shared between threads, so references
checked in parallel kept sending to a provider that had just asked them to stop.

``request`` is the one place such a request is sent from. Per provider and
process it keeps

* the earliest start of the next request (a small minimum spacing), and
* a cooldown after HTTP 429: as long as Retry-After asks, or a jittered backoff
  that doubles while the provider keeps answering 429, up to a cap.

A lookup sends again after 429 at most ``MAX_ATTEMPTS - 1`` times and waits
for cooldowns at most ``MAX_WAIT_SECONDS`` in total. When the provider asks
for more, the lookup ends with ``RateLimited``; nothing is sent before the
cooldown is over, by this caller or any other.

Only HTTP 429 is handled here. Every other status and every transport error
goes back to the caller unchanged, so retries for those stay where they were.
"""

import logging
import math
import random
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

import requests

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3  # requests per lookup, the first one included
MAX_WAIT_SECONDS = 5.0  # cooldown one lookup waits out, all its attempts together
BACKOFF_BASE_SECONDS = 1.0
MAX_BACKOFF_SECONDS = 30.0
BACKOFF_JITTER = 0.25
# A daily quota is renewed within a day; a longer Retry-After is cut to this so
# that one malformed header cannot switch a provider off for the process.
MAX_COOLDOWN_SECONDS = 86400.0
_MAX_BACKOFF_DOUBLINGS = 16  # keeps 2 ** n small; the cap is reached long before
_CANCEL_POLL_SECONDS = 0.1
# Minimum seconds between the starts of two requests of a provider. Semantic
# Scholar requests wait in their own queue (SemanticScholarRateLimiter).
MIN_INTERVAL_SECONDS = {'openalex': 0.1, 'crossref': 0.05, 'semantic_scholar': 0.0}

_LABELS = {'openalex': 'OpenAlex', 'semantic_scholar': 'Semantic Scholar', 'crossref': 'Crossref'}
_HOSTS = {'api.openalex.org': 'openalex', 'api.semanticscholar.org': 'semantic_scholar',
          'api.crossref.org': 'crossref'}
_ADAPTER_LABELS = {'openreview': 'OpenReview', 'dnb': 'DNB', 'tib': 'TIB', 'zdb': 'ZDB',
                   'open_library': 'Open Library', 'econbiz': 'EconBiz'}
# The hybrid checker's repeat of these also ends with the deadline of the check.
_DEADLINE_BOUND_ADAPTERS = ('openreview', 'dnb', 'tib', 'zdb', 'open_library')


class RateLimited(requests.exceptions.RequestException):
    """HTTP 429, or a cooldown that outlasts what this lookup may wait.

    The message names the status, so callers that classify a failure by its
    text keep reporting a rate limit. It holds no URL and no request data.
    """

    def __init__(self, provider, retry_after_seconds):
        super().__init__(
            f'{(_LABELS | _ADAPTER_LABELS).get(provider, "The cited website")} rate limited requests (HTTP 429); '
            f'next request in {math.ceil(retry_after_seconds)}s at the earliest'
        )
        self.provider = provider
        self.retry_after_seconds = retry_after_seconds


class DeadlineReached(requests.exceptions.Timeout):
    """The deadline of the enclosing ``request_scope`` passed; nothing was sent.

    A timeout for callers that report one, but not one to try again: every
    further request of the check ends the same way.
    """


class _ProviderState:
    """Pacing and cooldown of one provider, shared by every thread."""

    def __init__(self):
        self.lock = threading.Lock()
        self.next_start = 0.0
        self.cooldown_until = 0.0
        self.streak = 0  # 429 answers in a row; doubles the backoff
        self.strikes = 0  # every 429 answer, to recognise answers to one burst


_STATES = {provider: _ProviderState() for provider in _LABELS}
_SCOPE = ContextVar('provider_http_scope', default=(math.inf, ()))
_SCAN_RETRY_AFTER = ContextVar('provider_http_scan_retry_after', default=None)


class ScanRetryAfter:
    """Explicit cooldowns of adapters and cited websites, local to one scan and shared by its worker threads."""

    def __init__(self):
        self._lock = threading.Lock()
        self._until = {}

    @contextmanager
    def track(self):
        token = _SCAN_RETRY_AFTER.set(self)
        try:
            yield
        finally:
            _SCAN_RETRY_AFTER.reset(token)

    def note(self, provider, seconds):
        with self._lock:
            self._until[provider] = max(self._until.get(provider, 0), time.monotonic() + seconds)

    def until(self, providers):
        with self._lock:
            return max((self._until.get(provider, 0) for provider in providers), default=0)

    def remaining(self, providers):
        return max(0.0, self.until(providers) - time.monotonic())


def page_provider(url):
    """The name a scan holds the cooldown of a cited page under; None for an unparsable URL.

    A page of OpenReview shares the cooldown of its API, any other page that of
    its host. An arXiv page holds no other request to arXiv.
    """
    try:
        host = (urlsplit(url).hostname or '').rstrip('.')
    except ValueError:
        return None
    return 'openreview' if host == 'openreview.net' or host.endswith('.openreview.net') else host or None


def note_scan_retry_after(provider, response):
    """Record an explicit HTTP 429 Retry-After and return its delay in a scan only."""
    scan = _SCAN_RETRY_AFTER.get()
    if scan is None or response.status_code != 429:
        return None
    delay = _retry_after_seconds(response)
    if delay is not None:
        scan.note(provider, delay)
    return delay


def scan_retry_after_is_tracked():
    """Whether this check belongs to a scan that tracks adapter cooldowns."""
    return _SCAN_RETRY_AFTER.get() is not None


def scan_retry_after_remaining(providers):
    scan = _SCAN_RETRY_AFTER.get()
    return scan.remaining(providers) if scan is not None else 0.0


def scan_retry_after_until(providers):
    """When the last cooldown of the providers ends or ended (``time.monotonic()``); 0 if this scan noted none."""
    scan = _SCAN_RETRY_AFTER.get()
    return scan.until(providers) if scan is not None else 0


def check_scan_cooldown(provider):
    """Refuse a request while the scan holds a cooldown of the provider."""
    cooldown = scan_retry_after_remaining((provider,))
    if cooldown:
        raise RateLimited(provider, cooldown)


def adapter_request_timeout(provider, timeout):
    """Check before sending, preserving the adapter's own pacing outside scans."""
    remaining = _scope_time_left()
    check_scan_cooldown(provider)
    return min(timeout, remaining)


def _scope_time_left(delay=0.0):
    deadline, checks = _SCOPE.get()
    for check in checks:
        check()
    remaining = deadline - time.monotonic()
    if delay >= remaining:
        raise DeadlineReached('Provider request not sent: the deadline of this check was reached')
    return remaining


def wait_within_scope(seconds, *, wait=None):
    """Do not start a wait that would use up the check's remaining time."""
    _scope_time_left(seconds)
    if wait is None:
        _sleep(seconds, _SCOPE.get()[1])
    else:
        wait(seconds)
    _scope_time_left()


def adapter_retry_blocked(provider, delay):
    """Leave these adapters to the scan's retry when they cannot retry now."""
    # arXiv's cooldown is only noted for the recheck; no request of the first pass is left out for it.
    return (provider != 'arxiv_citation' and scan_retry_after_remaining((provider,)) > 0
            or provider in _DEADLINE_BOUND_ADAPTERS and delay >= _SCOPE.get()[0] - time.monotonic())


def reset():
    """Forget pacing and cooldowns (for tests)."""
    for provider in _STATES:
        _STATES[provider] = _ProviderState()


def cooldown_remaining():
    """Seconds until the cooldown after HTTP 429 ends, for every provider (0.0 when none is open)."""
    remaining = {}
    for provider, state in list(_STATES.items()):
        with state.lock:
            remaining[provider] = max(0.0, state.cooldown_until - time.monotonic())
    return remaining


@contextmanager
def request_scope(*, deadline=None, check_cancelled=None):
    """Bound the requests made inside the block.

    ``deadline`` is a ``time.monotonic()`` value after which nothing is waited
    for or sent. ``check_cancelled`` is called before every wait step and every
    request and raises to abort. Threads started with a copy of the context
    inherit both.
    """
    outer_deadline, outer_checks = _SCOPE.get()
    token = _SCOPE.set((
        outer_deadline if deadline is None else min(outer_deadline, deadline),
        outer_checks if check_cancelled is None else outer_checks + (check_cancelled,),
    ))
    try:
        yield
    finally:
        _SCOPE.reset(token)


def request(provider, send, *, timeout, min_interval=0.0, attempts=MAX_ATTEMPTS, max_wait=MAX_WAIT_SECONDS,
            queue=None):
    """Send one request through the provider's pacing and HTTP 429 handling.

    ``send(timeout_seconds)`` performs the request and returns the response.
    The first response that is not HTTP 429 is returned as it is. Raises
    ``RateLimited`` when the attempts or ``max_wait`` seconds of cooldown are
    used up, or the cooldown ends after the deadline of the enclosing
    ``request_scope``; ``DeadlineReached`` when that deadline has passed.
    Whatever a cancellation check of the scope raises ends the request too.

    ``queue()`` blocks until a request queue of the provider's own (Semantic
    Scholar) grants a turn; every request, sent again or not, takes one.
    """
    state = _STATES[provider]
    deadline, checks = _SCOPE.get()
    attempts = max(1, attempts)
    wait_left = max_wait
    for attempt in range(1, attempts + 1):
        while True:
            seen_strikes, wait_left, cleared_until = _wait_for_turn(
                provider, state, attempt, min_interval=min_interval,
                wait_left=wait_left, deadline=deadline, checks=checks,
            )
            if queue is None:
                break
            queue()
            for check in checks:
                check()
            with state.lock:
                # A 429 that arrived while this request stood in the queue has
                # opened a cooldown it has not waited for yet.
                if state.cooldown_until <= cleared_until and time.monotonic() < deadline:
                    break
        # A request that starts right at the deadline fails by its own timeout.
        response = send(min(timeout, max(_CANCEL_POLL_SECONDS, deadline - time.monotonic())))
        if getattr(response, 'status_code', None) != 429:
            _note_answered(state, seen_strikes)
            return response

        cooldown, reason = _open_cooldown(state, seen_strikes, response)
        _log(logging.WARNING, provider, 'rate_limited', attempt, cooldown, reason)
        if attempt == attempts:
            exhausted_by = 'attempt_limit'
        elif cooldown > wait_left:
            exhausted_by = 'wait_budget'
        elif time.monotonic() + cooldown > deadline:
            exhausted_by = 'deadline'
        else:
            _log(logging.INFO, provider, 'retry', attempt + 1, cooldown, reason)
            continue
        _log(logging.WARNING, provider, 'exhausted', attempt, cooldown, exhausted_by)
        raise RateLimited(provider, cooldown)


def get(url, *, timeout, **kwargs):
    """``requests.get`` for lookups made outside the checkers.

    A URL of one of the three providers shares that provider's pacing and
    cooldown. Such a lookup adds detail to a result that already exists, so it
    neither waits for a cooldown nor is sent again after HTTP 429: it raises
    ``RateLimited``. Any other URL is fetched directly.
    """
    provider = _HOSTS.get(urlsplit(url).hostname or '')
    if provider is None:
        return requests.get(url, timeout=timeout, **kwargs)
    return request(provider, lambda remaining: requests.get(url, timeout=remaining, **kwargs),
                   timeout=timeout, min_interval=MIN_INTERVAL_SECONDS[provider], attempts=1, max_wait=0.0)


def _wait_for_turn(provider, state, attempt, *, min_interval, wait_left, deadline, checks):
    """Block until this caller may send.

    Returns the strikes seen, the cooldown wait left and the end of the
    cooldown this caller has waited for.
    """
    waited_until = 0.0
    while True:
        for check in checks:
            check()
        with state.lock:
            now = time.monotonic()
            cooldown = state.cooldown_until - now
            start = max(now, state.cooldown_until, state.next_start)
            too_late = start > deadline or now >= deadline
            # After sleeping until ``waited_until`` the turn is taken without
            # asking the clock again: a test that replaces ``time.sleep`` must
            # not make this loop spin.
            if not too_late and start <= max(now, waited_until):
                state.next_start = start + min_interval
                return state.strikes, wait_left, state.cooldown_until
            cooldown_too_long = cooldown > 0 and (too_late or cooldown > wait_left)
            if not too_late and not cooldown_too_long:
                wait_left -= max(0.0, cooldown)
        if cooldown_too_long:
            # No request was sent. Logged below warning level: during a long
            # cooldown every lookup of the provider ends here.
            _log(logging.INFO, provider, 'exhausted', attempt, cooldown, 'cooldown')
            raise RateLimited(provider, cooldown)
        if too_late:
            raise DeadlineReached(
                f'{_LABELS[provider]} request not sent: the deadline of this check was reached')
        _sleep(start - now, checks)
        waited_until = start


def _sleep(seconds, checks):
    """Sleep, in short steps while a cancellation check has to be asked."""
    while seconds > 0:
        step = min(seconds, _CANCEL_POLL_SECONDS) if checks else seconds
        time.sleep(step)
        seconds -= step
        for check in checks:
            check()


def _note_answered(state, seen_strikes):
    with state.lock:
        # An answer to a request sent before the latest 429 says nothing about
        # the time after it.
        if state.strikes == seen_strikes:
            state.streak = 0


def _open_cooldown(state, seen_strikes, response):
    """Record an HTTP 429; return the seconds until the cooldown ends and why."""
    retry_after = _retry_after_seconds(response)
    with state.lock:
        # Requests already under way when a 429 arrived are answered 429 as
        # well; together they are one refusal, not several in a row.
        if state.strikes == seen_strikes or state.streak == 0:
            state.streak += 1
        state.strikes += 1
        doublings = min(state.streak - 1, _MAX_BACKOFF_DOUBLINGS)
        jitter = random.uniform(1 - BACKOFF_JITTER, 1 + BACKOFF_JITTER)
        backoff = min(MAX_BACKOFF_SECONDS, BACKOFF_BASE_SECONDS * 2 ** doublings * jitter)
        delay = max(backoff, min(retry_after or 0.0, MAX_COOLDOWN_SECONDS))
        now = time.monotonic()
        state.cooldown_until = max(state.cooldown_until, now + delay)
        return state.cooldown_until - now, 'retry_after' if delay > backoff else 'backoff'


def _retry_after_seconds(response):
    """Seconds asked for by Retry-After; None when absent or unreadable."""
    # Imported here: the checkers package imports this module while it loads.
    from refchecker.checkers.provider_retry import retry_after_seconds
    try:
        return retry_after_seconds(response, None)
    except Exception:
        return None


def _log(level, provider, event, attempt, delay_seconds, reason):
    # Fixed words and numbers only: no URL, header text, key or cited data.
    logger.log(level, '[PROVIDER_RATE_LIMIT] provider=%s event=%s attempt=%d delay_seconds=%.1f reason=%s',
               provider, event, attempt, delay_seconds, reason)
