"""A lasting HTTP 429 from DNB or Open Library is a rate limit, not a miss."""
import pytest
import requests

from refchecker.checkers import dnb_sru, open_library

REFERENCE = {'title': 'Grundlagen der Betriebswirtschaftslehre', 'authors': ['Max Mustermann'], 'year': 2015}


class TooManyRequests:
    status_code = 429
    headers = {'Retry-After': '1'}
    content = b''
    text = ''
    url = 'https://provider.invalid/search'

    def raise_for_status(self):
        raise requests.exceptions.HTTPError('429 Too Many Requests', response=self)

    def json(self):
        raise ValueError('no json')


@pytest.mark.parametrize('module, checker_type', [
    (dnb_sru, dnb_sru.DnbSruReferenceChecker),
    (open_library, open_library.OpenLibraryReferenceChecker),
])
def test_lasting_429_raises_a_rate_limit_error(monkeypatch, module, checker_type):
    sleeps, calls = [], []
    monkeypatch.setattr(module.time, 'sleep', sleeps.append)
    checker = checker_type()
    checker.cache_dir = None
    monkeypatch.setattr(checker, '_wait_for_slot', lambda: None)

    def get(*args, **kwargs):
        calls.append(args)
        return TooManyRequests()

    monkeypatch.setattr(module.requests, 'get', get)

    with pytest.raises(requests.exceptions.HTTPError) as raised:
        checker.verify_reference(dict(REFERENCE))

    # The hybrid checker reads the status of the response as "throttled".
    assert raised.value.response.status_code == 429
    assert len(calls) == checker.max_retries
    # No wait after the last attempt.
    assert len(sleeps) == checker.max_retries - 1
