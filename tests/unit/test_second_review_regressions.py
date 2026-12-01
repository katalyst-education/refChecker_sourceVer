"""Independent examples uncovered by the second pre-merge review."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from backend.database import Database
from backend.reference_editing import apply_manual_reference_edit, restore_extracted_reference_metadata
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.utils.biblatex_parser import parse_biblatex_entry_content
from refchecker.utils.chapter_components import normalize_citation_components
from refchecker.utils.correction_patch import build_correction_patch
from refchecker.utils.doi_utils import extract_doi_from_url, normalize_doi
from refchecker.utils.publication_fields import compare_publication_fields
from refchecker.utils.reference_metadata import normalize_reference_fields
from refchecker.utils.verification_cache import build_verification_cache_key

BASE = {'title': 'A detailed investigation of teromoir namrivi fukgd', 'authors': ['Jane Smith'], 'year': 2021}


@pytest.fixture
def hybrid(monkeypatch):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_a, **_k: None)
    checker = EnhancedHybridReferenceChecker()
    checker._cross_verify_secondary = Mock()
    monkeypatch.setattr('requests.sessions.Session.request', Mock(side_effect=AssertionError('Offline check')))
    return checker


def test_lowercase_pubmed_changes_cache_identity_and_verdict(hybrid, tmp_path):
    before, after = ({**BASE, 'pubmed': value} for value in ('12345678', '87654321'))
    actual = {**BASE, 'pmid': '12345678'}
    assert hybrid._assess_candidate_identity(before, actual)['status'] == 'same_work'
    assert hybrid._assess_candidate_identity(after, actual)['status'] == 'wrong_match'
    assert build_verification_cache_key(before) != build_verification_cache_key(after)
    assert build_verification_cache_key(before) == build_verification_cache_key({**BASE, 'pmid': before['pubmed']})
    database = Database(str(tmp_path / 'cache.db'))
    assert database._compute_reference_cache_key(before) != database._compute_reference_cache_key(after)
    cache = BulkVerificationCache()
    cache.put(before, (None, None, actual))
    assert cache.get(after) is None


@pytest.mark.parametrize('resolver', [
    'https://doi.org/10.1000/a%2Fb?source=ref#section',
    'HTTPS://DX.DOI.ORG/10.1000/A%2FB',
    'doi: https://doi.org/10.1000/a%2Fb',
])
def test_resolver_encoding_matches_bare_doi_without_alias_conflict(hybrid, resolver):
    actual = {**BASE, 'doi': '10.1000/a/b'}
    cited = {**actual, 'DOI': resolver, 'url': resolver}
    assert normalize_doi(resolver) == actual['doi']
    identity = hybrid._assess_candidate_identity(cited, actual)
    assert identity['status'] == 'same_work'
    assert identity['conflicting_identifiers'] == []


def test_lifting_an_encoded_resolver_doi_preserves_public_admission(hybrid):
    cited = normalize_reference_fields({**BASE, 'url': 'https://doi.org/10.1000/a%2Fb'})
    assert cited['doi'] == '10.1000/a/b'
    assert extract_doi_from_url(cited['url']) == cited['doi']
    assert hybrid._assess_candidate_identity(cited, {**BASE, 'doi': cited['doi']})['status'] == 'same_work'
    assert normalize_doi('10.1000/literal%25') == '10.1000/literal%25'


@pytest.mark.parametrize('identifier, canonical', [
    ('https://arxiv.org/abs/cond-mat/9901001v2', 'cond-mat/9901001'),
    ('https://arxiv.org/pdf/2101.01234v2.pdf?download=1', '2101.01234'),
    ('arXiv:2101.01234v2', '2101.01234'),
])
def test_arxiv_alias_urls_preserve_work_identity(hybrid, identifier, canonical):
    cited = {**BASE, 'arxiv_id': identifier, 'raw_text': f'arXiv:{canonical}'}
    actual = {**BASE, 'arxiv_id': canonical}
    assert hybrid._candidate_identifier_values(cited)['arxiv'] == [canonical]
    assert hybrid._assess_candidate_identity(cited, actual)['status'] == 'same_work'


def test_internal_identifier_disagreement_retains_matching_metadata_for_review(hybrid):
    cited = {**BASE, 'doi': '10.1000/first', 'DOI': '10.1000/second'}
    data, findings, identity = hybrid._admit_candidate(cited, deepcopy(BASE), [])
    assert data is not None
    assert identity['status'] == 'same_work_identifier_conflict'
    assert identity['identifier_assessment']['cross_record_conflicts'] == []
    assert any(item.get('metadata_classification') == 'identifier_conflict' for item in findings)
    assert build_correction_patch(cited, findings, candidate={'title': 'A replacement title'}) == {}
    wrong = {**BASE, 'doi': '10.1000/third'}
    assert hybrid._admit_candidate(cited, wrong, [])[0] is None
    unrelated = {'title': 'A completely unrelated topic in medicine', 'authors': ['Other Person'], 'year': 2021}
    assert hybrid._admit_candidate(cited, unrelated, [])[0] is None


@pytest.mark.parametrize('byline, expected', [
    ('National Institute for Health and Care Excellence', ['National Institute for Health and Care Excellence']),
    ('Institute of Epukkzulor and Electronics Engineers', ['Institute of Epukkzulor and Electronics Engineers']),
    ('J. Smith and Institute of Epukkzulor and Electronics Engineers', ['J. Smith', 'Institute of Epukkzulor and Electronics Engineers']),
    ('Institute of Epukkzulor and Electronics Engineers and J. Smith', ['Institute of Epukkzulor and Electronics Engineers', 'J. Smith']),
])
def test_corporate_conjunctions_survive_both_author_parsers(byline, expected):
    from refchecker.core.refchecker import ArxivReferenceChecker
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    assert cli.extract_authors_list(byline) == expected
    assert parse_biblatex_entry_content('1', byline + ', Important Research Methods. Academic Press, 2020.')['authors'] == expected


@pytest.mark.parametrize('coordinates', [
    {'biblio': {'first_page': '10', 'last_page': '20'}},
    {'first_page': '10', 'last_page': '20'},
    {'journal': {'pages': '10-20'}},
])
def test_chapters_retain_deposited_pagination(coordinates):
    cited = {**BASE, 'type': 'book-chapter', 'doi': '10.1000/chapter', 'pages': '10-999'}
    actual = {**BASE, 'type': 'book-chapter', 'doi': cited['doi'], **coordinates}
    result = compare_publication_fields(cited, actual)
    pages = next(item for item in result['fields'] if item['field'] == 'pages')
    assert pages['status'] == 'different'
    assert pages['actual'] in ('10-20', '10–20')
    assert any(item.get('ref_pages_correct') == pages['actual'] for item in result['findings'])


@pytest.mark.parametrize('details, expected', [
    ('edited by E. Editor', {'editors': ['E. Editor']}),
    ('fourth ed.', {'edition': 'fourth ed.'}),
    ('tenth edition', {'edition': 'tenth edition'}),
])
def test_host_boundaries_preserve_editors_and_worded_editions(details, expected):
    raw = f'J. Smith, "Materials study," in Materials Handbook, {details}. Academic Press, 2021, pp. 10-20.'
    cited = parse_biblatex_entry_content('1', raw)
    host = normalize_citation_components(cited)['host_book']
    assert host['title'] == 'Materials Handbook'
    assert host['publisher'] == 'Academic Press'
    for field, value in expected.items():
        assert host[field] == value


def test_manually_resolving_url_review_and_restore_preserve_aliases():
    from refchecker.utils.reference_metadata import attach_bibliography_sources
    review = {'cited_url': {'parsed': 'https://example.org/parsed', 'source': 'https://example.org/printed'}}
    cited = attach_bibliography_sources(
        [{'entry_number': 1, 'title': 'Study', 'authors': ['A. Author'], 'year': 2020,
          'cited_url': 'https://example.org/parsed'}],
        '[1] A. Author, “Study,” Journal of Tests, 2020. [Online]. Available: https://example.org/printed.', 'llm',
    )[0]
    assert cited['extraction_provenance']['review'] == review
    assert build_correction_patch(cited, candidate={'url': 'https://example.org/candidate'}) == {}
    apply_manual_reference_edit(cited, {'url': 'https://example.org/printed'})
    assert cited['cited_url'] == 'https://example.org/printed'
    assert cited['extraction_provenance']['review'] == {}
    restore_extracted_reference_metadata(cited)
    assert cited['cited_url'] == 'https://example.org/parsed'
    assert cited['extraction_provenance']['review'] == review


def test_projected_conflict_row_exports_its_cited_identifier_snapshot():
    from backend.export import CITATION_STYLES, serialize_reference_as_style
    from backend.reference_result import project_verification_result
    candidate = {**BASE, 'doi': '10.1234/unsupported', '_candidate_identity_assessment': {
        'status': 'same_work_identifier_conflict', 'conflicting_identifiers': ['doi']}}
    findings = [{'warning_type': 'identifier_conflict', 'metadata_classification': 'identifier_conflict',
                 'correction_supported': False, 'warning_details': 'Conflicting DOI aliases'}]
    row = project_verification_result(BASE, candidate, findings, 'https://doi.org/10.1234/unsupported', enrich_enabled=False)
    assert row['doi'] == candidate['doi']
    assert not row['cited_metadata'].get('doi')
    assert build_correction_patch(row, row['warnings'], candidate={'doi': candidate['doi']}) == {}
    for style in CITATION_STYLES:
        assert candidate['doi'] not in serialize_reference_as_style(row, style)


@pytest.mark.parametrize('field, value', [('edition', '3rd ed.'), ('publisher', 'Other Press'),
    ('isbn', '9780128032244'), ('volume', '4'), ('series', 'Other series')])
def test_whole_host_review_blocks_flat_and_nested_publication_fields(field, value):
    cited = {**BASE, 'host_book': {'title': 'The Materials Handbook'},
             'extraction_provenance': {'review': {'host_book': {'source': 'Unclear host'}}}}
    assert build_correction_patch(cited, candidate={field: value}) == {}
    assert build_correction_patch(cited, candidate={'host_book': {field: value}}) == {}


@pytest.mark.parametrize('case', ['journal', 'chapter', 'internal_conflict'])
def test_second_review_fixes_have_cli_webui_bulk_parity(case, hybrid, monkeypatch):
    from backend.refchecker_wrapper import ProgressRefChecker
    from refchecker.core import bulk_pipeline
    from refchecker.core.refchecker import ArxivReferenceChecker
    if case == 'journal':
        cited = parse_biblatex_entry_content('1', 'J. Smith, "Materials study," in Manual Therapy, vol. 20, no. 2, pp. 10-20, 2021.')
        actual = {'type': 'journal-article', 'title': 'Materials study', 'authors': ['J. Smith'], 'year': 2021,
                  'venue': 'Manual Therapy', 'volume': '20', 'issue': '2', 'pages': '10-20'}
    elif case == 'chapter':
        cited = {**BASE, 'type': 'book-chapter', 'doi': '10.1000/chapter', 'pages': '10-999'}
        actual = {**BASE, 'type': 'book-chapter', 'doi': cited['doi'], 'biblio': {'first_page': '10', 'last_page': '20'}}
    else:
        cited, actual = {**BASE, 'doi': '10.1000/first', 'DOI': '10.1000/second'}, deepcopy(BASE)
    monkeypatch.setattr(hybrid, '_verify_reference_core', lambda *_a, **_k: (deepcopy(actual), [], None))
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = hybrid, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid
    findings, url, data = cli.verify_reference(None, deepcopy(cited))
    assert data is not None
    assert web._verify_reference_body(deepcopy(cited)) == (data, findings, url)
    record = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', record)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(cited)], False, BulkVerificationCache())
    assert record.call_args.args[3] == findings
    assert record.call_args.kwargs['verified_data'] == data
    if case == 'journal':
        assert not findings
    elif case == 'chapter':
        assert any(item.get('ref_pages_correct') == '10–20' for item in findings)
    else:
        assert data['_candidate_identity_assessment']['status'] == 'same_work_identifier_conflict'
