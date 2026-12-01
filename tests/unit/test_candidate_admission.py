"""Identity conflicts stay visible throughout provider, fallback and shared paths."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from backend.refchecker_wrapper import ProgressRefChecker
from backend.reference_status import classify_verification_result
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core import bulk_pipeline
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.candidate_identity import assess_document_type_compatibility, assess_identifier_consistency


REFERENCE = {'title': 'Thin film crystallization in silicon', 'authors': ['John Smith'],
             'year': 2020, 'doi': '10.1000/a', 'pmid': '123'}


class CandidateProvider:
    database_label = 'Semantic Scholar'

    def __init__(self, data, findings=None):
        self.data, self.findings = data, findings or []

    def verify_reference(self, _reference):
        return deepcopy(self.data), deepcopy(self.findings), 'https://example.org/work'


@pytest.fixture
def checker(monkeypatch):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    checker = EnhancedHybridReferenceChecker()
    checker._cross_verify_secondary = Mock()
    checker._wait_or_cancel = Mock()
    return checker


def test_identifier_assessment_preserves_mixed_agreement():
    assessment = assess_identifier_consistency({'doi': '10.1000/a', 'pmid': '123'},
                                              {'doi': '10.1000/b', 'pmid': '123'})
    assert assessment['status'] == 'conflict'
    assert assessment['matching'] == ['pmid']
    assert assessment['authoritative_conflicts'] == ['doi']
    assert assessment['identifiers'][0] == {'kind': 'doi', 'cited': '10.1000/a',
                                          'actual': '10.1000/b', 'status': 'different'}


@pytest.mark.parametrize('force_all', [False, True])
@pytest.mark.parametrize('conflict_kind', ['doi', 'pmid', 'arxiv'])
def test_matching_identifier_cannot_hide_another_conflict(checker, force_all, conflict_kind):
    reference = deepcopy(REFERENCE)
    actual = deepcopy(reference)
    if conflict_kind == 'doi':
        actual['doi'] = '10.1000/b'
    elif conflict_kind == 'pmid':
        actual['pmid'] = '456'
    else:
        reference['arxiv_id'], actual['arxiv_id'] = '2001.00001', '2001.00002'
    checker.semantic_scholar = CandidateProvider(actual)

    data, findings, url = checker.verify_reference(reference, force_all_databases=force_all)

    assert data is not None
    conflict = next(issue for issue in findings if issue.get('warning_type') == 'identifier_conflict')
    assert conflict['identifier_assessment']['authoritative_conflicts'] == [conflict_kind]
    assert conflict['correction_supported'] is False
    assert conflict['requires_user_confirmation'] is True
    assert classify_verification_result(reference, data, findings, url)[0] == ('error' if conflict_kind == 'arxiv' else 'warning')


def test_doi_resolver_url_participates_in_identity_guard(checker):
    reference = {**REFERENCE, 'doi': None, 'url': 'https://doi.org/10.1000/alpha'}
    actual = {**REFERENCE, 'doi': '10.1000/beta'}
    data, findings, _ = checker._admit_candidate(reference, actual, [])
    assert data['_candidate_identity_assessment']['status'] == 'same_work_identifier_conflict'
    assert findings[0]['warning_type'] == 'identifier_conflict'


@pytest.mark.parametrize('force_all', [False, True])
def test_openreview_search_uses_the_same_candidate_gate(checker, force_all):
    reference = {**REFERENCE, 'pmid': None, 'venue': 'ICLR'}
    provider = Mock(spec=['is_openreview_reference', 'verify_reference_by_search'])
    provider.is_openreview_reference.return_value = False
    provider.verify_reference_by_search.return_value = (
        {**reference, 'title': 'A completely unrelated candidate', 'doi': '10.1000/b'},
        [], 'https://openreview.net/forum?id=other',
    )
    checker.openreview = provider

    data, findings, _ = checker.verify_reference(reference, force_all_databases=force_all)

    assert data is None
    assert any(issue.get('error_type') == 'unverified' for issue in findings)
    provider.verify_reference_by_search.assert_called_once()


def test_conflicting_ids_have_cli_web_search_all_and_bulk_parity(checker, monkeypatch):
    candidate = {**REFERENCE, 'doi': '10.1000/b'}
    checker.semantic_scholar = CandidateProvider(candidate)
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = checker, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = checker

    findings, url, data = cli.verify_reference(None, deepcopy(REFERENCE))
    web_data, web_findings, web_url = web._verify_reference_body(deepcopy(REFERENCE))
    assert (web_data, web_findings, web_url) == (data, findings, url)
    assert checker.verify_reference(deepcopy(REFERENCE), force_all_databases=True) == (data, findings, url)
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(REFERENCE)], False, BulkVerificationCache())
    assert record.call_args.kwargs['verified_data'] == data
    assert record.call_args.args[3] == findings


@pytest.mark.parametrize('cited_type,actual_type', [
    ('phdthesis', 'journal-article'), ('book', 'book-chapter'), ('article', 'monograph'),
])
def test_explicit_incompatible_types_require_the_right_work(checker, cited_type, actual_type):
    reference = {'title': REFERENCE['title'], 'authors': ['John Smith'], 'bibtex_type': cited_type}
    candidate = {**reference, 'type': actual_type, 'bibtex_type': None}
    assert assess_document_type_compatibility(reference, candidate)['status'] == 'incompatible'
    data, findings, identity = checker._admit_candidate(reference, candidate, [])
    assert data is None
    assert identity['status'] == 'wrong_match'


def test_same_doi_with_conflicting_work_type_stays_under_review(checker):
    reference = {**REFERENCE, 'bibtex_type': 'phdthesis'}
    actual = {**REFERENCE, 'type': 'journal-article'}
    data, findings, _ = checker._admit_candidate(reference, actual, [])
    assert data['_candidate_identity_assessment']['status'] == 'same_work_type_conflict'
    assert findings[0]['warning_type'] == 'publication_type'
    assert findings[0]['correction_supported'] is False


@pytest.mark.parametrize('actual_type', ['journal-article', 'conference-paper', 'posted-content'])
def test_scholarly_version_types_remain_compatible(checker, actual_type):
    reference = {**REFERENCE, 'bibtex_type': 'article'}
    actual = {**REFERENCE, 'type': actual_type}
    data, findings, identity = checker._admit_candidate(reference, actual, [])
    assert data is not None
    assert identity['status'] == 'same_work'
    assert findings == []


def test_book_manifestation_identifiers_keep_existing_edition_policy(checker):
    reference = {'title': 'A complete reference handbook', 'authors': ['John Smith'],
                 'bibtex_type': 'book', 'isbn': '9780123456786'}
    candidate = {**reference, 'type': 'monograph', 'isbn': '9780123456793'}
    data, findings, identity = checker._admit_candidate(reference, candidate, [])
    assert data is not None
    assert identity['status'] == 'same_work_different_version'
    assert findings == []


@pytest.mark.parametrize('metadata_kind', ['web_metadata', 'github_metadata'])
def test_dedicated_url_verification_keeps_its_source_decision(checker, metadata_kind):
    reference = {'title': 'Project name', 'authors': ['John Smith'], 'url': 'https://example.org/project'}
    data = {'title': 'An extended description for the cited software project',
            'authors': ['John Smith'], metadata_kind: {'status_code': 200}}
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli._verify_reference_standard = Mock(return_value=([], reference['url'], data))
    findings, url, result = cli.verify_reference(None, reference)
    assert findings is None
    assert url == reference['url']
    assert result['_candidate_identity_assessment']['status'] == 'direct_source'


@pytest.mark.parametrize('scenario', ['different_doi', 'wrong_title', 'provider_finding', 'valid'])
def test_paperclip_secondary_confirmation_requires_supported_identity(checker, monkeypatch, scenario):
    primary = {**REFERENCE, '_matched_database': 'CrossRef'}
    candidate = deepcopy(REFERENCE)
    findings = []
    if scenario == 'different_doi':
        candidate['doi'] = '10.1000/b'
    elif scenario == 'wrong_title':
        candidate = {'title': 'Unrelated publication', 'authors': ['Other Person']}
    elif scenario == 'provider_finding':
        findings = [{'error_type': 'doi', 'error_details': 'DOI mismatch'}]
    checker.paperclip = CandidateProvider(candidate, findings)
    response = Mock(status_code=200)
    response.json.return_value = {'results': {'bindings': []}}
    monkeypatch.setattr('requests.get', Mock(return_value=response))
    EnhancedHybridReferenceChecker._cross_verify_secondary(checker, primary, REFERENCE)
    assert ('Paperclip' in primary['_verified_by']) is (scenario == 'valid')
    assessment = primary['_source_confirmation_assessments'][0]
    assert assessment['source'] == 'Paperclip'
    assert assessment['verification_scope'] == 'work_identity'


def test_wikidata_doi_presence_has_an_explicit_evidence_scope(checker, monkeypatch):
    primary = {**REFERENCE, '_matched_database': 'CrossRef'}
    response = Mock(status_code=200)
    response.json.return_value = {'results': {'bindings': [{'work': {'value': 'https://www.wikidata.org/entity/Q1'}}]}}
    monkeypatch.setattr('requests.get', Mock(return_value=response))
    EnhancedHybridReferenceChecker._cross_verify_secondary(checker, primary, REFERENCE)
    assert primary['_verified_by'] == ['CrossRef']
    assert primary['_source_confirmation_assessments'] == [{
        'source': 'Wikidata', 'status': 'identifier_present',
        'verification_scope': 'identifier_presence', 'identifiers': {'doi': REFERENCE['doi']},
    }]


@pytest.mark.parametrize('title,authors', [
    ('Glow Dajhlosna Ondatah Emission Spongfodkolj: A Practical Guide', ['T. Nicop', 'R. Puwgarn']),
    ('Critical Pkecotunu at Surfaces and Ibpenfatuk: Evanescent X-Ray and Neiprep Shudbigipz', ['H. Desbr']),
    ('Esunzsomfvobigp of Sodakc: Ondatah Properties of Egidmtirj in Matter', ['M. Ddepjad', 'G. Grükib']),
])
@pytest.mark.parametrize('review_type', ['book-review', 'BookReview'])
def test_a_review_of_a_cited_book_requires_its_own_identity(checker, title, authors, review_type):
    cited = {'title': title, 'authors': authors, 'type': 'whole-book'}
    review = {'title': title, 'authors': authors, 'type': review_type, 'doi': '10.1000/review'}
    data, findings, identity = checker._admit_candidate(cited, review, [])
    assert data is None
    assert identity['status'] == 'wrong_match'
    assert identity['type_assessment']['cited'] == 'whole-book'
    assert identity['type_assessment']['actual'] == 'book-review'


@pytest.mark.parametrize('force_all', [False, True])
def test_public_standard_entry_checks_specialized_source_candidates(checker, force_all):
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli._verify_reference_standard = Mock(return_value=(None, 'https://example.org/work', {**REFERENCE, 'doi': '10.1000/b'}))
    findings, _, data = cli.verify_reference_standard(None, deepcopy(REFERENCE), force_all_databases=force_all)
    assert data['_candidate_identity_assessment']['status'] == 'same_work_identifier_conflict'
    assert findings[0]['warning_type'] == 'identifier_conflict'
    cli._verify_reference_standard.assert_called_once()


def test_reconciliation_retains_wrong_work_classification_from_the_shared_guard(checker):
    cited = {'title': 'A shared generic scientific title', 'authors': ['John Smith'],
             'year': 2020, 'venue': 'Segoh Research'}
    actual = {'title': cited['title'], 'authors': ['Alice Brown'],
              'year': 2018, 'venue': 'Oceanography Letters'}
    evidence = checker._database_evidence('semantic_scholar', (actual, [], 'https://example.org/other'))
    data, findings, _ = checker._reconcile_database_evidence(cited, [evidence])
    assert data is None
    assert findings[0]['metadata_classification'] == 'all_candidates_wrong_match'


@pytest.mark.parametrize('source,value', [
    ('cited_url', 'https://arxiv.org/abs/2505.12081v3'),
    ('raw_text', 'Y. Liu et al. A reference. arXiv:2505.12081v3.'),
    ('venue', 'arXiv preprint arXiv:2505.12081'),
    ('journal', 'arXiv:2505.12081'),
    ('eprint', '2505.12081v2'),
    ('doi', '10.48550/arXiv.2505.12081'),
])
def test_explicit_arxiv_identifiers_survive_citation_field_variations(checker, source, value):
    assert checker._candidate_identifiers({source: value})['arxiv'] == '2505.12081'


def test_old_style_arxiv_text_retains_its_category(checker):
    assert checker._candidate_identifiers({'raw_text': 'Available as arXiv:hep-th/9901001v2.'})['arxiv'] == 'hep-th/9901001'


def test_arxiv_version_variations_keep_the_shared_work_identity(checker):
    cited = {'title': 'An earlier title for the same paper', 'cited_url': 'https://arxiv.org/abs/2505.12081v1'}
    actual = {'title': 'A revised title for this research work', 'url': 'https://arxiv.org/abs/2505.12081v5'}
    identity = checker._assess_candidate_identity(cited, actual)
    assert identity['status'] == 'same_work'
    assert identity['matching_identifiers'] == ['arxiv']
    assert identity['conflicting_identifiers'] == []
