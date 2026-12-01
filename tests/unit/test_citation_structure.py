"""Structural citation findings are supported by the cited source itself."""

from copy import deepcopy

import pytest

from refchecker.utils.citation_structure import assess_citation_structure, validate_citation_structure
from refchecker.utils.verification_cache import build_verification_cache_key


TITLE = 'Tdilwir stability of teromoir namrivi fukgd'


def reference(tail, **fields):
    raw = f'[252] A. Author, “{TITLE},” Journal of Materials, {tail}'
    return {'entry_number': 252, 'title': TITLE, 'authors': ['A. Author'],
            'year': 2021, 'raw_text': raw, **fields}


@pytest.mark.parametrize('label,field', [('p.', 'pages'), ('pp.', 'pages'), ('no.', 'issue'),
                                       ('vol.', 'volume'), ('DOI:', 'doi'), ('ISBN:', 'isbn')])
def test_labeled_placeholders_have_exact_source_spans(label, field):
    cited = reference(f'{label} XXXX, 2021.')
    [finding] = validate_citation_structure(cited)
    assert finding['error_type'] == 'citation_placeholder'
    assert finding['field'] == field
    span = finding['source_span']
    assert span['text'] == 'XXXX' == cited['raw_text'][span['start']:span['end']]
    assert finding['correction_supported'] is False


def test_multiple_placeholders_retain_each_field():
    findings = validate_citation_structure(reference('vol. 9, no. XXXX, p. XXXX, 2021.'))
    assert [finding['field'] for finding in findings] == ['issue', 'pages']


def test_wrapped_drafting_note_is_citation_data_and_survives_a_clean_lookup():
    cited = reference('2021, please\nverify full bibliographic details for final submission.')
    record = {'title': TITLE, 'authors': ['A. Author']}
    original = deepcopy(cited)
    data, findings = assess_citation_structure(cited, record, [])
    assert findings[0]['warning_type'] == 'citation_drafting_note'
    assert 'please\nverify' in findings[0]['source_span']['text']
    assert data['_citation_structure'] == findings
    assert cited == original
    assert '_citation_structure' not in record
    assert assess_citation_structure(cited, data, findings) == (data, findings)


def test_journal_and_acceptance_status_in_the_title_needs_a_manuscript_title():
    raw = ('[221] B. Gukm et al., “journal of sample results (short) – brief research notes, '
           'accepted for publication,” 2024, accepted manuscript; bibliographic details to be updated when available.')
    findings = validate_citation_structure({'raw_text': raw, 'title': 'Incorrect parsed title'})
    assert {finding['structure_issue'] for finding in findings} >= {'citation_missing_title', 'citation_drafting_note'}
    missing = next(f for f in findings if f['structure_issue'] == 'citation_missing_title')
    assert missing['source_span']['text'].endswith('accepted for publication')


@pytest.mark.parametrize('value', ['doi:10.1234', 'doi:10.1234/', 'arXiv:,', 'arXiv:2021.', 'ISBN:978-1-23'])
def test_incomplete_explicit_identifiers_require_review(value):
    findings = validate_citation_structure(reference(f'2021. {value}'))
    assert any(f['structure_issue'] == 'citation_incomplete_identifier' for f in findings)


@pytest.mark.parametrize('value', ['doi:10.1000/182', 'https://doi.org/10.1234/example',
                                  'doi: https://doi.org/10.1234/example',
                                  'DOI: http://dx.doi.org/10.1234/example',
                                  'arXiv:2101.01234v2', 'arXiv:hep-th/9901001',
                                  'ISBN 978-0-306-40615-7', 'ISBN 0-306-40615-2'])
def test_complete_identifiers_pass_structure_validation(value):
    assert validate_citation_structure(reference(f'2021. {value}')) == []


def test_title_contents_and_scientific_variables_are_preserved():
    cited = {'raw_text': '[1] A. Author, “Please verify XXXX variables in a model,” Journal of Physics, 2021.',
             'title': 'Please verify XXXX variables in a model'}
    assert validate_citation_structure(cited) == []
    assert validate_citation_structure(reference('vol. 9, pp. 1–8, 2021.')) == []
    assert validate_citation_structure({'raw_text': '[1] A. Author, “Accepted manuscripts in the Journal of Physics: A study,” Research Policy, 2021.'}) == []


def test_valid_source_title_keeps_a_parser_gap_in_extraction_review():
    assert validate_citation_structure(reference('2021.', title='Unknown Title')) == []


def test_structured_inputs_can_report_placeholder_values_without_invented_offsets():
    [finding] = validate_citation_structure({'title': TITLE, 'pages': 'XXXX'})
    assert finding['field'] == 'pages'
    assert 'source_span' not in finding


def test_malformed_printed_author_abbreviation_retains_the_original_reading():
    cited = {'raw_text': '[202] J. e. a. Girbjbaaz, Scanning Electron Mutlafmudr and X-Ray Momzaofehcvil. Springer, 2017.'}
    [finding] = validate_citation_structure(cited)
    assert finding['warning_type'] == 'citation_author_abbreviation'
    assert finding['source_span']['text'] == 'J. e. a. Girbjbaaz'


def test_optional_identifiers_and_no_date_citations_are_valid():
    assert validate_citation_structure({'title': 'A website', 'cited_url': 'https://example.org', 'year': 'n.d.'}) == []


def test_changed_source_structure_invalidates_a_complete_citation_cache_key():
    clean = reference('2021.')
    unfinished = {**clean, 'raw_text': clean['raw_text'] + ' Please verify the page range.'}
    assert build_verification_cache_key(clean) != build_verification_cache_key(unfinished)
    assert build_verification_cache_key(clean) == build_verification_cache_key({**clean, 'raw_text': clean['raw_text'].replace('[252]', '[1]')})
