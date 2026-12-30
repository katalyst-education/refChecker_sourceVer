"""HTTP 429 handling shared by OpenAlex, Semantic Scholar and Crossref.

Every test runs on a fake clock with fake responses; no provider is contacted.
"""

import logging
import threading
import time
from datetime import datetime, timezone
from email.utils import format_datetime

import pytest
import requests

from refchecker.checkers import provider_retry
from refchecker.utils import provider_http
from refchecker.utils.provider_http import RateLimited

WALL_CLOCK = 1_800_000_000  # "now" of the fake clock, for Retry-After dates


class _Clock:
    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def monotonic(self):
        return self.now

    def time(self):
        return WALL_CLOCK

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(provider_http, 'time', fake)
    monkeypatch.setattr(provider_retry, 'time', fake)  # reads Retry-After dates
    monkeypatch.setattr(provider_http.random, 'uniform', lambda low, high: 1.0)  # no jitter
    return fake


class _Response:
    url = 'https://api.example.org/works?search=Private+cited+title&api_key=SECRET-KEY&mailto=someone@example.org'
    text = 'Private response body'

    def __init__(self, status, retry_after=None):
        self.status_code = status
        self.headers = {} if retry_after is None else {'Retry-After': retry_after}


class _Provider:
    """Answers each request with the next answer (the last one repeats) and notes the time."""

    def __init__(self, clock, *answers):
        self.clock = clock
        self.answers = list(answers)
        self.sent_at = []
        self.timeouts = []

    def send(self, timeout):
        self.sent_at.append(self.clock.now)
        self.timeouts.append(timeout)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _http_date(seconds_from_now):
    return format_datetime(datetime.fromtimestamp(WALL_CLOCK + seconds_from_now, timezone.utc), usegmt=True)


# --- HTTP 429, then an answer ------------------------------------------------------------

@pytest.mark.parametrize('retry_after, waited', [
    ('2', 2.0),
    (_http_date(3), 3.0),
    (None, 1.0),  # no header: backoff
    ('soon', 1.0),  # unreadable
    ('', 1.0),
    ('nan', 1.0),
    ('9' * 400, 1.0),  # not a finite number
    ('0', 1.0),  # "at once" still waits the backoff
    ('-5', 1.0),
    (_http_date(-3600), 1.0),  # a date in the past
])
def test_a_429_is_sent_again_after_the_cooldown_and_the_answer_returned(clock, retry_after, waited):
    provider = _Provider(clock, _Response(429, retry_after), _Response(200))

    response = provider_http.request('openalex', provider.send, timeout=30)

    assert response.status_code == 200
    assert provider.sent_at == [1000.0, 1000.0 + waited]


def test_an_answer_ends_the_growing_backoff(clock):
    provider = _Provider(clock, _Response(429), _Response(429), _Response(200), _Response(429), _Response(200))

    assert provider_http.request('openalex', provider.send, timeout=30).status_code == 200
    assert provider_http.request('openalex', provider.send, timeout=30).status_code == 200

    assert provider.sent_at == [1000.0, 1001.0, 1003.0, 1003.0, 1004.0]


# --- Giving up ---------------------------------------------------------------------------

def test_a_lookup_gives_up_after_three_requests(clock):
    provider = _Provider(clock, _Response(429))

    with pytest.raises(RateLimited) as failure:
        provider_http.request('crossref', provider.send, timeout=30)

    assert provider.sent_at == [1000.0, 1001.0, 1003.0]  # backoff of 1 s, then 2 s
    assert isinstance(failure.value, requests.exceptions.RequestException)
    assert 'HTTP 429' in str(failure.value) and 'rate limit' in str(failure.value)


def test_repeating_a_failed_lookup_cannot_reach_the_provider_before_the_cooldown_ends(clock):
    """A caller that repeats a throttled lookup (the hybrid checker does, up to
    three times) used to multiply the requests: 3 x 4 = 12 for one reference."""
    provider = _Provider(clock, _Response(429))

    for _ in range(4):
        with pytest.raises(RateLimited):
            provider_http.request('semantic_scholar', provider.send, timeout=30)

    # 4 s after the third refusal one more request, then 8 s without any.
    assert provider.sent_at == [1000.0, 1001.0, 1003.0, 1007.0]
    assert clock.now == 1007.0


def test_backoff_doubles_while_the_provider_keeps_refusing_and_stops_at_the_cap(clock, monkeypatch):
    spans = []
    monkeypatch.setattr(provider_http.random, 'uniform', lambda low, high: spans.append((low, high)) or high)
    provider = _Provider(clock, _Response(429))
    cooldowns = []

    for _ in range(8):
        with pytest.raises(RateLimited) as failure:
            provider_http.request('openalex', provider.send, timeout=30, attempts=1)
        cooldowns.append(failure.value.retry_after_seconds)
        clock.now += failure.value.retry_after_seconds

    assert cooldowns == [1.25, 2.5, 5.0, 10.0, 20.0, 30.0, 30.0, 30.0]
    assert set(spans) == {(0.75, 1.25)}


def test_a_long_run_of_refusals_does_not_overflow_the_backoff(clock):
    provider_http._STATES['openalex'].streak = 100_000

    with pytest.raises(RateLimited) as failure:
        provider_http.request('openalex', _Provider(clock, _Response(429)).send, timeout=30, attempts=1)

    assert failure.value.retry_after_seconds == provider_http.MAX_BACKOFF_SECONDS


def test_a_longer_retry_after_ends_the_lookup_and_keeps_every_caller_away(clock, caplog):
    provider = _Provider(clock, _Response(429, '12'), _Response(200))

    with pytest.raises(RateLimited) as failure:
        provider_http.request('semantic_scholar', provider.send, timeout=30)
    assert failure.value.retry_after_seconds == 12.0
    assert 'event=exhausted attempt=1 delay_seconds=12.0 reason=wait_budget' in caplog.text

    clock.now += 6  # 6 s of the cooldown remain: more than a lookup waits
    with pytest.raises(RateLimited):
        provider_http.request('semantic_scholar', provider.send, timeout=30)
    assert provider.sent_at == [1000.0] and clock.slept == []

    clock.now += 5.5  # 0.5 s remain: waited out, then sent
    assert provider_http.request('semantic_scholar', provider.send, timeout=30).status_code == 200
    assert provider.sent_at == [1000.0, 1012.0]


@pytest.mark.parametrize('retry_after', ['1', '2', '3', '4', '5', '6', None])
def test_a_lookup_never_waits_longer_than_its_budget(clock, retry_after):
    """Scan 34 (1 Dec 2026): a pause for all callers after each HTTP 429 added
    up to 160 s for one reference. A lookup now gives up instead."""
    provider = _Provider(clock, _Response(429, retry_after))

    with pytest.raises(RateLimited):
        provider_http.request('semantic_scholar', provider.send, timeout=30)

    assert clock.now - 1000.0 <= provider_http.MAX_WAIT_SECONDS


def test_an_absurd_retry_after_is_cut_to_one_day(clock):
    provider = _Provider(clock, _Response(429, str(10 ** 9)))

    with pytest.raises(RateLimited) as failure:
        provider_http.request('crossref', provider.send, timeout=30)

    assert failure.value.retry_after_seconds == provider_http.MAX_COOLDOWN_SECONDS == 86400.0


# --- Deadline and cancellation -----------------------------------------------------------

def test_nothing_is_waited_for_or_sent_past_the_deadline_of_the_check(clock, caplog):
    provider = _Provider(clock, _Response(429, '3'), _Response(200))

    with provider_http.request_scope(deadline=clock.now + 2):
        with pytest.raises(RateLimited):
            provider_http.request('openalex', provider.send, timeout=30)
        assert provider.timeouts == [2.0]  # the request may not outlast the check either
        assert 'event=exhausted attempt=1 delay_seconds=3.0 reason=deadline' in caplog.text
        with pytest.raises(RateLimited):
            provider_http.request('openalex', provider.send, timeout=30)

    assert provider.sent_at == [1000.0] and clock.slept == []


def test_a_request_is_not_sent_once_the_deadline_has_passed(clock):
    provider = _Provider(clock, _Response(200))

    with provider_http.request_scope(deadline=clock.now - 1), pytest.raises(requests.exceptions.Timeout):
        provider_http.request('crossref', provider.send, timeout=30)

    assert provider.sent_at == []


def test_a_turn_after_the_deadline_is_not_waited_for(clock):
    provider = _Provider(clock, _Response(200))
    provider_http.request('crossref', provider.send, timeout=30, min_interval=1)

    with provider_http.request_scope(deadline=clock.now + 0.5), pytest.raises(requests.exceptions.Timeout):
        provider_http.request('crossref', provider.send, timeout=30, min_interval=1)

    assert provider.sent_at == [1000.0] and clock.slept == []


def test_an_inner_scope_cannot_extend_the_deadline(clock):
    provider = _Provider(clock, _Response(200))

    with provider_http.request_scope(deadline=clock.now + 2), provider_http.request_scope(deadline=clock.now + 60):
        provider_http.request('openalex', provider.send, timeout=30)

    assert provider.timeouts == [2.0]


def test_cancelling_during_the_cooldown_stops_the_lookup(clock):
    class Cancelled(Exception):
        pass

    def check_cancelled():
        if clock.now >= 1000.25:
            raise Cancelled

    provider = _Provider(clock, _Response(429, '2'), _Response(200))

    with provider_http.request_scope(check_cancelled=check_cancelled), pytest.raises(Cancelled):
        provider_http.request('openalex', provider.send, timeout=30)

    assert provider.sent_at == [1000.0]
    assert clock.now < 1000.5  # noticed within a wait step, not after the 2 s


def test_a_cancelled_check_sends_nothing(clock):
    def check_cancelled():
        raise KeyboardInterrupt

    provider = _Provider(clock, _Response(200))

    with provider_http.request_scope(check_cancelled=check_cancelled), pytest.raises(KeyboardInterrupt):
        provider_http.request('crossref', provider.send, timeout=30)

    assert provider.sent_at == []


# --- Only HTTP 429 -----------------------------------------------------------------------

@pytest.mark.parametrize('status', [400, 401, 403, 404, 408, 500, 502, 503])
def test_other_statuses_are_returned_without_another_request_or_a_cooldown(clock, status):
    provider = _Provider(clock, _Response(status), _Response(200))

    assert provider_http.request('openalex', provider.send, timeout=30).status_code == status
    assert provider_http.request('openalex', provider.send, timeout=30).status_code == 200

    assert provider.sent_at == [1000.0, 1000.0] and clock.slept == []


@pytest.mark.parametrize('error', [
    requests.exceptions.ConnectTimeout('connect timed out'),
    requests.exceptions.ReadTimeout('read timed out'),
    requests.exceptions.ConnectionError('connection reset'),
])
def test_transport_errors_reach_the_caller_unchanged(clock, error):
    provider = _Provider(clock, error, _Response(200))

    with pytest.raises(type(error)) as failure:
        provider_http.request('crossref', provider.send, timeout=30)
    assert failure.value is error
    assert provider_http.request('crossref', provider.send, timeout=30).status_code == 200

    assert provider.sent_at == [1000.0, 1000.0] and clock.slept == []


# --- Providers, spacing and parallel callers ---------------------------------------------

def test_a_cooldown_of_one_provider_leaves_the_others_alone(clock):
    with pytest.raises(RateLimited):
        provider_http.request('crossref', _Provider(clock, _Response(429, '600')).send, timeout=30)

    for other in ('openalex', 'semantic_scholar'):
        provider = _Provider(clock, _Response(200))
        assert provider_http.request(other, provider.send, timeout=30).status_code == 200
        assert provider.sent_at == [1000.0]
    assert clock.slept == []


def test_requests_of_a_provider_start_a_minimum_interval_apart(clock):
    provider = _Provider(clock, _Response(200))

    for _ in range(3):
        provider_http.request('openalex', provider.send, timeout=30, min_interval=0.1)
    clock.now += 5  # time spent on other work counts towards the interval
    provider_http.request('openalex', provider.send, timeout=30, min_interval=0.1)

    assert provider.sent_at == pytest.approx([1000.0, 1000.1, 1000.2, 1005.2])


def test_waiting_for_a_turn_does_not_use_up_the_cooldown_wait(clock):
    """A queue longer than MAX_WAIT_SECONDS is not a rate limit."""
    provider = _Provider(clock, _Response(200))

    provider_http.request('semantic_scholar', provider.send, timeout=30, min_interval=8)
    provider_http.request('semantic_scholar', provider.send, timeout=30, min_interval=8)

    assert provider.sent_at == [1000.0, 1008.0]


def test_parallel_429_answers_to_one_burst_count_once(clock):
    """Up to three requests of a provider are under way at a time; when the
    provider refuses them together, the backoff must not double per answer."""
    other = _Provider(clock, _Response(429))

    def send_while_another_request_is_refused(_timeout):
        with pytest.raises(RateLimited):
            provider_http.request('crossref', other.send, timeout=30, attempts=1)
        return _Response(429)

    with pytest.raises(RateLimited) as failure:
        provider_http.request('crossref', send_while_another_request_is_refused, timeout=30, attempts=1)

    assert failure.value.retry_after_seconds == 1.0


def test_a_caller_waiting_for_its_turn_sees_a_cooldown_opened_meanwhile(clock):
    first, other, waiting = (_Provider(clock, _Response(status, retry_after))
                             for status, retry_after in ((200, None), (429, '60'), (200, None)))
    provider_http.request('openalex', first.send, timeout=30, min_interval=1)
    plain_sleep = clock.sleep

    def sleep_while_another_thread_is_refused(seconds):
        plain_sleep(seconds)
        clock.sleep = plain_sleep
        with pytest.raises(RateLimited):
            provider_http.request('openalex', other.send, timeout=30, attempts=1)

    clock.sleep = sleep_while_another_thread_is_refused

    with pytest.raises(RateLimited):
        provider_http.request('openalex', waiting.send, timeout=30, min_interval=1)

    assert other.sent_at == [1001.0] and waiting.sent_at == []


def test_every_request_takes_one_turn_in_the_providers_own_queue(clock):
    """Semantic Scholar has a queue of its own; a request sent again queues again."""
    queued = []
    provider = _Provider(clock, _Response(429), _Response(200))

    provider_http.request('semantic_scholar', provider.send, timeout=30, queue=lambda: queued.append(clock.now))

    assert queued == provider.sent_at == [1000.0, 1001.0]


def test_a_request_standing_in_the_queue_is_not_sent_into_a_new_cooldown(clock):
    """Requests of other references are already queued when one is refused."""
    refused, waiting = _Provider(clock, _Response(429, '60')), _Provider(clock, _Response(200))

    def queue_while_another_request_is_refused():
        with pytest.raises(RateLimited):
            provider_http.request('semantic_scholar', refused.send, timeout=30, attempts=1)

    with pytest.raises(RateLimited):
        provider_http.request('semantic_scholar', waiting.send, timeout=30,
                              queue=queue_while_another_request_is_refused)

    assert refused.sent_at == [1000.0] and waiting.sent_at == []


def test_a_short_cooldown_opened_while_queueing_is_waited_out_before_queueing_again(clock):
    refused, waiting = _Provider(clock, _Response(429, '2')), _Provider(clock, _Response(200))
    queued = []

    def queue():
        queued.append(clock.now)
        if len(queued) == 1:
            with pytest.raises(RateLimited):
                provider_http.request('semantic_scholar', refused.send, timeout=30, attempts=1)

    assert provider_http.request('semantic_scholar', waiting.send, timeout=30, queue=queue).status_code == 200
    assert queued == [1000.0, 1002.0] and waiting.sent_at == [1002.0]


def test_a_deadline_reached_in_the_queue_stops_the_request(clock):
    provider = _Provider(clock, _Response(200))

    with provider_http.request_scope(deadline=clock.now + 2), pytest.raises(requests.exceptions.Timeout):
        provider_http.request('semantic_scholar', provider.send, timeout=30, queue=lambda: clock.sleep(3))

    assert provider.sent_at == []


def test_the_deadline_is_told_apart_from_a_transport_timeout(clock):
    """Callers that retry a timeout must not retry (or sleep for) the end of the check."""
    provider = _Provider(clock, _Response(200))

    with provider_http.request_scope(deadline=clock.now - 1), pytest.raises(requests.exceptions.Timeout) as caught:
        provider_http.request('crossref', provider.send, timeout=30)

    assert isinstance(caught.value, provider_http.DeadlineReached)
    assert provider.sent_at == []


def test_a_check_cancelled_in_the_queue_sends_nothing(clock):
    class Cancelled(Exception):
        pass

    cancelled = []

    def check_cancelled():
        if cancelled:
            raise Cancelled

    provider = _Provider(clock, _Response(200))

    with provider_http.request_scope(check_cancelled=check_cancelled), pytest.raises(Cancelled):
        provider_http.request('semantic_scholar', provider.send, timeout=30, queue=lambda: cancelled.append(True))

    assert provider.sent_at == []


def test_a_request_started_at_the_deadline_gets_a_usable_timeout(clock):
    """requests rejects a timeout of zero or less with ValueError."""
    provider = _Provider(clock, _Response(200))
    real_monotonic = clock.monotonic

    def monotonic_that_passes_the_deadline_after_the_turn():
        now = real_monotonic()
        clock.now += 1.2
        return now

    with provider_http.request_scope(deadline=clock.now + 1):
        clock.monotonic = monotonic_that_passes_the_deadline_after_the_turn
        provider_http.request('openalex', provider.send, timeout=30)

    assert len(provider.timeouts) == 1 and provider.timeouts[0] > 0


def test_threads_share_the_spacing():
    interval, sent_at, lock = 0.02, [], threading.Lock()

    def send(_timeout):
        with lock:
            sent_at.append(time.monotonic())
        return _Response(200)

    threads = [threading.Thread(target=provider_http.request, args=('openalex', send),
                                kwargs={'timeout': 30, 'min_interval': interval}) for _ in range(6)]
    begin = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(sent_at) == 6
    assert max(sent_at) - begin >= 5 * interval - 0.005


def test_a_replaced_sleep_does_not_make_the_wait_spin(monkeypatch):
    """Existing tests replace time.sleep while the real clock keeps running."""
    slept, sent = [], []
    monkeypatch.setattr(provider_http.time, 'sleep', slept.append)

    with pytest.raises(RateLimited):
        provider_http.request('openalex', lambda _timeout: sent.append(1) or _Response(429), timeout=30)

    assert len(sent) == 3 and len(slept) == 2


# --- Telemetry ---------------------------------------------------------------------------

def test_rate_limit_events_are_logged_without_request_data(clock, caplog):
    provider = _Provider(clock, _Response(429, 'SECRET-HEADER'), _Response(429, '3'), _Response(429, '60'))

    with caplog.at_level(logging.INFO, logger='refchecker.utils.provider_http'):
        with pytest.raises(RateLimited) as failure:
            provider_http.request('crossref', provider.send, timeout=30)
        with pytest.raises(RateLimited):
            provider_http.request('crossref', provider.send, timeout=30)

    events = [(record.levelname, record.getMessage().removeprefix('[PROVIDER_RATE_LIMIT] provider=crossref '))
              for record in caplog.records if record.name == 'refchecker.utils.provider_http']
    assert events == [
        ('WARNING', 'event=rate_limited attempt=1 delay_seconds=1.0 reason=backoff'),
        ('INFO', 'event=retry attempt=2 delay_seconds=1.0 reason=backoff'),
        ('WARNING', 'event=rate_limited attempt=2 delay_seconds=3.0 reason=retry_after'),
        ('INFO', 'event=retry attempt=3 delay_seconds=3.0 reason=retry_after'),
        ('WARNING', 'event=rate_limited attempt=3 delay_seconds=60.0 reason=retry_after'),
        ('WARNING', 'event=exhausted attempt=3 delay_seconds=60.0 reason=attempt_limit'),
        ('INFO', 'event=exhausted attempt=1 delay_seconds=60.0 reason=cooldown'),
    ]
    for private in ('SECRET', 'Private', 'example.org', 'api_key', 'mailto', 'http://', 'https://'):
        assert private not in caplog.text and private not in str(failure.value)
