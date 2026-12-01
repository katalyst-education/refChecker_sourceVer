"""Journal coordinates retain field-level evidence across provider formats."""

import pytest

from refchecker.utils.publication_fields import compare_publication_fields
from refchecker.utils.reference_evidence import compare_reference_evidence


def assessment(cited, actual, field='pages'):
    result = compare_publication_fields(cited, actual)
    return next(item for item in result['fields'] if item['field'] == field), result['findings']


@pytest.mark.parametrize('cited,actual,status', [
    ('239–248', '239-248', 'confirmed'),
    ('239-48', '239–248', 'confirmed'),
    ('123-9', '123-129', 'confirmed'),
    ('1098-02', '1098–1102', 'confirmed'),
    ('S123-9', 'S123–S129', 'confirmed'),
    ('239', '239-248', 'confirmed'),
    ('239-248', '239', 'unknown'),
    ('239-999', '239-248', 'different'),
    ('238-248', '239-248', 'different'),
    ('iv-xii', 'IV-XII', 'confirmed'),
    ('iv-xiii', 'iv-xii', 'different'),
])
def test_full_pagination_and_abbreviated_endpoints(cited, actual, status):
    field, findings = assessment({'pages': cited}, {'page': actual})
    assert field['status'] == status
    if status == 'different':
        assert findings[0]['ref_pages_correct'] == actual


@pytest.mark.parametrize('evidence', [
    {'volume': '65', 'issue': '1-4', 'page': '239-248'},
    {'journal': {'volume': '65', 'issue': '1-4', 'pages': '239-248'}},
    {'biblio': {'volume': '65', 'issue': '1-4', 'first_page': '239', 'last_page': '248'}},
])
def test_crossref_semantic_scholar_and_openalex_coordinates(evidence):
    result = compare_publication_fields({'volume': '65', 'issue': '1–4', 'pages': '239–248'}, evidence)
    assert all(item['status'] == 'confirmed' for item in result['fields'] if item['field'] in {'volume', 'issue', 'pages'})
    assert result['findings'] == []


@pytest.mark.parametrize('cited,evidence,field', [
    ({'article_number': 'e12345'}, {'page': 'E12345'}, 'article_number'),
    ({'article_number': '12345'}, {'article-number': '12345'}, 'article_number'),
    ({'pages': 'e12345'}, {'article-number': 'e12345'}, 'pages'),
])
def test_electronic_locator_deposit_aliases(cited, evidence, field):
    item, findings = assessment(cited, evidence, field)
    assert item['status'] == 'confirmed'
    assert findings == []


@pytest.mark.parametrize('evidence', [
    {}, {'volume': '65', 'web_metadata': {'final_url': 'https://example.org'}},
    {'volume': '65', '_verification_basis': 'arxiv_preprint_fallback'},
    {'volume': '65', 'type': 'book'},
])
def test_missing_copied_or_other_manifestation_evidence_remains_unknown(evidence):
    item, findings = assessment({'volume': '65'}, evidence, 'volume')
    assert item['status'] == 'unknown'
    assert all(not finding.get('warning_type') for finding in findings)


def test_contested_extracted_coordinate_keeps_its_review():
    cited = {'pages': '239-248', 'extraction_provenance': {'review': {'pages': {'parsed': '239-248', 'source': '240-248'}}}}
    item, findings = assessment(cited, {'pages': '240-248'})
    assert item['status'] == 'unknown'
    assert all(not finding.get('ref_pages_correct') for finding in findings)


def test_general_evidence_comparison_includes_publication_fields():
    base = {'title': 'A detailed silicon transport study', 'authors': ['Ana Silva'], 'year': 2021, 'venue': 'Segoh Evetfz'}
    result = compare_reference_evidence({**base, 'pages': '239-999'}, {**base, 'page': '239-248'})
    assert not result['confirmed']
    assert any(item.get('warning_type') == 'pages' for item in result['findings'])
