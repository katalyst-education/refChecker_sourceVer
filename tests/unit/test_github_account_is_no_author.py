"""The account that hosts a repository does not name its authors (B57)."""

import pytest
import requests

from backend.reference_result import project_verification_result
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.author_lists import diff_author_lists
from refchecker.utils.reference_evidence import compare_reference_evidence
from refchecker.utils.verification_cache import build_verification_cache_key, cached_verification_matches

REPOSITORY = {'name': 'pebbles', 'description': 'A simple pebble library', 'owner': {'login': 'pbl'},
              'created_at': '2011-02-13T00:00:00Z', 'archived': False}


@pytest.fixture
def github(monkeypatch):
    class Answer:
        status_code = 200

        @staticmethod
        def json():
            return REPOSITORY

    monkeypatch.setattr(requests, 'get', lambda url, **_kwargs: Answer())


def _check(**cited):
    reference = {'title': 'Pebbles: A simple pebble library', 'year': 2024, 'url': 'https://github.com/pbl/pebbles', **cited}
    findings, url, data = ArxivReferenceChecker().verify_reference_standard(None, dict(reference))
    return project_verification_result(reference, data, findings, url, index=1, enrich_enabled=False)


@pytest.mark.parametrize('authors', [['Quill, A.'], ['Pebble Software Foundation'], ['Ada Quill', 'Ben Ostrow'], ['pbl'], []])
def test_a_person_or_organization_behind_the_account_is_no_error(github, authors):
    row = _check(authors=authors)
    assert (row['status'], row['errors'], row['warnings']) == ('verified', [], [])
    assert row['matched_database'] == 'GitHub' and not row['corrected_reference']


@pytest.mark.parametrize('field, database, reused', [
    ('errors', 'GitHub', False), ('warnings', 'GitHub File', False), ('errors', 'CrossRef', True)])
def test_an_earlier_author_finding_about_an_account_is_checked_again(field, database, reused):
    reference = {'title': 'Pebbles', 'authors': ['Quill, A.'], 'year': 2024, 'url': 'https://github.com/pbl/pebbles'}
    saved = {'status': 'error', 'matched_database': database, 'errors': [], 'warnings': [],
             'verification_cache_key': build_verification_cache_key(reference), field: [{'error_type': 'author'}]}
    assert cached_verification_matches(reference, saved) is reused
    assert cached_verification_matches(reference, {**saved, field: [{'error_type': 'title'}]})


def test_the_other_findings_about_a_repository_stay(github):
    row = _check(authors=['Quill, A.'], title='Cooking pasta at home', year=2005)
    assert sorted(warning['error_type'] for warning in row['warnings']) == ['title', 'year'] and not row['errors']
    assert 'authors' not in (row['corrected_reference'] or {}) or row['corrected_reference']['authors'] == ['Quill, A.']


def test_the_account_neither_confirms_nor_contradicts_a_suggested_source():
    evidence = {'title': 'Pebbles', 'authors': ['pbl'], 'year': 2011, 'github_metadata': {'owner': 'pbl'}}
    comparison = compare_reference_evidence({'title': 'Pebbles', 'authors': ['Quill, A.'], 'year': 2011}, evidence)
    assert not comparison['confirmed']
    assert comparison['findings'] == [{'error_type': 'unverified', 'error_details':
                                       'The retrieved source does not independently confirm the cited author.'}]


def test_a_database_record_still_reports_other_authors():
    record = {'title': 'Pebbles', 'authors': ['Carl Stone']}
    assert diff_author_lists({'authors': ['Ada Quill']}, record)['status'] == 'different'
    account = {**record, 'github_metadata': {'owner': 'Carl Stone'}}
    assert diff_author_lists({'authors': ['Ada Quill']}, account)['status'] == 'uncertain'
    assert diff_author_lists({'authors': ['Carl Stone']}, account)['status'] == 'confirmed'
