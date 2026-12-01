import pytest

from backend.reference_editing import (
    apply_manual_reference_edit,
    normalize_manual_reference_overrides,
    restore_extracted_reference_metadata,
)


def test_manual_edit_preserves_original_and_accepts_title_authors_and_year():
    reference = {
        "title": "Technologieund Innovationsmanagement",
        "authors": ["Alexander Gerybadze"],
        "year": 2004,
        "venue": "Vahlen",
        "doi": None,
        "cited_url": None,
        "status": "unverified",
        "errors": [{"error_type": "unverified"}],
        "verified_title": "Stale verified title",
    }

    apply_manual_reference_edit(
        reference,
        {
            "title": "Technologie- und Innovationsmanagement",
            "authors": ["Alexander Gerybadze", "Second Author"],
            "year": "2005",
            "venue": "Vahlen",
            "doi": "",
            "arxiv_id": "",
            "cited_url": "https://example.org/book",
        },
        edited_by=7,
    )

    assert reference["title"] == "Technologie- und Innovationsmanagement"
    assert reference["authors"] == ["Alexander Gerybadze", "Second Author"]
    assert reference["year"] == 2005
    assert reference["cited_url"] == "https://example.org/book"
    assert reference["manual_edit"]["original"]["title"] == "Technologieund Innovationsmanagement"
    assert reference["manual_edit"]["edited_by"] == 7
    assert set(reference["manual_edit"]["edited_fields"]) >= {
        "title", "authors", "year", "cited_url",
    }
    assert "errors" not in reference
    assert "verified_title" not in reference


def test_second_manual_edit_keeps_first_extracted_snapshot():
    reference = {"title": "Extracted", "authors": ["Author"], "year": 2000}
    apply_manual_reference_edit(reference, {"title": "First edit"})
    apply_manual_reference_edit(reference, {"title": "Second edit", "year": 2001})

    assert reference["manual_edit"]["original"]["title"] == "Extracted"
    assert reference["manual_edit"]["original"]["year"] == 2000


def test_restore_manual_edit_recovers_all_extracted_fields():
    reference = {
        "title": "Extracted",
        "authors": ["Original Author"],
        "year": 2000,
        "venue": "Original Venue",
    }
    apply_manual_reference_edit(
        reference,
        {"title": "Edited", "authors": ["Edited Author"], "year": 2001},
    )

    restore_extracted_reference_metadata(reference)

    assert reference["title"] == "Extracted"
    assert reference["authors"] == ["Original Author"]
    assert reference["year"] == 2000
    assert reference["venue"] == "Original Venue"
    assert "manual_edit" not in reference


def test_manual_edit_rejects_non_list_authors_and_invalid_year():
    with pytest.raises(ValueError, match="Authors must"):
        normalize_manual_reference_overrides({"authors": "One, Two"})
    with pytest.raises(ValueError, match="whole number"):
        normalize_manual_reference_overrides({"year": "two thousand"})


def test_blank_optional_text_fields_remain_verifier_safe_strings():
    normalized = normalize_manual_reference_overrides({
        "venue": "  ",
        "doi": "",
        "arxiv_id": None,
        "cited_url": "  ",
    })

    assert normalized == {
        "venue": "",
        "doi": "",
        "arxiv_id": "",
        "cited_url": "",
    }
    assert all(value.strip() == "" for value in normalized.values())


def test_manual_undo_restores_existing_aliases_and_identifier_containers():
    reference = {'title': 'A study', 'authors': ['A. Author'], 'year': 2020,
                 'doi': '10.1234/original', 'DOI': '10.1234/original',
                 'externalIds': {'DOI': '10.1234/original'}, 'pages': '1-2', 'page': '1-2',
                 'issue': '2', 'number': '2'}
    apply_manual_reference_edit(reference, {'doi': '10.1234/new', 'pages': '3-4', 'issue': '3'})
    restore_extracted_reference_metadata(reference)
    assert reference['doi'] == reference['DOI'] == reference['externalIds']['DOI'] == '10.1234/original'
    assert reference['pages'] == reference['page'] == '1-2'
    assert reference['issue'] == reference['number'] == '2'


def test_manual_confirmation_resolves_a_field_review_and_keeps_its_undo_evidence():
    review = {'title': {'parsed': 'A study', 'source': 'A different title'}, 'source': {'source': None}}
    reference = {'title': 'A study', 'authors': ['A. Author'], 'extraction_provenance': {'review': review.copy()}}
    apply_manual_reference_edit(reference, {'title': 'A study'})
    assert reference['extraction_provenance']['review'] == {'source': review['source']}
    assert reference['manual_edit']['resolved_source_fields'] == ['title']
    restore_extracted_reference_metadata(reference)
    assert reference['extraction_provenance']['review'] == review


def test_nested_chapter_edits_update_the_verifier_identity_fields():
    reference = {'title': 'Extracted title', 'authors': ['Original Author'], 'year': 2000,
                 'chapter': {'title': 'Extracted title', 'authors': ['Original Author'], 'year': 2000}}
    apply_manual_reference_edit(reference, {'chapter': {'title': 'Reviewed title', 'authors': ['Reviewed Author']}})
    assert reference['title'] == reference['chapter']['title'] == 'Reviewed title'
    assert reference['authors'] == reference['chapter']['authors'] == ['Reviewed Author']
