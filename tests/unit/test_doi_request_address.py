"""A DOI is looked up under its own address, whatever characters it contains."""
import asyncio
from unittest.mock import AsyncMock, Mock
from urllib.parse import unquote, urlsplit

import pytest
import requests

from backend.refchecker_wrapper import ProgressRefChecker
from refchecker.checkers.crossref import CrossRefReferenceChecker
from refchecker.checkers.openalex import OpenAlexReferenceChecker
from refchecker.checkers.semantic_scholar import NonArxivReferenceChecker

LOOKUPS = {
    'crossref': (CrossRefReferenceChecker, 'get_work_by_doi', '/works/'),
    'openalex': (OpenAlexReferenceChecker, 'get_work_by_doi', '/works/doi:'),
    'semantic scholar': (NonArxivReferenceChecker, 'get_paper_by_doi', '/paper/DOI:'),
}


@pytest.fixture(params=LOOKUPS.values(), ids=LOOKUPS.keys())
def look_up(request, monkeypatch):
    """Look a DOI up; returns (result, paths as sent, whether the checker reports a failure)."""
    checker_class, method, prefix = request.param

    def _look_up(doi):
        sent = []

        def send(self, prepared, **kwargs):
            address = urlsplit(prepared.url)
            assert not address.fragment
            sent.append(address.path)
            response = requests.Response()
            response.status_code, response.url, response.request = 404, prepared.url, prepared
            response._content = b'{}'
            return response

        monkeypatch.setattr(requests.Session, 'send', send)
        checker = checker_class()
        result = getattr(checker, method)(doi)
        return result, [path.partition(prefix)[2] for path in sent], bool(getattr(checker, '_api_failed', False))

    return _look_up


@pytest.mark.parametrize('doi', [
    '10.1038/nature14539',
    '10.1016/S0140-6736(20)30183-5',
    '10.1002/(SICI)1097-4636(199823)43:4<402::AID-JBM6>3.0.CO;2-S',
    '10.1000/a#b',
    '10.1000/a?b=c',
    '10.1000/a+b&c',
    '10.1000/größe',
])
def test_the_whole_doi_is_requested(look_up, doi):
    result, requested, failed = look_up(doi)

    assert [unquote(path) for path in requested] == [doi]
    assert (result, failed) == (None, False)


def test_an_escaped_doi_is_not_escaped_twice(look_up):
    assert [unquote(path) for path in look_up('10.1000/a%23b')[1]] == ['10.1000/a#b']


@pytest.mark.parametrize('doi', ['10.1000/../x', '10.1000/..', '10.1000/a b', '10.1000/a\nb', 'not a doi'])
def test_what_is_no_doi_is_not_requested_and_is_no_outage(look_up, doi):
    assert look_up(doi) == (None, [], False)


@pytest.fixture
def web_requests(monkeypatch):
    """The paths the Web UI asks Crossref and Unpaywall for; nothing is found."""
    sent = []

    def send(self, prepared, **kwargs):
        address = urlsplit(prepared.url)
        assert not address.fragment
        sent.append((address.hostname, unquote(address.path)))
        response = requests.Response()
        response.status_code, response.url, response.request = 404, prepared.url, prepared
        response._content = b'{}'
        return response

    monkeypatch.setattr(requests.Session, 'send', send)
    return sent


@pytest.mark.parametrize('doi, asked', [
    ('10.1000/a#b', '10.1000/a#b'), ('10.1000/a?b=c', '10.1000/a?b=c'), ('10.1000/a%23b', '10.1000/a#b'),
    ('10.1002/(SICI)1097-4636(199823)43:4<402::AID-JBM6>3.0.CO;2-S',) * 2,
])
def test_the_open_access_lookup_asks_for_the_whole_doi(web_requests, doi, asked):
    assert asyncio.run(ProgressRefChecker.__new__(ProgressRefChecker)._resolve_doi_to_pdf_urls(doi)) == []
    assert web_requests == [('api.crossref.org', f'/works/{asked}'), ('api.unpaywall.org', f'/v2/{asked}')]


def test_the_open_access_lookup_does_not_ask_for_what_is_no_doi(web_requests):
    assert asyncio.run(ProgressRefChecker.__new__(ProgressRefChecker)._resolve_doi_to_pdf_urls('10.1000/../x')) == []
    assert web_requests == []


@pytest.mark.parametrize('link, asked', [
    ('https://doi.org/10.1000/a%23b', ['/works/10.1000/a#b']),
    ('https://publisher.test/doi/10.1000/a%3Fb?journal=x', ['/works/10.1000/a?b']),
    ('https://publisher.test/doi/10.1000/..%2Fx', []),
])
def test_the_reference_list_of_an_article_link_is_asked_for_by_the_whole_doi(web_requests, monkeypatch, tmp_path, link, asked):
    monkeypatch.setattr('refchecker.utils.url_utils.get_public_url', Mock(side_effect=OSError('offline')))
    checker = ProgressRefChecker(use_llm=False, progress_callback=AsyncMock(), cache_dir=str(tmp_path))
    try:
        asyncio.run(checker.check_paper(link, 'url'))
    except Exception:  # the article itself cannot be read either
        pass
    assert [path for host, path in web_requests if host == 'api.crossref.org' and path.startswith('/works/')][:1] == asked
