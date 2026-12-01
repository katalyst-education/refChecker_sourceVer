"""Edition, publisher, and series evidence with manifestation-safe corrections."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from backend.reference_result import project_verification_result
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.utils.book_editions import assess_book_edition
from refchecker.utils.book_editions import edition_evidence_key, edition_label
from refchecker.utils.publication_fields import compare_publication_fields
from refchecker.utils.reference_evidence import compare_reference_evidence


CITED = {
    'title': 'A handbook of silicon transport and ibpenfatuk',
    'authors': ['A. Author'], 'year': 2020, 'bibtex_type': 'book',
    'isbn': '9780261102217', 'edition': 'Second edition',
    'publisher': 'Example Press', 'series': 'Materials Science',
}
RECORD = {
    'title': CITED['title'], 'authors': ['Alice Author'], 'year': 2020,
    'type': 'book', 'isbn': CITED['isbn'], 'edition': '2nd ed.',
    'publisher': 'Example Press', 'series': 'Materials Science',
    '_book_work_level': False,
}


def field_result(cited, record, field):
    result = compare_publication_fields(cited, record)
    return next(item for item in result['fields'] if item['field'] == field), result['findings']


@pytest.mark.parametrize('edition', ['2', '2nd ed.', 'Second edition', '2d ed.', '2. Auflage'])
def test_numbered_edition_spellings_confirm_the_same_manifestation(edition):
    item, findings = field_result({**CITED, 'edition': edition}, RECORD, 'edition')
    assert item['status'] == 'confirmed'
    assert not any(finding.get('warning_type') == 'edition' for finding in findings)


@pytest.mark.parametrize('publisher', ['EXAMPLE PRESS', 'Example Press, Inc.', 'Example Publishers Ltd.'])
def test_publisher_typography_and_legal_suffixes_are_normalized(publisher):
    item, findings = field_result({**CITED, 'publisher': publisher}, RECORD, 'publisher')
    assert item['status'] == 'confirmed'
    assert not any(finding.get('warning_type') == 'publisher' for finding in findings)


def test_series_typography_and_conjunctions_are_normalized():
    item, findings = field_result({**CITED, 'series': 'Research & Applications'},
                                 {**RECORD, 'series': 'research and applications.'}, 'series')
    assert item['status'] == 'confirmed'
    assert not any(finding.get('warning_type') == 'series' for finding in findings)


@pytest.mark.parametrize('change', [
    {'_book_work_level': True},
    {'web_metadata': {'final_url': 'https://example.org'}},
    {'_verification_basis': 'arxiv_preprint_fallback'},
])
def test_work_level_copied_and_other_version_metadata_stay_unknown(change):
    result = compare_publication_fields(CITED, {**RECORD, **change})
    fields = {item['field']: item for item in result['fields']}
    assert all(fields[name]['status'] == 'unknown' for name in ('edition', 'publisher', 'series'))
    assert all(not any(finding.get(f'ref_{name}_correct') for name in ('edition', 'publisher', 'series'))
               for finding in result['findings'])


def test_missing_metadata_stays_unknown_without_filling_from_the_citation():
    record = {key: value for key, value in RECORD.items() if key not in {'edition', 'publisher', 'series'}}
    result = compare_publication_fields(CITED, record)
    fields = {item['field']: item for item in result['fields']}
    assert all(fields[name]['status'] == 'unknown' for name in ('edition', 'publisher', 'series'))


def test_other_isbn_and_edition_keep_the_available_record_for_review():
    other = {**RECORD, 'isbn': '9780140328721', 'edition': 'First edition',
             'publisher': 'Another Press', 'series': 'Another series'}
    record, broad_findings = assess_book_edition(CITED, other, [])
    assert record['_book_edition_assessment']['status'] == 'unverified'
    assert any(finding.get('warning_type') == 'edition_unverified' for finding in broad_findings)
    result = compare_publication_fields(CITED, record)
    fields = {item['field']: item for item in result['fields']}
    assert all(fields[name]['status'] == 'unknown' for name in ('edition', 'publisher', 'series'))
    assert all(not finding.get(f'ref_{field}_correct') for finding in result['findings']
               for field in ('edition', 'publisher', 'series'))


@pytest.mark.parametrize('cited_ids,record_ids', [
    ({'doi': '10.1234/book'}, {'doi': '10.1234/book', 'isbn': '9780140328721'}),
    ({'doi': '10.1234/one'}, {'doi': '10.1234/two'}),
])
def test_one_matching_identifier_does_not_erase_another_identifier_conflict(cited_ids, record_ids):
    cited = {**CITED, **cited_ids}
    record, _ = assess_book_edition(cited, {**RECORD, **record_ids, 'publisher': 'Another Press'}, [])
    assert record['_book_edition_assessment']['status'] == 'unverified'
    item, findings = field_result(cited, record, 'publisher')
    assert item['status'] == 'unknown'
    assert all(not finding.get('ref_publisher_correct') for finding in findings)


def test_a_previous_citations_edition_assessment_is_rechecked():
    stale = {**RECORD, '_book_edition_assessment': {'status': 'matched'}}
    item, findings = field_result({**CITED, 'edition': 'First edition'}, stale, 'edition')
    assert item['status'] == 'different'
    assert all(not finding.get('ref_edition_correct') for finding in findings)


def test_reassessing_a_different_edition_discards_previous_field_corrections():
    record, old_findings = assess_book_edition(CITED, {**RECORD, 'publisher': 'Another Press'}, [])
    assert any(finding.get('ref_publisher_correct') for finding in old_findings)
    _, new_findings = assess_book_edition({**CITED, 'edition': 'First edition'}, record, old_findings)
    assert all(not finding.get('ref_publisher_correct') for finding in new_findings)


def test_shared_verifier_rechecks_cached_manifestation_evidence_for_this_citation(monkeypatch):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_cross_verify_secondary', lambda *_: None)
    hybrid = EnhancedHybridReferenceChecker()
    record, old_findings = assess_book_edition(CITED, {**RECORD, 'publisher': 'Another Press'}, [])
    monkeypatch.setattr(hybrid, '_verify_reference_core', lambda *_args, **_kwargs: (deepcopy(record), deepcopy(old_findings), None))
    cited = {**CITED, 'edition': 'First edition'}
    data, findings, url = hybrid.verify_reference(cited)
    assert data['_book_edition_assessment']['status'] == 'unverified'
    assert all(not finding.get('ref_publisher_correct') for finding in findings)
    assert project_verification_result(cited, data, findings, url, enrich_enabled=False)['corrected_reference'] is None


def test_same_isbn_exposes_a_conflicting_edition_without_an_automatic_replacement():
    record, _ = assess_book_edition(CITED, {**RECORD, 'edition': 'Third edition'}, [])
    item, findings = field_result(CITED, record, 'edition')
    assert item['status'] == 'different'
    finding = next(item for item in findings if item.get('warning_type') == 'edition')
    assert finding['cited_value'] == CITED['edition']
    assert finding['actual_value'] == 'Third edition'
    assert not finding.get('ref_edition_correct')


def test_structured_doi_values_keep_publisher_checks_available():
    item, _ = field_result({**CITED, 'doi': {'value': '10.1234/book'}},
                           {**RECORD, 'doi': {'value': '10.1234/book'}}, 'publisher')
    assert item['status'] == 'confirmed'


def test_unsupported_correction_flags_survive_projection_and_block_apply_payloads():
    finding = {'warning_type': 'publisher', 'warning_details': 'Competing publisher records.',
               'actual_value': 'Another Press', 'ref_publisher_correct': 'Another Press',
               'correction_supported': False}
    result = project_verification_result(CITED, RECORD, [finding], None, enrich_enabled=False)
    assert result['warnings'][0]['correction_supported'] is False
    assert result['corrected_reference'] is None


def test_revised_qualifier_requires_support_from_the_record():
    item, findings = field_result({**CITED, 'edition': 'Second revised edition'}, RECORD, 'edition')
    assert item['status'] == 'unknown'
    assert all(not finding.get('ref_edition_correct') for finding in findings)
    supported, _ = field_result(CITED, {**RECORD, 'edition': 'Second revised edition'}, 'edition')
    assert supported['status'] == 'confirmed'


def test_unconfirmed_revision_without_identifier_keeps_series_corrections_unavailable():
    cited = {**CITED, 'isbn': None, 'edition': 'Second revised edition'}
    record, findings = assess_book_edition(cited, {**RECORD, 'series': 'Another series'}, [])
    assert record['_book_edition_assessment']['status'] == 'unverified'
    assert all(not finding.get('ref_series_correct') for finding in findings)


def test_volume_number_alone_does_not_establish_the_publishing_manifestation():
    cited = {**CITED, 'isbn': None, 'edition': None, 'year': None, 'volume': '1'}
    record = {**RECORD, 'volume': '1', 'series': 'Another series'}
    item, findings = field_result(cited, record, 'series')
    assert item['status'] == 'unknown'
    assert all(not finding.get('ref_series_correct') for finding in findings)


def test_a_named_revision_can_be_confirmed_by_a_numbered_revised_edition():
    cited = {**CITED, 'edition': 'Revised edition'}
    record, findings = assess_book_edition(cited, {**RECORD, 'edition': 'Second revised edition'}, [])
    assert record['_book_edition_assessment']['status'] == 'matched'
    assert all(not finding.get('warning_type') == 'edition_unverified' for finding in findings)


@pytest.mark.parametrize('value,key', [
    ('Second revised edition', '2:revised'),
    ('2nd rev. and expanded ed.', '2:expanded:revised'),
    ('2., überarbeitete Auflage', '2:revised'),
])
def test_complete_qualified_edition_labels_are_preserved(value, key):
    assert edition_label('A handbook, ' + value + '.') == value
    assert edition_evidence_key(value) == key


@pytest.mark.parametrize('field,value', [('publisher', 'Unknown Publisher'), ('publisher', '[s.n.]'),
                                      ('publisher', 'Publishers'), ('publisher', 'Inc.'), ('series', 'Series:'),
                                      ('series', 'Unknown series'), ('edition', 'N/A')])
def test_provider_placeholders_remain_unknown(field, value):
    item, findings = field_result(CITED, {**RECORD, field: value}, field)
    assert item['status'] == 'unknown'
    assert all(not finding.get(f'ref_{field}_correct') for finding in findings)


@pytest.mark.parametrize('field,values', [
    ('publisher', ['Other Press', 'Example Press']),
    ('series', ['Physics Research', 'Materials Science']),
])
def test_a_matching_deposited_value_confirms_the_citation(field, values):
    item, findings = field_result(CITED, {**RECORD, field: values[0], f'{field}_values': values}, field)
    assert item['status'] == 'confirmed'
    assert not any(finding.get('warning_type') == field for finding in findings)


@pytest.mark.parametrize('field,values', [
    ('publisher', ['Other Press', 'Third Press']),
    ('series', ['Physics Research', 'Chemistry Research']),
])
def test_multiple_competing_values_have_no_arbitrary_correction(field, values):
    item, findings = field_result(CITED, {**RECORD, field: values[0], f'{field}_values': values}, field)
    assert item['status'] == 'different'
    finding = next(item for item in findings if item.get('warning_type') == field)
    assert not finding.get(f'ref_{field}_correct')


@pytest.mark.parametrize('field', ['edition', 'publisher', 'series'])
def test_source_review_keeps_the_field_unconfirmed(field):
    cited = {**CITED, 'extraction_provenance': {'review': {field: {'parsed': CITED[field], 'source': 'Competing reading'}}}}
    item, findings = field_result(cited, RECORD, field)
    assert item['status'] == 'unknown'
    assert all(not finding.get(f'ref_{field}_correct') for finding in findings)


def test_article_publisher_and_series_are_checked_as_explicit_fields():
    cited = {'title': 'An article about cchlsebnule transport', 'type': 'journal-article',
             'publisher': 'Old Press', 'series': 'Old series'}
    record = {'type': 'journal-article', 'publisher': 'New Press', 'series': 'New series'}
    result = compare_publication_fields(cited, record)
    findings = {item['warning_type']: item for item in result['findings'] if item.get('warning_type')}
    assert findings['publisher']['ref_publisher_correct'] == 'New Press'
    assert findings['series']['ref_series_correct'] == 'New series'


def test_series_is_not_inferred_from_a_book_container_title():
    record = {key: value for key, value in RECORD.items() if key != 'series'}
    item, findings = field_result(CITED, {**record, 'container-title': ['Materials Science']}, 'series')
    assert item['status'] == 'unknown'
    assert all(not finding.get('ref_series_correct') for finding in findings)


def test_general_evidence_result_includes_the_new_field_findings():
    result = compare_reference_evidence(CITED, {**RECORD, 'publisher': 'Another Press'})
    assert not result['confirmed']
    assert any(item['field'] == 'publisher' and item['status'] == 'different' for item in result['fields'])
    assert any(item.get('warning_type') == 'publisher' for item in result['findings'])


def test_publication_field_findings_and_corrections_have_execution_path_parity(monkeypatch):
    from backend.refchecker_wrapper import ProgressRefChecker
    from refchecker.core import bulk_pipeline
    from refchecker.core.refchecker import ArxivReferenceChecker

    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_cross_verify_secondary', lambda *_: None)
    hybrid = EnhancedHybridReferenceChecker()
    candidate = {**RECORD, 'publisher': 'Another Press', 'series': 'Another series'}
    monkeypatch.setattr(hybrid, '_verify_reference_core', lambda *_args, **_kwargs: (deepcopy(candidate), [], None))
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = hybrid, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid
    findings, url, data = cli.verify_reference(None, deepcopy(CITED))
    assert web._verify_reference_body(deepcopy(CITED)) == (data, findings, url)
    search_data, search_findings, _ = hybrid.verify_reference(deepcopy(CITED), force_all_databases=True)
    assert search_data['_publication_field_assessment'] == data['_publication_field_assessment']
    assert search_findings == findings
    projected = project_verification_result(CITED, data, findings, url, enrich_enabled=False)
    assert projected['status'] == 'warning'
    assert projected['corrected_reference'] == {'publisher': 'Another Press', 'series': 'Another series'}
    assert {item['error_type'] for item in projected['warnings']} >= {'publisher', 'series'}
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(CITED)], False, BulkVerificationCache())
    assert record.call_args.kwargs['verified_data'] == data
    assert record.call_args.args[3] == findings


@pytest.mark.parametrize('field,value', [
    ('edition', 'Third edition'), ('publisher', 'Another Press'), ('series', 'Another series'),
])
def test_remaining_publication_fields_are_part_of_bulk_cache_identity(field, value):
    cache = BulkVerificationCache()
    cache.put(CITED, ('findings', 'url', 'data'))
    assert cache.get({**CITED, field: value}) is None
