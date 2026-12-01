"""Supported patches preserve cited values and independent field decisions."""

from copy import deepcopy

import pytest

from refchecker.utils.correction_patch import (
    PUBLICATION_CORRECTION_FIELDS, apply_correction_patch, build_correction_patch,
    sanitize_correction_candidate,
)


CITED = {'title': 'A cited transport study', 'authors': ['A. Author', 'B. Writer'],
         'year': 2020, 'venue': 'Transport Letters', 'doi': '10.1234/cited',
         'volume': '12', 'issue': '1', 'pages': '10-20', 'article_number': '100',
         'edition': 'Second edition', 'publisher': 'Cited Press', 'series': 'Cited series'}
REPLACEMENTS = {'volume': '13', 'issue': '2', 'pages': '21-30', 'article_number': '101',
                'edition': 'Third edition', 'publisher': 'Verified Press', 'series': 'Verified series'}


@pytest.mark.parametrize('field', PUBLICATION_CORRECTION_FIELDS)
def test_supported_publication_field_is_a_typed_patch(field):
    issue = {'warning_type': field, f'ref_{field}_correct': REPLACEMENTS[field],
             'correction_supported': True}
    assert build_correction_patch(CITED, [issue]) == {field: REPLACEMENTS[field]}


@pytest.mark.parametrize('field', PUBLICATION_CORRECTION_FIELDS)
def test_review_only_publication_field_retains_the_source(field):
    issue = {'warning_type': field, f'ref_{field}_correct': REPLACEMENTS[field],
             'actual_value': REPLACEMENTS[field], 'correction_supported': False}
    assert build_correction_patch(CITED, [issue], candidate={field: REPLACEMENTS[field]}) == {}


def test_consolidated_review_only_author_finding_preserves_supported_volume_fix():
    issues = [
        {'warning_type': 'author', 'ref_authors_correct': 'Other Author, Other Writer',
         'metadata_classification': 'author_list_unverified', 'correction_supported': False},
        {'warning_type': 'volume', 'ref_volume_correct': '13', 'correction_supported': True},
    ]
    consolidated = {'error_type': 'multiple', 'correction_supported': False, '_original_errors': issues}
    assert build_correction_patch(CITED, consolidated, candidate={'authors': ['Other Author'], 'volume': '13'}) == {'volume': '13'}


def test_positional_author_change_preserves_surname_comma_boundaries():
    cited = {**CITED, 'authors': ['Author, Alice', 'Writer, Bob', 'Editor, Carol']}
    issue = {'error_type': 'author', 'error_details': 'Author 2 mismatch\nActual: Writer, Barbara',
             'actual_value': 'Writer, Barbara'}
    assert build_correction_patch(cited, [issue]) == {
        'authors': ['Author, Alice', 'Writer, Barbara', 'Editor, Carol']}


def test_unrelated_provider_metadata_keeps_the_original_citation_fields():
    record = {'title': 'Replacement title', 'authors': ['Another Author'], 'year': 2024, 'volume': '99'}
    assert build_correction_patch(CITED, [{'error_type': 'title'}], record) == {'title': 'Replacement title'}


@pytest.mark.parametrize('classification', ['identifier_conflict', 'publication_type_conflict'])
def test_unresolved_candidate_identity_blocks_every_replacement(classification):
    issue = {'warning_type': classification, 'metadata_classification': classification,
             'correction_supported': False, 'requires_user_confirmation': True}
    record = {'title': 'Another title', 'doi': '10.1234/other', 'volume': '99'}
    assert build_correction_patch(CITED, [issue], record, record) == {}
    assert sanitize_correction_candidate(record, [issue]) is None


def test_identity_assessment_blocks_saved_candidate_without_findings():
    record = {'title': 'Another title', '_candidate_identity_assessment': {
        'status': 'same_work_identifier_conflict', 'conflicting_identifiers': ['doi']}}
    assert build_correction_patch(CITED, candidate=record) == {}


def test_copied_web_metadata_cannot_supply_bibliographic_changes():
    issue = {'warning_type': 'title', 'ref_title_correct': 'Copied title'}
    record = {'title': 'Copied title', 'web_metadata': {'final_url': 'https://example.org'}}
    assert build_correction_patch(CITED, [issue], record) == {}


def test_unverified_book_manifestation_retains_publication_fields_and_year():
    record = {'year': 1999, 'publisher': 'Other Press', '_book_edition_assessment': {'status': 'unverified'}}
    issues = [{'warning_type': 'year', 'ref_year_correct': 1999},
              {'warning_type': 'publisher', 'ref_publisher_correct': 'Other Press'}]
    assert build_correction_patch(CITED, issues, record) == {}


def test_author_review_does_not_block_independent_title_and_year_candidate():
    issue = {'warning_type': 'author', 'metadata_classification': 'author_list_mismatch',
             'correction_supported': False, 'ref_authors_correct': 'Other Person'}
    assert sanitize_correction_candidate({'title': 'Supported title', 'year': 2021, 'authors': ['Other Person']}, [issue]) == {
        'title': 'Supported title', 'year': 2021}


def test_candidate_aliases_are_canonical_and_patch_application_is_independent():
    candidate = {'journal': 'Verified journal', 'verified_url': 'https://example.org/verified', 'number': '3'}
    patch = build_correction_patch(CITED, candidate=candidate)
    assert patch == {'venue': 'Verified journal', 'url': 'https://example.org/verified', 'issue': '3'}
    cited = {**CITED, 'journal': CITED['venue'], 'number': '1', 'raw_text': 'Original citation'}
    before = deepcopy(cited)
    result = apply_correction_patch(cited, patch)
    assert cited == before
    assert result['journal'] == result['venue'] == 'Verified journal'
    assert result['number'] == result['issue'] == '3'
    assert result['raw_text'] == 'Original citation'


def test_selected_candidate_values_take_precedence_over_legacy_issue_text():
    issue = {'warning_type': 'title', 'actual_value': 'An abbreviated title'}
    assert build_correction_patch(CITED, [issue], candidate={'title': 'The full selected title'}) == {
        'title': 'The full selected title'}


def test_positional_author_fix_rebuilds_stale_single_name_candidate():
    issue = {'error_type': 'author', 'error_details': 'Author 2 mismatch', 'actual_value': 'Barbara Writer'}
    assert build_correction_patch(CITED, [issue], candidate={'authors': ['Barbara Writer']}) == {
        'authors': ['A. Author', 'Barbara Writer']}


def test_confirmation_candidate_keeps_supported_unchanged_title_for_review():
    record = {**CITED, '_author_list_diff': {'status': 'uncertain'}}
    candidate = build_correction_patch(CITED, [{'requires_user_confirmation': True}], record)
    assert candidate['title'] == CITED['title']
    assert 'authors' not in candidate


@pytest.mark.parametrize('field,value,old_url,new_url', [
    ('doi', 'https://doi.org/10.1234/correct', 'https://dx.doi.org/10.1234/old', 'https://doi.org/10.1234/correct'),
    ('arxiv_id', 'arXiv:2501.00001', 'https://arxiv.org/pdf/2401.00001', 'https://arxiv.org/abs/2501.00001'),
])
def test_identifier_patch_rewrites_its_matching_link_family(field, value, old_url, new_url):
    record = {'url': old_url, 'cited_url': old_url}
    assert apply_correction_patch(record, {field: value})['url'] == new_url
    assert apply_correction_patch(record, {field: value})['cited_url'] == new_url
    unrelated = {'url': 'https://example.org/paper'}
    assert apply_correction_patch(unrelated, {field: value})['url'] == unrelated['url']
    assert apply_correction_patch(record, {field: value, 'url': unrelated['url']})['url'] == unrelated['url']


def test_other_book_manifestation_cannot_replace_identifiers_or_links():
    candidate = {'doi': '10.1234/otheredition', 'url': 'https://example.org/otheredition',
                 '_book_edition_assessment': {'status': 'unverified'}}
    assert sanitize_correction_candidate(candidate) is None
    assert build_correction_patch(CITED, candidate=candidate) == {}


@pytest.mark.parametrize('field,value', [('publisher', ['First Press', 'Second Press']),
                                         ('title', ['First title', 'Second title']),
                                         ('year', {'print': 2020, 'online': 2019})])
def test_ambiguous_scalar_candidate_values_remain_for_review(field, value):
    assert sanitize_correction_candidate({field: value}) is None


def test_ambiguous_author_extraction_preserves_positions_and_independent_volume_fix():
    cited = {**CITED, 'extraction_provenance': {'review': {'authors': {'parsed': ['A. Author', 'B. Writer']}}}}
    issues = [{'error_type': 'author', 'error_details': 'Author 2 mismatch', 'actual_value': 'Barbara Writer'},
              {'warning_type': 'volume', 'ref_volume_correct': '13'}]
    assert build_correction_patch(cited, issues) == {'volume': '13'}


def test_unresolved_source_boundary_withholds_every_correction():
    cited = {**CITED, 'extraction_provenance': {'review': {'source': {'parsed': 'Ambiguous source'}}}}
    assert build_correction_patch(cited, [{'warning_type': 'volume', 'ref_volume_correct': '13'}]) == {}


def test_saved_identity_assessment_on_reference_guards_candidate_without_findings():
    cited = {**CITED, 'candidate_identity_assessment': {'status': 'same_work_identifier_conflict'}}
    assert build_correction_patch(cited, candidate={'title': 'Other title'}) == {}


def test_positional_finding_with_a_whole_list_actual_value_keeps_cited_authors():
    issue = {'error_type': 'author', 'error_details': 'Author 2 mismatch',
             'actual_value': ['Alice Author', 'Barbara Writer']}
    assert build_correction_patch(CITED, [issue]) == {}


def test_preprint_fallback_keeps_published_citation_corrections_for_review():
    record = {'_verification_basis': 'arxiv_preprint_fallback', 'year': 2019}
    issues = [{'warning_type': 'year', 'ref_year_correct': 2019}]
    assert build_correction_patch(CITED, issues, record, {'year': 2019, 'venue': 'arXiv'}) == {}


def test_identifier_patch_synchronizes_existing_aliases_and_nested_identifiers():
    cited = {'DOI': '10.1234/old', 'ISBN': '9780140328721',
             'externalIds': {'DOI': '10.1234/old', 'ISBN': '9780140328721', 'CorpusId': 'unchanged'},
             'external_ids': {'doi': 'https://doi.org/10.1234/old', 'PubMed': '12345'},
             'ids': {'doi': '10.1234/old', 'isbn': ['9780140328721'], 'openalex': 'W123'},
             'raw_text': 'Original DOI 10.1234/old',
             'extraction_provenance': {'source_text': 'Original ISBN 9780140328721'}}
    before = deepcopy(cited)
    result = apply_correction_patch(cited, {'doi': '10.1234/new', 'isbn': '9780261102217'})
    assert result['doi'] == result['DOI'] == result['externalIds']['DOI'] == result['ids']['doi'] == '10.1234/new'
    assert result['external_ids']['doi'] == '10.1234/new'
    assert result['isbn'] == result['ISBN'] == result['externalIds']['ISBN'] == '9780261102217'
    assert result['ids']['isbn'] == ['9780261102217']
    assert result['externalIds']['CorpusId'] == 'unchanged'
    assert result['external_ids']['PubMed'] == '12345'
    assert result['ids']['openalex'] == 'W123'
    assert 'arxiv_id' not in result
    assert 'ArXiv' not in result['externalIds']
    assert result['raw_text'] == before['raw_text']
    assert result['extraction_provenance'] == before['extraction_provenance']
    assert cited == before


def test_publication_patch_synchronizes_existing_aliases_and_provider_shapes():
    cited = {'page': '10-20', 'pagination': '10-20', 'edition-number': 'Second edition',
             'edition_number': '2', 'edition_name': '2nd', 'articleNumber': '100',
             'publisher_values': ['Cited Press'], 'series_values': ['Cited series'],
             'series-title': 'Cited series', 'first_page': '10', 'last_page': '20',
             'journal': {'name': 'Cited journal', 'volume': '12', 'number': '1', 'page': '10-20'},
             'biblio': {'volume': '12', 'issue': '1', 'first_page': '10', 'last_page': '20'}}
    patch = {'venue': 'Verified journal', **REPLACEMENTS}
    result = apply_correction_patch(cited, patch)
    assert result['pages'] == result['page'] == result['pagination'] == '21-30'
    assert result['first_page'] == result['biblio']['first_page'] == '21'
    assert result['last_page'] == result['biblio']['last_page'] == '30'
    assert result['edition'] == result['edition-number'] == result['edition_number'] == result['edition_name'] == 'Third edition'
    assert result['article_number'] == result['articleNumber'] == '101'
    assert result['publisher_values'] == ['Verified Press']
    assert result['series_values'] == ['Verified series']
    assert result['series-title'] == 'Verified series'
    assert result['journal'] == {'name': 'Verified journal', 'volume': '13', 'number': '2', 'page': '21-30'}
    assert result['biblio'] == {'volume': '13', 'issue': '2', 'first_page': '21', 'last_page': '30'}


def test_arxiv_patch_updates_existing_identifier_keys_and_preserves_other_identifiers():
    cited = {'arxiv': '2401.00001', 'ArXiv': '2401.00001',
             'externalIds': {'ArXiv': '2401.00001', 'DOI': '10.1234/unchanged'},
             'ids': {'arxiv_id': '2401.00001'}}
    result = apply_correction_patch(cited, {'arxiv_id': '2501.00001v2'})
    assert result['arxiv_id'] == result['arxiv'] == result['ArXiv'] == '2501.00001v2'
    assert result['externalIds']['ArXiv'] == result['ids']['arxiv_id'] == '2501.00001v2'
    assert result['externalIds']['DOI'] == '10.1234/unchanged'
    assert 'DOI' not in result


def test_patch_does_not_create_identifier_containers_or_missing_aliases():
    result = apply_correction_patch({'title': 'A source title', 'ids': {'openalex': 'W123'}}, {'doi': '10.1234/new'})
    assert result['ids'] == {'openalex': 'W123'}
    assert 'externalIds' not in result
    assert 'external_ids' not in result
    assert 'DOI' not in result
