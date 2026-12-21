"""Unit tests for the retraction signal (OpenAlex is_retracted, no fabrication)."""

import requests

from backend import retraction
from refchecker.core import retraction as core


def _refs():
    return [
        {"index": 1, "title": "Retracted study", "doi": "10.1000/retracted"},
        {"index": 2, "title": "Clean study", "doi": "https://doi.org/10.1000/clean"},
        {"index": 3, "title": "No DOI study", "authors": []},
        {"index": 4, "title": "Unknown-to-openalex", "doi": "10.9999/notfound"},
    ]


def _fake_fetch(dois):
    # Simulates OpenAlex: only knows about two of the DOIs.
    db = {
        "10.1000/retracted": {"is_retracted": True, "title": "Retracted study (OA)"},
        "10.1000/clean": {"is_retracted": False, "title": "Clean study (OA)"},
    }
    return {d: db[d] for d in dois if d in db}


def test_normalize_doi_variants():
    assert retraction.normalize_doi("https://doi.org/10.1000/abc") == "10.1000/abc"
    assert retraction.normalize_doi("doi:10.1000/abc") == "10.1000/abc"
    assert retraction.normalize_doi("10.1000/abc.") == "10.1000/abc"
    assert retraction.normalize_doi("not a doi") is None
    assert retraction.normalize_doi(None) is None


def test_flags_only_real_retractions():
    res = retraction.check_retractions(_refs(), fetch=_fake_fetch)
    by_idx = {r["index"]: r for r in res["results"]}
    assert by_idx[1]["status"] == "retracted"
    assert by_idx[2]["status"] == "clean"
    assert by_idx[3]["status"] == "no_doi"
    assert by_idx[4]["status"] == "unknown"
    assert res["retracted"] == 1
    assert res["with_doi"] == 3
    assert res["source"] == "openalex"


def test_no_fabrication_when_fetch_empty():
    # If the source returns nothing, NOTHING is flagged retracted.
    res = retraction.check_retractions(_refs(), fetch=lambda dois: {})
    assert res["retracted"] == 0
    assert all(r["status"] in ("no_doi", "unknown") for r in res["results"])


def test_handles_non_list_and_non_dict():
    assert retraction.check_retractions(None, fetch=_fake_fetch)["checked"] == 0
    res = retraction.check_retractions([{"index": 1, "doi": "10.1000/retracted"}, "garbage"], fetch=_fake_fetch)
    assert res["retracted"] == 1
    assert res["checked"] == 1


def test_screen_matches_resolved_doi_and_queries_each_doi_once():
    refs = [
        {"index": 1, "doi": "10.1000/wrong", "verified_doi": "https://doi.org/10.1000/retracted"},
        {"index": 2, "cited_url": "https://doi.org/10.1000/retracted"},
    ]

    def fetch(dois):
        assert dois == ["10.1000/retracted"]
        return _fake_fetch(dois)

    report = core.check_retractions(refs, fetch=fetch)
    assert report["retracted"] == 2
    assert report["with_doi"] == 1


def test_openalex_batches_authenticates_and_leaves_incomplete_results_unknown(monkeypatch):
    class Response:
        status_code = 200

        def json(self):
            return {"results": [
                {"doi": "https://doi.org/10.1000/test0", "is_retracted": False},
                {"doi": "https://doi.org/10.1000/test1"},
            ]}

    batches = []

    def get(url, *, params, headers, timeout):
        assert headers == {"Authorization": "Bearer test-key"}
        batches.append(params["filter"].removeprefix("doi:").split("|"))
        return Response()

    monkeypatch.setenv("OPENALEX_API_KEY", "test-key")
    monkeypatch.setattr(requests, "get", get)
    report = core.check_retractions([{"doi": f"10.1000/test{i}"} for i in range(41)])
    assert [len(batch) for batch in batches] == [40, 1]
    assert report["clean"] == 1
    assert report["unknown"] == 40
