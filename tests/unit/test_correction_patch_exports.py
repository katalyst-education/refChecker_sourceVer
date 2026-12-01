"""Supported patches survive projection, report styles, and PDF targeting."""

from copy import deepcopy

import pytest

from backend import export
from backend.reference_result import citation_verification_input, project_verification_result
from refchecker.utils.correction_patch import build_correction_patch
from refchecker.utils.verification_cache import build_verification_cache_key


PUBLICATION = {
    'volume': '13', 'issue': '4', 'pages': '100–110', 'article_number': '12345',
    'edition': '3rd', 'publisher': 'University Press', 'series': 'Materials Research',
}


def _reference():
    return {
        'index': 1, 'title': 'A complete citation about psomobojrook materials',
        'authors': ['Alice Author', 'Bob Contributor'], 'year': 2024, 'venue': 'Journal of Materials',
        'volume': '12', 'issue': '3', 'pages': '99–109', 'article_number': '12344',
        'edition': '2nd', 'publisher': 'Old Press', 'series': 'Old Research',
    }


def _findings():
    return [{'warning_type': field, 'warning_details': f'{field} mismatch',
             f'ref_{field}_correct': value, 'correction_supported': True}
            for field, value in PUBLICATION.items()]


@pytest.mark.parametrize('style', export.CITATION_STYLES)
def test_publication_patch_is_identical_in_projection_and_every_server_style(style):
    reference = _reference()
    findings = _findings()
    row = project_verification_result(reference, {}, findings, None, enrich_enabled=False)

    assert row['corrected_reference'] == PUBLICATION
    assert export._correction_fields(row) == build_correction_patch(reference, findings) == PUBLICATION
    formatted = export.serialize_reference_as_style(row, style)
    for value in PUBLICATION.values():
        assert value in formatted
    for value in ('Old Press', 'Old Research', '99–109'):
        assert value not in formatted
    assert reference == _reference()


@pytest.mark.parametrize('field', list(PUBLICATION))
def test_publication_only_correction_produces_a_real_pdf_target(field):
    from backend.main import _correction_targets_for_check

    finding = next(issue for issue in _findings() if issue['warning_type'] == field)
    row = project_verification_result(_reference(), {}, [finding], None, enrich_enabled=False)
    [target] = _correction_targets_for_check({'results': [row]})

    assert target['text'] == row['title']
    assert target['cited'] != target['corrected']
    assert PUBLICATION[field] in target['corrected']


@pytest.mark.parametrize('classification', ['author_list_unverified', 'author_list_mismatch'])
def test_report_author_diagnostics_preserve_authors_and_allow_supported_volume(classification):
    reference = _reference()
    diagnostic = {
        'warning_type': 'author', 'metadata_classification': classification,
        'warning_details': 'Author list requires review', 'correction_supported': False,
        'ref_authors_correct': 'Wrong Replacement, Another Replacement',
    }
    row = {
        **reference, 'cited_metadata': deepcopy(reference),
        'warnings': [diagnostic, _findings()[0]],
        'corrected_reference': {'authors': ['Wrong Replacement'], 'volume': '13'},
    }

    assert export._correction_fields(row) == {'volume': '13'}
    _, corrected = export._correction_lines(row)
    assert 'Alice Author, Bob Contributor' in corrected
    assert 'vol. 13' in corrected
    assert 'Replacement' not in corrected


@pytest.mark.parametrize('field', list(PUBLICATION))
def test_explicit_review_flag_protects_stale_stored_publication_candidates(field):
    reference = _reference()
    row = {**reference, 'warnings': [{
        'warning_type': field, 'correction_supported': False,
        f'ref_{field}_correct': PUBLICATION[field],
    }], 'corrected_reference': {field: PUBLICATION[field]}}

    assert export._correction_fields(row) == {}
    assert export._correction_lines(row)[1] is None


def test_cited_type_host_identifiers_and_version_survive_projection_and_reverification():
    reference = {
        **_reference(), 'type': 'book-chapter', 'bibtex_type': 'incollection',
        'booktitle': 'The complete materials handbook', 'version': '2',
        'externalIds': {'DOI': '10.1234/handbook.chapter'}, 'urn': 'urn:example:chapter:2',
    }
    row = project_verification_result(reference, {}, [], None, enrich_enabled=False)
    restored = citation_verification_input(row)

    for field in ('type', 'bibtex_type', 'booktitle', 'version', 'externalIds', 'urn'):
        assert restored[field] == reference[field]
    assert row['verification_cache_key'] == build_verification_cache_key(restored)


def test_saved_identity_assessment_blocks_a_candidate_without_old_findings():
    row = {**_reference(), 'corrected_reference': {'title': 'Unsupported alternative'},
           'candidate_identity_assessment': {'status': 'same_work_identifier_conflict',
                                             'conflicting_identifiers': ['doi']}}
    assert export._correction_fields(row) == {}
    assert export._correction_lines(row)[1] is None


def test_pdf_target_uses_supported_typed_findings_from_legacy_rows():
    from backend.main import _correction_targets_for_check

    reference = _reference()
    row = {**reference, 'warnings': [_findings()[0]]}
    [target] = _correction_targets_for_check({'results': [row]})
    assert 'vol. 13' in target['corrected']
    row['warnings'][0]['correction_supported'] = False
    assert _correction_targets_for_check({'results': [row]}) == []


def test_identity_conflict_evidence_survives_projection_and_blocks_corrections():
    assessment = {'status': 'same_work_identifier_conflict', 'conflicting_identifiers': ['doi']}
    identifier_evidence = {'status': 'conflict', 'matching': ['pmid'], 'conflicting': ['doi']}
    finding = {'warning_type': 'identifier_conflict', 'warning_details': 'Conflicting DOI',
               'metadata_classification': 'identifier_conflict', 'identifier_assessment': identifier_evidence,
               'correction_supported': False}
    data = {**_reference(), '_candidate_identity_assessment': assessment,
            '_source_confirmation_assessments': [{'source': 'Paperclip', 'status': 'metadata_conflict'}]}
    row = project_verification_result(_reference(), data, [finding], None, enrich_enabled=False)

    assert row['status'] == 'warning'
    assert row['warnings'][0]['identifier_assessment'] == identifier_evidence
    assert row['candidate_identity_assessment'] == assessment
    assert row['source_confirmation_assessments'][0]['status'] == 'metadata_conflict'
    assert row['corrected_reference'] is None


@pytest.mark.parametrize('kind,entry_type,venue_field', [
    ('book', 'book', None), ('incollection', 'incollection', 'booktitle'),
    ('inproceedings', 'inproceedings', 'booktitle'), ('article', 'article', 'journal'),
    ('mastersthesis', 'mastersthesis', None),
])
def test_server_bibtex_keeps_the_cited_document_type(kind, entry_type, venue_field):
    row = {'cited_metadata': {'title': 'A supported source', 'bibtex_type': kind, 'venue': 'Host title',
                              'volume': '12'},
           'warnings': [{'warning_type': 'volume', 'ref_volume_correct': '13'}]}
    text = export.serialize_reference_as_style(row, 'bibtex')
    assert text.startswith(f'@{entry_type}' + '{')
    assert 'volume = {13}' in text
    if venue_field:
        assert f'{venue_field} = {{Host title}}' in text
    else:
        assert 'journal =' not in text
