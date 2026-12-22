"""An entry that is only a link, or whose text the parser could not read, is never confirmed unchecked.

Offline: every provider request ends in the fake below. No sleeps, no real source.
"""

import asyncio
import json
import re
from urllib.parse import unquote

import pytest
import requests

from backend import database
from backend import refchecker_wrapper as wrapper
from backend.database import Database
from backend.reference_result import citation_verification_input, project_verification_result
from backend.reference_status import is_source_unavailable
from backend.refchecker_wrapper import ProgressRefChecker
from refchecker.checkers import enhanced_hybrid_checker, webpage_checker
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core import bulk_pipeline
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils import arxiv_rate_limiter, provider_http
from refchecker.utils.reference_metadata import normalize_reference_fields
from refchecker.utils.verification_cache import build_verification_cache_key, cached_verification_matches

DOI = 'https://doi.org/10.5555/pebbles'
ARXIV = 'https://arxiv.org/abs/2001.01234'
TITLE = 'Lunar pebbles and their quiet orbits'
WORK = {'DOI': '10.5555/pebbles', 'title': [TITLE], 'author': [{'given': 'Ada', 'family': 'Quill'}],
        'issued': {'date-parts': [[2020]]}, 'published': {'date-parts': [[2020]]},
        'container-title': ['Journal of Synthetic Tests'], 'type': 'journal-article', 'URL': DOI}
BIBTEX = ('@misc{quill2020lunar, title={%s}, author={Ada Quill}, year={2020}, eprint={2001.01234}, '
          'archivePrefix={arXiv}, primaryClass={cs.DL}}' % TITLE)


def _response(status, body='', headers=None):
    response = requests.Response()
    response.status_code = status
    response._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    response.headers.update({'content-type': 'text/html' if isinstance(body, str) else 'application/json',
                             **(headers or {})})
    response.encoding = 'utf-8'
    return response


class _Web:
    """Answers every request; ''answers'' maps a URL part to a status or (status, body)."""

    def __init__(self):
        self.answers, self.sent = {}, []

    def request(self, url):
        url = unquote(url)
        self.sent.append(url)
        return self.answer(url)

    def page(self, url, **_kwargs):
        self.sent.append('PAGE ' + url)
        return self.answer(url)

    def answer(self, url):
        for part, answer in self.answers.items():
            if part in url:
                if isinstance(answer, Exception):
                    raise answer
                response = _response(*answer) if isinstance(answer, tuple) else _response(answer)
                response.url = url
                return response
        response = _response(404)
        response.url = url
        return response

    def count(self, part):
        return sum(part in url for url in self.sent)


@pytest.fixture
def web(monkeypatch, tmp_path):
    fake = _Web()
    monkeypatch.setattr(requests.sessions.Session, 'request',
                        lambda _session, method, url, **_kwargs: fake.request(url))
    monkeypatch.setattr(webpage_checker, 'get_public_url', fake.page)
    monkeypatch.setattr(arxiv_rate_limiter, '_arxiv_cache', arxiv_rate_limiter._ArxivCache())
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_wait_or_cancel', lambda self, delay: None)
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_cross_verify_secondary', lambda *_args: None)
    for module in (provider_http, enhanced_hybrid_checker, webpage_checker):
        if hasattr(module, 'time'):
            monkeypatch.setattr(module.time, 'sleep', lambda _seconds: None)
    monkeypatch.setattr(wrapper, 'RECHECK_MAX_ROUNDS', 0)
    provider_http.reset()
    library = Database(str(tmp_path / 'library.db'))
    asyncio.run(library.init_db())
    monkeypatch.setattr(database, 'db', library)
    yield fake
    provider_http.reset()


def _found(web):
    web.answers.update({'api.crossref.org/works/10.5555/pebbles': (200, {'message': WORK}),
                        'arxiv.org/bibtex/2001.01234': (200, BIBTEX)})


def _parse(entry):
    # The second entry only keeps the parser from giving up on a list it cannot read at all.
    entries = f'[1] {entry}\n[2] J. Miller, "Another study of nothing," Journal of Tests, 2019.\n'
    return ArxivReferenceChecker().parse_references(entries)[0]


def _scan(references):
    checker = ProgressRefChecker(use_llm=False)
    checker.enrich_enabled = False
    # The scan normalizes the parsed entries before it checks them.
    rows = [{**normalize_reference_fields(dict(reference)), 'ref_uid': f'u{number}'} for number, reference in enumerate(references)]
    results, *_counters = asyncio.run(checker._check_references_parallel(rows, len(rows)))
    return results


def _link(url, **fields):
    return {'title': url, 'authors': ['URL Reference'], 'url': url, 'raw_text': url, 'year': None, **fields}


def _unread(text, url):
    return _link(url, title=text, raw_text=f'[1] {text} {url}')


LINKS = pytest.mark.parametrize('url, source', [(DOI, 'CrossRef'), (ARXIV, 'ArXiv')], ids=['doi', 'arxiv'])


@LINKS
def test_a_link_to_an_existing_work_is_confirmed_by_its_record(web, url, source):
    _found(web)
    [row] = _scan([_parse(url)])
    assert (row['status'], row['errors'], row['warnings']) == ('verified', [], [])
    assert row['verified_title'] == TITLE and source.casefold() in row['matched_database'].casefold()
    assert (row['title'], row['authors']) == (url, []) or row['title'] == url
    assert web.count('/search') == 0 and web.count('PAGE') == 0
    assert len(web.sent) == (1 if url == DOI else 2), 'each source is asked once, and no version history'


@LINKS
def test_a_link_to_nothing_is_unverified(web, url, source):
    [row] = _scan([_parse(url)])
    assert row['status'] == 'unverified' and not is_source_unavailable(row)
    assert row['errors'][0]['verification_reason'] == 'no_match'
    assert web.sent and web.count('/search') == 0 and web.count('PAGE') == 0
    assert len(web.sent) == len(set(web.sent))
    # Only databases that can look up the identifier are named.
    assert not re.search('DNB|TIB|DBLP|Open Library|EconBiz', row['errors'][0]['error_details'])


def test_a_doi_registered_with_datacite_is_found(web):
    web.answers['api.datacite.org/dois/10.5555/pebbles'] = (200, {'data': {'attributes': {
        'doi': '10.5555/pebbles', 'titles': [{'title': TITLE}], 'creators': [{'name': 'Quill, Ada'}],
        'publicationYear': 2020, 'publisher': 'Synthetic Archive', 'url': DOI}}})
    [row] = _scan([_parse(DOI)])
    assert (row['status'], row['matched_database']) == ('verified', 'DataCite')


@LINKS
@pytest.mark.parametrize('failure', [503, (429, '', {'Retry-After': '30'}), requests.exceptions.ConnectionError('offline')],
                         ids=['503', '429', 'offline'])
def test_a_failing_source_leaves_the_link_unavailable(web, url, source, failure):
    web.answers.update({'api.crossref.org': failure, 'arxiv.org/': failure})
    [row] = _scan([_parse(url)])
    assert is_source_unavailable(row)
    assert ('crossref' if url == DOI else 'arxiv_citation') in row['errors'][0]['sources_failed']


def test_one_failing_registry_is_enough_to_leave_the_link_unavailable(web):
    web.answers['api.openalex.org'] = requests.exceptions.ConnectionError('offline')
    [row] = _scan([_parse(DOI)])
    assert is_source_unavailable(row) and row['errors'][0]['sources_failed'] == ['openalex']


@LINKS
def test_the_record_of_another_index_confirms_the_link_without_findings(web, url, source):
    # The cited entry has no title, year or venue; that is not reported as missing.
    web.answers['api.semanticscholar.org/graph/v1/paper/'] = (200, {
        'paperId': 'p1', 'title': TITLE, 'authors': [{'name': 'Ada Quill'}], 'year': 2020,
        'venue': 'Journal of Synthetic Tests', 'url': 'https://www.semanticscholar.org/paper/p1',
        'externalIds': {'DOI': '10.5555/pebbles', 'ArXiv': '2001.01234'}})
    [row] = _scan([_parse(url)])
    assert (row['status'], row['errors'], row['warnings']) == ('verified', [], [])
    assert row['matched_database'] == 'Semantic Scholar'


def test_the_scan_checks_an_unavailable_link_again(web, monkeypatch):
    monkeypatch.setattr(wrapper, 'RECHECK_MAX_ROUNDS', 1)
    pauses = []

    async def pause(seconds):
        pauses.append(seconds)
        provider_http.reset()
        web.answers.clear()
        _found(web)

    monkeypatch.setattr(wrapper, '_recheck_sleep', pause)
    web.answers['api.crossref.org'] = (429, '', {'Retry-After': '30'})
    [row] = _scan([_parse(DOI)])
    assert pauses and row['status'] == 'verified'


@pytest.mark.parametrize('text', [
    f'Quill A. {TITLE}. Journal of Synthetic Tests 12. 2020.',
    f'{TITLE}. Available at:',
    'Lunar peb-\nbles and their quiet orbits,',
    'Quill 2020.',
    'Quill et al., 2021.',
    '[Online]. Available:',
])
@LINKS
def test_unread_text_that_fits_the_record_is_confirmed(web, url, source, text):
    _found(web)
    [row] = _scan([_unread(text, url)])
    assert (row['status'], row['warnings'], row['errors']) == ('verified', [], [])


def test_markup_in_the_title_and_a_wrapped_link_are_no_contradiction(web):
    _found(web)
    web.answers['api.crossref.org/works/10.5555/pebbles'] = (200, {'message': {
        **WORK, 'title': ['<i>Lunar</i> pebbles and their quiet orbits']}})
    rows = _scan([_unread(f'{TITLE}. Verfügbar unter:', DOI),
                  _link(DOI, raw_text='[1] https://doi.org/10.5555/\npebbles')])
    assert (rows[0]['status'], rows[0]['warnings']) == ('verified', [])
    # The incomplete DOI is reported as before, but its second half is not read as a title.
    assert [warning['error_type'] for warning in rows[1]['warnings']] == ['citation_incomplete_identifier']


def test_checking_a_saved_row_again_gives_the_same_result(web):
    [saved] = _scan([_parse(DOI)])
    checker = ArxivReferenceChecker()
    assert saved['status'] == 'unverified'
    _found(web)
    findings, _url, data = checker.verify_reference_standard(None, citation_verification_input(saved))
    assert not findings and data['title'] == TITLE


def test_the_journal_of_the_record_explains_the_text_as_well(web):
    _found(web)
    [row] = _scan([_unread('Quill et al., Journal of Synthetic Tests, 2020.', DOI)])
    assert row['status'] == 'verified'


@pytest.mark.parametrize('text, finding', [
    ('Quill A. A different study of cooking pasta. 2020.', 'title'),
    ('Cooking pasta.', 'title'),
    (f'Stranger B. {TITLE}. 2020.', 'author'),
    (f'Quill A. {TITLE}. 2011.', 'year'),
])
@LINKS
def test_unread_text_that_contradicts_the_record_is_not_confirmed(web, url, source, text, finding):
    _found(web)
    [row] = _scan([_unread(text, url)])
    assert row['status'] == 'warning' and row['verified_title'] == TITLE
    assert [warning['error_type'] for warning in row['warnings']] == [finding]
    assert not row['corrected_reference']


def test_a_title_the_user_added_to_a_link_is_compared(web):
    _found(web)
    [row] = _scan([_link(DOI, title='Cooking pasta at home', authors=[], url_reference=True)])
    assert row['status'] == 'warning'


def test_an_entry_without_a_title_keeps_its_author_for_the_comparison(web):
    _found(web)
    entry = {'title': '', 'url': DOI, 'year': 2020, 'raw_text': '@misc{x, url={%s}}' % DOI}
    good, bad, unknown = _scan([{**entry, 'authors': [name]} for name in ('Ada Quill', 'Bob Stranger', 'Unknown Author')])
    assert (good['status'], bad['status'], unknown['status']) == ('verified', 'error', 'verified')


@pytest.mark.parametrize('url', ['https://www.nature.com/articles/none', 'https://openreview.net/forum?id=none',
                                 'https://example.org/none', 'https://example.org/data.zip', 'https://github.com/acme/none'])
def test_a_page_that_does_not_exist_is_unverified(web, url):
    [row] = _scan([_link(url)])
    assert row['status'] == 'unverified' and row['errors']


@pytest.mark.parametrize('url', ['https://www.nature.com/articles/pebbles', 'https://example.org/pebbles'])
def test_a_page_that_exists_is_confirmed_by_the_page(web, url):
    web.answers['/pebbles'] = (200, f'<html><head><title>{TITLE}</title></head><body><h1>{TITLE}</h1></body></html>')
    [row] = _scan([_link(url)])
    assert (row['status'], row['matched_database'], web.count('PAGE')) == ('verified', 'Web Page', 1)


@pytest.mark.parametrize('field', ['cited_url', 'url'])
@pytest.mark.parametrize('url', ['www.example.org/page', 'https://github.com/acme/none', 'ftp://example.org/a', DOI])
def test_no_path_returns_an_unchecked_entry_as_confirmed(web, url, field):
    checker = ArxivReferenceChecker()
    for reference in ({'title': '', 'authors': [], field: url}, {'title': 'Some words', 'authors': [], 'url_reference': True, field: url}):
        findings, _url, data = checker.verify_reference(None, reference)
        assert data or any(finding.get('error_type') == 'unverified' for finding in findings or [])


def test_the_command_line_and_bulk_report_the_missing_work(web, capsys):
    checker = ArxivReferenceChecker()
    references = [_parse(DOI)]
    for counter in ('unverified_refs', 'errors_found', 'warnings_found', 'info_found'):
        setattr(checker, f'total_{counter}', 0)
    paper_errors = []
    paper = checker._create_local_file_paper('synthetic.txt')
    checker._verify_references_sequential(paper, [dict(references[0])], paper_errors, {}, [0], False)
    assert checker.total_unverified_refs == 1 and 'Could not verify' in capsys.readouterr().out
    bulk_pipeline._verify_bibliography_silent(checker, paper, [dict(references[0])], False)
    assert checker.total_unverified_refs == 2


def _cached(reference, **changes):
    row = project_verification_result(dict(reference), None, [], reference['url'], index=1, enrich_enabled=False)
    return {**row, 'status': 'verified', 'errors': [], **changes}


@pytest.mark.parametrize('changes', [{}, {'status': 'warning', 'warnings': [{'warning_type': 'cache_inconsistency'}]}])
def test_an_unchecked_result_in_the_cache_is_not_reused(web, changes):
    reference = normalize_reference_fields(_parse(DOI))
    old = _cached(reference, **changes)
    asyncio.run(database.db.upsert_verified_reference(old))
    assert old['verification_cache_key'] == build_verification_cache_key(reference)
    assert not cached_verification_matches(reference, old)
    [row] = _scan([reference])
    assert row['status'] == 'unverified' and not row.get('from_cache')


def test_entries_with_the_same_link_but_different_text_do_not_share_a_result(web):
    _found(web)
    link, contradicting = _link(DOI), _link(DOI, raw_text=f'[9] Cooking pasta at home {DOI}')
    first = _scan([link, contradicting])
    again = _scan([link, contradicting])
    assert [row['status'] for row in first] == [row['status'] for row in again] == ['verified', 'warning']
    # The text of an entry with a title was compared field by field; its fingerprint is the one it always had.
    read = {'title': TITLE, 'authors': ['Ada Quill'], 'url': DOI, 'raw_text': 'one print'}
    assert build_verification_cache_key(read) == build_verification_cache_key({**read, 'raw_text': 'another print'})


def test_a_checked_link_is_reused_from_the_cache(web):
    _found(web)
    _scan([_parse(DOI)])
    web.sent.clear()
    [row] = _scan([_parse(DOI)])
    assert row['status'] == 'verified' and row['from_cache'] and web.sent == []
