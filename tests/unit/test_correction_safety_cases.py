"""Independent correction cases shared by server and browser export tests."""

import json
from pathlib import Path

import pytest

from backend.export import CITATION_STYLES, serialize_reference_as_style
from backend.reference_editing import apply_manual_reference_edit, restore_extracted_reference_metadata
from refchecker.utils.correction_patch import apply_correction_patch, sanitize_correction_candidate


CASES = json.loads((Path(__file__).parents[1] / 'fixtures' / 'correction_safety_cases.json').read_text(encoding='utf-8'))


@pytest.mark.parametrize('case', CASES, ids=lambda case: case['name'])
@pytest.mark.parametrize('style', CITATION_STYLES)
def test_supported_corrections_match_the_browser_acceptance_cases(case, style):
    output = serialize_reference_as_style(case['reference'], style)
    for expected in case['contains']:
        assert expected in output
    for denied in case['excludes']:
        assert denied not in output


def test_flat_host_patch_updates_legacy_host_objects_without_a_nested_chapter():
    cited = {'title': 'A chapter', 'type': 'book-chapter',
             'host_book': {'title': 'A handbook', 'edition': '2nd ed.'}}
    updated = apply_correction_patch(cited, {'edition': '3rd ed.'})
    assert updated['host_book']['edition'] == '3rd ed.'
    assert cited['host_book']['edition'] == '2nd ed.'


def test_partial_manual_host_edit_preserves_a_whole_host_review():
    cited = {'title': 'A chapter', 'host_book': {'title': 'A handbook', 'edition': '2nd ed.'},
             'extraction_provenance': {'review': {
                 'host_book': {'source': 'Host details require confirmation'},
                 'host_book.edition': {'parsed': '2nd ed.', 'source': '3rd ed.'},
             }}}
    apply_manual_reference_edit(cited, {'host_book': {'edition': '3rd ed.'}})
    assert set(cited['extraction_provenance']['review']) == {'host_book'}
    restore_extracted_reference_metadata(cited)
    assert set(cited['extraction_provenance']['review']) == {'host_book', 'host_book.edition'}


def test_manual_root_identity_edit_resolves_its_nested_source_review():
    cited = {'title': 'A chapter', 'pages': '1-2', 'chapter': {'title': 'A chapter', 'pages': '1-2'},
             'extraction_provenance': {'review': {'chapter.pages': {'parsed': '1-2', 'source': '1-3'}}}}
    apply_manual_reference_edit(cited, {'pages': '1-3'})
    assert cited['chapter']['pages'] == '1-3'
    assert cited['extraction_provenance']['review'] == {}


def test_unresolved_host_evidence_protects_flat_candidates_without_a_host_object():
    assert sanitize_correction_candidate({'edition': '3rd ed.', 'publisher': 'A different press',
                                          'host_book_assessment': {'status': 'unverified'}}) is None
