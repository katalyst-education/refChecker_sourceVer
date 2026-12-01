"""Partial aliases and native provider identities preserve author evidence."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from refchecker.checkers.openalex import OpenAlexReferenceChecker
from refchecker.utils.author_lists import diff_author_lists
from refchecker.utils.contributors import (
    assess_contributors, author_names, contributor_snapshot,
    normalize_contributor_record, normalize_contributors,
)


ORCID = 'https://orcid.org/0000-0001-1111-1111'
TITLE = 'A detailed study of psomobojrook cells'
AUTHORS = ['Ada Alpha', 'Ben Bravo', 'Cara Charlie', 'Dan Delta']


@pytest.mark.parametrize('field', ['author', 'creators', 'authorships'])
@pytest.mark.parametrize('complete', [True, None])
def test_partial_identified_alias_keeps_surplus_same_named_occurrences(field, complete):
    identified = {'name': 'Wei Wang', 'ORCID': ORCID}
    if field == 'authorships':
        identified = {'author': {'display_name': 'Wei Wang', 'orcid': ORCID}}
    record = {'authors': ['Wei Wang', 'Wei Wang'], field: [identified]}
    if complete is not None:
        record['author_list_complete'] = complete
    before = deepcopy(record)
    normalized, findings = assess_contributors({'authors': ['Wei Wang', 'Wei Wang']}, record, [])
    assert author_names(normalized) == ['Wei Wang', 'Wei Wang']
    assert normalized['_author_list_diff']['status'] == 'confirmed'
    assert findings == []
    assert normalize_contributor_record(normalized) == normalized
    assert record == before


@pytest.mark.parametrize('role,group,authors', [
    ('aut', 'authors', ['Jane Smith', 'J. Doe']),
    ('ths', 'supervisors', ['Jane Smith']),
    ('edt', 'editors', ['Jane Smith']),
])
def test_same_identifier_reconciles_display_variants_and_explicit_roles(role, group, authors):
    record = {'authors': ['Jane Smith', {'name': 'J. Doe', 'ORCID': ORCID}],
              'contributors': [{'name': 'Jane Doe', 'orcid': ORCID, 'role': role}]}
    normalized = normalize_contributor_record(record)
    assert author_names(normalized) == authors
    assert len(normalized[group]) == (2 if group == 'authors' else 1)
    assert normalized['_contributor_assessment']['status'] == 'resolved'
    assert normalize_contributor_record(normalized) == normalized


def test_same_identifier_name_variants_deduplicate_author_aliases():
    record = {'authors': [{'name': 'Jane Doe', 'ORCID': ORCID}],
              'author': [{'given': 'J.', 'family': 'Doe', 'orcid': ORCID}]}
    assert author_names(record) == ['Jane Doe']
    assert diff_author_lists(['Jane Doe'], record)['status'] == 'confirmed'


def test_same_identifier_author_and_editor_variants_keep_both_native_roles():
    record = {'authors': [{'name': 'Jane Doe', 'ORCID': ORCID}],
              'editors': [{'name': 'J. Doe', 'orcid': ORCID}]}
    normalized = normalize_contributor_record(record)
    assert author_names(normalized) == ['Jane Doe']
    assert [person['name'] for person in normalized['editors']] == ['J. Doe']
    assert normalize_contributor_record(normalized) == normalized


def native_openalex_record(names=AUTHORS):
    return {'title': TITLE, 'publication_year': 2024, 'type': 'article',
            'id': 'https://openalex.org/W123', 'doi': 'https://doi.org/10.1234/example',
            'authorships': [
                {'author': {'display_name': name, 'id': f'https://openalex.org/A{index}',
                            'orcid': ORCID if index == 1 else None},
                 'author_position': 'first' if index == 1 else 'last' if index == len(names) else 'middle'}
                for index, name in enumerate(names, 1)
            ]}


@pytest.mark.parametrize('include_alias', [False, True])
def test_native_openalex_authorships_keep_namesakes_nested_ids_and_source_order(include_alias):
    record = native_openalex_record(['Wei Wang', 'Wei Wang'])
    if include_alias:
        record['authors'] = ['Wei Wang', 'Wei Wang']
    before = deepcopy(record)
    normalized = normalize_contributor_record(record)
    assert author_names(normalized) == ['Wei Wang', 'Wei Wang']
    assert [person['author']['id'] for person in normalized['authors']] == [
        'https://openalex.org/A1', 'https://openalex.org/A2']
    assert normalized['_contributor_assessment']['status'] == 'resolved'
    assert normalize_contributor_record(normalized) == normalized
    assert record == before
    changed = deepcopy(record)
    changed['authorships'][1]['author']['id'] = 'https://openalex.org/A3'
    assert contributor_snapshot(record) != contributor_snapshot(changed)


def test_real_openalex_adapter_complete_author_assessment_reports_minor_omission(monkeypatch):
    checker = OpenAlexReferenceChecker()
    candidate = native_openalex_record()
    monkeypatch.setattr(checker, 'get_work_by_doi', lambda _doi: deepcopy(candidate))
    cited = {'title': TITLE, 'authors': AUTHORS[:3], 'year': 2024, 'doi': '10.1234/example'}
    data, adapter_findings, _url = checker.verify_reference(cited)
    # The shared final assessment evaluates all authors returned by the adapter.
    assert adapter_findings == []
    normalized, findings = assess_contributors(cited, data, adapter_findings)
    assert author_names(normalized) == AUTHORS
    assert normalized['_author_list_diff']['missing'] == [{'name': 'Dan Delta', 'position': 4}]
    assert len(findings) == 1
    assert findings[0]['metadata_classification'] == 'author_list_mismatch'


@pytest.mark.parametrize('field', ['authorships', 'author', 'creators'])
def test_native_author_names_without_ids_change_citation_fingerprints(field):
    from refchecker.utils.reference_metadata import cited_metadata_changed
    from refchecker.utils.verification_cache import build_verification_cache_key

    first = {'title': TITLE, field: ([{'author': {'display_name': 'Jane Doe'}}]
                                  if field == 'authorships' else ['Jane Doe'])}
    changed = {'title': TITLE, field: ([{'author': {'display_name': 'John Smith'}}]
                                    if field == 'authorships' else ['John Smith'])}
    assert cited_metadata_changed(first, changed)
    assert build_verification_cache_key(first) != build_verification_cache_key(changed)


@pytest.mark.parametrize('scenario', ['partial_alias', 'same_id_variant', 'native_openalex'])
def test_review_followups_have_cli_bulk_and_webui_parity(scenario, monkeypatch):
    from backend.refchecker_wrapper import ProgressRefChecker
    from backend.reference_result import project_verification_result
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
    from refchecker.core import bulk_pipeline
    from refchecker.core.bulk_pipeline import BulkVerificationCache
    from refchecker.core.refchecker import ArxivReferenceChecker

    cited = {'title': TITLE, 'authors': ['Jane Doe'], 'year': 2024, 'doi': '10.1234/example'}
    actual = deepcopy(cited)
    if scenario == 'partial_alias':
        cited['authors'] = actual['authors'] = ['Wei Wang', 'Wei Wang']
        actual.update(author=[{'name': 'Wei Wang', 'ORCID': ORCID}], author_list_complete=True)
    elif scenario == 'same_id_variant':
        actual.update(authors=[{'name': 'Jane Doe', 'ORCID': ORCID}],
                      author=[{'name': 'J. Doe', 'ORCID': ORCID}])
    else:
        cited['authors'] = AUTHORS[:3]
        adapter = OpenAlexReferenceChecker()
        monkeypatch.setattr(adapter, 'get_work_by_doi', lambda _doi: native_openalex_record())
        actual, adapter_findings, _url = adapter.verify_reference(cited)
        assert adapter_findings == []

    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_a, **_k: None)
    hybrid = EnhancedHybridReferenceChecker()
    monkeypatch.setattr(hybrid, '_verify_reference_core', lambda *_a, **_k: (deepcopy(actual), [], None))
    monkeypatch.setattr(hybrid, '_cross_verify_secondary', lambda *_a: None)
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = hybrid, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid
    findings, url, data = cli.verify_reference(None, deepcopy(cited))
    assert web._verify_reference_body(deepcopy(cited)) == (data, findings, url)
    bulk_result = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', bulk_result)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(cited)], False, BulkVerificationCache())
    assert bulk_result.call_args.kwargs['verified_data'] == data
    assert (bulk_result.call_args.args[3] or []) == (findings or [])
    projected = project_verification_result(cited, data, findings, url, enrich_enabled=False)
    if scenario == 'native_openalex':
        assert projected['status'] == 'warning'
        assert data['_author_list_diff']['actual_authors'] == AUTHORS
        assert data['_author_list_diff']['missing'] == [{'name': 'Dan Delta', 'position': 4}]
    else:
        assert projected['status'] == 'verified'
        assert data['_author_list_diff']['status'] == 'confirmed'
