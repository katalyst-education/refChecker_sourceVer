"""Bounded journal-coordinate recovery and explicit conflict reporting."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from refchecker.checkers.crossref import CrossRefReferenceChecker


TITLE = 'Duzsebeig bogwuobg for cchlsebnule silicon segoh cells'
CITED = {
    'title': TITLE,
    'authors': ['A. Silva'],
    'year': 2021,
    'journal': 'Journal of Thin Fukgd',
    'volume': '65',
    'issue': '3',
    'pages': '239–248',
}
WORK = {
    'DOI': '10.1234/silicon-bogwuobg',
    'title': [TITLE],
    'author': [{'given': 'Ana', 'family': 'Silva'}],
    'published': {'date-parts': [[2021]]},
    'container-title': ['Journal of Thin Fukgd'],
    'type': 'journal-article',
    'volume': '65',
    'issue': '3',
    'page': '239-248',
}


def checker_with_results(monkeypatch, *replies):
    checker = CrossRefReferenceChecker()
    calls = []
    responses = iter(replies)

    def search(query, year=None, limit=5):
        calls.append({'query': query, 'year': year, 'limit': limit})
        return deepcopy(next(responses, replies[-1] if replies else []))

    monkeypatch.setattr(checker, 'search_works_bibliographic', search)
    return checker, calls


def finding_kinds(findings):
    return {item.get('warning_type') or item.get('error_type') for item in findings}


def test_supported_strict_locator_stops_after_one_search(monkeypatch):
    checker, calls = checker_with_results(monkeypatch, [WORK])

    result = checker.recover_by_locator(dict(CITED))

    assert result.status == 'supported_recovery'
    assert result.work['DOI'] == WORK['DOI']
    assert not result.relaxed
    assert len(result.attempts) == len(calls) == 1
    assert calls[0]['year'] == 2021


@pytest.mark.parametrize('changes', [
    {'year': 1992},
    {'authors': ['B. Different']},
    {'year': 1992, 'authors': ['B. Different']},
])
def test_strong_title_and_coordinates_recover_wrong_year_or_author(monkeypatch, changes):
    checker, calls = checker_with_results(monkeypatch, [WORK], [WORK])

    result = checker.recover_by_locator({**CITED, **changes})

    assert result.status == 'supported_recovery'
    assert result.work['DOI'] == WORK['DOI']
    assert result.relaxed
    assert len(result.attempts) == len(calls) == 2
    assert calls[1] == {'query': calls[0]['query'], 'year': None, 'limit': 20}


def test_empty_searches_stop_at_the_bounded_second_attempt(monkeypatch):
    checker, calls = checker_with_results(monkeypatch, [], [])

    result = checker.recover_by_locator(dict(CITED))

    assert result.status == 'no_match'
    assert result.work is None
    assert result.reason
    assert len(calls) == 2


def test_matching_coordinates_with_a_different_title_report_collision(monkeypatch):
    different = {**WORK, 'title': ['Mechanical properties of sfaap at high temperature']}
    checker, calls = checker_with_results(monkeypatch, [different], [different])

    result = checker.recover_by_locator(dict(CITED))

    assert result.status == 'locator_collision'
    assert result.work is None
    assert result.candidates
    assert result.reason
    assert len(calls) <= 2


def test_coordinates_without_a_title_remain_ambiguous(monkeypatch):
    checker, calls = checker_with_results(monkeypatch, [WORK], [WORK])

    result = checker.recover_by_locator({**CITED, 'title': ''})

    assert result.status == 'ambiguous'
    assert result.work is None
    assert result.candidates
    assert len(calls) <= 2


def test_missing_authors_can_use_strong_title_and_coordinate_evidence(monkeypatch):
    checker, calls = checker_with_results(monkeypatch, [WORK], [WORK])

    result = checker.recover_by_locator({**CITED, 'authors': []})

    assert result.status == 'supported_recovery'
    assert result.work['DOI'] == WORK['DOI']
    assert result.relaxed
    assert len(calls) <= 2


def test_unrelated_records_at_other_coordinates_produce_no_match(monkeypatch):
    unrelated = {
        **WORK, 'DOI': '10.1234/sfaap', 'title': ['Mechanical properties of sfaap'],
        'container-title': ['Sfaap Research'], 'volume': '20', 'page': '1-10',
        'author': [{'given': 'Ben', 'family': 'Other'}],
    }
    checker, calls = checker_with_results(monkeypatch, [unrelated], [unrelated])

    result = checker.recover_by_locator(dict(CITED))

    assert result.status == 'no_match'
    assert result.work is None
    assert len(calls) <= 2


def test_repeated_case_variant_dois_represent_one_candidate(monkeypatch):
    checker, _ = checker_with_results(monkeypatch, [WORK, {**WORK, 'DOI': WORK['DOI'].upper()}])

    result = checker.recover_by_locator(dict(CITED))

    assert result.status == 'supported_recovery'
    assert result.work['DOI'].casefold() == WORK['DOI']


def test_distinct_matching_dois_remain_ambiguous(monkeypatch):
    matches = [WORK, {**WORK, 'DOI': '10.1234/second-silicon-work'}]
    checker, calls = checker_with_results(monkeypatch, matches, matches)

    result = checker.recover_by_locator(dict(CITED))

    assert result.status == 'ambiguous'
    assert result.work is None
    assert len(result.candidates) >= 2
    assert len(calls) <= 2


def test_book_record_with_matching_text_and_numbers_is_excluded(monkeypatch):
    book = {**WORK, 'type': 'book-chapter'}
    checker, calls = checker_with_results(monkeypatch, [book], [book])

    result = checker.recover_by_locator(dict(CITED))

    assert result.status == 'no_match'
    assert result.work is None
    assert len(calls) <= 2


def test_coordinate_and_title_match_without_a_doi_remains_ambiguous(monkeypatch):
    checker, _ = checker_with_results(monkeypatch, [{**WORK, 'DOI': None}])
    result = checker.recover_by_locator(dict(CITED))
    assert result.status == 'ambiguous'
    assert result.work is None


def test_conflicting_coordinates_on_title_hits_remain_available_for_review(monkeypatch):
    checker, _ = checker_with_results(monkeypatch, [], [])
    candidate = {**WORK, 'page': '999-1000'}
    monkeypatch.setattr(checker, 'search_works', lambda *_: [candidate])
    data, findings, _ = checker.verify_reference(dict(CITED))
    assert data is None
    assert findings[0]['verification_reason'] == 'locator_collision'
    assert findings[0]['locator_recovery']['candidates'][0]['doi'] == WORK['DOI']
    assert TITLE in findings[0]['error_details']


@pytest.mark.parametrize('changes', [
    {'volume': None},
    {'extraction_provenance': {'review': {'pages': {'parsed': '239–248', 'source': '240–248'}}}},
])
def test_ineligible_or_unresolved_coordinates_skip_locator_queries(monkeypatch, changes):
    checker, calls = checker_with_results(monkeypatch, [WORK])

    result = checker.recover_by_locator({**CITED, **changes})

    assert result.status == 'no_match'
    assert result.work is None
    assert calls == []


def test_recovered_wrong_year_survives_verification_with_a_year_finding(monkeypatch):
    checker, calls = checker_with_results(monkeypatch, [], [WORK])
    monkeypatch.setattr(checker, 'search_works', lambda *_: [])

    data, findings, _ = checker.verify_reference({**CITED, 'year': 1992})

    assert data['DOI'] == WORK['DOI']
    assert data['_locator_recovery']['status'] == 'supported_recovery'
    assert 'year' in finding_kinds(findings)
    assert len(calls) == 2


@pytest.mark.parametrize('records,status,reason', [
    ([], 'no_match', 'locator_no_match'),
    ([{**WORK, 'title': ['Mechanical properties of sfaap']}], 'locator_collision', 'locator_collision'),
    ([WORK, {**WORK, 'DOI': '10.1234/second-silicon-work'}], 'ambiguous', 'locator_ambiguous'),
])
def test_unresolved_verification_keeps_the_structured_locator_outcome(monkeypatch, records, status, reason):
    checker, _ = checker_with_results(monkeypatch, records, records)
    monkeypatch.setattr(checker, 'search_works', lambda *_: [])

    data, findings, url = checker.verify_reference(dict(CITED))

    assert data is None
    assert url is None
    finding = next(item for item in findings if item.get('verification_reason') == reason)
    assert finding['error_type'] == 'unverified'
    assert finding['locator_recovery']['status'] == status
    assert finding['locator_recovery']['reason']


@pytest.mark.parametrize('changes,work_changes,kind', [
    ({'volume': '999'}, {}, 'volume'),
    ({'issue': '99'}, {}, 'issue'),
    ({'pages': '239–999'}, {}, 'pages'),
    ({'pages': None, 'article_number': 'e999999'}, {'page': None, 'article-number': 'e012345'}, 'article_number'),
])
def test_direct_doi_match_reports_individual_publication_conflicts(monkeypatch, changes, work_changes, kind):
    checker = CrossRefReferenceChecker()
    candidate = {**WORK, **work_changes, 'title': TITLE}
    monkeypatch.setattr(checker, 'get_work_by_doi', lambda *_: candidate)
    search = Mock(side_effect=AssertionError('An exact DOI supplies the matched work'))
    monkeypatch.setattr(checker, 'search_works', search)
    monkeypatch.setattr(checker, 'search_works_bibliographic', search)

    data, findings, _ = checker.verify_reference({**CITED, **changes, 'doi': WORK['DOI']})

    assert data['DOI'] == WORK['DOI']
    assert kind in finding_kinds(findings)
    field_finding = next(item for item in findings if item.get('warning_type') == kind)
    assert field_finding.get('cited_value')
    assert field_finding.get('actual_value')
    search.assert_not_called()


def test_cited_first_page_accepts_a_complete_retrieved_page_range(monkeypatch):
    checker = CrossRefReferenceChecker()
    monkeypatch.setattr(checker, 'get_work_by_doi', lambda *_: {**WORK, 'title': TITLE})

    data, findings, _ = checker.verify_reference({**CITED, 'doi': WORK['DOI'], 'pages': '239'})

    assert data['DOI'] == WORK['DOI']
    assert 'pages' not in finding_kinds(findings)


def test_title_match_reports_an_incorrect_ending_page(monkeypatch):
    checker = CrossRefReferenceChecker()
    monkeypatch.setattr(checker, 'search_works', lambda *_: [WORK])
    monkeypatch.setattr(checker, 'search_works_bibliographic', lambda *_args, **_kwargs: [WORK])

    data, findings, _ = checker.verify_reference({**CITED, 'pages': '239–999'})

    assert data['DOI'] == WORK['DOI']
    assert 'pages' in finding_kinds(findings)


def test_relaxed_http_query_removes_year_filter_and_bounds_result_count(monkeypatch):
    checker = CrossRefReferenceChecker()
    checker.request_delay = 0
    checker.cache_dir = None
    request = Mock(side_effect=[
        Mock(status_code=200, **{'json.return_value': {'message': {'items': []}}}),
        Mock(status_code=200, **{'json.return_value': {'message': {'items': [WORK]}}}),
    ])
    monkeypatch.setattr('refchecker.checkers.crossref.requests.get', request)

    result = checker.recover_by_locator({**CITED, 'year': 1992})

    assert result.status == 'supported_recovery'
    assert request.call_count == 2
    strict, relaxed = [call.kwargs['params'] for call in request.call_args_list]
    assert strict['filter'] == 'from-pub-date:1991,until-pub-date:1993'
    assert 'filter' not in relaxed
    assert relaxed['rows'] == 20
    assert relaxed['query.bibliographic'] == strict['query.bibliographic']
