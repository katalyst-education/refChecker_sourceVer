"""Source-supported contributor roles survive author normalization."""

from copy import deepcopy
from xml.etree import ElementTree

import pytest

from refchecker.checkers.dnb_sru import TibSruReferenceChecker
from refchecker.utils.author_utils import compare_authors as compare_authors_legacy
from refchecker.utils.contributors import normalize_contributors
from refchecker.utils.text_utils import compare_authors


def names(record, field):
    return [contributor["name"] for contributor in record[field]]


def thesis_record():
    return {
        "title": "Nidobipzda Sevajucoecen von Dünnschichtsolarzellen",
        "type": "dissertation",
        "authors": [
            {
                "name": "Gioßujcödjil, Stefan Ewald",
                "kind": "person",
                "marc_tag": "100",
                "role": "aut",
            },
            {
                "name": "Agert, Carsten",
                "kind": "person",
                "marc_tag": "700",
                "role": "ths",
            },
            {
                "name": "Parisi, Jüpfol",
                "kind": "person",
                "marc_tag": "700",
                "role": "ths",
            },
        ],
    }


def test_dissertation_86_keeps_one_author_and_two_supervisors():
    normalized = normalize_contributors(thesis_record())

    assert names(normalized, "authors") == ["Gioßujcödjil, Stefan Ewald"]
    assert names(normalized, "supervisors") == ["Agert, Carsten", "Parisi, Jüpfol"]
    assert normalized["assessment"]["unknown_role_names"] == []
    assert normalized["assessment"]["status"] == "resolved"


def test_shared_author_comparison_uses_explicit_supervisor_roles():
    matched, message = compare_authors(
        ["S. E. Gioßujcödjil"],
        thesis_record()["authors"],
    )

    assert matched, message
    assert "count mismatch" not in message.lower()


def test_legacy_author_comparison_uses_explicit_supervisor_roles():
    result = compare_authors_legacy(
        ["Jane Doe"],
        [{"name": "Jane Doe", "role": "aut"}, {"name": "John Smith", "role": "ths"}],
    )

    assert result["match"], result["details"]


@pytest.mark.parametrize("role", ["aut", "author", "Verfasser", "Verfasserin", "http://id.loc.gov/vocabulary/relators/aut"])
def test_explicit_author_role_is_recognized(role):
    normalized = normalize_contributors({"authors": [{"name": "Jane Doe", "marc_tag": "700", "role": role}]})

    assert names(normalized, "authors") == ["Jane Doe"]
    assert normalized["unknown_contributors"] == []


@pytest.mark.parametrize("role", ["edt", "editor", "Herausgeber", "Herausgeberin", "https://id.loc.gov/vocabulary/relators/edt"])
def test_explicit_editor_role_is_preserved(role):
    normalized = normalize_contributors({"authors": [{"name": "Jane Doe", "marc_tag": "700", "role": role}]})

    assert normalized["authors"] == []
    assert names(normalized, "editors") == ["Jane Doe"]


@pytest.mark.parametrize("role", ["ths", "dgs", "thesis advisor", "supervisor", "Betreuer", "http://id.loc.gov/vocabulary/relators/ths"])
def test_explicit_supervisor_role_is_preserved(role):
    normalized = normalize_contributors({"authors": [{"name": "Jane Doe", "marc_tag": "700", "role": role}]})

    assert normalized["authors"] == []
    assert names(normalized, "supervisors") == ["Jane Doe"]


@pytest.mark.parametrize("contributor", [
    {"name": "Jane Doe", "roles": ["ths"]},
    {"name": "Jane Doe", "contributorType": "Supervisor"},
    {"name": "Jane Doe", "contributorType": "DataCurator"},
])
def test_structured_role_aliases_are_classified(contributor):
    normalized = normalize_contributors({"authors": [contributor]})
    expected_field = "other_contributors" if contributor.get("contributorType") == "DataCurator" else "supervisors"

    assert normalized["authors"] == []
    assert names(normalized, expected_field) == ["Jane Doe"]


def test_author_and_editor_roles_for_the_same_person_are_both_preserved():
    normalized = normalize_contributors({"authors": [{"name": "Jane Doe", "role": "aut; edt"}]})

    assert names(normalized, "authors") == ["Jane Doe"]
    assert names(normalized, "editors") == ["Jane Doe"]


def test_plain_provider_author_lists_remain_supported():
    normalized = normalize_contributors({"authors": ["Jane Doe", {"name": "John Smith"}]})

    assert names(normalized, "authors") == ["Jane Doe", "John Smith"]


def test_role_free_main_personal_entry_remains_an_author():
    normalized = normalize_contributors({"authors": [{"name": "Jane Doe", "marc_tag": "100"}]})

    assert names(normalized, "authors") == ["Jane Doe"]


@pytest.mark.parametrize("role", [None, "", "unrecognized cataloguing role"])
def test_additional_catalogue_contributor_with_unknown_role_keeps_uncertainty(role):
    contributor = {"name": "John Smith", "kind": "person", "marc_tag": "700"}
    if role is not None:
        contributor["role"] = role
    normalized = normalize_contributors({"authors": [
        {"name": "Jane Doe", "marc_tag": "100", "role": "aut"},
        contributor,
    ]})

    assert names(normalized, "authors") == ["Jane Doe"]
    assert names(normalized, "unknown_contributors") == ["John Smith"]
    assert "John Smith" in normalized["assessment"]["unknown_role_names"]
    assert normalized["assessment"]["status"] == "uncertain"


@pytest.mark.parametrize("role", ["trl", "fnd", "ill"])
def test_known_other_roles_are_retained_as_other_contributors(role):
    normalized = normalize_contributors({"authors": [{"name": "Jane Doe", "marc_tag": "700", "role": role}]})

    assert normalized["authors"] == []
    assert names(normalized, "other_contributors") == ["Jane Doe"]
    assert normalized["unknown_contributors"] == []


@pytest.mark.parametrize("role", ["ctb", "contributor", "Mitwirkender", "Mitwirkende"])
def test_broad_contributor_roles_preserve_authorship_uncertainty(role):
    normalized = normalize_contributors({"authors": [
        {"name": "Jane Doe", "marc_tag": "100", "role": "aut"},
        {"name": "John Smith", "marc_tag": "700", "role": role},
    ]})

    assert names(normalized, "authors") == ["Jane Doe"]
    assert names(normalized, "other_contributors") == ["John Smith"]
    assert names(normalized, "unknown_contributors") == ["John Smith"]
    assert normalized["assessment"]["status"] == "uncertain"


def test_explicit_institutional_authors_participate_in_author_comparison():
    normalized = normalize_contributors({
        "corporate_contributors": [
            {"name": "IBULU", "kind": "organization", "marc_tag": "110", "role": "aut"},
            {"name": "IEA-PVPS", "kind": "organization", "marc_tag": "710", "role": "aut"},
        ]
    })

    assert names(normalized, "authors") == ["IBULU", "IEA-PVPS"]
    assert names(normalized, "corporate_contributors") == ["IBULU", "IEA-PVPS"]


def test_issuing_body_is_preserved_alongside_the_personal_author():
    normalized = normalize_contributors({
        "authors": [{"name": "Jane Doe"}],
        "corporate_contributors": [{"name": "Example Institute", "kind": "organization", "role": "isb"}],
    })

    assert names(normalized, "authors") == ["Jane Doe"]
    assert names(normalized, "corporate_contributors") == ["Example Institute"]


def test_explicit_typed_editor_and_supervisor_fields_are_respected():
    normalized = normalize_contributors({
        "authors": ["Jane Doe"],
        "editors": [{"name": "John Smith"}],
        "supervisors": ["Ada Green"],
    })

    assert names(normalized, "authors") == ["Jane Doe"]
    assert names(normalized, "editors") == ["John Smith"]
    assert names(normalized, "supervisors") == ["Ada Green"]


def test_contributor_normalization_preserves_the_source_record():
    source = thesis_record()
    original = deepcopy(source)

    normalized = normalize_contributors(source)
    normalized["authors"][0]["name"] = "Changed in normalized result"

    assert source == original


def test_distinct_names_are_preserved_in_source_order():
    normalized = normalize_contributors({"authors": ["J. Smith", "John Smith", "Jane Smith"]})

    assert names(normalized, "authors") == ["J. Smith", "John Smith", "Jane Smith"]


def test_repeated_normalization_keeps_classification_and_uncertainty():
    source = thesis_record()
    source["authors"].append({"name": "Unknown Contributor", "marc_tag": "700"})

    first = normalize_contributors(source)
    second = normalize_contributors(first)

    for field in ("authors", "editors", "supervisors", "unknown_contributors", "corporate_contributors"):
        assert names(first, field) == names(second, field)
    assert first["assessment"]["unknown_role_names"] == second["assessment"]["unknown_role_names"]


def test_empty_record_explicitly_reports_unavailable_contributor_metadata():
    normalized = normalize_contributors({"title": "A book with missing contributor metadata"})

    assert normalized["authors"] == []
    assert normalized["assessment"]["status"] == "unavailable"


def test_tib_thesis_catalogue_roles_reach_the_shared_author_check(monkeypatch):
    record = ElementTree.fromstring("""
        <record xmlns="http://www.loc.gov/MARC21/slim">
          <controlfield tag="001">785780521</controlfield>
          <datafield tag="100"><subfield code="a">Gioßujcödjil, Stefan Ewald</subfield><subfield code="4">aut</subfield></datafield>
          <datafield tag="700"><subfield code="a">Agert, Carsten</subfield><subfield code="4">ths</subfield></datafield>
          <datafield tag="700"><subfield code="a">Parisi, Jüpfol</subfield><subfield code="e">Betreuer</subfield></datafield>
          <datafield tag="245"><subfield code="a">Nidobipzda Sevajucoecen von Dünnschichtsolarzellen</subfield></datafield>
          <datafield tag="264"><subfield code="c">2012</subfield></datafield>
        </record>
    """)
    checker = TibSruReferenceChecker()
    candidate = checker._parse_record(record)
    monkeypatch.setattr(checker, "search", lambda query, limit=10: [candidate])

    matched, findings, url = checker.verify_reference({
        "title": "Nidobipzda Sevajucoecen von Dünnschichtsolarzellen",
        "authors": ["S. E. Gioßujcödjil"],
        "year": 2012,
        "ppn": "785780521",
    })

    assert matched is not None
    assert names(matched, "authors") == ["Gioßujcödjil, Stefan Ewald"]
    assert names(matched, "supervisors") == ["Agert, Carsten", "Parisi, Jüpfol"]
    assert findings == []
    assert url == "https://www.tib.eu/de/suchen/id/TIBKAT:785780521"
