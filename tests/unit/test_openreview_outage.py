"""OpenReview outages must not be reported as a missing paper."""
import pytest
import requests

from refchecker.checkers import openreview_checker as orc
from refchecker.checkers.provider_retry import ProviderUnavailable

REFERENCE = {'title': 'Some Paper', 'url': 'https://openreview.net/forum?id=abc123XYZ'}


class FakeResponse:
    def __init__(self, status, payload=None, headers=None, text=''):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}
        self.text = text
        self.url = 'https://openreview.invalid/'

    def json(self):
        if self._payload is None:
            raise ValueError('no json')
        return self._payload


@pytest.fixture
def checker(monkeypatch):
    sleeps = []
    monkeypatch.setattr(orc.time, 'sleep', sleeps.append)
    instance = orc.OpenReviewReferenceChecker(request_delay=0.0)
    instance.cache_dir = None
    instance.sleeps = sleeps
    return instance


def _answer_all(checker, answer):
    calls = []

    def send(url, **kwargs):
        calls.append(url)
        return answer(url)

    checker.session.get = send
    checker.session.post = send
    return calls


def _raise(error):
    def answer(url):
        raise error
    return answer


@pytest.mark.parametrize('answer, http_status', [
    (_raise(requests.exceptions.ConnectTimeout('timed out')), None),
    (_raise(requests.exceptions.ConnectionError('offline')), None),
    (lambda url: FakeResponse(503), 503),
    (lambda url: FakeResponse(429, headers={'Retry-After': '1'}), 429),
])
def test_outage_is_reported_as_api_failure(checker, answer, http_status):
    _answer_all(checker, answer)

    with pytest.raises(ProviderUnavailable) as raised:
        checker.get_paper_metadata('abc123XYZ')
    assert raised.value.http_status == http_status

    data, findings, url = checker.verify_reference(dict(REFERENCE))
    assert data is None
    assert [finding['error_type'] for finding in findings] == ['api_failure']
    assert findings[0]['http_status'] == http_status
    assert url == REFERENCE['url']


@pytest.mark.parametrize('answer', [
    lambda url: FakeResponse(404),
    lambda url: FakeResponse(200, {'notes': []}),
    # One usable answer is enough: the record is not there.
    lambda url: FakeResponse(200, {'notes': []}) if url.endswith('/notes/search') else FakeResponse(503),
])
def test_answered_lookup_without_record_stays_not_found(checker, answer):
    _answer_all(checker, answer)

    data, findings, _ = checker.verify_reference(dict(REFERENCE))

    assert data is None
    assert findings == [{'error_type': 'unverified', 'error_details': 'Paper not found on OpenReview'}]


def test_outage_is_not_cached(checker, tmp_path):
    checker.cache_dir = str(tmp_path)
    _answer_all(checker, lambda url: FakeResponse(503))
    with pytest.raises(ProviderUnavailable):
        checker.get_paper_metadata('abc123XYZ')

    note = {'id': 'abc123XYZ', 'content': {'title': {'value': 'Some Paper'}}}
    _answer_all(checker, lambda url: FakeResponse(200, {'notes': [note]}))

    assert checker.get_paper_metadata('abc123XYZ')['title'] == 'Some Paper'


def test_long_retry_after_is_not_slept_and_reads_as_throttled(checker):
    calls = _answer_all(checker, lambda url: FakeResponse(429, headers={'Retry-After': '3600'}))

    data, findings, _ = checker.verify_reference(dict(REFERENCE))

    assert data is None
    assert findings[0]['error_type'] == 'api_failure'
    assert findings[0]['http_status'] == 429
    assert checker.sleeps == []
    # The server asked for a long pause: no further endpoint is tried.
    assert len(calls) == 1


def test_long_retry_after_ends_a_listing_request_without_sleeping(checker):
    _answer_all(checker, lambda url: FakeResponse(429, headers={'Retry-After': '3600'}))

    response = checker._respectful_request('https://api2.openreview.net/notes/search', max_attempts=2)

    assert response.status_code == 429
    assert checker.sleeps == []


def test_short_retry_after_is_waited_for(checker):
    answers = [FakeResponse(429, headers={'Retry-After': '7'}), FakeResponse(200, {'notes': []})]
    _answer_all(checker, lambda url: answers.pop(0))

    response = checker._respectful_request('https://api2.openreview.net/notes/search', max_attempts=2)

    assert response.status_code == 200
    assert checker.sleeps == [7.0]


def test_waits_use_the_injected_wait_and_can_be_cancelled():
    class Cancelled(Exception):
        pass

    def wait(seconds):
        raise Cancelled()

    instance = orc.OpenReviewReferenceChecker(request_delay=0.0, wait=wait)
    _answer_all(instance, lambda url: FakeResponse(429, headers={'Retry-After': '5'}))

    with pytest.raises(Cancelled):
        instance.verify_reference(dict(REFERENCE))
