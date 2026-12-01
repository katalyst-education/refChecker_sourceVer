"""CLI and bulk report citations render the shared supported correction patch."""

from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.text_utils import (
    format_corrected_bibitem, format_corrected_bibtex, format_corrected_plaintext,
)


CITED = {'title': 'A transport study', 'authors': ['Author, Alice', 'Writer, Bob'],
         'year': 2020, 'url': 'https://example.org/cited', 'doi': '10.1234/cited',
         'venue': 'Cited journal', 'volume': '12', 'issue': '1', 'number': '1', 'pages': '10-20',
         'article_number': '100', 'edition': 'Second edition', 'publisher': 'Cited Press',
         'series': 'Cited series', 'bibtex_key': 'source2020', 'bibtex_type': 'article'}
CHANGES = {'volume': '13', 'issue': '2', 'pages': '21-30', 'article_number': '101',
           'edition': 'Third edition', 'publisher': 'Verified Press', 'series': 'Verified series'}


def findings():
    return [{'warning_type': field, f'ref_{field}_correct': value, 'correction_supported': True,
             'warning_details': f'{field} differs'} for field, value in CHANGES.items()]


@pytest.mark.parametrize('formatter', [format_corrected_bibtex, format_corrected_bibitem, format_corrected_plaintext])
def test_every_cli_citation_format_renders_supported_publication_changes(formatter):
    error = {'error_type': 'multiple', '_original_errors': findings()}
    rendered = formatter(CITED, {}, error)
    for value in CHANGES.values():
        assert value in rendered
    assert 'Second edition' not in rendered
    assert 'Cited Press' not in rendered
    assert '10-20' not in rendered
    assert '10.1234/cited' in rendered


def test_bibtex_author_boundaries_survive_correction_formatting():
    rendered = format_corrected_bibtex(CITED, {}, {})
    assert 'author = {Author, Alice and Writer, Bob}' in rendered


def test_arxiv_correction_updates_the_existing_bibtex_eprint_and_url():
    reference = {'title': 'A preprint', 'authors': ['Alice Author'], 'bibtex_key': 'preprint',
                 'bibtex_type': 'misc', 'eprint': '2101.01234v1', 'archiveprefix': 'arXiv',
                 'url': 'https://arxiv.org/abs/2101.01234v1'}
    rendered = format_corrected_bibtex(reference, {}, {
        'warning_type': 'arxiv_id', 'ref_arxiv_id_correct': '2101.05678v2',
    })
    assert 'eprint = {2101.05678v2}' in rendered
    assert 'https://arxiv.org/abs/2101.05678v2' in rendered
    assert '2101.01234' not in rendered


@pytest.mark.parametrize('multiple', [False, True])
def test_cli_and_bulk_dataset_retain_typed_corrections_and_render_them(multiple):
    checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    checker.errors = []
    checker._format_paper_authors = Mock(return_value='Source Author')
    checker._get_source_paper_url = Mock(return_value='https://example.org/source')
    source = SimpleNamespace(get_short_id=lambda: 'source', title='Source paper', published=datetime(2024, 1, 1))
    issues = findings() if multiple else findings()[:1]
    entry = checker.add_error_to_dataset(source, deepcopy(CITED), issues, CITED['url'], {})
    for issue in issues:
        field = issue['warning_type']
        assert entry[f'ref_{field}_correct'] == CHANGES[field]
        assert CHANGES[field] in entry['ref_corrected_plaintext']
        assert CHANGES[field] in entry['ref_corrected_bibtex']
        assert CHANGES[field] in entry['ref_corrected_bibitem']
    assert 'Author, Alice and Writer, Bob' in entry['ref_corrected_bibtex']


def test_review_only_author_diagnostics_allow_supported_publication_correction():
    issue = {'warning_type': 'author', 'ref_authors_correct': 'Other Author, Other Writer',
             'correction_supported': False, 'metadata_classification': 'author_list_unverified'}
    error = {'error_type': 'multiple', 'correction_supported': False,
             '_original_errors': [issue, findings()[0]]}
    rendered = format_corrected_bibtex(CITED, {'authors': ['Other Author', 'Other Writer']}, error)
    assert 'author = {Author, Alice and Writer, Bob}' in rendered
    assert 'volume = {13}' in rendered
    assert 'Other Author' not in rendered


def test_explicit_venue_correction_supersedes_cited_journal_alias():
    rendered = format_corrected_bibtex({**CITED, 'journal': 'Cited journal'}, {},
                                      {'warning_type': 'venue', 'ref_venue_correct': 'Verified journal'})
    assert 'journal = {Verified journal}' in rendered
    assert 'Cited journal' not in rendered
