"""Chapter fields retain their containing-book scope across shared comparisons."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from refchecker.utils.chapter_components import (
    compare_chapter_fields, compare_host_book_fields, normalize_citation_components,
)
from refchecker.utils.publication_fields import compare_publication_fields
from refchecker.utils.reference_evidence import compare_reference_evidence


GRAY_SOURCE = ('J. L. Gray, “The physics of the segoh cell,”Handbook of psomobojrook\n'
               'science and engineering, vol. 2, pp. 82–128, 2011.')
WAVWUNWOC_SOURCE = ('D. Wavwunwoc, “Ricug spongfodkolj,” inClucopgigakuboat of Suhe-\n'
                    'jipjoncov Huwenovzzorrurid and Nojuhhpulzageg. Elsevier, 2008.')
WARGIK_SOURCE = ('A. V. Wargik, “Secondary ion mejk snimltanucrz,” inEjlfdmecokee\n'
                 'of Spongfodkolj and Snimltanucrz, 3rd ed. Academic Press, 2017,\n'
                 'pp. 44–49.')


def chapter(**values):
    return {'type': 'book-chapter', 'title': 'A chapter about thin-film materials',
            'authors': ['Alice Author'], 'doi': '10.1234/book.chapter', 'year': 2024,
            'pages': '82–128', 'booktitle': 'The Materials Handbook', **values}


def host(**values):
    return {'title': 'The Materials Handbook', 'edition': '3rd ed.',
            'year': 2024, 'isbn': '9780128032244', 'publisher': 'Academic Press',
            'editors': ['Ellen Editor'], **values}


def field(result, name):
    return next(item for item in result['fields'] if item['field'] == name)


@pytest.mark.parametrize('cited,actual,status', [
    ('82–128', '82-128', 'confirmed'), ('82–128', '82-129', 'different'),
    ('82', '82–129', 'confirmed'), ('82–129', '82', 'unknown'),
])
def test_chapter_pagination_uses_complete_supported_ranges(cited, actual, status):
    result = compare_publication_fields(chapter(pages=cited), chapter(pages=actual))
    assert field(result, 'pages')['status'] == status
    if status == 'different':
        finding = next(item for item in result['findings'] if item.get('warning_type') == 'pages')
        assert finding['ref_pages_correct'] == actual
        assert finding['component'] == 'chapter'


def test_whole_book_pagination_cannot_replace_a_chapter_range():
    result = compare_publication_fields(chapter(), {'type': 'book', 'title': 'The Materials Handbook',
                                                   'authors': ['Ellen Editor'], 'pages': '1–900'})
    assert field(result, 'pages')['status'] == 'unknown'
    assert all(not item.get('ref_pages_correct') for item in result['findings'])


def test_unconfirmed_chapter_pages_stay_visible_through_public_verification(monkeypatch):
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
    from refchecker.utils.correction_patch import build_correction_patch

    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    checker = EnhancedHybridReferenceChecker()
    cited, actual = chapter(host_book=host()), chapter(pages=None, host_book=host())
    monkeypatch.setattr(checker, '_verify_reference_core', lambda *_args, **_kwargs: (deepcopy(actual), [], None))
    monkeypatch.setattr(checker, '_cross_verify_secondary', lambda *_args: None)
    data, findings, _ = checker.verify_reference(cited)
    warning = next(item for item in findings if item.get('warning_type') == 'chapter_pages_unverified')
    assert warning['component'] == 'chapter' and warning['field'] == 'pages'
    assert warning['correction_supported'] is False
    assert data['_publication_field_assessment'][0]['status'] == 'unknown'
    assert build_correction_patch(cited, findings, candidate={'pages': '1–900'}) == {}


def test_chapter_and_host_byline_and_page_scopes_remain_separate():
    source = chapter(host_book={**host(), 'pages': '1–900'})
    original = deepcopy(source)
    components = normalize_citation_components(source)
    assert components['chapter']['authors'] == ['Alice Author']
    assert components['chapter']['pages'] == '82–128'
    assert components['host_book']['editors'] == ['Ellen Editor']
    assert components['host_book']['pages'] == '1–900'
    assert source == original


def test_crossref_editor_objects_stay_in_the_host_scope():
    components = normalize_citation_components(chapter(editor=[{'given': 'Ellen', 'family': 'Editor'}]))
    assert components['host_book']['editors'] == ['Ellen Editor']
    assert components['chapter']['authors'] == ['Alice Author']


@pytest.mark.parametrize('dates', [
    {'year': 2017}, {'publication_year': 2017},
    {'published-print': {'date-parts': [[2017]]}},
    {'published-online': {'date-parts': [[2017]]}},
    {'published': {'date-parts': [[2017]]}},
])
def test_chapter_dates_require_independent_host_evidence_before_host_year_correction(dates):
    cited = chapter(year=2017, host_book=host(year=2018))
    actual = chapter(isbn='9780128032244', **dates)
    normalized = normalize_citation_components(actual)
    assert not any(key in normalized['host_book'] for key in ('year', 'published', 'published-print', 'published-online'))
    result = compare_host_book_fields(cited, actual)
    assert field(result, 'host_book.year')['status'] == 'unknown'
    assert all('year' not in item.get('ref_host_book_correct', {}) for item in result['findings'])


def test_explicit_host_dates_support_host_year_comparison():
    cited = chapter(year=2017, host_book=host(year=2018))
    actual = chapter(year=2017, isbn='9780128032244', book_year=2018)
    assert field(compare_host_book_fields(cited, actual), 'host_book.year')['status'] == 'confirmed'
    actual.pop('book_year')
    actual['book_publication_dates'] = {'print': 2018}
    assert field(compare_host_book_fields(cited, actual), 'host_book.year')['status'] == 'confirmed'


@pytest.mark.parametrize('kind', [None, 'inproceedings'])
def test_conference_containers_keep_their_conference_component_policy(kind):
    reference = {'title': 'A conference contribution', 'authors': ['Alice Author'],
                 'raw_text': 'A. Author, “A conference contribution,” in Proceedings of the Segoh Conference, pp. 10–20, 2024.'}
    if kind:
        reference['bibtex_type'] = kind
    assert not normalize_citation_components(reference)['is_chapter']


def test_host_edition_is_compared_against_the_explicit_host_record():
    cited = chapter(edition='3rd ed.', host_book=host())
    actual = chapter(edition='1st ed.', host_book=host())
    result = compare_publication_fields(cited, actual)
    assert field(result, 'host_book.edition')['status'] == 'confirmed'
    assert result['host_book_assessment']['status'] == 'matched'
    assert not any(item.get('warning_type') == 'edition_unverified' for item in result['findings'])


def test_unresolved_host_edition_retains_review_without_replacing_the_chapter():
    result = compare_publication_fields(chapter(host_book=host()), chapter(host_book=host(edition='2nd ed.')))
    finding = next(item for item in result['findings'] if item.get('warning_type') == 'host_book_edition')
    assert finding['correction_supported'] is False
    assert 'ref_host_book_correct' not in finding
    assert field(result, 'pages')['status'] == 'confirmed'


def test_host_title_correction_requires_supported_chapter_identity():
    cited = chapter(host_book=host(title='The Wrong Handbook'))
    actual = chapter(host_book=host())
    result = compare_host_book_fields(cited, actual)
    finding = next(item for item in result['findings'] if item.get('warning_type') == 'host_book_title')
    assert finding['ref_host_book_correct'] == {'title': 'The Materials Handbook'}
    changed = {**actual, 'doi': '10.1234/different.chapter'}
    disputed = compare_host_book_fields(cited, changed)
    assert field(disputed, 'host_book.title')['status'] == 'unknown'


def test_supported_host_series_correction_is_scoped():
    result = compare_host_book_fields(chapter(host_book=host(series='Old series')),
                                      chapter(host_book=host(series='Materials Research')))
    finding = next(item for item in result['findings'] if item.get('warning_type') == 'host_book_series')
    assert finding['ref_host_book_correct'] == {'series': 'Materials Research'}
    assert not finding.get('ref_series_correct')


def test_registry_publisher_group_difference_does_not_replace_a_cited_imprint():
    cited = chapter(publisher='Academic Press', edition='3rd ed.')
    actual = chapter(publisher='Elsevier', edition='3rd ed.')
    result = compare_host_book_fields(cited, actual)
    assert field(result, 'host_book.publisher')['status'] == 'unknown'
    assert all(not item.get('ref_host_book_correct') for item in result['findings'])


@pytest.mark.parametrize('review', [
    {'pages': {'parsed': '82–128', 'source': 'Unclear'}},
    {'source': {'parsed': 'An entry', 'source': None}},
])
def test_contested_source_pages_stay_unconfirmed(review):
    cited = chapter(extraction_provenance={'review': review})
    result = compare_chapter_fields(cited, chapter(pages='82–129'))
    assert field(result, 'pages')['status'] == 'unknown'
    assert all(not item.get('ref_pages_correct') for item in result['findings'])


@pytest.mark.parametrize('source,title,author,host_title', [
    (GRAY_SOURCE, 'The physics of the segoh cell', 'J. L. Gray', 'Handbook of psomobojrook science and engineering'),
    (WAVWUNWOC_SOURCE, 'Ricug spongfodkolj', 'D. Wavwunwoc', 'Clucopgigakuboat of Suhejipjoncov Huwenovzzorrurid and Nojuhhpulzageg'),
    (WARGIK_SOURCE, 'Secondary ion mejk snimltanucrz', 'A. V. Wargik', 'Ejlfdmecokee of Spongfodkolj and Snimltanucrz'),
])
def test_original_dissertation_chapters_retain_exact_host_source_spans(source, title, author, host_title):
    record = {'title': title, 'authors': [author], 'raw_text': source}
    normalized = normalize_citation_components(record)
    assert normalized['is_chapter']
    assert normalized['host_book']['title'] == host_title
    span = normalized['source_spans']['host_book.title']
    assert source[span['start']:span['end']] == span['text']


def test_gray_chapter_reports_the_reviewed_last_page_error():
    cited = {'title': 'The physics of the segoh cell', 'authors': ['J. L. Gray'], 'raw_text': GRAY_SOURCE}
    actual = {'type': 'other', 'title': ['The Physics of the Segoh Cell'],
              'author': [{'given': 'Jodbopr L.', 'family': 'Gray'}],
              'DOI': '10.1002/9780470974704.ch3', 'page': '82-129',
              'container-title': ['Handbook of Psomobojrook Science and Engineering'],
              'published-online': {'date-parts': [[2011]]}}
    result = compare_publication_fields(cited, actual)
    assert field(result, 'pages')['status'] == 'different'
    assert next(item for item in result['findings'] if item.get('warning_type') == 'pages')['ref_pages_correct'] == '82-129'
    assert 'publisher' not in normalize_citation_components(cited)['host_book']


@pytest.mark.parametrize('prefix', ['in', 'In:', 'IN:', 'inThe'])
def test_printed_book_hosts_accept_capitalized_and_fused_in_prefixes(prefix):
    name = ' Materials Handbook' if prefix == 'inThe' else ' The Materials Handbook'
    raw = f'A. Author, “An important chapter,” {prefix}{name}, 3rd ed. Academic Press, 2021, pp. 10–20.'
    components = normalize_citation_components({'title': 'An important chapter', 'raw_text': raw})
    assert components['is_chapter']
    assert components['host_book']['title'] == 'The Materials Handbook'
    assert components['host_book']['publisher'] == 'Academic Press'


@pytest.mark.parametrize('journal', ['Nature', 'IEEE Transactions on Electron Dokajed'])
def test_in_journal_citations_keep_their_journal_identity_across_checking_paths(journal, monkeypatch):
    from backend.refchecker_wrapper import ProgressRefChecker
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
    from refchecker.core import bulk_pipeline
    from refchecker.core.bulk_pipeline import BulkVerificationCache
    from refchecker.core.refchecker import ArxivReferenceChecker
    from refchecker.utils.biblatex_parser import parse_biblatex_entry_content

    raw = f'A. Author, “An important paper,” in {journal}, vol. 600, pp. 10–20, 2021.'
    cited = parse_biblatex_entry_content('1', raw)
    actual = {'type': 'journal-article', 'title': 'An important paper', 'authors': ['A. Author'],
              'year': 2021, 'venue': journal, 'volume': '600', 'pages': '10–20', '_matched_database': 'CrossRef'}
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_a, **_k: None)
    hybrid = EnhancedHybridReferenceChecker()
    monkeypatch.setattr(hybrid, '_verify_reference_core', lambda *_a, **_k: (deepcopy(actual), [], None))
    monkeypatch.setattr(hybrid, '_cross_verify_secondary', lambda *_a: None)
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = hybrid, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid
    findings, url, data = cli.verify_reference(None, deepcopy(cited))
    assert findings is None or findings == []
    assert data['type'] == 'journal-article'
    assert data['_candidate_identity_assessment']['status'] == 'same_work'
    assert web._verify_reference_body(deepcopy(cited)) == (data, findings, url)
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(cited)], False, BulkVerificationCache())
    assert record.call_args.kwargs['verified_data'] == data
    assert record.call_args.args[3] == findings


def test_printed_root_pages_override_conflicting_nested_chapter_pages(monkeypatch):
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
    from refchecker.utils.reference_metadata import record_extraction_source, reconcile_reference_source

    raw = ('Alice Author, “A chapter about thin-film materials,” in The Materials Handbook, '
           '3rd ed. Academic Press, 2024, pp. 82–128. DOI: 10.1234/book.chapter')
    cited = chapter(host_book=host(), chapter=chapter(pages='82–129'))
    record_extraction_source(cited, 'llm', source_text=raw)
    reconcile_reference_source(cited)
    assert cited['pages'] == cited['chapter']['pages'] == '82–128'
    assert cited['extraction_provenance']['review']['chapter.pages'] == {'parsed': '82–129', 'source': '82–128'}
    actual = chapter(pages='82–129', host_book=host())
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_a, **_k: None)
    checker = EnhancedHybridReferenceChecker()
    monkeypatch.setattr(checker, '_verify_reference_core', lambda *_a, **_k: (deepcopy(actual), [], None))
    monkeypatch.setattr(checker, '_cross_verify_secondary', lambda *_a: None)
    data, findings, _ = checker.verify_reference(cited)
    assert field({'fields': data['_publication_field_assessment']}, 'pages')['status'] == 'different'
    assert any(finding.get('ref_pages_correct') == '82–129' for finding in findings)


def test_root_identity_aliases_override_stale_nested_chapter_values():
    cited = {'type': 'book-chapter', 'title': 'Canonical chapter', 'author': ['Canonical Author'],
             'page': '10–20', 'DOI': '10.1234/canonical', 'publication_year': 2020,
             'chapter': {'title': 'Stale title', 'authors': ['Stale Author'], 'pages': '1–900',
                         'doi': '10.1234/stale', 'year': 2000}}
    normalized = normalize_citation_components(cited)['chapter']
    assert {key: normalized[key] for key in ('title', 'authors', 'pages', 'doi', 'year')} == {
        'title': 'Canonical chapter', 'authors': ['Canonical Author'], 'pages': '10–20',
        'doi': '10.1234/canonical', 'year': 2020,
    }


def test_wargik_chapter_confirms_the_independently_recorded_third_edition_host():
    cited = {'title': 'Secondary ion mejk snimltanucrz', 'authors': ['A. V. Wargik'], 'raw_text': WARGIK_SOURCE}
    actual = {'type': 'book-chapter', 'title': 'Secondary Ion Mejk Snimltanucrz', 'authors': ['Amy V. Wargik'],
              'DOI': '10.1016/b978-0-12-803224-4.00022-4', 'page': '44-49',
              'host_book': {'title': 'Ejlfdmecokee of Spongfodkolj and Snimltanucrz',
                            'edition': '3rd ed.', 'publisher': 'Academic Press', 'year': 2017,
                            'isbn': '9780128032244'}}
    result = compare_publication_fields(cited, actual)
    assert field(result, 'pages')['status'] == 'confirmed'
    assert field(result, 'host_book.edition')['status'] == 'confirmed'
    assert result['findings'] == []


def test_general_evidence_comparison_keeps_chapter_field_findings():
    cited = chapter(host_book=host())
    result = compare_reference_evidence(cited, chapter(pages='82–129', host_book=host()))
    assert not result['confirmed']
    assert any(item.get('warning_type') == 'pages' for item in result['findings'])


def test_chapter_and_host_findings_have_cli_web_search_all_and_bulk_parity(monkeypatch):
    from backend.refchecker_wrapper import ProgressRefChecker
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
    from refchecker.core import bulk_pipeline
    from refchecker.core.bulk_pipeline import BulkVerificationCache
    from refchecker.core.refchecker import ArxivReferenceChecker

    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_cross_verify_secondary', lambda *_args: None)
    hybrid = EnhancedHybridReferenceChecker()
    cited = chapter(host_book=host(title='The Incorrect Handbook'))
    candidate = chapter(pages='82–129', host_book=host())
    monkeypatch.setattr(hybrid, '_verify_reference_core', lambda *_args, **_kwargs: (deepcopy(candidate), [], None))
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = hybrid, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid

    findings, url, data = cli.verify_reference(None, deepcopy(cited))
    assert web._verify_reference_body(deepcopy(cited)) == (data, findings, url)
    assert hybrid.verify_reference(deepcopy(cited), force_all_databases=True) == (data, findings, url)
    assert {item.get('warning_type') for item in findings} >= {'pages', 'host_book_title'}
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(cited)], False, BulkVerificationCache())
    assert record.call_args.kwargs['verified_data'] == data
    assert record.call_args.args[3] == findings


def test_matching_host_isbn_cannot_anchor_two_different_chapters():
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker

    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    cited = chapter(doi=None, isbn='9780128032244')
    candidate = chapter(title='A different chapter about quantum optics', authors=['Bob Writer'],
                        doi=None, isbn='9780128032244')
    before = deepcopy(candidate)
    data, _, identity = checker._admit_candidate(cited, candidate, [])
    assert data is None
    assert identity['status'] == 'wrong_match'
    assert 'isbn' not in identity['matching_identifiers']
    assert candidate == before
    assert normalize_citation_components(candidate)['host_book']['isbn'] == '9780128032244'


def test_matching_chapter_doi_preserves_unresolved_host_isbn_evidence():
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker

    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    cited = chapter(isbn='9780128032244', host_book=host())
    candidate = chapter(isbn='9780123744135', host_book=host(isbn='9780123744135'))
    data, _, identity = checker._admit_candidate(cited, candidate, [])
    assert data is not None
    assert identity['status'] == 'same_work'
    assert identity['matching_identifiers'] == ['doi']
    assert identity['conflicting_identifiers'] == []
    assert data['isbn'] == '9780123744135'
    result = compare_publication_fields(cited, candidate)
    assert result['host_book_assessment']['status'] == 'unverified'
    assert field(result, 'host_book.isbn')['status'] == 'unknown'
    assert field(result, 'pages')['status'] == 'confirmed'
    assert all(not item.get('ref_host_book_correct') for item in result['findings'])


def test_whole_book_isbn_keeps_its_work_identity_anchor():
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker

    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    cited = {'type': 'book', 'title': 'The Materials Handbook', 'isbn': '9780128032244'}
    candidate = {'type': 'book', 'title': 'The Materials Handbook', 'isbn': '9780128032244'}
    assert checker._candidate_identifiers(cited)['isbn'] == '9780128032244'
    assert checker._assess_candidate_identity(cited, candidate)['matching_identifiers'] == ['isbn']


@pytest.mark.parametrize('host_change', [
    {'edition': '2nd ed.'}, {'isbn': '9780123744135'}, {'volume': '2'}, {'year': 2010},
])
def test_pagination_from_a_competing_host_copy_keeps_its_review(host_change):
    cited = chapter(host_book=host(volume='1'))
    actual = chapter(pages='82–129', host_book=host(volume='1', **host_change)) if 'volume' not in host_change else chapter(
        pages='82–129', host_book=host(**host_change))
    result = compare_publication_fields(cited, actual)
    assert field(result, 'pages')['status'] == 'unknown'
    assert all(not item.get('ref_pages_correct') for item in result['findings'])


def test_years_supported_by_host_print_and_online_dates_keep_chapter_pagination_comparable():
    cited = chapter(year=2011, host_book=host(year=2011))
    actual_host = host(year=2010)
    actual_host['published-print'] = {'date-parts': [[2010]]}
    actual_host['published-online'] = {'date-parts': [[2011]]}
    result = compare_publication_fields(cited, chapter(year=2010, pages='82–129', host_book=actual_host))
    assert field(result, 'pages')['status'] == 'different'
