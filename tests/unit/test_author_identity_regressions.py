"""Contributor identities and collective bylines retain independent evidence."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from refchecker.utils.author_lists import diff_author_lists
from refchecker.utils.contributors import normalize_contributor_record, normalize_contributors


ORCIDS = ['https://orcid.org/0000-0001-1111-1111', 'https://orcid.org/0000-0002-2222-2222']


@pytest.mark.parametrize('record', [
    {'authors': ['Jane Doe'], 'editors': ['Jane Doe']},
    {'author': [{'given': 'Jane', 'family': 'Doe'}], 'editor': [{'given': 'Jane', 'family': 'Doe'}]},
    {'creators': [{'name': 'Jane Doe'}], 'editors': [{'name': 'Jane Doe', 'role': 'edt'}]},
])
def test_separate_author_and_editor_fields_preserve_duom_roles(record):
    normalized = normalize_contributor_record(record)
    assert [item['name'] for item in normalized['authors']] == ['Jane Doe']
    assert [item['name'] for item in normalized['editors']] == ['Jane Doe']
    assert normalized['_contributor_assessment']['status'] == 'resolved'
    assert normalize_contributor_record(normalized) == normalized
    assert diff_author_lists(['J. Doe'], normalized)['status'] == 'confirmed'


def test_explicit_catalogue_editor_evidence_still_resolves_flattened_author_aliases():
    record = {'authors': ['Jane Doe', 'Ellen Editor'], 'author': [
        {'name': 'Jane Doe', 'marc_tag': '100', 'role': 'aut'},
        {'name': 'Ellen Editor', 'marc_tag': '700', 'role': 'edt'},
    ]}
    normalized = normalize_contributor_record(record)
    assert [item['name'] for item in normalized['authors']] == ['Jane Doe']
    assert [item['name'] for item in normalized['editors']] == ['Ellen Editor']
    assert normalize_contributor_record(normalized) == normalized


@pytest.mark.parametrize('include_aliases', [False, True])
def test_identified_namesakes_survive_provider_aliases_and_repeated_normalization(include_aliases):
    record = {'author': [{'given': 'Wei', 'family': 'Wang', 'ORCID': orcid} for orcid in ORCIDS],
              'editor': [{'name': 'Ellen Editor'}]}
    if include_aliases:
        record['authors'] = [{'name': 'Wei Wang'}, {'name': 'Wei Wang'}]
    original = deepcopy(record)
    normalized = normalize_contributor_record(record)
    assert [item['name'] for item in normalized['authors']] == ['Wei Wang', 'Wei Wang']
    assert {item['ORCID'] for item in normalized['authors']} == set(ORCIDS)
    assert diff_author_lists(['Wei Wang', 'Wei Wang'], normalized)['status'] == 'confirmed'
    assert normalize_contributor_record(normalized) == normalized
    assert record == original


def test_actual_unidentified_occurrences_survive_duplicate_alias_slots():
    actual = {'authors': ['Wei Wang', 'Wei Wang'], 'author': ['Wei Wang', 'Wei Wang']}
    assert diff_author_lists(['Wei Wang', 'Wei Wang'], actual)['status'] == 'confirmed'
    assert len(normalize_contributors(actual)['authors']) == 2


def test_repeated_identified_aliases_represent_one_person():
    actual = {'authors': [{'name': 'Wei Wang', 'ORCID': ORCIDS[0]}] * 2,
              'author': [{'given': 'Wei', 'family': 'Wang', 'orcid': ORCIDS[0]}]}
    assert len(normalize_contributors(actual)['authors']) == 1
    assert diff_author_lists(['Wei Wang'], actual)['status'] == 'confirmed'


@pytest.mark.parametrize('complete,status', [(True, 'different'), (False, 'uncertain'), (None, 'uncertain')])
def test_unmatched_collective_requires_authoritative_support(complete, status):
    actual = {'authors': ['Jane Doe']}
    if complete is not None:
        actual['author_list_complete'] = complete
    result = diff_author_lists(['Jane Doe', 'Invented Research Consortium'], actual)
    assert result['status'] == status
    contested = result['extra'] if complete is True else result['unconfirmed_cited']
    assert [item['name'] for item in contested] == ['Invented Research Consortium']


def test_explicit_collective_and_named_authors_can_cover_collective_members():
    actual = {'authors': ['Jane Doe', 'ATLAS Collaboration', 'Another Member']}
    result = diff_author_lists(['Jane Doe', 'ATLAS Collaboration'], actual)
    assert result['status'] == 'confirmed'
    assert result['reason'] == 'collective_authorship'


@pytest.mark.parametrize('case', ['duom_roles', 'identified_namesakes', 'unsupported_group'])
def test_author_identity_findings_have_shared_cli_webui_and_bulk_parity(case, monkeypatch):
    from backend.refchecker_wrapper import ProgressRefChecker
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
    from refchecker.core import bulk_pipeline
    from refchecker.core.bulk_pipeline import BulkVerificationCache
    from refchecker.core.refchecker import ArxivReferenceChecker

    cited = {'type': 'book-chapter', 'title': 'A chapter about suhejipjoncov materials',
             'authors': ['Jane Doe'], 'year': 2024, 'doi': '10.1234/chapter', 'pages': '10-20',
             'host_book': {'title': 'The Materials Handbook'}}
    actual = deepcopy(cited)
    if case == 'duom_roles':
        actual['author'] = [{'given': 'Jane', 'family': 'Doe'}]
        actual['editor'] = [{'given': 'Jane', 'family': 'Doe'}]
    elif case == 'identified_namesakes':
        cited['authors'] = actual['authors'] = ['Wei Wang', 'Wei Wang']
        actual['author'] = [{'given': 'Wei', 'family': 'Wang', 'ORCID': orcid} for orcid in ORCIDS]
    else:
        cited['authors'] = ['Jane Doe', 'Invented Research Consortium']
        actual['author_list_complete'] = True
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
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(cited)], False, BulkVerificationCache())
    assert record.call_args.args[3] == findings
    assert record.call_args.kwargs['verified_data'] == data
    if case == 'unsupported_group':
        assert any(item.get('metadata_classification') == 'author_list_mismatch' for item in findings)
    else:
        assert data['_author_list_diff']['status'] == 'confirmed'
        assert all(item.get('error_type') != 'author' and item.get('warning_type') != 'author' for item in findings or [])


def test_contributor_fingerprint_retains_identifiers_and_alias_boundaries():
    from refchecker.utils.verification_cache import build_verification_cache_key

    first = {'title': 'A chapter', 'authors': [{'name': 'Wei Wang', 'ORCID': ORCIDS[0]}]}
    changed = {'title': 'A chapter', 'authors': [{'name': 'Wei Wang', 'ORCID': ORCIDS[1]}]}
    assert build_verification_cache_key(first) != build_verification_cache_key(changed)
    aliased = {**deepcopy(first), 'author': [{'given': 'Wei', 'family': 'Wang', 'ORCID': ORCIDS[0]}]}
    assert build_verification_cache_key(first) == build_verification_cache_key(aliased)
