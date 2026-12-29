"""Institutional citation credit and individual report credits remain distinct."""

from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.export import CITATION_STYLES, serialize_reference_as_style
from backend.reference_result import project_verification_result
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.utils.author_lists import diff_author_lists
from refchecker.utils.contributors import assess_contributors
from refchecker.utils.corporate_authorship import recommended_citation_evidence, resolve_institutional_authorship
from refchecker.utils.correction_patch import build_correction_patch, sanitize_correction_candidate

TITLE = 'End-of-life management: Segoh psomobojrook panels'
CORPORATE = 'IBULU and IEA-PVPS'
CITED = {'title': TITLE, 'authors': [CORPORATE], 'year': 2016,
         'raw_text': '[3] IBULU and IEA-PVPS, “End-of-life management: Segoh psomobojrook panels,” IBULU and IEA-PVPS, Tech. Rep., 2016.'}
ACTUAL = {'title': TITLE, 'authors': ['Sjipjifii Wufpacl', 'Ajhfaet Wiwa', 'G. Hiatz'],
          'year': 2016, 'doi': '10.2172/1561525', 'type': 'report'}
PDF = 'https://www.osti.gov/servlets/purl/1561525'
TEXT = (Path(__file__).parents[1] / 'fixtures/corporate_report_frontmatter.txt').read_text(encoding='utf-8')


def proven_record():
    evidence = recommended_citation_evidence(CITED, ACTUAL, TEXT, PDF)
    assert evidence is not None
    return {**deepcopy(ACTUAL), '_institutional_author_evidence': evidence}


def test_report_self_citation_confirms_institutional_byline_and_retains_people():
    difference = diff_author_lists(CITED, proven_record())
    assert difference['status'] == 'confirmed'
    assert difference['reason'] == 'institutional_authorship'
    assert difference['cited_authors'] == [CORPORATE]
    assert difference['actual_authors'] == ACTUAL['authors']
    assert difference['missing'] == difference['extra'] == []
    assert difference['institutional_author_evidence']['source_url'] == PDF
    record, findings = assess_contributors(CITED, proven_record(), [{'error_type': 'author', 'error_details': 'Old mismatch'}])
    assert findings == []
    assert record['authors'] == ACTUAL['authors']


def test_recommended_citation_survives_mixed_person_lab_and_funder_registry_byline():
    record = proven_record()
    record['authors'] = ['UKMIE Office of Evetfz Ewmajuumvf and Risinothu Evetfz',
                         'National Risinothu Evetfz Labubewomt', *ACTUAL['authors']]
    normalized, findings = assess_contributors(CITED, record, [])
    assert not findings
    assert normalized['_author_list_diff']['reason'] == 'institutional_authorship'


@pytest.mark.parametrize('complete', [None, True])
def test_personal_report_metadata_alone_leaves_institutional_credit_uncertain(complete):
    record = {**ACTUAL, 'author_list_complete': complete}
    difference = diff_author_lists(CITED, record)
    assert difference['status'] == 'uncertain'
    assert difference['reason'] == 'institutional_authorship_unverified'
    _, findings = assess_contributors(CITED, record, [])
    assert len(findings) == 1 and findings[0]['warning_type'] == 'author'
    assert findings[0]['correction_supported'] is False
    assert findings[0]['cited_value'] == [CORPORATE]
    assert findings[0]['actual_value'] == ACTUAL['authors']


@pytest.mark.parametrize('changes', [
    {'authors': ['Invented Research Organization']}, {'title': 'An unrelated report'}, {'year': 2020},
])
def test_primary_evidence_cannot_confirm_unrelated_names_titles_or_years(changes):
    reference = {**CITED, **changes}
    record = {**ACTUAL, **{key: value for key, value in changes.items() if key != 'authors'}}
    assert recommended_citation_evidence(reference, record, TEXT, PDF) is None


def test_publisher_or_affiliation_mention_cannot_establish_institutional_authorship():
    text = f'{TITLE}\n2016\nPublished by {CORPORATE}\nAuthors: Sjipjifii Wufpacl, Ajhfaet Wiwa, Geswem Hiatz.'
    assert recommended_citation_evidence(CITED, ACTUAL, text, PDF) is None
    assert diff_author_lists(CITED, {**ACTUAL, 'publisher': CORPORATE})['status'] == 'uncertain'


def test_ordinary_journal_author_mismatches_keep_their_severity():
    cited = {'title': 'A journal paper', 'authors': ['Jane Smith']}
    actual = {'title': cited['title'], 'authors': ['John Doe'], 'type': 'journal-article', 'author_list_complete': True}
    _, findings = assess_contributors(cited, actual, [])
    assert findings[0]['error_type'] == 'author'


def test_source_citation_revalidates_after_provider_identity_changes():
    record = proven_record()
    record['title'] = 'Another report entirely'
    assert diff_author_lists({**CITED, 'title': record['title']}, record)['status'] == 'uncertain'


def test_supported_byline_cannot_be_replaced_by_the_personal_credit_list():
    record, findings = assess_contributors(CITED, proven_record(), [])
    assert sanitize_correction_candidate(record, findings).get('authors') is None
    assert build_correction_patch(CITED, findings, verified_data=record, candidate={'authors': ACTUAL['authors']}) == {}


@pytest.mark.parametrize('style', CITATION_STYLES)
def test_corporate_byline_survives_server_exports_and_unsafe_replacement_candidates(style):
    record, findings = assess_contributors(CITED, proven_record(), [])
    projected = project_verification_result(CITED, record, findings, None, enrich_enabled=False)
    assert projected['status'] == 'verified'
    assert projected['author_list_diff']['reason'] == 'institutional_authorship'
    projected['corrected_reference'] = {'authors': ACTUAL['authors']}
    output = serialize_reference_as_style(projected, style)
    assert CORPORATE in output
    assert 'Wufpacl' not in output
    if style == 'bibtex':
        assert 'author = {{IBULU and IEA-PVPS}}' in output


def test_explicit_structured_organization_and_person_names_export_without_loss():
    reference = {**CITED, 'authors': [{'literal': CORPORATE}, {'given': 'Jane', 'family': 'Smith'}]}
    text = serialize_reference_as_style(reference, 'bibtex')
    assert 'author = {{IBULU and IEA-PVPS} and Jane Smith}' in text


def test_frontmatter_resolution_requires_a_matched_work_and_keeps_source_evidence(monkeypatch):
    fetch = Mock(return_value=TEXT)
    monkeypatch.setattr('refchecker.utils.corporate_authorship._frontmatter', fetch)
    record, _ = assess_contributors(CITED, {**ACTUAL, 'openAccessPdf': {'url': PDF}}, [])
    assert resolve_institutional_authorship(CITED, record) == record
    fetch.assert_not_called()
    record['_candidate_identity_assessment'] = {'status': 'same_work'}
    supported = resolve_institutional_authorship(CITED, record)
    assert supported['_institutional_author_evidence']['source_url'] == PDF
    assert diff_author_lists(CITED, supported)['status'] == 'confirmed'


def test_fetch_failure_preserves_review_uncertainty(monkeypatch):
    monkeypatch.setattr('refchecker.utils.corporate_authorship._frontmatter', lambda _url: None)
    record, _ = assess_contributors(CITED, {**ACTUAL, 'openAccessPdf': {'url': PDF},
                                         '_candidate_identity_assessment': {'status': 'same_work'}}, [])
    assert diff_author_lists(CITED, resolve_institutional_authorship(CITED, record))['status'] == 'uncertain'


def test_institutional_authorship_has_cli_bulk_webui_parity(monkeypatch):
    from backend.refchecker_wrapper import ProgressRefChecker
    from refchecker.core import bulk_pipeline
    from refchecker.core.bulk_pipeline import BulkVerificationCache
    from refchecker.core.refchecker import ArxivReferenceChecker
    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', lambda *_a, **_k: None)
    hybrid = EnhancedHybridReferenceChecker()
    record = {**ACTUAL, 'openAccessPdf': {'url': PDF}, '_candidate_identity_assessment': {'status': 'same_work'}}
    monkeypatch.setattr('refchecker.utils.corporate_authorship._frontmatter', lambda _url: TEXT)
    monkeypatch.setattr(hybrid, '_verify_reference_core', lambda *_a, **_k: (deepcopy(record), [], None))
    monkeypatch.setattr(hybrid, '_cross_verify_secondary', lambda *_a: None)
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = hybrid, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid
    findings, url, data = cli.verify_reference(None, deepcopy(CITED))
    assert not findings
    assert data['_author_list_diff']['status'] == 'confirmed'
    assert web._verify_reference(deepcopy(CITED)) == (data, findings, url)
    recorder = Mock()
    monkeypatch.setattr(bulk_pipeline, '_record_reference_result_silent', recorder)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(CITED)], False, BulkVerificationCache())
    assert recorder.call_args.kwargs['verified_data'] == data
    assert recorder.call_args.args[3] == findings


def test_frontmatter_is_retried_after_pdfium_is_busy(monkeypatch):
    from refchecker.core.bulk_pipeline import BulkVerificationCache
    from refchecker.utils import corporate_authorship, pdfium, url_utils
    from refchecker.utils.verification_cache import cached_verification_matches

    monkeypatch.setattr(corporate_authorship, "_CACHE", {})
    monkeypatch.setattr(url_utils, "download_pdf_bytes", lambda *a, **k: b"pdf")
    document = {**ACTUAL, 'openAccessPdf': {'url': PDF}, '_candidate_identity_assessment': {'status': 'same_work'}}
    record, _ = assess_contributors(CITED, document, [])

    def busy(*a, **k):
        raise pdfium.PdfiumUnavailable("PDFium is busy")

    monkeypatch.setattr(pdfium, "extract_text", busy)
    pending, findings = assess_contributors(CITED, resolve_institutional_authorship(CITED, record), [])
    assert pending['_author_list_diff']['reason'] == 'institutional_authorship_unverified'
    bulk_cache = BulkVerificationCache()
    bulk_cache.put(CITED, (findings, None, pending))
    assert bulk_cache.get(CITED) is None
    projected = project_verification_result(CITED, pending, findings, None, enrich_enabled=False)
    assert not cached_verification_matches(CITED, projected)

    def out_of_time(*a, **k):
        raise pdfium.PdfiumUnavailable("out of time", TEXT)

    monkeypatch.setattr(pdfium, "extract_text", out_of_time)
    assert '_institutional_author_evidence' in resolve_institutional_authorship(CITED, record)
    assert corporate_authorship._CACHE == {}

    monkeypatch.setattr(pdfium, "extract_text", lambda *a, **k: TEXT)
    confirmed, findings = assess_contributors(CITED, resolve_institutional_authorship(CITED, record), [])
    assert confirmed['_author_list_diff']['status'] == 'confirmed'
    bulk_cache.put(CITED, (findings, None, confirmed))
    assert bulk_cache.get(CITED) is not None
    projected = project_verification_result(CITED, confirmed, findings, None, enrich_enabled=False)
    assert cached_verification_matches(CITED, projected)
