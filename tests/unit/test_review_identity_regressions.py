"""Regression examples from the pre-merge review of shared verification."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from backend.refchecker_wrapper import ProgressRefChecker
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core import bulk_pipeline
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.candidate_identity import assess_identifier_consistency
from refchecker.utils.correction_patch import build_correction_patch
from refchecker.utils.reference_evidence import compare_reference_evidence
from refchecker.utils.suggestion_ranking import rank_reference_suggestions


REFERENCE = {'title': 'A detailed investigation of teromoir namrivi fukgd',
             'authors': ['Jane Smith'], 'year': 2021, 'doi': '10.1000/alpha'}


@pytest.fixture
def hybrid(monkeypatch):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    checker = EnhancedHybridReferenceChecker()
    checker._cross_verify_secondary = Mock()
    checker._wait_or_cancel = Mock()
    monkeypatch.setattr('requests.sessions.Session.request', Mock(side_effect=AssertionError('Offline regression')))
    return checker


def cli(checker):
    result = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    result.non_arxiv_checker, result.enable_parallel = checker, False
    result.verify_github_reference = Mock(return_value=None)
    result.verify_webpage_reference = Mock(return_value=None)
    return result


@pytest.mark.parametrize('value', [
    '10.1000/alpha', 'http://dx.doi.org/10.1000/alpha',
    'https://DX.DOI.ORG/10.1000/ALPHA', 'doi:10.1000/alpha',
    'https://doi.org/10.1000/alpha?source=ref#section',
])
def test_equivalent_doi_forms_survive_public_admission(hybrid, monkeypatch, value):
    monkeypatch.setattr(hybrid, '_verify_reference_core',
                        lambda *_args, **_kwargs: (deepcopy(REFERENCE), [], 'https://doi.org/10.1000/alpha'))
    findings, _url, data = cli(hybrid).verify_reference_standard(None, {**REFERENCE, 'doi': value})
    assert data is not None
    assert data['_candidate_identity_assessment']['status'] == 'same_work'
    assert not findings


@pytest.mark.parametrize('changes', [
    {'DOI': '10.1000/beta'},
    {'externalIds': {'DOI': '10.1000/beta'}},
    {'external_ids': {'doi': '10.1000/beta'}},
    {'ids': {'DOI': '10.1000/beta'}},
    {'doi': ['10.1000/alpha', '10.1000/beta']},
    {'cited_url': 'https://doi.org/10.1000/beta'},
])
def test_contradictory_doi_aliases_remain_visible_and_review_only(hybrid, changes):
    cited = {**REFERENCE, **changes}
    data, findings, identity = hybrid._admit_candidate(cited, deepcopy(REFERENCE), [])
    assert data is not None
    assert identity['status'] == 'same_work_identifier_conflict'
    warning = next(item for item in findings if item.get('warning_type') == 'identifier_conflict')
    assert warning['identifier_assessment']['authoritative_conflicts'] == ['doi']
    assert warning['correction_supported'] is False
    assert build_correction_patch(cited, findings, candidate={'doi': REFERENCE['doi']}) == {}


def test_conflicting_provider_aliases_keep_the_same_review_boundary(hybrid):
    data, findings, identity = hybrid._admit_candidate(REFERENCE, {**REFERENCE, 'DOI': '10.1000/beta'}, [])
    assert data is not None and identity['status'] == 'same_work_identifier_conflict'
    assert findings[0]['metadata_classification'] == 'identifier_conflict'


def test_equivalent_aliases_are_one_identifier_and_isbn_variants_stay_valid(hybrid):
    values = hybrid._candidate_identifier_values({**REFERENCE, 'DOI': 'https://dx.doi.org/10.1000/ALPHA',
                                                 'externalIds': {'DOI': REFERENCE['doi']}})
    assert values['doi'] == [REFERENCE['doi']]
    assessment = assess_identifier_consistency({'isbn': ['9780128032244']},
                                              {'isbn': ['9780128032244', '9780123744135']})
    assert assessment['matching'] == ['isbn']
    assert assessment['conflicting'] == []


def test_provider_pubmed_resolver_aliases_match_the_cited_pmid(hybrid):
    cited = {**REFERENCE, 'pmid': '12345678'}
    actual = {**REFERENCE, 'ids': {'pmid': 'https://pubmed.ncbi.nlm.nih.gov/12345678/'}}
    identity = hybrid._assess_candidate_identity(cited, actual)
    assert identity['matching_identifiers'] == ['doi', 'pmid']
    assert identity['conflicting_identifiers'] == []


def test_internal_disagreement_is_visible_when_the_other_record_omits_that_identifier():
    assessment = assess_identifier_consistency({'doi': ['10.1000/alpha', '10.1000/beta']}, {})
    assert assessment['authoritative_conflicts'] == ['doi']
    assert assessment['identifiers'][0]['actual'] is None


def test_independent_evidence_and_suggestions_preserve_alias_conflicts():
    conflicted = {**REFERENCE, 'externalIds': {'DOI': '10.1000/beta'}}
    comparison = compare_reference_evidence(conflicted, REFERENCE)
    assert comparison['confirmed'] is False
    assert any(finding.get('metadata_classification') == 'identifier_conflict' for finding in comparison['findings'])
    assert build_correction_patch(conflicted, comparison['findings'], candidate={'doi': REFERENCE['doi']}) == {}
    ranked = rank_reference_suggestions(REFERENCE, [
        {**conflicted, 'source': 'crossref'}, {**REFERENCE, 'source': 'openalex'},
    ])
    assert len(ranked) == 2
    assert ranked[0]['source'] == 'openalex' and ranked[0]['strong_fit'] is True
    assert ranked[1]['source'] == 'crossref' and ranked[1]['strong_fit'] is False


def test_alias_conflicts_have_cli_web_search_all_and_bulk_parity(hybrid, monkeypatch):
    cited = {**REFERENCE, 'DOI': '10.1000/beta'}
    monkeypatch.setattr(hybrid, '_verify_reference_core',
                        lambda *_args, **_kwargs: (deepcopy(REFERENCE), [], 'https://doi.org/10.1000/alpha'))
    command_line = cli(hybrid)
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid
    findings, url, data = command_line.verify_reference(None, deepcopy(cited))
    assert web._verify_reference_body(deepcopy(cited)) == (data, findings, url)
    assert hybrid.verify_reference(deepcopy(cited), force_all_databases=True) == (data, findings, url)
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(command_line, None, [deepcopy(cited)], False, BulkVerificationCache())
    assert record.call_args.args[3] == findings
    assert record.call_args.kwargs['verified_data'] == data


def test_structural_findings_follow_repaired_fields_across_public_paths(hybrid, monkeypatch):
    cited = {'title': 'Journal of Segoh Research, accepted for publication',
             'authors': [REFERENCE['title']], 'year': 2021}
    monkeypatch.setattr(hybrid, '_verify_reference_core',
                        lambda *_args, **_kwargs: (deepcopy(REFERENCE), [], 'https://doi.org/10.1000/alpha'))
    findings, url, data = cli(hybrid).verify_reference(None, deepcopy(cited))
    assert not findings
    assert data['_citation_structure'] == []
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid
    assert web._verify_reference_body(deepcopy(cited)) == (data, findings, url)


def test_final_field_recovery_refreshes_structural_assessment(hybrid, monkeypatch):
    command_line = cli(hybrid)

    def recover(_source, reference, **_kwargs):
        reference['title'] = ''
        return [], None, None

    monkeypatch.setattr(command_line, '_verify_reference_standard', recover)
    findings, _url, _data = command_line.verify_reference_standard(None, {'title': REFERENCE['title']})
    assert any(item.get('error_type') == 'citation_missing_title' for item in findings)
