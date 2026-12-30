"""arxiv_cached_get keeps answers only: HTTP 200 and 404."""
import pytest
import requests

from refchecker.utils import arxiv_rate_limiter as limiter

URL = 'https://arxiv.org/bibtex/2301.00001'
BIBTEX = '@misc{x, title={T}, author={A B}, year={2023}, eprint={2301.00001}}'


class FakeResponse:
    def __init__(self, status, text=''):
        self.status_code = status
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(str(self.status_code), response=self)


@pytest.fixture
def http(monkeypatch):
    monkeypatch.setattr(limiter, '_arxiv_cache', limiter._ArxivCache())
    answers, calls = [], []

    def get(url, **kwargs):
        calls.append(url)
        return answers.pop(0)

    monkeypatch.setattr(limiter.requests, 'get', get)
    return answers, calls


@pytest.mark.parametrize('status', [429, 500, 503])
def test_error_answer_is_not_cached(http, status):
    answers, calls = http
    answers += [FakeResponse(status, '<html>error page</html>'), FakeResponse(200, BIBTEX)]

    assert limiter.arxiv_cached_get(URL) is None
    assert limiter.arxiv_cached_get(URL) == BIBTEX
    assert len(calls) == 2


def test_success_and_missing_page_are_cached(http):
    answers, calls = http
    answers += [FakeResponse(200, BIBTEX), FakeResponse(404, 'not found')]
    missing = 'https://arxiv.org/abs/2301.00002v9'

    assert [limiter.arxiv_cached_get(URL), limiter.arxiv_cached_get(URL)] == [BIBTEX, BIBTEX]
    assert [limiter.arxiv_cached_get(missing), limiter.arxiv_cached_get(missing)] == [None, None]
    assert calls == [URL, missing]
