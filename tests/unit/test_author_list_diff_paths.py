"""Complete author findings are shared by CLI, web, search-all and bulk."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from backend.reference_result import project_verification_result
from backend.refchecker_wrapper import ProgressRefChecker
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core import bulk_pipeline
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.core.refchecker import ArxivReferenceChecker


FULL = ['Ada Alpha', 'Ben Bravo', 'Cara Charlie', 'Dan Delta',
        'Eva Echo', 'Finn Foxtrot', 'Gina Golf', 'Hugo Hotel']


@pytest.mark.parametrize('scenario', ['missing', 'sosjweguzeaz', 'order', 'truncated', 'unknown_roles'])
def test_complete_author_diff_has_cli_web_search_all_and_bulk_parity(monkeypatch, scenario):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_cross_verify_secondary', lambda *_: None)
    hybrid = EnhancedHybridReferenceChecker()
    cited = {'title': 'Complete author evidence in psomobojrook research', 'authors': deepcopy(FULL), 'year': 2024}
    candidate = {**cited, 'authors': [{'name': name} for name in FULL], '_matched_database': 'CrossRef'}
    if scenario == 'missing':
        cited['authors'] = FULL[:1]
    elif scenario == 'sosjweguzeaz':
        cited['authors'][6] = 'Grace Wrong'
    elif scenario == 'order':
        cited['authors'][1:3] = reversed(cited['authors'][1:3])
    elif scenario == 'truncated':
        cited['authors'] = [FULL[0], 'et al.']
    else:
        cited['authors'] = [FULL[0]]
        candidate['authors'] = [{'name': FULL[0], 'role': 'aut', 'marc_tag': '100'},
                                {'name': FULL[1], 'marc_tag': '700'}]

    old_findings = [{'warning_type': 'author', 'warning_details': 'Author count mismatch: old provider message',
                     'ref_authors_correct': ', '.join(FULL)}]
    monkeypatch.setattr(hybrid, '_verify_reference_core', lambda *_args, **_kwargs: (
        deepcopy(candidate), deepcopy(old_findings), 'https://example.org/paper'
    ))
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = hybrid, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid

    findings, url, data = cli.verify_reference(None, deepcopy(cited))
    assert web._verify_reference_body(deepcopy(cited)) == (data, findings, url)
    search_data, search_findings, search_url = hybrid.verify_reference(deepcopy(cited), force_all_databases=True)
    assert (search_data, search_findings or [], search_url) == (data, findings or [], url)

    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(cited)], False, BulkVerificationCache())
    assert record.call_args.kwargs['verified_data'] == data
    assert (record.call_args.args[3] or []) == (findings or [])

    result = project_verification_result(cited, data, findings, url, enrich_enabled=False)
    assert result['cited_metadata']['authors'] == cited['authors']
    assert result['author_list_diff'] == data['_author_list_diff']
    assert not (result['corrected_reference'] or {}).get('authors')
    diff = data['_author_list_diff']
    if scenario == 'missing':
        assert diff['status'] == 'different'
        assert [item['name'] for item in diff['missing']] == FULL[1:]
        assert result['status'] == 'warning'
        assert any(item.get('metadata_classification') == 'author_list_mismatch' for item in findings)
    elif scenario == 'sosjweguzeaz':
        assert diff['status'] == 'different'
        assert diff['substitutions'][0]['cited_position'] == 7
        assert result['status'] == 'error'
    elif scenario in {'order', 'truncated'}:
        assert diff['status'] == 'confirmed'
        assert not findings
        assert result['status'] == 'verified'
    else:
        assert diff['status'] == 'uncertain'
        assert result['status'] == 'warning'
        assert all(issue.get('correction_supported') is False for issue in findings)


def test_a_late_author_change_requires_a_fresh_bulk_verdict_without_journal_fields():
    before = {'title': 'Complete author evidence in psomobojrook research', 'authors': deepcopy(FULL), 'year': 2024}
    after = deepcopy(before)
    after['authors'][7] = 'Wendy Wrong'
    cache = BulkVerificationCache()
    cache.put(before, ([], 'https://example.org/paper', {'authors': FULL}))

    assert cache.get(after) is None


def test_changing_explicit_truncation_requires_a_fresh_bulk_verdict():
    before = {'title': 'Complete author evidence in psomobojrook research', 'authors': ['Ada Alpha'], 'year': 2024}
    after = {**before, 'authors': ['Ada Alpha', 'et al.']}
    cache = BulkVerificationCache()
    cache.put(before, ([], 'https://example.org/paper', {'authors': FULL}))

    assert cache.get(after) is None
