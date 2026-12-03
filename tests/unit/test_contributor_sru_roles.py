"""Catalogue roles remain meaningful throughout shared reference checking."""

from xml.etree import ElementTree

import pytest

from refchecker.checkers.dnb_sru import (
    DnbSruReferenceChecker,
    TibSruReferenceChecker,
    ZdbSruReferenceChecker,
)
from refchecker.utils.contributors import normalize_contributor_record


TITLE = "Nidobipzda Sevajucoecen von Dünnschichtsolarzellen"
AUTHOR = "Gioßujcödjil, Stefan Ewald"


def _marc_record(extra_fields="", *, primary=None):
    primary = primary or f"""
      <datafield tag="100" ind1="1" ind2=" ">
        <subfield code="a">{AUTHOR}</subfield><subfield code="4">aut</subfield>
      </datafield>"""
    return ElementTree.fromstring(f"""
    <record xmlns="http://www.loc.gov/MARC21/slim">
      <controlfield tag="001">785780521</controlfield>
      <datafield tag="245" ind1="1" ind2="0"><subfield code="a">{TITLE}</subfield></datafield>
      <datafield tag="264" ind1=" " ind2="1"><subfield code="c">2012</subfield></datafield>
      {primary}{extra_fields}
    </record>""")


def _names(record, field):
    return [item["name"] for item in record.get(field, [])]


SUPERVISORS = """
  <datafield tag="700" ind1="1" ind2=" ">
    <subfield code="a">Agert, Carsten</subfield><subfield code="4">ths</subfield>
  </datafield>
  <datafield tag="700" ind1="1" ind2=" ">
    <subfield code="a">Parisi, Jüpfol</subfield><subfield code="e">Betreuer</subfield>
  </datafield>"""


@pytest.mark.parametrize("checker_type", [DnbSruReferenceChecker, TibSruReferenceChecker, ZdbSruReferenceChecker])
def test_catalogue_parse_separates_thesis_author_and_supervisors(checker_type):
    record = checker_type._parse_record(_marc_record(SUPERVISORS))

    assert _names(record, "authors") == [AUTHOR]
    assert _names(record, "supervisors") == ["Agert, Carsten", "Parisi, Jüpfol"]
    assert record["_contributor_assessment"]["status"] == "resolved"
    assert len(record["contributors"]) == 3


@pytest.mark.parametrize("checker_type", [DnbSruReferenceChecker, TibSruReferenceChecker, ZdbSruReferenceChecker])
def test_catalogue_verify_sole_thesis_author_has_no_count_warning(checker_type, monkeypatch):
    checker = checker_type()
    record = checker_type._parse_record(_marc_record(SUPERVISORS))
    monkeypatch.setattr(checker, "search", lambda query, limit=10: [record])

    data, findings, _ = checker.verify_reference({
        "title": TITLE,
        "authors": ["S. E. Gioßujcödjil"],
        "year": 2012,
    })

    assert _names(data, "authors") == [AUTHOR]
    assert _names(data, "supervisors") == ["Agert, Carsten", "Parisi, Jüpfol"]
    assert findings == []


def test_catalogue_genuine_author_mismatch_keeps_supervisors_out_of_correction(monkeypatch):
    checker = TibSruReferenceChecker()
    record = checker._parse_record(_marc_record(SUPERVISORS))
    monkeypatch.setattr(checker, "search", lambda query, limit=10: [record])

    data, findings, _ = checker.verify_reference({
        "title": TITLE,
        "authors": ["A. Completelydifferent"],
        "year": 2012,
        "ppn": "785780521",
    })

    assert _names(data, "authors") == [AUTHOR]
    author_findings = [finding for finding in findings if (
        finding.get("error_type") or finding.get("warning_type")
    ) in {"author", "authors"}]
    assert author_findings
    for finding in author_findings:
        assert "Agert" not in str(finding)
        assert "Parisi" not in str(finding)


def test_catalogue_explicit_editor_retains_separate_role():
    record = DnbSruReferenceChecker._parse_record(_marc_record("""
      <datafield tag="700" ind1="1" ind2=" ">
        <subfield code="a">Editor, Edith</subfield><subfield code="4">edt</subfield>
      </datafield>"""))

    assert _names(record, "authors") == [AUTHOR]
    assert _names(record, "editors") == ["Editor, Edith"]
    assert record["editors"][0]["role"] == "edt"


@pytest.mark.parametrize("role_field", [
    "",
    '<subfield code="4">zzz</subfield>',
    '<subfield code="4">ctb</subfield>',
    '<subfield code="e">Mitwirkender</subfield>',
])
def test_catalogue_ambiguous_added_person_preserves_role_uncertainty(role_field, monkeypatch):
    checker = TibSruReferenceChecker()
    record = checker._parse_record(_marc_record(f"""
      <datafield tag="700" ind1="1" ind2=" ">
        <subfield code="a">Contributor, Casey</subfield>{role_field}
      </datafield>"""))
    monkeypatch.setattr(checker, "search", lambda query, limit=10: [record])

    data, findings, _ = checker.verify_reference({
        "title": TITLE, "authors": ["S. E. Gioßujcödjil"], "year": 2012,
    })

    assert _names(data, "authors") == [AUTHOR]
    assert _names(data, "unknown_contributors") == ["Contributor, Casey"]
    assert data["_contributor_assessment"]["status"] == "uncertain"
    assert "Contributor, Casey" in data["_contributor_assessment"]["unknown_role_names"]
    assert any(finding.get("correction_supported") is False for finding in findings)
    assert all("count mismatch" not in str(finding).lower() for finding in findings)


def test_catalogue_corporate_author_and_funder_preserve_distinct_roles():
    record = DnbSruReferenceChecker._parse_record(_marc_record(primary="""
      <datafield tag="110" ind1="2" ind2=" ">
        <subfield code="a">Example Research Agency</subfield><subfield code="4">aut</subfield>
      </datafield>
      <datafield tag="710" ind1="2" ind2=" ">
        <subfield code="a">Example Funding Body</subfield><subfield code="4">fnd</subfield>
      </datafield>"""))

    assert _names(record, "authors") == ["Example Research Agency"]
    assert _names(record, "corporate_contributors") == ["Example Research Agency", "Example Funding Body"]
    assert _names(record, "other_contributors") == ["Example Funding Body"]


def test_repeated_catalogue_normalization_preserves_original_role_evidence():
    record = DnbSruReferenceChecker._parse_record(_marc_record(SUPERVISORS))

    reassessed = normalize_contributor_record(record)

    assert reassessed == record
    assert len(reassessed["contributors"]) == 3


def test_explicit_catalogue_roles_survive_flattened_author_alias():
    record = DnbSruReferenceChecker._parse_record(_marc_record(SUPERVISORS))
    record["author"] = [AUTHOR, "Agert, Carsten", "Parisi, Jüpfol"]

    normalized = normalize_contributor_record(record)

    assert _names(normalized, "authors") == [AUTHOR]
    assert _names(normalized, "supervisors") == ["Agert, Carsten", "Parisi, Jüpfol"]
    assert normalized["_contributor_assessment"]["status"] == "resolved"


def test_generic_other_contributor_type_retains_attribution_uncertainty():
    record = DnbSruReferenceChecker._parse_record(_marc_record())
    record["contributors"].append({
        "name": "Contributor, Casey", "contributorType": "Other",
    })

    normalized = normalize_contributor_record(record)

    assert _names(normalized, "authors") == [AUTHOR]
    assert _names(normalized, "unknown_contributors") == ["Contributor, Casey"]
    assert normalized["_contributor_assessment"]["status"] == "uncertain"
