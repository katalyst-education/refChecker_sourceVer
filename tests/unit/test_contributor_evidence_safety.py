"""Role evidence survives aliases, enrichment, and independent comparisons."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from refchecker.core.bulk_pipeline import _compare_reference_with_ss_data
from refchecker.utils.contributors import assess_contributors, normalize_contributor_record
from refchecker.utils.enrichment import build_enrichment
from refchecker.utils.reference_evidence import compare_reference_evidence


CITED = {'title': 'Nidobipzda Sevajucoecen von Dünnschichtsolarzellen',
         'authors': ['S. E. Gioßujcödjil'], 'year': 2012}
RECORD = {'title': CITED['title'], 'year': 2012, 'authors': [
    {'name': 'Gioßujcödjil, Stefan Ewald', 'role': 'aut', 'marc_tag': '100'},
    {'name': 'Agert, Carsten', 'role': 'ths', 'marc_tag': '700'},
    {'name': 'Parisi, Jüpfol', 'role': 'ths', 'marc_tag': '700'},
]}


@pytest.mark.parametrize('field,expected', [
    ('editors', ['A. Author', 'B. Contributor']), ('supervisors', ['A. Author']),
])
def test_separate_provider_role_fields_preserve_their_supported_bylines(field, expected):
    record = {'authors': ['A. Author', 'B. Contributor'], field: ['B. Contributor']}
    normalized = normalize_contributor_record(record)
    assert [person['name'] for person in normalized['authors']] == expected
    assert [person['name'] for person in normalized[field]] == ['B. Contributor']
    assert normalize_contributor_record(normalized) == normalized


def test_enrichment_keeps_confirmed_authors_when_an_alias_contains_supervisors():
    record = deepcopy(RECORD)
    record['author'] = [{'given': 'Stefan Ewald', 'family': 'Gioßujcödjil'},
                        {'given': 'Carsten', 'family': 'Agert'},
                        {'given': 'Jüpfol', 'family': 'Parisi'}]
    record['authorships'] = [{'author': {'display_name': item['name']}}
                             for item in record['authors']]
    enrichment = build_enrichment(record)
    assert len(enrichment['authors']) == 1
    assert 'Gioßujcödjil' in enrichment['authors'][0]['name']


def test_independent_evidence_confirms_the_sole_thesis_author():
    assessment = compare_reference_evidence(CITED, RECORD)
    assert assessment['confirmed'] is True
    author = next(field for field in assessment['fields'] if field['field'] == 'author')
    assert author['status'] == 'confirmed'
    assert author['actual'] == ['Gioßujcödjil, Stefan Ewald']


def test_independent_evidence_retains_uncertainty_for_unlabelled_added_entry():
    record = deepcopy(RECORD)
    record['authors'][1].pop('role')
    assessment = compare_reference_evidence(CITED, record)
    assert assessment['confirmed'] is False
    author = next(field for field in assessment['fields'] if field['field'] == 'author')
    assert author['status'] == 'unknown'


def test_bulk_batch_comparison_uses_the_same_contributor_roles():
    checker = Mock()
    checker.check_independent_arxiv_id_mismatch.return_value = []
    assert _compare_reference_with_ss_data(checker, CITED, RECORD) is None
    record = deepcopy(RECORD)
    record['authors'][1].pop('role')
    findings = _compare_reference_with_ss_data(checker, CITED, record)
    assert len(findings) == 1
    assert findings[0]['metadata_classification'] == 'contributor_role_unverified'
    assert findings[0]['correction_supported'] is False


def test_changed_role_evidence_replaces_stale_assessments_and_findings():
    record, findings = assess_contributors(CITED, RECORD, [])
    record['contributors'][1]['role'] = 'unrecognized source role'
    # A current raw role record is the authoritative input to a fresh assessment.
    record['authors'] = []
    record['supervisors'] = []
    current, findings = assess_contributors(CITED, record, findings)
    assert current['_contributor_assessment']['status'] == 'uncertain'
    assert findings[0]['correction_supported'] is False


@pytest.mark.parametrize('explicit_author', [False, True])
def test_unlabelled_catalogue_entry_requires_explicit_authorship_to_resolve_alias(explicit_author):
    record = {'authors': [{'name': 'Jane Doe', 'marc_tag': '100'},
                          {'name': 'Smith, John', 'marc_tag': '700'}],
              'author': [{'name': 'John Smith', **({'role': 'aut'} if explicit_author else {})}]}
    normalized = normalize_contributor_record(record)
    if explicit_author:
        assert normalized['_contributor_assessment']['status'] == 'resolved'
        assert {person['name'] for person in normalized['authors']} == {'Jane Doe', 'John Smith'}
    else:
        assert normalized['_contributor_assessment']['status'] == 'uncertain'
        assert [person['name'] for person in normalized['authors']] == ['Jane Doe']
        assert normalized['_contributor_assessment']['unknown_role_names'] == ['Smith, John']


def test_a_citation_containing_only_a_supervisor_retains_attribution_uncertainty():
    _, findings = assess_contributors({'authors': [{'name': 'John Smith', 'role': 'ths'}]},
                                      {'authors': [{'name': 'Jane Doe', 'role': 'aut'}]}, [])
    assert len(findings) == 1
    assert findings[0]['metadata_classification'] == 'contributor_role_unverified'
    assert findings[0]['correction_supported'] is False


@pytest.mark.parametrize('role,expected', [('isb', ['Jane Doe']), ('aut', ['Jane Doe', 'Example Institute'])])
def test_flattened_corporate_alias_uses_the_explicit_organization_role(role, expected):
    record = {'authors': ['Jane Doe', 'Example Institute'],
              'corporate_contributors': [{'name': 'Example Institute', 'kind': 'organization', 'role': role}]}
    normalized = normalize_contributor_record(record)
    assert [person['name'] for person in normalized['authors']] == expected
    assert normalized['_contributor_assessment']['status'] == 'resolved'
    assert normalize_contributor_record(normalized) == normalized


def test_an_explicit_person_kind_is_preserved_with_a_same_named_organization():
    record = {'authors': [{'name': 'Jane Doe', 'kind': 'person', 'role': 'aut'}],
              'corporate_contributors': [{'name': 'Jane Doe', 'kind': 'organization', 'role': 'isb'}]}
    normalized = normalize_contributor_record(record)
    assert normalized['authors'] == [{'name': 'Jane Doe', 'kind': 'person', 'role': 'aut'}]
