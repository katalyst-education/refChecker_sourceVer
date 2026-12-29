"""A chapter cited with the DOI of its book is checked as the chapter, not as the book."""

from copy import deepcopy
from unittest.mock import Mock

import pytest
import requests

from backend.reference_result import project_verification_result
from refchecker.checkers.crossref import CrossRefReferenceChecker
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.checkers.openalex import OpenAlexReferenceChecker
from refchecker.core.refchecker import ArxivReferenceChecker

BOOK_DOI = '10.1000/978-3-000-00001-1'
HOST = 'Widget Studies: Methods and Practice'


def _names(*names):
    return [dict(zip(('given', 'family'), name.split())) for name in names]


def _work(doi, title, kind, *, authors=(), editors=(), container=None, year=2016, **extra):
    return {
        'DOI': doi, 'title': [title], 'type': kind, 'author': _names(*authors), 'editor': _names(*editors),
        'container-title': [container] if container else [], 'published': {'date-parts': [[year]]},
        'publisher': 'Example Press', 'URL': f'https://doi.org/{doi}', **extra,
    }


BOOK = _work(BOOK_DOI, 'Widget Studies', 'book', editors=['Erika Muster', 'Hans Beispiel'], ISBN=['9783000000011'])
CHAPTER = _work(BOOK_DOI + '_11', 'Economic Aspects of Modern Widgets', 'book-chapter',
                authors=['Anna Probe', 'Bernd Test'], container='Widget Studies', ISBN=['9783000000011'])
OPENALEX_BOOK = {
    'id': 'https://openalex.org/W1', 'doi': f'https://doi.org/{BOOK_DOI}', 'title': 'Widget Studies', 'type': 'book',
    'publication_year': 2016, 'authorships': [
        {'author': {'display_name': name}, 'raw_author_name': name} for name in ('Erika Muster', 'Hans Beispiel')],
}


def _reference(**changes):
    reference = {
        'title': 'Economic Aspects of Modern Widgets', 'authors': ['Anna Probe', 'Bernd Test'], 'year': 2016,
        'venue': HOST, 'doi': BOOK_DOI, 'url': f'http://dx.doi.org/{BOOK_DOI}',
        'cited_url': f'http://dx.doi.org/{BOOK_DOI}', 'type': 'non-arxiv',
    }
    reference.update(changes)
    reference['raw_text'] = (
        f"[1] {' ; '.join(reference['authors'])}: {reference['title']}. In: Muster, Erika (Hrsg.) ; "
        f"Beispiel, Hans (Hrsg.): {HOST}. Example Press, 2016. – DOI {reference['doi']}, Kapitel 11, S. 303–318")
    return reference


@pytest.fixture
def check(monkeypatch):
    """Verify through the path CLI, bulk and WebUI share; only the provider answers are replaced."""
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    monkeypatch.setattr('refchecker.utils.publication_years.reconcile_publication_year',
                        lambda _reference, data, findings: (data, findings))
    monkeypatch.setattr('refchecker.checkers.crossref.validate_doi_resolves', lambda _doi: True)

    def run(reference, works=(), found=(), openalex=None, search_error=None, force_all=False, text_search_only=False):
        hybrid = EnhancedHybridReferenceChecker()
        hybrid._cross_verify_secondary = Mock()
        hybrid._wait_or_cancel = Mock()
        crossref = hybrid.crossref = CrossRefReferenceChecker()
        by_doi = {work['DOI']: work for work in works}
        crossref._get_work_by_doi_uncached = lambda doi, **_kwargs: deepcopy(by_doi.get(doi))

        def search(*_args, **_kwargs):
            if search_error:
                raise search_error
            return deepcopy(list(found))
        crossref._search_works_uncached = (lambda *_args, **_kwargs: []) if text_search_only else search
        crossref._search_works_bibliographic_uncached = search
        if openalex:
            hybrid.openalex = OpenAlexReferenceChecker()
            hybrid.openalex._get_work_by_doi_uncached = lambda doi, **_kwargs: deepcopy(openalex.get(doi))
            hybrid.openalex._search_works_uncached = lambda *_args, **_kwargs: deepcopy(openalex.get('search', []))
        core = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
        core.non_arxiv_checker = hybrid
        core.verify_github_reference = core.verify_webpage_reference = lambda *_args, **_kwargs: None
        findings, url, data = core.verify_reference_standard(None, reference, force_all_databases=force_all)
        return project_verification_result(reference, data, findings, url, enrich_enabled=False)
    return run


def _kinds(result):
    return [item.get('error_type') for item in result['errors'] + result['warnings']]


@pytest.mark.parametrize('force_all', [False, True])
@pytest.mark.parametrize('openalex', [None, {BOOK_DOI: OPENALEX_BOOK}])
def test_chapter_is_compared_with_its_own_record(check, openalex, force_all):
    result = check(_reference(), [BOOK], [CHAPTER], openalex=openalex, force_all=force_all)

    assert (result['status'], _kinds(result)) == ('verified', [])
    assert result['verified_title'] == CHAPTER['title'][0]
    assert result['doi'] == BOOK_DOI  # the cited value stays as printed
    assert not result['corrected_reference']
    assert result['verified_doi'] == CHAPTER['DOI']  # retraction checks ask for the chapter
    notes = [info for info in result['infos'] if info['info_type'] == 'containing_book_doi']
    assert len(notes) == 1 and 'Widget Studies' in notes[0]['info_details']


def test_openalex_alone_recognizes_the_book(check):
    result = check(_reference(), [], [CHAPTER], openalex={BOOK_DOI: OPENALEX_BOOK})
    assert (result['status'], result['verified_title']) == ('verified', CHAPTER['title'][0])


def test_wrong_chapter_authors_are_still_reported(check):
    result = check(_reference(authors=['Anna Probe', 'Clara Falsch']), [BOOK], [CHAPTER])
    assert [error['error_type'] for error in result['errors']] == ['author']
    assert 'Bernd Test' in result['errors'][0]['error_details']
    assert 'Muster' not in result['errors'][0]['error_details']


@pytest.mark.parametrize('text_search_only', [False, True])
@pytest.mark.parametrize('title', ['Introduction', CHAPTER['title'][0]])
def test_entirely_wrong_chapter_authors_are_reported(check, title, text_search_only):
    """Title and book identify the chapter, so its authors need not agree to find it."""
    chapter = _work(BOOK_DOI + '_1', title, 'book-chapter', authors=['Anna Probe'], container='Widget Studies')
    result = check(_reference(title=title, authors=['Clara Falsch']), [BOOK], [chapter], text_search_only=text_search_only)
    assert [error['error_type'] for error in result['errors']] == ['author']


@pytest.mark.parametrize('openalex', [None, {BOOK_DOI: OPENALEX_BOOK}])
def test_only_the_book_found_says_nothing_about_the_authors(check, openalex):
    result = check(_reference(), [BOOK], [], openalex=openalex)

    assert (result['status'], _kinds(result)) == ('unverified', ['unverified'])
    assert result['errors'][0]['verification_reason'] == 'containing_book_only'
    assert 'Widget Studies' in result['errors'][0]['error_details']
    assert result['agreed_fields'] == [] and not result.get('verified_authors')


def test_generic_chapter_title_is_not_matched_in_another_book(check):
    others = [_work('10.1000/978-3-000-00002-8_1', 'Introduction', 'book-chapter', authors=authors, container='Gadget Theory')
              for authors in ([], ['Anna Probe'])]
    result = check(_reference(title='Introduction'), [BOOK], others)
    assert result['status'] == 'unverified'
    assert result['errors'][0]['verification_reason'] == 'containing_book_only'

    own = _work(BOOK_DOI + '_1', 'Introduction', 'book-chapter', authors=['Anna Probe', 'Bernd Test'],
                container='Widget Studies')
    result = check(_reference(title='Introduction'), [BOOK], [*others, own])
    assert (result['status'], result['verified_url']) == ('verified', own['URL'])


def test_provider_outage_is_not_reported_as_a_missing_chapter(check):
    result = check(_reference(), [BOOK], search_error=requests.exceptions.ConnectionError('down'))
    assert result['status'] == 'unverified'
    assert result['errors'][0]['verification_reason'] == 'provider_failure'
    assert result['errors'][0]['sources_failed'] == ['crossref']


def test_chapter_title_may_resemble_the_book_title(check):
    chapter = _work(BOOK_DOI + '_2', 'Widget Studies: A New Paradigm for Schools?', 'book-chapter',
                    authors=['Anna Probe'], container='Widget Studies')
    result = check(_reference(title=chapter['title'][0], authors=['Anna Probe']), [BOOK], [chapter])
    assert (result['status'], result['verified_url']) == ('verified', chapter['URL'])


@pytest.mark.parametrize('subtitle', ['', ': Methods and Practice', ', Volume 2', '. Second Edition'])
@pytest.mark.parametrize('venue', ['Example Press', 'Foundations of Applied Widget Studies',
                                   'Foundations of Applied Widget Studies: Methods and Practice'])
def test_wrong_authors_of_a_whole_book_are_still_reported(check, subtitle, venue):
    title = 'Foundations of Applied Widget Studies'
    book = _work(BOOK_DOI, title, 'book', authors=['Erika Muster', 'Hans Beispiel'])
    result = check(_reference(title=title + subtitle, venue=venue, authors=['Clara Falsch', 'Hans Beispiel']), [book])
    assert 'author' in _kinds(result)
    assert 'Erika Muster' in str(result['errors'] + result['warnings'])


def test_paper_cited_with_the_doi_of_its_proceedings(check):
    volume = _work('10.1000/3000001', 'Proceedings of the 2017 Conference on Widget Systems', 'proceedings', year=2017)
    paper = _work('10.1000/3000001.3000042', 'Economic Aspects of Modern Widgets', 'proceedings-article', year=2017,
                  authors=['Anna Probe', 'Bernd Test'], container=volume['title'][0])
    reference = _reference(doi=volume['DOI'], url=None, cited_url=None, year=2017, venue=volume['title'][0])
    result = check(reference, [volume], [paper])
    assert (result['status'], result['verified_url']) == ('verified', paper['URL'])


@pytest.mark.parametrize('record', [
    _work(BOOK_DOI, 'A Different Study of Gadget Economics', 'journal-article', authors=['Dora Irrtum'],
          container='Journal of Gadgets'),
    _work(BOOK_DOI, 'Gadget Theory', 'book', authors=['Dora Irrtum']),
])
def test_doi_of_an_unrelated_work_stays_a_finding(check, record):
    """Neither another article nor another book is the cited container."""
    venue = 'Gadget Theory Quarterly' if record['type'] == 'book' else 'Journal of Widgets'
    result = check(_reference(venue=venue), [record], [CHAPTER])
    assert not [info for info in result['infos'] if info['info_type'] == 'containing_book_doi']
    assert result['status'] == 'error' and 'author' in _kinds(result)


def _openalex_chapter(authors, source, doi='10.1000/unrelated'):
    return {
        'id': 'https://openalex.org/W2', 'doi': f'https://doi.org/{doi}', 'title': CHAPTER['title'][0],
        'type': 'book-chapter', 'publication_year': 2016,
        'authorships': [{'author': {'display_name': name}} for name in authors],
        'primary_location': {'source': source},
    }


@pytest.mark.parametrize('authors', [['Dora Irrtum'], ['Anna Probe', 'Bernd Test']])
def test_chapter_of_another_book_is_no_evidence_in_any_database(check, authors):
    chapter = _openalex_chapter(authors, {'display_name': 'Gadget Theory', 'type': 'conference'})
    result = check(_reference(), [BOOK], openalex={'search': [chapter]})
    assert (result['status'], _kinds(result)) == ('unverified', ['unverified'])


@pytest.mark.parametrize('authors, status', [(['Dora Irrtum'], 'unverified'), (['Anna Probe', 'Bernd Test'], 'warning')])
def test_record_that_names_no_book_needs_a_shared_author(check, authors, status):
    """OpenAlex often names only the platform of a chapter ("Example Press eBooks")."""
    chapter = _openalex_chapter(authors, {'display_name': 'Example Press eBooks', 'type': 'ebook platform'})
    result = check(_reference(), [BOOK], openalex={'search': [chapter]})
    assert result['status'] == status
    assert _kinds(result) == (['unverified'] if status == 'unverified' else ['host_book_title'])  # the book stays open


@pytest.mark.parametrize('force_all', [False, True])
def test_two_dois_of_the_same_book(check, force_all):
    second = '10.1000/b98765'
    reference = _reference(url=f'https://doi.org/{second}', cited_url=f'https://doi.org/{second}')
    result = check(reference, [BOOK, {**BOOK, 'DOI': second}], [CHAPTER], force_all=force_all)
    assert (result['status'], result['verified_url']) == ('verified', CHAPTER['URL'])


def test_book_doi_that_only_a_database_gives_is_not_treated_as_cited(check):
    """OpenAlex can hold the chapter under the DOI of its book; the citation gave no DOI."""
    chapter = _openalex_chapter(['Anna Probe', 'Bernd Test'], None, doi=BOOK_DOI)
    reference = _reference(doi=None, url=None, cited_url=None)
    reference['raw_text'] = reference['raw_text'].split(' – DOI')[0]  # else Crossref is asked first, without a hint
    result = check(reference, [BOOK], [CHAPTER], openalex={'search': [chapter]})
    assert result['verified_title'] == CHAPTER['title'][0]
    assert not result['infos'] or 'containing_book_doi' not in {info['info_type'] for info in result['infos']}
