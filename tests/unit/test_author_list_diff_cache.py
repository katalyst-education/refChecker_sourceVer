"""Cached author checks retain the shared full-list comparison and uncertainty."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest

from backend import database
from backend.refchecker_wrapper import ProgressRefChecker, _cached_author_evidence, _diff_cited_vs_truth
from backend.reference_result import project_verification_result
from refchecker.utils.author_lists import diff_author_lists
from refchecker.utils.contributors import assess_contributors
from refchecker.utils.verification_cache import build_verification_cache_key


FULL = ['Ada Alpha', 'Ben Bravo', 'Cara Charlie', 'Dan Delta',
        'Eva Echo', 'Finn Foxtrot', 'Gina Golf', 'Hugo Hotel']
REFERENCE = {'title': 'Full author evidence in psomobojrook research', 'authors': FULL, 'year': 2024}


def _author_findings(findings):
    return [finding for finding in findings if str(finding.get('warning_type') or finding.get('error_type')).lower()
            in {'author', 'authors'}]


@pytest.mark.parametrize('scenario', ['late_sosjweguzeaz', 'etal', 'partial', 'unknown_role'])
def test_cached_author_comparison_uses_the_same_shared_findings(scenario):
    cited = deepcopy(REFERENCE)
    truth = deepcopy(REFERENCE)
    if scenario == 'late_sosjweguzeaz':
        cited['authors'][7] = 'Helen Wrong'
    elif scenario == 'etal':
        cited['authors'] = [FULL[0], 'et al.']
    elif scenario == 'partial':
        truth['authors'] = FULL[:3]
        truth['author_list_complete'] = False
    else:
        truth['authors'] = [{'name': FULL[0], 'role': 'aut', 'marc_tag': '100'},
                            {'name': FULL[1], 'marc_tag': '700'}]
        cited['authors'] = [FULL[0]]
    _, fresh = assess_contributors(cited, truth, [])
    errors, warnings = _diff_cited_vs_truth(cited, truth)
    assert _author_findings([*errors, *warnings]) == _author_findings(fresh)


def test_legacy_surname_commas_retain_explicit_uncertainty():
    cited = {'authors': ['Smith, John', 'Doe, Jane']}
    errors, warnings = _diff_cited_vs_truth(cited, {'authors': 'Jones, Mary, Doe, Jane'})
    assert not errors
    assert len(warnings) == 1
    assert warnings[0]['metadata_classification'] == 'author_list_unverified'
    assert warnings[0]['correction_supported'] is False
    assert warnings[0]['actual_value'] == 'Jones, Mary, Doe, Jane'


def test_cached_evidence_restores_completeness_and_contributor_roles():
    diff = {'actual_authors': FULL, 'actual_complete': False, 'actual_truncated': True}
    roles = [{'name': FULL[0], 'role': 'aut'}, {'name': FULL[1], 'role': 'ths'}]
    truth = _cached_author_evidence({'author_list_diff': diff, 'contributors': roles,
                                    'contributor_assessment': {'status': 'resolved'}})
    assert truth['authors'] == FULL
    assert truth['author_list_complete'] is False
    assert truth['contributors'] == roles
    assert truth['_contributor_assessment'] == {'status': 'resolved'}


async def _replay(monkeypatch, cited, cached, fresh=None, strict=False):
    mock_db = Mock()
    mock_db.lookup_verified_reference = AsyncMock(return_value=deepcopy(cached) if strict else None)
    mock_db.find_verified_by_fuzzy = AsyncMock(return_value=deepcopy(cached))
    monkeypatch.setattr(database, 'db', mock_db)
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker._check_cancelled = AsyncMock()
    checker.emit_progress = AsyncMock()
    checker._add_citation_comparisons = AsyncMock(side_effect=lambda _reference, result: result)
    checker._check_reference_sync = Mock(return_value=deepcopy(fresh))
    result = await checker._check_single_reference_with_limit(cited, 0, 1, asyncio.get_running_loop(),
                                                             limiter=asyncio.Semaphore(1))
    return result, checker


def _cached(cited_snapshot, canonical=FULL):
    result = {**deepcopy(REFERENCE), 'status': 'verified', 'errors': [], 'warnings': [],
              'cited_metadata': deepcopy(cited_snapshot), 'verified_authors': deepcopy(canonical),
              'verification_cache_key': build_verification_cache_key(cited_snapshot)}
    return {**deepcopy(REFERENCE), 'authors': ', '.join(FULL), 'result': result, '_fuzzy_match_score': 0.95}


def _fresh_author_result(cited, truth):
    data, findings = assess_contributors(cited, truth, [])
    return project_verification_result(cited, data, findings, 'https://example.org/paper', enrich_enabled=False)


def test_fuzzy_author_change_gets_a_fresh_complete_author_assessment(monkeypatch):
    cited = deepcopy(REFERENCE)
    cited['authors'][7] = 'Helen Wrong'
    cached = _cached(REFERENCE)
    fresh = _fresh_author_result(cited, REFERENCE)
    result, checker = asyncio.run(_replay(monkeypatch, cited, cached, fresh))
    checker._check_reference_sync.assert_called_once_with(cited, 1)
    assert result['status'] == 'error'
    assert result['author_list_diff'] == diff_author_lists(cited, REFERENCE)
    assert result['author_list_diff']['substitutions'][0]['cited_position'] == 8
    assert result['authors'] == cited['authors']
    assert 'authors' not in (result.get('corrected_reference') or {})


def test_fuzzy_etal_variant_is_checked_with_its_current_truncation(monkeypatch):
    cited = {**deepcopy(REFERENCE), 'authors': [FULL[0], 'et al.']}
    fresh = _fresh_author_result(cited, REFERENCE)
    result, checker = asyncio.run(_replay(monkeypatch, cited, _cached(REFERENCE), fresh))
    checker._check_reference_sync.assert_called_once_with(cited, 1)
    assert result['status'] == 'verified'
    assert result['author_list_diff']['cited_truncated'] is True
    assert result['authors'] == cited['authors']
    assert 'authors' not in (result.get('corrected_reference') or {})


def test_changed_fuzzy_citation_with_legacy_flat_authors_gets_fresh_check(monkeypatch):
    cited = deepcopy(REFERENCE)
    cited['authors'][7] = 'Helen Wrong'
    cached = _cached(REFERENCE)
    cached['result'].pop('verified_authors')
    fresh = {**cited, 'status': 'error', 'errors': [{'error_type': 'author', 'error_details': 'fresh finding'}]}
    result, checker = asyncio.run(_replay(monkeypatch, cited, cached, fresh))
    checker._check_reference_sync.assert_called_once_with(cited, 1)
    assert result == fresh


def test_fuzzy_partial_author_record_keeps_the_shared_uncertainty(monkeypatch):
    snapshot = {**deepcopy(REFERENCE), 'authors': FULL[:3]}
    cached = _cached(snapshot, canonical=FULL[:3])
    cached['result']['author_list_diff'] = {'actual_authors': FULL[:3], 'actual_complete': False,
                                           'actual_truncated': True}
    fresh = _fresh_author_result(REFERENCE, {**snapshot, 'author_list_complete': False})
    result, checker = asyncio.run(_replay(monkeypatch, REFERENCE, cached, fresh))
    checker._check_reference_sync.assert_called_once_with(REFERENCE, 1)
    assert result['status'] == 'warning'
    assert result['author_list_diff']['status'] == 'uncertain'
    assert result['author_list_diff']['actual_truncated'] is True
    assert result['warnings'][0]['metadata_classification'] == 'author_list_unverified'
    assert 'authors' not in (result.get('corrected_reference') or {})


def test_fuzzy_unknown_contributor_roles_remain_uncertain(monkeypatch):
    cached = _cached(REFERENCE, canonical=[FULL[0]])
    cached['result']['contributors'] = [
        {'name': FULL[0], 'marc_tag': '100', 'role': 'aut'},
        {'name': FULL[1], 'marc_tag': '700'},
    ]
    cached['result']['contributor_assessment'] = {'status': 'uncertain'}
    cited = {**deepcopy(REFERENCE), 'authors': [FULL[0]]}
    fresh = _fresh_author_result(cited, {'authors': deepcopy(cached['result']['contributors'])})
    result, checker = asyncio.run(_replay(monkeypatch, cited, cached, fresh))
    checker._check_reference_sync.assert_called_once_with(cited, 1)
    assert result['status'] == 'warning'
    assert result['author_list_diff']['reason'] == 'contributor_roles_unverified'
    assert result['warnings'][0]['metadata_classification'] == 'contributor_role_unverified'
    assert 'authors' not in (result.get('corrected_reference') or {})


@pytest.mark.parametrize('strict', [False, True])
def test_identical_cited_snapshot_preserves_the_original_findings(monkeypatch, strict):
    cached = _cached(REFERENCE)
    original = {'error_type': 'author', 'error_details': 'Original complete author finding',
                'metadata_classification': 'author_list_mismatch', 'correction_supported': False}
    cached['result'].update(status='error', errors=[original])
    cached['result'].pop('verified_authors')
    if strict:
        cached.pop('_fuzzy_match_score')
    result, checker = asyncio.run(_replay(monkeypatch, REFERENCE, cached, strict=strict))
    checker._check_reference_sync.assert_not_called()
    assert result['status'] == 'error'
    assert result['errors'] == [original]


CHANGED_CITATION_FIELDS = [
    ('doi', '10.1000/first', '10.1000/second'),
    ('pmid', '12345678', '87654321'),
    ('arxiv_id', '2101.01234v1', '2101.01234v2'),
    ('url', 'https://arxiv.org/abs/2101.01234v1', 'https://arxiv.org/abs/2101.01234v2'),
    ('type', 'journal-article', 'preprint'),
    ('bibtex_type', 'article', 'inproceedings'),
    ('externalIds', {'DOI': '10.1000/first'}, {'DOI': '10.1000/second'}),
    ('extraction_provenance', {}, {'review': {'title': {'source': 'Original title', 'parsed': 'Parsed title'}}}),
]


@pytest.mark.parametrize('strict', [False, True], ids=['fuzzy', 'strict'])
@pytest.mark.parametrize('field,before,after', CHANGED_CITATION_FIELDS)
def test_parallel_wrapper_requires_current_citation_fingerprint(monkeypatch, strict, field, before, after):
    original = {**deepcopy(REFERENCE), field: before}
    cited = {**deepcopy(REFERENCE), field: after}
    cached = _cached(original)
    if strict:
        cached.pop('_fuzzy_match_score')
    fresh = {**deepcopy(cited), 'status': 'unverified', 'errors': [], 'warnings': [],
             'fresh_result': True}
    result, checker = asyncio.run(_replay(monkeypatch, cited, cached, fresh, strict=strict))
    checker._check_reference_sync.assert_called_once_with(cited, 1)
    assert result == fresh
    assert not result.get('from_cache')
    assert not result.get('from_fuzzy_cache')


@pytest.mark.parametrize('field,before,after', CHANGED_CITATION_FIELDS)
def test_direct_async_wrapper_requires_current_citation_fingerprint(monkeypatch, field, before, after):
    original = {**deepcopy(REFERENCE), field: before}
    cited = {**deepcopy(REFERENCE), field: after}
    cached = _cached(original)
    mock_db = Mock(lookup_verified_reference=AsyncMock(return_value=cached))
    monkeypatch.setattr(database, 'db', mock_db)
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    data = {'title': cited['title'], 'authors': FULL}
    checker._verify_reference = Mock(return_value=(data, [], 'https://example.org/paper'))
    fresh = {**deepcopy(cited), 'status': 'verified', 'fresh_result': True}
    checker._format_verification_result = Mock(return_value=fresh)
    result = asyncio.run(checker._check_reference(cited, 1))
    checker._verify_reference.assert_called_once_with(cited)
    checker._format_verification_result.assert_called_once_with(cited, 1, data, [], 'https://example.org/paper')
    assert result == fresh


def test_direct_async_wrapper_reuses_an_identical_fingerprint(monkeypatch):
    mock_db = Mock(lookup_verified_reference=AsyncMock(return_value=_cached(REFERENCE)))
    monkeypatch.setattr(database, 'db', mock_db)
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker._verify_reference = Mock()
    result = asyncio.run(checker._check_reference(deepcopy(REFERENCE), 1))
    checker._verify_reference.assert_not_called()
    assert result['from_cache'] is True
    assert result['verification_cache_key'] == build_verification_cache_key(REFERENCE)
