"""A DOI is looked up under its own address, whatever characters it contains."""
from urllib.parse import unquote, urlsplit

import pytest
import requests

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
