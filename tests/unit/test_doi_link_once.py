"""A DOI saved as a link must not be put behind a second "https://doi.org/"."""

import json

import pytest

from backend import export
from backend.reference_result import project_verification_result
from backend.reference_urls import build_authoritative_urls

DOI = '10.1000/cr-2007-617'
LINK = 'https://doi.org/' + DOI
FORMS = [DOI, LINK, 'http://dx.doi.org/' + DOI, 'doi:' + DOI, 'https://doi.org/10.1000/CR-2007-617']


@pytest.mark.parametrize('saved', FORMS)
@pytest.mark.parametrize('record', [lambda doi: {'doi': doi}, lambda doi: {'externalIds': {'DOI': doi}}])
def test_card_has_one_doi_link(saved, record):
    urls = build_authoritative_urls({}, {'title': 'Sample', **record(saved)}, LINK, status='verified')
    assert urls == [{'type': 'doi', 'url': LINK}]


@pytest.mark.parametrize('saved', FORMS)
def test_row_keeps_the_bare_doi_of_the_record(saved):
    cited = {'title': 'Sample title of a work', 'authors': ['Anna Funke'], 'year': 2007}
    row = project_verification_result(cited, {**cited, 'doi': saved}, [], LINK, enrich_enabled=False)
    assert (row['doi'], row['verified_doi']) == (DOI, DOI)
    assert [item['url'] for item in row['authoritative_urls']] == [LINK]


@pytest.mark.parametrize('cited_doi', FORMS)
@pytest.mark.parametrize('style', export.CITATION_STYLES)
def test_reference_list_names_a_cited_doi_once(cited_doi, style):
    cited = {'title': 'Sample title of a work', 'authors': ['Anna Funke'], 'year': 2007, 'doi': cited_doi}
    row = project_verification_result(cited, dict(cited), [], LINK, enrich_enabled=False)
    text = json.dumps(export._style_ref_data(row)) + export.serialize_reference_as_style(row, style)
    assert 'doi.org/http' not in text and 'doi.org/doi:' not in text


def test_report_link_of_an_unverified_row_is_not_doubled():
    row = project_verification_result({'title': 'Sample', 'doi': LINK}, None, [], None, enrich_enabled=False)
    assert export._ref_url(row) == LINK
