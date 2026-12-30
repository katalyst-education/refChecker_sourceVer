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


@pytest.mark.parametrize('source', ['Gadget Theory', 'Example Press eBooks'])
@pytest.mark.parametrize('authors, status', [(['Dora Irrtum'], 'unverified'), (['Anna Probe', 'Bernd Test'], 'warning')])
def test_part_without_proof_needs_a_shared_author_and_keeps_the_doi_finding(check, source, authors, status):
    """OpenAlex often names only the platform of a chapter ("Example Press eBooks")."""
    result = check(_reference(), [BOOK], openalex={'search': [_openalex_chapter(authors, {'display_name': source})]})
    assert result['status'] == status
    assert ('doi' if status == 'warning' else 'unverified') in _kinds(result) and 'author' not in _kinds(result)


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


def _volume(year):
    return f'Proceedings of the {year} Conference on Human Factors in Widget Systems'


HANDBOOK = 'Handbook of Applied Widget Research'
OTHER_DOI, OTHER_ISBN = '10.1000/978-3-000-00002-8', '9783000000028'


@pytest.mark.parametrize('cited, other', [
    (_volume(2017), _volume(2016)),
    (HANDBOOK + ', Volume 1', HANDBOOK + ', Volume 2'),
    (HANDBOOK + ', Volume I', HANDBOOK + ', Volume II'),
    (HANDBOOK + ', Part A', HANDBOOK + ', Part B'),
    (HANDBOOK + '. First Edition', HANDBOOK + '. Second Edition'),
    (HANDBOOK, HANDBOOK),
])
@pytest.mark.parametrize('with_isbn', [True, False])
def test_doi_of_another_volume_edition_or_namesake_is_never_verified(check, cited, other, with_isbn):
    """The part and its authors are right, but the cited DOI names a different book."""
    isbns = (['9783000000011'], [OTHER_ISBN]) if with_isbn else ([], [])
    book = _work(BOOK_DOI, cited, 'edited-book', editors=['Erika Muster'], ISBN=isbns[0])
    part = _work(OTHER_DOI + '_4', CHAPTER['title'][0], 'book-chapter', authors=['Anna Probe', 'Bernd Test'],
                 container=other, ISBN=isbns[1])
    result = check(_reference(venue=other), [book], [part])
    assert (result['status'], result['verified_url']) == ('warning', part['URL'])
    assert 'doi' in _kinds(result) and 'author' not in _kinds(result)
    assert 'Muster' not in str(result['warnings'])
    assert result['corrected_reference']['doi'] == part['DOI'].lower()
    assert 'containing_book_doi' not in [info['info_type'] for info in result['infos']]


@pytest.mark.parametrize('changes', [
    {'container-title': [HANDBOOK, 'Widget Studies'], 'ISBN': [OTHER_ISBN]},
    {'container-title': ['Widget Studies'], 'ISBN': [OTHER_ISBN]},
    {'container-title': ['Widget Studies'], 'type': 'book'},
    {'container-title': ['Widget Studies'], 'type': 'journal-article'},
    {'container-title': [HANDBOOK], 'DOI': BOOK_DOI + '-revision'},
])
@pytest.mark.parametrize('author', ['Anna Probe', 'Dora Irrtum'])
def test_generic_title_without_firm_evidence_counts_as_not_found(check, changes, author):
    other = {**_work(OTHER_DOI + '_1', 'Introduction', 'book-chapter', authors=[author]), **changes}
    result = check(_reference(title='Introduction', authors=['Anna Probe']), [BOOK], [other])
    assert (result['status'], _kinds(result)) == ('unverified', ['unverified'])
    assert result['errors'][0]['verification_reason'] == 'containing_book_only'


@pytest.mark.parametrize('suffix', ['_11', '_12-1', '.3025912', '.00042', '.ch004', '.ch-4', '-011', '-3'])
def test_part_doi_built_on_the_book_doi_is_firm_evidence(check, suffix):
    chapter = _work(BOOK_DOI + suffix, 'Introduction', 'book-chapter', authors=['Anna Probe'], container='Other Name')
    result = check(_reference(title='Introduction', authors=['Anna Probe']),
                   [{**BOOK, 'ISBN': []}], [chapter])
    assert result['verified_url'] == chapter['URL']
    assert 'doi' not in _kinds(result)


def test_shared_isbn_of_a_set_does_not_hide_another_volume(check):
    book = _work(BOOK_DOI, HANDBOOK + ', Volume 1', 'edited-book', ISBN=['9783000000011', '9783000000035'])
    part = _work(OTHER_DOI + '_4', CHAPTER['title'][0], 'book-chapter', authors=['Anna Probe', 'Bernd Test'],
                 container=HANDBOOK + ', Volume 2', ISBN=[OTHER_ISBN, '9783000000035'])
    result = check(_reference(venue=HANDBOOK + ', Volume 1'), [book], [part])
    assert result['status'] == 'warning' and 'doi' in _kinds(result)


def test_each_cited_book_doi_needs_its_own_evidence(check):
    """doi names the right book, the link a different one of the same title."""
    second = '10.1000/b98765'
    reference = _reference(url=f'https://doi.org/{second}', cited_url=f'https://doi.org/{second}')
    result = check(reference, [BOOK, {**BOOK, 'DOI': second, 'ISBN': [OTHER_ISBN]}], [CHAPTER])
    assert result['status'] == 'warning' and 'doi' in _kinds(result)
    assert second in str(result['warnings']) and 'containing_book_doi' in str(result['infos'])


@pytest.mark.parametrize('title, venue, book', [
    ('Widget Conference', 'Proceedings of the Widget Conference',
     _work(BOOK_DOI, 'Proceedings of the Widget Conference', 'proceedings', authors=['Erika Muster'])),
    ('Methods and Practice', 'Widget Studies',
     _work(BOOK_DOI, 'Widget Studies', 'book', authors=['Erika Muster'], subtitle=['Methods and Practice'])),
    ('Methods and Practice', 'Widget Studies', _work(BOOK_DOI, HOST, 'book', authors=['Erika Muster'])),
    ('Methods and Practice', HOST, _work(BOOK_DOI, 'Widget Studies', 'book', authors=['Erika Muster'])),
])
def test_a_whole_volume_is_not_a_part_of_itself(check, title, venue, book):
    result = check(_reference(title=title, venue=venue, authors=['Erika Muster']), [book])
    assert 'containing_book_only' not in str(result['errors'])
    assert result['status'] != 'unverified'


@pytest.mark.parametrize('cited, named', [
    (HANDBOOK + ', Volume 2', HANDBOOK + ', Volume 1'),
    (HANDBOOK + '. Second Edition', HANDBOOK + '. First Edition'),
    (_volume(2016), _volume(2017)),
])
@pytest.mark.parametrize('title', ['Introduction', CHAPTER['title'][0]])
def test_part_of_the_named_book_does_not_confirm_another_cited_volume(check, cited, named, title):
    """The DOI and the part agree with each other, but the citation prints another volume."""
    book = _work(BOOK_DOI, named, 'edited-book', ISBN=['9783000000011'])
    part = _work(BOOK_DOI + '_1', title, 'book-chapter', authors=['Anna Probe'], container=named, ISBN=['9783000000011'])
    result = check(_reference(title=title, venue=cited, authors=['Anna Probe']), [book], [part])
    assert result['status'] == 'unverified' if title == 'Introduction' else 'doi' in _kinds(result)
    assert result['status'] != 'verified'


@pytest.mark.parametrize('cited, confirmed', [
    ('Widget Studies, Part II', True), ('Widget Studies, Teil 2', True), ('Widget Studies: Methods and Practice, Part II', True),
    ('Widget Studies, Part I', False), ('Widget Studies, Teil 1', False)])
def test_volume_whose_part_is_in_the_registered_subtitle(check, cited, confirmed):
    """As Crossref registers "Computer Vision – ECCV 2014" with "... Proceedings, Part II"."""
    book = {**BOOK, 'subtitle': ['Fifth Meeting, Exampletown, Proceedings, Part II']}
    result = check(_reference(venue=cited), [book], [CHAPTER])
    assert ('doi' not in _kinds(result)) is confirmed
    assert 'author' not in _kinds(result)


@pytest.mark.parametrize('title', [
    'Widget Studies, Part II: Measurement Techniques', 'Widget Studies, Teil 2: Messverfahren', 'Widget Studies, Part II. Measurement'])
@pytest.mark.parametrize('venue', ['Widget Studies', HOST])
@pytest.mark.parametrize('kind', ['non-arxiv', 'incollection'])
def test_part_number_in_a_chapter_title_does_not_name_the_volume(check, title, venue, kind):
    """Only the title of the book may lose its part number, the chapter is still looked up."""
    result = check(_reference(title=title, venue=venue, type=kind), [BOOK], [{**CHAPTER, 'title': [title]}])
    assert result['status'] == 'verified', result
    assert 'author' not in _kinds(result)


@pytest.mark.parametrize('proof', [{'DOI': BOOK_DOI + '_1', 'ISBN': []}, {'DOI': '10.1000/separate-chapter', 'ISBN': BOOK['ISBN']}])
@pytest.mark.parametrize('kind', ['edited-book', 'proceedings'])
@pytest.mark.parametrize('container, confirmed', [
    ('Widget Studies, Part II', True), ('Widget Studies', True), ('Widget Studies, Part III', False), ('Widget Studies, Teil 3', False),
    ('Widget Studies: Part III', False)])
def test_chapter_registered_in_another_part_is_not_in_the_cited_one(check, container, confirmed, kind, proof):
    book = {**BOOK, 'type': kind, 'subtitle': ['Fifth Meeting, Exampletown, Part II']}
    result = check(_reference(venue='Widget Studies, Part II'), [book], [{**CHAPTER, **proof, 'container-title': [container]}])
    assert ('doi' not in _kinds(result)) is confirmed
    assert confirmed or result['status'] != 'verified'


@pytest.mark.parametrize('force_all', [False, True])
@pytest.mark.parametrize('cited, registered', [
    ('inproceedings', 'book-chapter'), ('incollection', 'proceedings-article'), ('article', 'book-chapter')])
def test_part_of_the_cited_book_is_not_rejected_for_its_type(check, cited, registered, force_all):
    """Crossref registers LNCS papers as chapters; they are cited as @inproceedings with the DOI of the volume."""
    book = {**BOOK, 'type': 'proceedings' if registered == 'proceedings-article' else 'book'}
    part = {**CHAPTER, 'type': registered}
    by_book_doi, by_own_doi = (check(_reference(bibtex_type=cited, type=cited, doi=doi, url=None, cited_url=None), [book, part], [part],
                                     force_all=force_all) for doi in (BOOK_DOI, part['DOI']))
    assert by_book_doi['verified_doi'] == part['DOI'] and 'author' not in _kinds(by_book_doi)
    assert (by_book_doi['status'], _kinds(by_book_doi)) == (by_own_doi['status'], _kinds(by_own_doi))
    assert by_book_doi['status'] != 'unverified'


def test_type_conflict_still_rejects_a_part_not_shown_to_be_in_the_cited_book(check):
    other = {**CHAPTER, 'DOI': '10.1000/elsewhere', 'ISBN': []}
    result = check(_reference(bibtex_type='inproceedings', type='inproceedings'), [BOOK], [other])
    assert result['status'] == 'unverified'


PART_FORMS = [', Part {}', ' – Part {}', ' — Part {}', ' - Part {}', '. Part {}', ': Part {}', '; Part {}', ' (Part {})', ' Part {}', ' – Teil {}', ', part {}']


@pytest.mark.parametrize('form', PART_FORMS)
def test_part_number_is_read_however_it_is_separated(check, form):
    second, third = ('Widget Studies' + form.format(number) for number in ('II', 'III'))
    book = {**BOOK, 'subtitle': ['Fifth Meeting, Exampletown, Part II']}
    editors = ['Erika Muster', 'Hans Beispiel']
    plain = check(_reference(title='Widget Studies', venue='Widget Studies', authors=editors), [book], [CHAPTER])
    for venue in ('Widget Studies', second):  # The whole volume stays the book.
        whole = check(_reference(title=second, venue=venue, authors=editors), [book], [CHAPTER])
        assert (whole['status'], _kinds(whole)) == (plain['status'], _kinds(plain))
    for container, confirmed in ((second, True), (third, False)):
        result = check(_reference(venue=second), [book], [{**CHAPTER, 'container-title': [container]}])
        assert ('doi' not in _kinds(result)) is confirmed, container
        assert confirmed or result['status'] != 'verified'
    if form[0] in '.:;' or '(' in form:
        return  # A title may be cut there, so "Widget Studies. Part II: Methods" can also name the volume.
    title = second + ': Measurement Techniques'
    chapter = check(_reference(title=title, venue='Widget Studies'), [book], [{**CHAPTER, 'title': [title]}])
    assert chapter['verified_doi'] == CHAPTER['DOI'] and 'author' not in _kinds(chapter)


@pytest.mark.parametrize('venue', ['Widget Studies', 'Widget Studies, Part II'])
@pytest.mark.parametrize('title', ['Widget Studies', 'Widget Studies, Part II'])
def test_volume_cited_as_a_whole_with_its_part_number_stays_the_book(check, title, venue):
    book = {**BOOK, 'subtitle': ['Fifth Meeting, Exampletown, Proceedings, Part II']}
    whole = {'title': title, 'authors': ['Erika Muster', 'Hans Beispiel']}
    result = check(_reference(venue=venue, **whole), [book], [CHAPTER])
    plain = check(_reference(venue='Widget Studies', **{**whole, 'title': 'Widget Studies'}), [book], [CHAPTER])
    assert (result['status'], _kinds(result)) == (plain['status'], _kinds(plain)) == ('warning', ['author'])


@pytest.mark.parametrize('suffix', ['-20supplement', '.2.ch15', '-2_3', '.2', '_11/suppl', '.ch', '_x1', '20'])
def test_unknown_doi_suffix_is_no_proof(check, suffix):
    chapter = _work(BOOK_DOI + suffix, CHAPTER['title'][0], 'book-chapter', authors=['Anna Probe', 'Bernd Test'],
                    container='Widget Studies')
    result = check(_reference(), [{**BOOK, 'ISBN': []}], [chapter])
    assert result['status'] == 'warning' and 'doi' in _kinds(result)


@pytest.mark.parametrize('kind, isbn, proven', [
    ('book-chapter', None, True), ('proceedings-article', None, True),
    ('reference-entry', '9783000000011', True), (None, '9783000000011', True),
    ('reference-entry', None, False), (None, None, False),
    *((kind, isbn, False) for isbn in (None, '9783000000011') for kind in (
        'article', 'journal-article', 'posted-content', 'preprint', 'dataset', 'book', 'proceedings', 'peer-review',
        'component', 'dissertation')),
])
def test_only_a_chapter_or_conference_paper_can_be_proven_a_part(check, kind, isbn, proven):
    part = _work(BOOK_DOI + '_11', CHAPTER['title'][0], kind, authors=['Anna Probe', 'Bernd Test'],
                 container='Widget Studies', ISBN=[isbn] if isbn else [])
    result = check(_reference(), [BOOK], [part])
    assert ('containing_book_doi' in str(result['infos'])) == proven
    assert proven or result['status'] != 'verified'


@pytest.mark.parametrize('cited, book, part', [
    ({}, {'volume': '1'}, {'volume': '2'}),
    ({}, {'edition-number': '1'}, {'edition-number': '2'}),
    ({'host_book': {'title': HANDBOOK, 'volume': '2'}}, {'volume': '1'}, {}),
    ({'host_book': {'title': HANDBOOK, 'edition': '2nd ed.'}}, {'edition-number': '1'}, {}),
    ({'host_book': {'title': HANDBOOK, 'edition': '2nd ed.'}}, {}, {'edition-number': '1'}),
    ({'host_book': {'title': HANDBOOK, 'year': 2016}}, {'published': {'date-parts': [[2012]]}}, {}),
    ({'host_book': {'title': HANDBOOK, 'isbn': '9783000000028'}}, {}, {}),
    ({'volume': '2'}, {'title': [HANDBOOK + ', Volume 1']}, {}),
    ({'edition': '3'}, {'title': [HANDBOOK + '. First Edition']}, {}),
    ({}, {'title': [HANDBOOK + ', Volume 1']}, {'volume': '2'}),
    ({}, {'title': [HANDBOOK + ': Volume One']}, {'container-title': [HANDBOOK + ': Volume Two']}),
])
@pytest.mark.parametrize('evidence', ['isbn', 'doi'])
def test_explicit_contradiction_beats_shared_identifiers(check, cited, book, part, evidence):
    """Citation, book and part must agree on every volume, edition, year and ISBN that they state."""
    book = {**_work(BOOK_DOI, HANDBOOK, 'edited-book', ISBN=['9783000000011', '9783000000035']), **book}
    part = {**_work((OTHER_DOI if evidence == 'isbn' else BOOK_DOI) + '_4', CHAPTER['title'][0], 'book-chapter',
                    authors=['Anna Probe', 'Bernd Test'], container=HANDBOOK, ISBN=['9783000000035']), **part}
    result = check({**_reference(venue=HANDBOOK), **deepcopy(cited)}, [book], [part])
    assert result['status'] != 'verified' and 'containing_book_doi' not in str(result['infos'])


def test_agreeing_series_and_part_numbers_are_no_contradiction(check):
    """The series volume of "ECCV, Part II" is another number than its part."""
    title = 'Widget Vision 2014, Part II'
    book = _work(BOOK_DOI, title, 'book', ISBN=['9783000000011'], volume='8690')
    part = _work(BOOK_DOI + '_4', CHAPTER['title'][0], 'book-chapter', authors=['Anna Probe', 'Bernd Test'],
                 container=title, ISBN=['9783000000011'], volume='8690')
    result = check({**_reference(venue=title), 'volume': '8690'}, [book], [part])
    assert 'containing_book_doi' in str(result['infos']) and 'doi' not in _kinds(result)


@pytest.mark.parametrize('title', ['Introduction', CHAPTER['title'][0]])
def test_doi_of_the_book_is_no_proof_and_never_the_doi_of_the_part(check, title):
    chapter = {**_openalex_chapter(['Anna Probe', 'Bernd Test'], None, doi=BOOK_DOI), 'title': title}
    result = check(_reference(title=title), [BOOK], openalex={'search': [chapter]})
    assert result['status'] == 'unverified' and result.get('verified_doi') is None


VOLUME = _volume(2017)


@pytest.mark.parametrize('kind', ['non-arxiv', 'proceedings'])
@pytest.mark.parametrize('editors, venue', [
    (['Erika Muster', 'Hans Beispiel', 'Clara Dritte'], 'ACM'),
    (['Erika Muster', 'Hans Beispiel'], None),
    (['Erika Muster', 'Hans Beispiel'], 'Association for Widget Machinery'),
    (['Li Wu'], 'Association for Widget Machinery'),
    (['Li Wu'], None),
    ([], 'ACM'),
    ([], 'Association for Widget Machinery'),
])
def test_field_repair_does_not_turn_a_whole_volume_into_a_part(check, editors, venue, kind):
    """fixup_reference_fields moves "Proceedings of the ..." from the title to the venue."""
    volume = _work('10.1145/3000001', VOLUME, 'proceedings', year=2017, authors=['Erika Muster', 'Hans Beispiel'])
    reference = {**_reference(title=VOLUME, authors=editors, venue=venue, year=2017, doi=volume['DOI'], url=None,
                              cited_url=None), 'bibtex_type': kind}
    result = check(reference, [volume])
    assert 'containing_book_only' not in str(result['errors']) and result['verified_title'] == VOLUME


def test_title_repaired_by_a_second_reading_still_names_the_part(check):
    """Only the field swap keeps the printed title; a corrected misreading does not."""
    reference = _reference()
    reference['extraction_provenance'] = {'parser': 'llm', 'source_text': reference['raw_text'], 'repairs': [
        {'field': 'title', 'before': HOST, 'after': reference['title'], 'reason': 'targeted_llm_reparse'}]}
    assert check(reference, [BOOK], [CHAPTER])['status'] == 'verified'


@pytest.mark.parametrize('stated, proven', [
    ({}, True), ({'publicationTypes': ['BookSection']}, True), ({'publicationTypes': ['Conference']}, True),
    ({'publicationTypes': ['Book']}, False), ({'publicationTypes': ['Dataset']}, False),
    ({'publicationTypes': ['JournalArticle']}, False), ({'media_type': 'Dataset'}, False),
])
def test_type_stated_in_another_field_counts(stated, proven):
    from refchecker.utils.chapter_components import containing_book, record_in_book
    book = containing_book(_reference(), {**BOOK, 'title': 'Widget Studies'})
    record = {'title': CHAPTER['title'][0], 'isbn': '9783000000011', 'doi': OTHER_DOI, **stated}
    assert record_in_book(record, book) is proven
