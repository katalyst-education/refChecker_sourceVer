"""A finding says so when an older arXiv version could have cleared it but arXiv did not answer."""
import asyncio
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import requests

from backend.reference_result import project_verification_result
from backend.refchecker_wrapper import ProgressRefChecker
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.checkers.semantic_scholar import NonArxivReferenceChecker
from refchecker.core import bulk_pipeline
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils import arxiv_rate_limiter as limiter
from refchecker.utils.verification_cache import cached_verification_matches

ARXIV_ID = '2301.00001'
NOTE = 'older arXiv versions could not be checked'
TITLE, FIRST_TITLE = 'A Study of Things in Depth', 'A Study of Curious Objects in Depth'
OTHER_TITLE = 'Early Notes on Curious Objects'
AUTHORS = ['Ada Lovelace', 'Grace Hopper', 'Mary Shaw']
FIRST_AUTHORS = ['Ada Lovelace', 'Grace Hopper', 'Alan Turing']
UNANSWERED = [429, 503, requests.exceptions.Timeout('slow')]


class FakeResponse:
    headers = {}

    def __init__(self, status, text=''):
        self.status_code = status
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(str(self.status_code), response=self)


def version_page(title, authors, year, history=''):
    return ''.join([f'<meta name="citation_title" content="{title}"/>',
                    *(f'<meta name="citation_author" content="{name}"/>' for name in authors),
                    f'<meta name="citation_date" content="{year}/01/03"/>', history])


def overview(arxiv_id=ARXIV_ID):
    return f'https://arxiv.org/abs/{arxiv_id}'


def bibtex(arxiv_id=ARXIV_ID):
    return f'https://arxiv.org/bibtex/{arxiv_id}'


def paper_pages(arxiv_id, *versions):
    """The pages of a paper; each version is (title, authors, year), the last one the latest."""
    title, authors, year = versions[-1]
    history = '<div class="submission-history">' + '<br>'.join(
        f'[v{number}] Tue, 3 Jan {version[2]} 10:00:00 UTC (5 KB)' for number, version in enumerate(versions, 1)
    ) + '</div>'
    return {
        bibtex(arxiv_id): '@misc{x, title={%s}, author={%s}, year={%s}, eprint={%s}}' % (
            title, ' and '.join(authors), year, arxiv_id),
        overview(arxiv_id): version_page(title, authors, year, history),
        **{f'{overview(arxiv_id)}v{number}': version_page(*version) for number, version in enumerate(versions, 1)},
    }


@pytest.fixture
def arxiv(monkeypatch):
    """arXiv with two versions; ``arxiv[url] = status or exception`` replaces a page."""
    pages = paper_pages(ARXIV_ID, (FIRST_TITLE, FIRST_AUTHORS, 2021), (TITLE, AUTHORS, 2023))

    def get(url, **kwargs):
        page = pages[url]
        if isinstance(page, Exception):
            raise page
        return FakeResponse(200, page) if isinstance(page, str) else FakeResponse(page)

    monkeypatch.setattr(limiter, '_arxiv_cache', limiter._ArxivCache())
    monkeypatch.setattr(limiter.requests, 'get', get)
    return pages


@pytest.fixture
def checker():
    hybrid = EnhancedHybridReferenceChecker(
        enable_openalex=False, enable_crossref=False, enable_open_library=False, enable_econbiz=False,
        enable_dnb=False, enable_zdb=False, enable_tib=False, enable_google_books=False,
        enable_acl_anthology=False, enable_paperclip=False, enable_springer_nature=False)
    hybrid.semantic_scholar = None
    shared = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    shared.non_arxiv_checker = hybrid
    return shared


def cite(**fields):
    return {'title': TITLE, 'authors': list(AUTHORS), 'year': 2023, 'url': overview(), **fields}


def verify(checker, reference):
    findings, _, data = checker.verify_reference_standard(None, dict(reference))
    return data, findings or []


def severities(findings):
    return [(key, finding[key]) for finding in findings
            for key in ('error_type', 'warning_type', 'info_type') if key in finding]


def details(finding):
    return finding.get('error_details') or finding.get('warning_details') or finding.get('info_details')


def without_note(findings):
    text = f' ({NOTE})', f' Note: {NOTE}.'
    return [{key: value.replace(text[0], '').replace(text[1], '') if isinstance(value, str) else value
             for key, value in finding.items()} for finding in findings]


WRONG = {
    'year': dict(year=2019),
    'author': dict(authors=['Ada Lovelace', 'Grace Hopper', 'Karl Popper']),
    'title': dict(title='A Study of Strange Things in Depth and Detail'),
}


# ── The note ──

@pytest.mark.parametrize('answer', UNANSWERED, ids=str)
@pytest.mark.parametrize('field', WRONG)
def test_finding_keeps_type_and_severity_and_names_the_unchecked_versions(arxiv, checker, field, answer):
    data, answered = verify(checker, cite(**WRONG[field]))
    assert [kind for _, kind in severities(answered)] == [field]
    assert NOTE not in str((data, answered))

    limiter._arxiv_cache.__init__()
    arxiv[overview()] = answer
    outage_data, findings = verify(checker, cite(**WRONG[field]))
    assert [details(finding).count(NOTE) for finding in findings] == [1]
    assert without_note(findings) == answered, 'only the text differs'
    assert NOTE not in str(outage_data) and set(outage_data) == set(data), 'nothing internal is left behind'


@pytest.mark.parametrize('field', WRONG)
def test_missing_page_is_an_answer(arxiv, checker, field):
    arxiv[overview()] = 404
    _, findings = verify(checker, cite(**WRONG[field]))
    assert [kind for _, kind in severities(findings)] == [field]
    assert NOTE not in str(findings)


def test_text_of_the_note(arxiv, checker):
    arxiv[overview()] = 503
    _, (year,) = verify(checker, cite(year=2019))
    assert details(year) == f'Year mismatch ({NOTE}):\n       cited:  2019\n       actual: 2023'
    _, (author,) = verify(checker, cite(**WRONG['author']))
    assert details(author).endswith(f'Unmatched cited names: Karl Popper. Note: {NOTE}.')


def test_correct_citation_of_the_first_version(arxiv, checker):
    reference = cite(title=FIRST_TITLE, authors=FIRST_AUTHORS, year=2021)
    _, findings = verify(checker, reference)
    assert severities(findings) == [('warning_type', 'title (v1 vs v2 update)'),
                                    ('warning_type', 'author (v1 vs v2 update)')]

    limiter._arxiv_cache.__init__()
    arxiv[overview() + 'v1'] = 503
    _, findings = verify(checker, reference)
    assert [kind for _, kind in severities(findings)] == ['title', 'author']
    assert all(NOTE in details(finding) for finding in findings)

    del arxiv[overview() + 'v1']
    limiter._arxiv_cache.__init__()
    arxiv[overview()] = 429
    _, findings = verify(checker, reference)
    assert sorted(kind for _, kind in severities(findings)) == ['author', 'title', 'year']
    assert all(NOTE in details(finding) for finding in findings)


def test_first_version_with_an_entirely_different_title(arxiv, checker):
    arxiv.update(paper_pages(ARXIV_ID, (OTHER_TITLE, AUTHORS, 2021), (TITLE, AUTHORS, 2023)))
    arxiv[overview()] = 503
    _, findings = verify(checker, cite(title=OTHER_TITLE))
    noted = [finding for finding in findings if NOTE in details(finding)]
    assert severities(noted) == [('error_type', 'url')]


# ── Only when an older version could have cleared the finding ──

def test_submission_history_settles_the_year_without_the_version_pages(arxiv, checker):
    arxiv[overview() + 'v1'] = 503
    _, findings = verify(checker, cite(year=2019))
    assert [kind for _, kind in severities(findings)] == ['year']
    assert NOTE not in str(findings)


def test_missing_year_is_not_explained_by_a_version(arxiv, checker):
    arxiv[overview()] = 503
    _, findings = verify(checker, cite(year=None))
    assert [kind for _, kind in severities(findings)] == ['year']
    assert NOTE not in str(findings)


@pytest.mark.parametrize('first, noted', [
    (('Unrelated Title', ['Jon Jonsson'], 2020), True), ((FIRST_TITLE, FIRST_AUTHORS, 2020), False)])
def test_partly_answered_versions(arxiv, checker, first, noted):
    arxiv.update(paper_pages(ARXIV_ID, first, ('Second Title', AUTHORS, 2021), (TITLE, AUTHORS, 2023)))
    arxiv[overview() + 'v2'] = 503
    _, findings = verify(checker, cite(title=FIRST_TITLE, authors=FIRST_AUTHORS))
    assert [NOTE in details(finding) for finding in findings] == [noted, noted]
    if not noted:
        assert all(kind.endswith('(v1 vs v3 update)') for _, kind in severities(findings))


def test_no_request_is_added(arxiv, checker, monkeypatch):
    asked = []
    get = limiter.requests.get
    monkeypatch.setattr(limiter.requests, 'get', lambda url, **kwargs: (asked.append(url), get(url, **kwargs))[1])
    arxiv[overview()] = 503
    verify(checker, cite(title=FIRST_TITLE))
    assert asked == [bibtex(), overview()]


# ── Findings of other databases ──

class Database:
    def verify_reference(self, reference):
        data = {'title': TITLE, 'authors': [{'name': name} for name in AUTHORS], 'year': 2023,
                'externalIds': {'ArXiv': ARXIV_ID}}
        finding = {'warning_type': 'year',
                   'warning_details': 'Year mismatch:\n       cited:  2019\n       actual: 2023'}
        return data, [finding], 'https://example.org/work'


@pytest.mark.parametrize('source, url', [('crossref', None), ('local_dblp', overview())])
@pytest.mark.parametrize('answer, noted', [*((answer, True) for answer in UNANSWERED), (404, False)], ids=str)
def test_other_database_answers_while_arxiv_is_down(arxiv, checker, source, url, answer, noted):
    local = [(source, source, Database())] if source.startswith('local') else []
    checker.non_arxiv_checker.crossref = None if local else Database()
    for page in arxiv:
        arxiv[page] = answer
    with patch.object(checker.non_arxiv_checker, '_iter_local_db_checkers', return_value=local):
        data, findings = verify(checker, cite(year=2019, url=url))
    assert data['_matched_checker'] == source
    assert [kind for _, kind in severities(findings)] == ['year']
    assert (NOTE in details(findings[0])) is noted


@pytest.mark.parametrize('down, noted', [('v1', True), ('v2', True), (None, False)])
def test_semantic_scholar_compares_versions_itself(arxiv, checker, down, noted):
    """The BibTeX page is not needed once Semantic Scholar supplied the latest version."""
    semantic_scholar = NonArxivReferenceChecker()
    paper = {'title': TITLE, 'authors': [{'name': name} for name in AUTHORS], 'year': 2023,
             'externalIds': {'ArXiv': ARXIV_ID}}
    checker.non_arxiv_checker.semantic_scholar = semantic_scholar
    arxiv[bibtex()] = 503
    if down:
        arxiv[overview() + down] = 503
    with patch.object(semantic_scholar, 'get_paper_by_arxiv_id', return_value=paper), \
            patch.object(semantic_scholar, '_enrich_matched_paper', side_effect=lambda record: record):
        data, findings = verify(checker, cite(**WRONG['author']))
    assert data['_matched_checker'] == 'semantic_scholar'
    assert [kind for _, kind in severities(findings)] == ['author']
    assert (NOTE in details(findings[0])) is noted


def test_publication_record_is_not_explained_by_a_preprint_version(arxiv, checker, monkeypatch):
    """For a cited publication DOI Crossref decides; arXiv versions never replace its findings."""
    doi = '10.1016/j.example.2023.01.001'

    class Publication(Database):
        def verify_reference(self, reference):
            data, findings, url = super().verify_reference(reference)
            return {**data, 'doi': doi, 'externalIds': {'DOI': doi}}, findings, url

    class AsksForVersions(Publication):
        def verify_reference(self, reference):
            limiter.arxiv_cached_get(overview())
            return super().verify_reference(reference)

    monkeypatch.setattr('refchecker.utils.publication_years.reconcile_publication_year',
                        lambda reference, data, findings: (data, findings))
    checker.non_arxiv_checker.datacite = None
    checker.non_arxiv_checker.crossref = Publication()
    checker.non_arxiv_checker.semantic_scholar = AsksForVersions()
    arxiv[overview()] = 503
    data, findings = verify(checker, cite(year=2019, doi=doi))
    assert data['_matched_checker'] == 'crossref'
    assert 'year' in [kind for _, kind in severities(findings)]
    assert NOTE not in str(findings)


# ── Checks running at the same time ──

def test_parallel_checks_do_not_share_an_outage(arxiv, checker):
    other = '2302.00002'
    arxiv.update(paper_pages(other, (FIRST_TITLE, FIRST_AUTHORS, 2021), (TITLE, AUTHORS, 2023)))
    arxiv[overview()] = 503
    together = threading.Barrier(2, timeout=5)
    get = limiter.requests.get

    def meet(url, **kwargs):
        if '/abs/' in url and not re.search(r'v\d+$', url):
            together.wait()  # both checks ask for their versions at the same moment
        return get(url, **kwargs)

    with patch.object(limiter.requests, 'get', meet), ThreadPoolExecutor(2) as pool:
        down, up = pool.map(lambda url: verify(checker, cite(url=url, **WRONG['author'])),
                            [overview(), overview(other)])
    assert [NOTE in details(finding) for finding in down[1]] == [True]
    assert [NOTE in details(finding) for finding in up[1]] == [False]
    assert severities(down[1]) == severities(up[1])


# ── Result caches ──

def projected(checker, reference):
    findings, url, data = checker.verify_reference_standard(None, dict(reference))
    return project_verification_result(dict(reference), data, findings, url, index=1)


@pytest.mark.parametrize('field', WRONG)
@pytest.mark.parametrize('answer, reused', [(None, True), (404, True), (503, False)])
def test_web_result_is_asked_again_only_after_an_outage(arxiv, checker, field, answer, reused):
    if answer:
        arxiv[overview()] = answer
    reference = cite(**WRONG[field])
    result = projected(checker, reference)
    assert result['errors'] or result['warnings']
    assert cached_verification_matches(reference, result) is reused


@pytest.mark.parametrize('path', ['_check_reference', '_check_single_reference_with_limit'])
@pytest.mark.parametrize('answer, reused', [(None, True), (503, False)])
def test_web_scan_checks_a_reference_again_after_an_outage(arxiv, checker, path, answer, reused):
    reference = cite(year=2019)
    if answer:
        arxiv[overview()] = answer
    stored = projected(checker, reference)
    fresh = {'status': 'verified', 'errors': [], 'warnings': [], 'index': 1}
    wrapper = ProgressRefChecker.__new__(ProgressRefChecker)
    wrapper.checker = checker.non_arxiv_checker
    wrapper.check_id = wrapper.cancel_event = wrapper.progress_callback = None
    wrapper._check_reference_sync = lambda *args: dict(fresh)
    wrapper._format_verification_result = lambda *args: dict(fresh)
    wrapper._add_citation_comparisons = AsyncMock(side_effect=lambda reference, result: result)
    lookup = SimpleNamespace(lookup_verified_reference=AsyncMock(return_value={'result': stored}),
                             find_verified_by_fuzzy=AsyncMock(return_value=None))
    arguments = (reference, 0) if path == '_check_reference' else (reference, 0, 1, None)

    async def inline(check, *args):
        return check(*args) or (None, [], None)

    with patch('backend.database.db', lookup), patch('backend.refchecker_wrapper._run_reference_check', inline):
        result = asyncio.run(getattr(wrapper, path)(*arguments))
    assert bool(result.get('from_cache')) is reused


@pytest.mark.parametrize('answer, checks', [(None, 1), (503, 2)])
def test_bulk_run_checks_a_reference_again_after_an_outage(arxiv, checker, answer, checks):
    if answer:
        arxiv[overview()] = answer
    asked = []

    def verify_reference(paper, reference):
        asked.append(reference['title'])
        return checker.verify_reference_standard(paper, reference)

    runner = SimpleNamespace(verify_reference=verify_reference, enable_parallel=False)
    cache = bulk_pipeline.BulkVerificationCache()
    with patch.object(bulk_pipeline, '_record_reference_result_silent'), \
            patch.object(bulk_pipeline, 'check_retractions', create=True, return_value=[]):
        for _ in range(2):
            bulk_pipeline._verify_bibliography_silent(runner, None, [cite(year=2019)], False, cache)
    assert len(asked) == checks
