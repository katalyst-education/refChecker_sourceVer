"""Batch metadata follows the shared verifier or leaves ordinary checks pending."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core import bulk_pipeline
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.core.refchecker import ArxivReferenceChecker


REFERENCE = {'title': 'Thin film crystallization in silicon', 'authors': ['John Smith'],
             'year': 2020, 'venue': 'Segoh Research', 'doi': '10.1000/original', 'volume': '12', 'pages': '123–129'}
METADATA = {**REFERENCE, 'authors': [{'name': 'John Smith'}], 'paperId': 'test-paper',
            'url': 'https://www.semanticscholar.org/paper/test-paper'}


class Provider:
    database_label = 'Semantic Scholar'

    def __init__(self, metadata):
        self.metadata, self.calls = deepcopy(metadata), []

    def verify_reference(self, reference):
        self.calls.append(deepcopy(reference))
        return deepcopy(self.metadata), [], METADATA['url']


@pytest.fixture
def checker(monkeypatch):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_args, **_kwargs: None)
    hybrid = EnhancedHybridReferenceChecker()
    hybrid._cross_verify_secondary = Mock()
    hybrid._wait_or_cancel = Mock()
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel, cli.db_path = hybrid, False, None
    return cli


def _batch_response(monkeypatch, metadata):
    response = Mock(status_code=200)
    response.json.return_value = [deepcopy(metadata)]
    request = Mock(return_value=response)
    monkeypatch.setattr('requests.post', request)
    return request


def test_complete_batch_result_matches_ordinary_shared_verification(checker, monkeypatch):
    provider = Provider(METADATA)
    checker.non_arxiv_checker.semantic_scholar = provider
    expected = checker.verify_reference(None, deepcopy(REFERENCE))
    assert len(provider.calls) == 1
    request = _batch_response(monkeypatch, METADATA)
    cache = BulkVerificationCache()

    assert bulk_pipeline._batch_prefetch_ss_metadata([deepcopy(REFERENCE)], checker, cache) == 1
    assert cache.get(REFERENCE) == expected
    request.assert_called_once()
    # The seeded candidate passed the same core verifier without another
    # request to the original provider.
    assert len(provider.calls) == 1
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(checker, None, [deepcopy(REFERENCE)], False, cache)
    assert record.call_args.args[3] == expected[0]
    assert record.call_args.kwargs['verified_data'] == expected[2]
    assert len(provider.calls) == 1


@pytest.mark.parametrize('scenario', ['identifier_conflict', 'missing_pages', 'wrong_work', 'year_difference', 'book_review'])
def test_ambiguous_batch_records_continue_through_the_normal_path(checker, monkeypatch, scenario):
    cited, metadata = deepcopy(REFERENCE), deepcopy(METADATA)
    if scenario == 'identifier_conflict':
        cited['pmid'] = metadata['pmid'] = '123'
        metadata['doi'] = '10.1000/different'
    elif scenario == 'missing_pages':
        metadata.pop('pages')
    elif scenario == 'wrong_work':
        metadata['doi'] = '10.1000/different'
        metadata['title'] = 'A completely different publication'
    elif scenario == 'year_difference':
        metadata['year'] = 2018
    else:
        cited['type'], metadata['type'] = 'whole-book', 'book-review'
    provider = Provider(metadata)
    checker.non_arxiv_checker.semantic_scholar = provider
    expected = checker.verify_reference(None, deepcopy(cited))
    calls_before = len(provider.calls)
    _batch_response(monkeypatch, metadata)
    cache = BulkVerificationCache()

    assert bulk_pipeline._batch_prefetch_ss_metadata([deepcopy(cited)], checker, cache) == 0
    assert cache.get(cited) is None
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(checker, None, [deepcopy(cited)], False, cache)
    assert record.call_args.args[3] == expected[0]
    assert record.call_args.kwargs['verified_data'] == expected[2]
    assert len(provider.calls) > calls_before


def test_batch_prefetch_keeps_multi_provider_selection_in_the_normal_pipeline(checker, monkeypatch):
    checker.non_arxiv_checker.semantic_scholar = Provider(METADATA)
    checker.non_arxiv_checker.crossref = Provider(METADATA)
    request = _batch_response(monkeypatch, METADATA)
    cache = BulkVerificationCache()
    assert bulk_pipeline._batch_prefetch_ss_metadata([deepcopy(REFERENCE)], checker, cache) == 0
    assert cache.get(REFERENCE) is None
    request.assert_not_called()


def test_version_sensitive_citations_remain_in_the_normal_pipeline(checker, monkeypatch):
    checker.non_arxiv_checker.semantic_scholar = Provider(METADATA)
    request = _batch_response(monkeypatch, METADATA)
    cache = BulkVerificationCache()
    cited = {**REFERENCE, 'arxiv_id': '2001.00001'}
    assert bulk_pipeline._batch_prefetch_ss_metadata([cited], checker, cache) == 0
    assert cache.get(cited) is None
    request.assert_not_called()


def test_unfinished_citations_keep_structural_findings_through_the_normal_pipeline(checker, monkeypatch):
    checker.non_arxiv_checker.semantic_scholar = Provider(METADATA)
    request = _batch_response(monkeypatch, METADATA)
    cache = BulkVerificationCache()
    cited = {**REFERENCE, 'raw_text': '[1] J. Smith, “Thin film crystallization in silicon,” Segoh Research, 2020, p. XXXX.'}
    assert bulk_pipeline._batch_prefetch_ss_metadata([deepcopy(cited)], checker, cache) == 0
    request.assert_not_called()
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(checker, None, [deepcopy(cited)], False, cache)
    findings = record.call_args.args[3]
    assert any(finding.get('error_type') == 'citation_placeholder' for finding in findings)
