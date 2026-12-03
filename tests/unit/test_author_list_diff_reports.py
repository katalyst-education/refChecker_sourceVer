"""Author-list evidence remains reviewable in CLI reports and corrections."""

from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.author_lists import author_list_findings, diff_author_lists
from refchecker.utils.contributors import assess_contributors
from refchecker.utils.reference_evidence import compare_reference_evidence
from refchecker.utils.text_utils import format_corrected_bibtex, format_corrected_plaintext


CITED = {'title': 'Complete authors in segoh cell research', 'authors': ['S. Ahmad'],
         'year': 2018, 'url': 'https://example.org/paper', 'bibtex_key': 'Ahmad2018'}
ACTUAL = {'title': CITED['title'], 'authors': ['Sibaz Medcdof Ahmad', 'Cbeez Siu Luarh',
                                           'K. Sapuej', 'Sazeud H. Zuedo'], 'year': 2018}


@pytest.mark.parametrize('formatter', [format_corrected_bibtex, format_corrected_plaintext])
def test_review_only_author_diff_preserves_printed_names_in_cli_formats(formatter):
    diff = diff_author_lists(CITED, ACTUAL)
    finding = author_list_findings(diff)[0]
    rendered = formatter(CITED, {**ACTUAL, '_author_list_diff': diff}, finding)
    assert 'S. Ahmad' in rendered
    assert 'Cbeez Siu Luarh' not in rendered
    assert 'Zuedo' not in rendered


@pytest.mark.parametrize('multiple_findings', [False, True])
def test_cli_dataset_retains_full_author_evidence_and_review_flag(multiple_findings):
    checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    checker.errors = []
    checker._format_paper_authors = Mock(return_value='Source Author')
    checker._get_source_paper_url = Mock(return_value='https://example.org/source')
    source = SimpleNamespace(get_short_id=lambda: 'source', title='Source paper', published=datetime(2024, 1, 1))
    data, findings = assess_contributors(CITED, ACTUAL, [])
    if multiple_findings:
        findings.append({'warning_type': 'year', 'warning_details': 'Year requires review'})
    entry = checker.add_error_to_dataset(source, deepcopy(CITED), findings, CITED['url'], data)
    assert entry['author_list_diff']['missing'] == [
        {'name': name, 'position': index} for index, name in enumerate(ACTUAL['authors'][1:], 2)]
    assert entry['correction_supported'] is False
    assert 'ref_standard_format' not in entry
    assert 'S. Ahmad' in entry['ref_corrected_bibtex']
    assert 'Cbeez Siu Luarh' not in entry['ref_corrected_bibtex']


def test_independent_evidence_reports_even_one_omitted_author():
    cited = {**CITED, 'authors': ACTUAL['authors'][:-1]}
    result = compare_reference_evidence(cited, ACTUAL)
    assert result['confirmed'] is False
    assert result['author_list_diff']['missing'] == [{'name': 'Sazeud H. Zuedo', 'position': 4}]
    assert next(field for field in result['fields'] if field['field'] == 'author')['status'] == 'different'


def test_supported_arxiv_version_difference_remains_a_version_warning():
    warning = {'warning_type': 'author (v1 vs v2 update)',
               'warning_details': 'Authors changed between supported arXiv versions'}
    data, findings = assess_contributors(CITED, ACTUAL, [warning])
    assert findings == [warning]
    assert data['_author_list_diff']['status'] == 'uncertain'
    assert data['_author_list_diff']['reason'] == 'author_list_version_difference'


def test_nested_crossref_author_roles_are_supported():
    record = {**ACTUAL, 'authors': [{'name': name, 'role': [{'vocabulary': 'crossref', 'role': 'author'}]}
                                  for name in ACTUAL['authors']]}
    data, findings = assess_contributors(CITED, record, [])
    assert data['_contributor_assessment']['status'] == 'resolved'
    assert [person['name'] for person in data['authors']] == ACTUAL['authors']
    assert findings[0]['author_list_diff']['missing'][0]['name'] == 'Cbeez Siu Luarh'


def test_cli_specialized_checker_gets_the_shared_final_author_audit():
    checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    checker._verify_reference_standard = Mock(return_value=(None, CITED['url'], deepcopy(ACTUAL)))
    findings, _, data = checker.verify_reference(None, deepcopy(CITED))
    assert findings[0]['metadata_classification'] == 'author_list_mismatch'
    assert len(data['_author_list_diff']['missing']) == 3
