"""Coordinate outcomes, field warnings, and caches agree across execution paths."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from backend.reference_result import project_verification_result
from refchecker.checkers.crossref import CrossRefReferenceChecker
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.utils import provider_http


TITLE = 'Duzsebeig bogwuobg for cchlsebnule silicon segoh cells'
CITED = {'title': TITLE, 'authors': ['A. Silva'], 'year': 2021,
         'venue': 'Journal of Thin Fukgd', 'volume': '65', 'issue': '3', 'pages': '239–248'}
WORK = {'DOI': '10.1234/silicon-bogwuobg', 'title': [TITLE],
        'author': [{'given': 'Ana', 'family': 'Silva'}],
        'published': {'date-parts': [[2021]]}, 'container-title': ['Journal of Thin Fukgd'],
        'type': 'journal-article', 'volume': '65', 'issue': '3', 'page': '239-248'}


def hybrid(monkeypatch, records):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_cross_verify_secondary', lambda *_: None)
    monkeypatch.setattr('refchecker.utils.publication_years.reconcile_publication_year', lambda ref, data, errors: (data, errors))
    checker = EnhancedHybridReferenceChecker(enable_openalex=False, enable_arxiv_citation=False)
    checker.crossref = CrossRefReferenceChecker()
    checker.crossref.search_works = Mock(return_value=[])
    checker.crossref.search_works_bibliographic = Mock(side_effect=lambda *_args, **_kwargs: deepcopy(records))
    return checker


@pytest.mark.parametrize('records,status,reason,row_status', [
    ([], 'no_match', 'locator_no_match', 'unverified'),
    # One deposited record confirms the cited coordinates under another title:
    # the row is an error that names that title.
    ([{**WORK, 'title': ['Mechanical properties of sfaap']}], 'locator_collision', 'locator_collision', 'error'),
    ([WORK, {**WORK, 'DOI': '10.1234/second'}], 'ambiguous', 'locator_ambiguous', 'unverified'),
])
def test_unresolved_coordinate_outcomes_survive_hybrid_and_projection(monkeypatch, records, status, reason, row_status):
    checker = hybrid(monkeypatch, records)
    data, findings, url = checker.verify_reference(deepcopy(CITED))
    assert data is None
    outcome = next(finding for finding in findings if finding.get('verification_reason') == reason)
    assert outcome['locator_recovery']['status'] == status
    assert 'checker failures:' not in outcome['error_details']
    assert 'All available checkers failed' not in outcome['error_details']
    assert checker.crossref.search_works_bibliographic.call_count <= 2
    projected = project_verification_result(CITED, data, findings, url, enrich_enabled=False)
    assert projected['status'] == row_status
    assert projected['locator_recovery']['status'] == status
    assert projected['errors'][0]['locator_recovery']['status'] == status


@pytest.mark.parametrize('records,status,reason', [
    ([], 'no_match', 'provider_failure'),
    ([{**WORK, 'title': ['Mechanical properties of sfaap']}], 'locator_collision', 'locator_collision'),
    ([WORK, {**WORK, 'DOI': '10.1234/second'}], 'ambiguous', 'locator_ambiguous'),
])
def test_only_a_missing_coordinate_match_stays_open_when_the_cited_page_was_not_asked(monkeypatch, records, status, reason):
    """In a scan the cooldown of OpenReview refuses the page; records found at the coordinates remain the result."""
    checker = hybrid(monkeypatch, records)
    scan = provider_http.ScanRetryAfter()
    scan.note('openreview', 3600)
    with scan.track():
        _, findings, _ = checker.verify_reference({**CITED, 'cited_url': 'https://openreview.net/forum?id=fixture'})
    assert findings[0]['verification_reason'] == reason
    assert findings[0]['locator_recovery']['status'] == status
    assert ('sources_failed' in findings[0]) is (reason == 'provider_failure')


@pytest.mark.parametrize('force_all', [False, True])
def test_relaxed_wrong_author_and_year_recovery_passes_identity_gates(monkeypatch, force_all):
    checker = hybrid(monkeypatch, [WORK])
    reference = {**CITED, 'authors': ['B. Different'], 'year': 1992}
    data, findings, url = checker.verify_reference(reference, force_all_databases=force_all)
    assert data['DOI'] == WORK['DOI']
    assert data['_locator_recovery']['relaxed'] is True
    assert checker._assess_candidate_identity(reference, data)['status'] == 'same_work'
    assert not checker._is_wrong_paper_match(reference, data, findings, 'crossref')
    kinds = {finding.get('warning_type') or finding.get('error_type') for finding in findings}
    assert 'year' in kinds and any(kind.startswith('author') for kind in kinds)
    projected = project_verification_result(reference, data, findings, url, enrich_enabled=False)
    assert projected['locator_recovery']['status'] == 'supported_recovery'


def test_coordinate_warning_and_correction_reach_every_execution_path(monkeypatch):
    from backend.refchecker_wrapper import ProgressRefChecker
    from refchecker.core import bulk_pipeline
    from refchecker.core.refchecker import ArxivReferenceChecker

    checker = hybrid(monkeypatch, [WORK])
    checker.crossref.get_work_by_doi = Mock(return_value={**WORK, 'title': TITLE})
    cited = {**CITED, 'doi': WORK['DOI'], 'pages': '239–999'}
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = checker, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = checker
    errors, url, data = cli.verify_reference(None, dict(cited))
    assert web._verify_reference(dict(cited)) == (data, errors, url)
    assert len([finding for finding in errors if finding.get('warning_type') == 'pages']) == 1
    projected = project_verification_result(cited, data, errors, url, enrich_enabled=False)
    assert projected['status'] == 'warning'
    assert projected['corrected_reference']['pages'] == '239-248'
    assert projected['warnings'][0]['ref_pages_correct'] == '239-248'
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    cache = BulkVerificationCache()
    bulk_pipeline._verify_bibliography_silent(cli, None, [dict(cited)], False, cache)
    assert record.call_args.kwargs['verified_data'] == data
    assert cache.get({**cited, 'pages': '239–248'}) is None


@pytest.mark.parametrize('field,value', [('pages', '239-999'), ('issue', '4'), ('volume', '66'), ('article_number', 'e1234')])
def test_coordinate_changes_never_reuse_bulk_verdicts(field, value):
    cache = BulkVerificationCache()
    cache.put(CITED, ('findings', 'url', 'data'))
    assert cache.get({**CITED, field: value}) is None


def test_partial_coordinates_and_source_reviews_are_part_of_cache_identity():
    cache = BulkVerificationCache()
    cited = {key: value for key, value in CITED.items() if key not in {'pages', 'issue'}}
    cache.put(cited, ('findings', 'url', 'data'))
    assert cache.get({**cited, 'volume': '66'}) is None
    assert cache.get({**cited, 'venue': 'Another Journal'}) is None
    assert cache.get({**cited, 'extraction_provenance': {'review': {'volume': {'parsed': '65', 'source': '66'}}}}) is None


def test_sparse_other_provider_metadata_does_not_invent_coordinate_conflicts(monkeypatch):
    checker = hybrid(monkeypatch, [])
    data = {'title': TITLE, 'authors': ['Ana Silva'], 'year': 2021, 'venue': 'Journal of Thin Fukgd'}
    monkeypatch.setattr(checker, '_verify_reference_core', lambda _ref: (dict(data), [], None))
    verified, findings, _ = checker.verify_reference(dict(CITED))
    assert findings == []
    assert all(item['status'] in {'unknown', 'not_cited'} for item in verified['_publication_field_assessment'])


@pytest.mark.parametrize('records', [[], [{**WORK, 'title': ['Mechanical properties of sfaap']}],
                                     [WORK, {**WORK, 'DOI': '10.1234/second'}]])
def test_unresolved_locator_findings_have_cli_webui_and_bulk_parity(monkeypatch, records):
    from backend.refchecker_wrapper import ProgressRefChecker
    from refchecker.core import bulk_pipeline
    from refchecker.core.refchecker import ArxivReferenceChecker

    checker = hybrid(monkeypatch, records)
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = checker, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = checker
    errors, url, data = cli.verify_reference(None, dict(CITED))
    assert data is None
    assert web._verify_reference(dict(CITED)) == (data, errors, url)
    assert errors[0]['locator_recovery']['status']
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(cli, None, [dict(CITED)], False, BulkVerificationCache())
    assert record.call_args.args[3] == errors


def test_locator_collision_allows_another_provider_to_identify_the_work(monkeypatch):
    checker = hybrid(monkeypatch, [{**WORK, 'title': ['Mechanical properties of sfaap']}])
    other = Mock()
    other.verify_reference.return_value = ({
        'title': TITLE, 'authors': ['Ana Silva'], 'year': 2021,
        'venue': CITED['venue'], 'doi': WORK['DOI'],
        'journal': {'volume': '65', 'issue': '3', 'pages': '239-248'},
    }, [], None)
    checker.semantic_scholar = other
    data, findings, _ = checker.verify_reference(dict(CITED))
    assert data['doi'] == WORK['DOI']
    assert findings == []
    other.verify_reference.assert_called_once()


def test_other_provider_coordinates_receive_the_same_field_audit(monkeypatch):
    checker = hybrid(monkeypatch, [])
    data = {'title': TITLE, 'authors': ['Ana Silva'], 'year': 2021,
            'biblio': {'volume': '65', 'issue': '3', 'first_page': '239', 'last_page': '248'}}
    monkeypatch.setattr(checker, '_verify_reference_core', lambda _ref: (dict(data), [], None))
    _, findings, _ = checker.verify_reference({**CITED, 'pages': '239-999'})
    assert len([finding for finding in findings if finding.get('warning_type') == 'pages']) == 1


def test_direct_doi_also_reports_a_conflicting_journal(monkeypatch):
    checker = hybrid(monkeypatch, [])
    checker.crossref.get_work_by_doi = Mock(return_value={**WORK, 'title': TITLE})
    cited = {**CITED, 'doi': WORK['DOI'], 'venue': 'A different journal'}
    data, findings, _ = checker.verify_reference(cited)
    assert data['DOI'] == WORK['DOI']
    assert any(finding.get('warning_type') == 'venue' for finding in findings)
