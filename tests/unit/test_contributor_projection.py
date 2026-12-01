"""Contributor role evidence survives projection and correction previews."""

from copy import deepcopy

import pytest

from backend.reference_result import (
    derive_corrected_reference,
    merge_fresh_verification,
    project_verification_result,
    safe_correction_candidate,
)


def _reference():
    return {"title": "Nidobipzda Sevajucoecen von Dünnschichtsolarzellen", "authors": ["S. E. Gioßujcödjil"], "year": 2012}


def _record(*, unresolved=False):
    return {
        "title": _reference()["title"], "year": 2012,
        "authors": [
            {"name": "Gioßujcödjil, Stefan Ewald", "role": "aut", "marc_tag": "100"},
            {"name": "Agert, Carsten", "role": "unknown-role" if unresolved else "ths", "marc_tag": "700"},
            {"name": "Parisi, Jüpfol", "role": "ths", "marc_tag": "700"},
        ],
    }


def _names(authors):
    return [author.get("name") if isinstance(author, dict) else author for author in authors]


def _role_finding(**extra):
    return {
        "warning_type": "author",
        "warning_details": "Contributor roles need review.",
        "metadata_classification": "contributor_role_unverified",
        "correction_supported": False,
        "actual_value": ["Agert, Carsten"],
        **extra,
    }


def test_thesis_projection_preserves_supervisors_as_contributors():
    record = _record()
    original = deepcopy(record)
    result = project_verification_result(_reference(), record, [], None, enrich_enabled=False)

    assert result["status"] == "verified"
    assert result["authors"] == ["S. E. Gioßujcödjil"]
    assert _names(result["verified_authors"]) == ["Gioßujcödjil, Stefan Ewald"]
    assert set(_names(result["contributors"])) == {"Gioßujcödjil, Stefan Ewald", "Agert, Carsten", "Parisi, Jüpfol"}
    assert result["contributor_assessment"]["status"] == "resolved"
    assert result["corrected_reference"] is None
    assert record == original


def test_confirmation_candidate_contains_the_role_supported_author_list():
    candidate = derive_corrected_reference(_reference(), [{"requires_user_confirmation": True}], _record())

    assert _names(candidate["authors"]) == ["Gioßujcödjil, Stefan Ewald"]


@pytest.mark.parametrize("confirmation", [False, True])
def test_unknown_roles_withhold_author_corrections(confirmation):
    findings = [_role_finding(requires_user_confirmation=confirmation)]
    candidate = derive_corrected_reference(_reference(), findings, _record(unresolved=True))

    assert candidate is None or "authors" not in candidate


def test_projection_carries_unknown_role_assessment_and_warning():
    result = project_verification_result(
        _reference(), _record(unresolved=True), [_role_finding()], None,
        enrich_enabled=False, include_raw_errors=True,
    )

    assert result["status"] == "warning"
    assert result["authors"] == _reference()["authors"]
    assert result["contributor_assessment"]["status"] == "uncertain"
    assert result["warnings"][0]["correction_supported"] is False
    assert result["warnings"][0]["metadata_classification"] == "contributor_role_unverified"
    assert result["warnings"][0]["actual_value"] == ["Agert, Carsten"]


def test_unknown_record_roles_protect_confirmation_without_a_separate_finding():
    candidate = derive_corrected_reference(
        _reference(), [{"requires_user_confirmation": True}], _record(unresolved=True),
    )

    assert "authors" not in candidate
    assert candidate["title"] == _reference()["title"]


@pytest.mark.parametrize("finding", [
    _role_finding(requires_user_confirmation=True),
    {"warning_type": "author", "correction_supported": False, "actual_value": "Agert, Carsten"},
])
def test_saved_candidates_preserve_other_supported_fields_when_authors_are_unsafe(finding):
    candidate = {"authors": ["Agert, Carsten"], "title": "Confirmed title"}

    assert safe_correction_candidate(candidate, [finding]) == {"title": "Confirmed title"}


def test_unsupported_positional_author_value_remains_review_only():
    finding = _role_finding(
        warning_details="Author 1 mismatch\n       cited: S. E. Gioßujcödjil\n       actual: Agert, Carsten",
        actual_value="Agert, Carsten",
    )

    assert derive_corrected_reference(_reference(), [finding], _record(unresolved=True)) is None


def test_reverification_replaces_stale_contributor_evidence():
    stored = dict(_reference(), contributors=[{"name": "Stale supervisor"}], contributor_assessment={"status": "uncertain"})
    projected = project_verification_result(_reference(), None, [], None, enrich_enabled=False)
    merged = merge_fresh_verification(stored, projected)

    assert merged["contributors"] == []
    assert merged["contributor_assessment"] is None

