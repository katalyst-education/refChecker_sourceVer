"""Complete author comparisons survive presentation and preserve cited names."""

from copy import deepcopy

import pytest

from backend.reference_result import (
    derive_corrected_reference, merge_fresh_verification,
    project_verification_result, safe_correction_candidate,
)
from backend.reference_status import sanitize_errors


AUTHORS = ['Sibaz Medcdof Ahmad', 'Cbeez Siu Luarh', 'K. Sapuej', 'Sazeud H. Zuedo']
CITED = {'title': 'Role of mixing duration', 'authors': ['S. Ahmad'], 'year': 2018}
DIFF = {
    'status': 'different', 'cited_authors': CITED['authors'], 'actual_authors': AUTHORS,
    'matched': [{'cited': 'S. Ahmad', 'cited_position': 1, 'actual': AUTHORS[0], 'actual_position': 1}],
    'missing': [{'name': name, 'position': position} for position, name in enumerate(AUTHORS[1:], 2)],
    'extra': [], 'substitutions': [], 'order_changes': [],
    'cited_truncated': False, 'actual_truncated': False,
    'reason': 'Three published authors are omitted.',
}


def _finding():
    return {
        'warning_type': 'author',
        'warning_details': 'Author count mismatch: 1 cited vs 4 correct. Missing authors: Cbeez Siu Luarh; K. Sapuej; Sazeud H. Zuedo.',
        'metadata_classification': 'author_list_mismatch',
        'author_list_diff': deepcopy(DIFF), 'correction_supported': False,
        'cited_value': 'S. Ahmad', 'actual_value': '; '.join(AUTHORS),
    }


def _record():
    return {'title': CITED['title'], 'year': 2018,
            'authors': [{'name': name} for name in AUTHORS], '_author_list_diff': deepcopy(DIFF)}


def test_author_diff_survives_sanitization_and_projection():
    finding, record = _finding(), _record()
    original = deepcopy(record)

    assert sanitize_errors([finding])[0]['author_list_diff'] == DIFF
    result = project_verification_result(CITED, record, [finding], None,
                                         enrich_enabled=False, include_raw_errors=True)

    assert result['author_list_diff'] == DIFF
    assert result['warnings'][0]['author_list_diff'] == DIFF
    assert result['warnings'][0]['correction_supported'] is False
    assert result['warnings'][0]['error_details'] == finding['warning_details']
    assert result['status'] == 'warning'
    assert result['authors'] == CITED['authors']
    assert result['corrected_reference'] is None
    assert record == original


@pytest.mark.parametrize('status', ['different', 'uncertain'])
@pytest.mark.parametrize('confirmation', [False, True])
def test_whole_list_comparison_withholds_saved_author_replacements(status, confirmation):
    finding = {'author_list_diff': {**DIFF, 'status': status}, 'requires_user_confirmation': confirmation}
    candidate = {'title': 'Confirmed title', 'authors': AUTHORS}

    assert safe_correction_candidate(candidate, [finding]) == {'title': 'Confirmed title'}


@pytest.mark.parametrize('classification', ['author_list_mismatch', 'author_list_unverified'])
def test_whole_list_classification_protects_candidates_without_a_payload(classification):
    finding = {'metadata_classification': classification, 'requires_user_confirmation': True}

    assert safe_correction_candidate({'authors': AUTHORS}, [finding]) is None


def test_verified_record_diff_protects_confirmation_candidates_without_findings():
    candidate = derive_corrected_reference(CITED, [{'requires_user_confirmation': True}], _record())

    assert candidate['title'] == CITED['title']
    assert 'authors' not in candidate


def test_review_only_diff_withholds_stale_positional_replacement():
    finding = {
        'warning_type': 'author', 'warning_details': 'Author 1 mismatch',
        'actual_value': AUTHORS[1], 'author_list_diff': DIFF,
    }

    assert derive_corrected_reference(CITED, [finding], _record()) is None


def test_legacy_supported_positional_replacement_still_works():
    reference = {'authors': ['A. Author', 'B. Misspelled', 'C. Contributor']}
    finding = {'warning_type': 'author', 'warning_details': 'Author 2 mismatch',
               'actual_value': 'B. Correct'}

    assert derive_corrected_reference(reference, [finding]) == {
        'authors': ['A. Author', 'B. Correct', 'C. Contributor'],
    }


def test_reverification_replaces_stale_author_diff():
    stored = {**CITED, 'author_list_diff': DIFF}
    projected = project_verification_result(CITED, None, [], None, enrich_enabled=False)

    assert merge_fresh_verification(stored, projected)['author_list_diff'] is None
