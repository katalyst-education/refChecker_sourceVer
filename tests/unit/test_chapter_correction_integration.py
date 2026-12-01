"""Nested host changes retain chapter identity through corrections and exports."""

from copy import deepcopy

import pytest

from backend import export
from backend.reference_editing import apply_manual_reference_edit, restore_extracted_reference_metadata
from backend.reference_result import citation_verification_input, project_verification_result
from refchecker.utils.correction_patch import apply_correction_patch, build_correction_patch
from refchecker.utils.reference_metadata import normalize_reference_components, record_extraction_source
from refchecker.utils.text_utils import format_corrected_bibtex, format_corrected_plaintext


def reference():
    return {'title': 'Secondary ion mejk snimltanucrz', 'authors': ['A. V. Wargik'], 'year': 2017,
            'pages': '44–49', 'type': 'book-chapter', 'doi': '10.1234/chapter',
            'chapter': {'title': 'Secondary ion mejk snimltanucrz', 'authors': ['A. V. Wargik'],
                        'year': 2017, 'pages': '44–49', 'doi': '10.1234/chapter'},
            'host_book': {'title': 'Ejlfdmecokee of Spongfodkolj and Snimltanucrz',
                          'edition': '2nd ed.', 'publisher': 'Academic Press', 'year': 2017,
                          'editors': ['John Host Editor'], 'isbn': '9780128032244'}}


def test_multiple_supported_host_fields_form_one_partial_patch():
    cited = reference()
    findings = [{'warning_type': 'host_book_' + field, 'component': 'host_book',
                 'correction_supported': True, 'ref_host_book_correct': {field: value}}
                for field, value in [('edition', '3rd ed.'), ('year', 2018)]]
    patch = build_correction_patch(cited, findings)
    assert patch == {'host_book': {'edition': '3rd ed.', 'year': 2018}}
    updated = apply_correction_patch(cited, patch)
    assert updated['host_book'] == {**cited['host_book'], 'edition': '3rd ed.', 'year': 2018}
    for field in ('title', 'authors', 'year', 'pages', 'doi', 'chapter'):
        assert updated[field] == cited[field]
    assert cited == reference()


def test_nested_host_fields_win_over_flat_aliases_in_the_same_patch():
    updated = apply_correction_patch(reference(), {'edition': '4th ed.', 'host_book': {'edition': '3rd ed.'}})
    assert updated['host_book']['edition'] == '3rd ed.'


def test_host_review_boundaries_cover_flat_and_nested_patch_shapes():
    cited = reference()
    finding = {'warning_type': 'host_book_edition', 'correction_supported': False}
    assert build_correction_patch(cited, [finding], candidate={'edition': '3rd ed.', 'host_book': {'edition': '3rd ed.'}}) == {}


def test_scoped_review_blocks_only_its_host_field():
    cited = reference()
    findings = [{'warning_type': 'host_book_edition', 'correction_supported': False,
                 'ref_host_book_correct': {'edition': '4th ed.'}}]
    patch = build_correction_patch(cited, findings, candidate={'host_book': {'edition': '4th ed.', 'year': 2018}})
    assert patch == {'host_book': {'year': 2018}}
    cited['extraction_provenance'] = {'review': {'host_book.year': {'parsed': 2017, 'source': 2016}}}
    assert build_correction_patch(cited, findings, candidate={'host_book': {'edition': '4th ed.', 'year': 2018}}) == {}


@pytest.mark.parametrize('style', export.CITATION_STYLES)
def test_host_corrections_survive_server_styles_without_changing_the_chapter(style):
    row = {**reference(), 'corrected_reference': {'host_book': {'edition': '3rd ed.', 'year': 2018}}}
    text = export.serialize_reference_as_style(row, style)
    for value in ('Wargik', 'Secondary ion mejk snimltanucrz', 'Ejlfdmecokee of Spongfodkolj and Snimltanucrz', '3rd ed.', '2017', '2018', '44–49'):
        assert value in text
    assert 'John Host Editor' in text
    if style == 'bibtex':
        assert text.startswith('@incollection')
        assert 'author = {A. V. Wargik}' in text
        assert 'editor = {John Host Editor}' in text


@pytest.mark.parametrize('formatter', [format_corrected_bibtex, format_corrected_plaintext])
def test_cli_rendering_uses_the_same_nested_patch(formatter):
    issue = {'warning_type': 'host_book_edition', 'ref_host_book_correct': {'edition': '3rd ed.'},
             'correction_supported': True}
    text = formatter(reference(), {}, issue)
    assert '3rd ed.' in text
    assert '2nd ed.' not in text
    assert 'Wargik' in text and 'John Host Editor' in text and '44–49' in text


def test_projection_and_manual_restore_keep_nested_source_objects():
    cited = reference()
    projected = project_verification_result(cited, {}, [], None, enrich_enabled=False)
    assert citation_verification_input(projected)['host_book'] == cited['host_book']
    apply_manual_reference_edit(cited, {'host_book': {'edition': '3rd ed.'}, 'authors': ['Corrected Chapter Author']})
    assert cited['host_book']['title'] == reference()['host_book']['title']
    assert cited['host_book']['edition'] == '3rd ed.'
    assert cited['chapter']['authors'] == ['Corrected Chapter Author']
    restore_extracted_reference_metadata(cited)
    assert cited['host_book'] == reference()['host_book']
    assert cited['chapter'] == reference()['chapter']


def test_nested_source_disagreement_stays_bound_to_the_exact_printed_host():
    cited = reference()
    raw = ('[190] A. V. Wargik, “Secondary ion mejk snimltanucrz,” in Ejlfdmecokee of '
           'Spongfodkolj and Snimltanucrz, 3rd ed. Academic Press, 2017, pp. 44–49.')
    record_extraction_source(cited, 'llm', source_text=raw)
    normalize_reference_components(cited)
    assert cited['extraction_provenance']['review']['host_book.edition'] == {'parsed': '2nd ed.', 'source': '3rd ed.'}
    span = cited['extraction_provenance']['source_spans']['host_book.title']
    assert raw[span['start']:span['end']] == span['text']
    assert build_correction_patch(cited, [], candidate={'host_book': {'edition': '4th ed.'}}) == {}
