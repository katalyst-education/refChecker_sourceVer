"""Contributor roles give matching evidence and corrections in every path."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from backend.reference_result import project_verification_result
from backend.refchecker_wrapper import ProgressRefChecker
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.core import bulk_pipeline
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.reference_metadata import cited_metadata_changed


CITED = {
    "title": "Nidobipzda Sevajucoecen von Dünnschichtsolarzellen",
    "authors": ["S. E. Gioßujcödjil"],
    "year": 2012,
    "type": "dissertation",
}
RECORD = {
    "title": CITED["title"],
    "authors": [
        {"name": "Gioßujcödjil, Stefan Ewald", "marc_tag": "100", "role": "aut"},
        {"name": "Agert, Carsten", "marc_tag": "700", "role": "ths"},
        {"name": "Parisi, Jüpfol", "marc_tag": "700", "role": "ths"},
    ],
    "publication_year": 2012,
    "year": 2012,
    "type": "dissertation",
    "_matched_database": "TIB Catalogue",
}


@pytest.mark.parametrize("scenario", ["resolved_supervisors", "unknown_role", "wrong_author"])
def test_contributor_findings_have_cli_web_search_all_and_bulk_parity(monkeypatch, scenario):
    monkeypatch.setattr(EnhancedHybridReferenceChecker, "_initialize_checker", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(EnhancedHybridReferenceChecker, "_cross_verify_secondary", lambda *_: None)
    hybrid = EnhancedHybridReferenceChecker()
    candidate = deepcopy(RECORD)
    cited = deepcopy(CITED)
    if scenario == "unknown_role":
        candidate["authors"][1].pop("role")
    elif scenario == "wrong_author":
        cited["authors"] = ["A. Wrong"]
    old_findings = [{
        "warning_type": "author",
        "warning_details": "Author count mismatch: 1 cited vs 3 correct",
        "ref_authors_correct": [person["name"] for person in RECORD["authors"]],
    }]
    monkeypatch.setattr(hybrid, "_verify_reference_core", lambda *_args, **_kwargs: (
        deepcopy(candidate), deepcopy(old_findings), "https://www.tib.eu/de/suchen/id/TIBKAT:785780521"
    ))
    cli = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli.non_arxiv_checker, cli.enable_parallel = hybrid, False
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.checker = hybrid

    findings, url, data = cli.verify_reference(None, deepcopy(cited))
    assert web._verify_reference_body(deepcopy(cited)) == (data, findings, url)
    search_data, search_findings, search_url = hybrid.verify_reference(deepcopy(cited), force_all_databases=True)
    assert (search_data, search_findings or [], search_url) == (data, findings or [], url)

    record_result = Mock()
    monkeypatch.setattr(bulk_pipeline, "_record_reference_result_silent", record_result)
    bulk_pipeline._verify_bibliography_silent(cli, None, [deepcopy(cited)], False, BulkVerificationCache())
    assert record_result.call_args.kwargs["verified_data"] == data
    assert (record_result.call_args.args[3] or []) == (findings or [])

    projected = project_verification_result(cited, data, findings, url, enrich_enabled=False)
    assert projected["cited_metadata"]["authors"] == cited["authors"]
    assert [person["name"] for person in projected["verified_authors"]] == ["Gioßujcödjil, Stefan Ewald"]
    if scenario == "resolved_supervisors":
        assert not findings
        assert projected["status"] == "verified"
        assert projected["corrected_reference"] is None
    elif scenario == "unknown_role":
        assert data["_contributor_assessment"]["status"] == "uncertain"
        assert any(item.get("metadata_classification") == "contributor_role_unverified" for item in findings)
        assert projected["status"] == "warning"
        assert projected["corrected_reference"] is None
        assert all(item.get("correction_supported") is False for item in projected["warnings"])
    else:
        assert projected["status"] == "error"
        assert any(item["error_type"] == "author" for item in projected["errors"])
        assert all("Agert" not in str(value) and "Parisi" not in str(value)
                   for value in (projected["corrected_reference"] or {}).get("authors", []))


@pytest.mark.parametrize("field", ["editors", "supervisors", "contributors", "corporate_contributors"])
def test_contributor_group_changes_require_new_citation_verification(field):
    before = {**CITED, field: [{"name": "Jane Doe", "role": "edt"}]}
    after = {**CITED, field: [{"name": "Jane Doe", "role": "ths"}]}

    assert cited_metadata_changed(before, after)
    cache = BulkVerificationCache()
    cache.put(before, ([], "https://example.org/record", RECORD))
    assert cache.get(after) is None


def test_an_added_author_role_change_requires_new_citation_verification():
    before = {**CITED, "authors": [
        {"name": "Jane Doe", "role": "aut"},
        {"name": "John Smith", "role": "aut"},
    ]}
    after = deepcopy(before)
    after["authors"][1]["role"] = "ths"

    assert cited_metadata_changed(before, after)
    cache = BulkVerificationCache()
    cache.put(before, ([], "https://example.org/record", RECORD))
    assert cache.get(after) is None


def test_retrieved_contributor_assessments_preserve_the_printed_citation_identity():
    with_retrieved = {**CITED, "verified_authors": RECORD["authors"],
                      "contributor_assessment": {"status": "resolved", "unknown_role_names": []}}

    assert not cited_metadata_changed(CITED, with_retrieved)
