"""Share/export robustness for database-shaped verification results."""

import json
import io
import zipfile

import pytest

from backend import export


def _database_check():
    return {
        "paper_title": "Stored report",
        "timestamp": "2026-06-08T10:00:00Z",
        "results": json.dumps([
            {
                "index": 1,
                "title": "Stored reference",
                "status": "verified",
                "errors": [],
                "warnings": [],
            }
        ]),
    }


@pytest.mark.parametrize("fmt", ("html", "md", "pdf", "docx"))
def test_database_json_results_render_in_every_format(fmt):
    content, media_type, extension = export.render_export(_database_check(), fmt)
    assert content
    assert media_type
    assert extension


@pytest.mark.parametrize("fmt", ("html", "md", "pdf", "docx"))
def test_empty_database_results_render_in_every_format(fmt):
    content, _, _ = export.render_export({"paper_title": None, "results": ""}, fmt)
    assert content


def _mixed_check():
    return {"paper_title": "Mixed report", "results": [
        {"index": 1, "title": "Clean citation", "status": "verified"},
        {"index": 2, "title": "Warning citation", "status": "warning",
         "warnings": [{"message": "Year differs"}]},
        {"index": 3, "title": "Error citation", "status": "error",
         "errors": [{"error_type": "title", "message": "Wrong title"}],
         "warnings": [{"message": "Also warns"}]},
        {"index": 4, "title": "Missing citation", "status": "unverified",
         "errors": [{"error_type": "unverified", "message": "Missing"}]},
        {"index": 5, "title": "Suggested citation", "status": "suggestion",
         "suggestions": [{"message": "Optional change"}]},
    ]}


@pytest.mark.parametrize("fmt", ["html", "md", "pdf", "docx"])
@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("selected_lists", [None, "review,ask-library"])
def test_report_includes_all_references_or_selected_custom_lists(fmt, batch, selected_lists):
    check = _mixed_check()
    check["results"][1]["review_list"] = "ask-library"
    check["results"][2]["review_list"] = "review"
    check["results"][4]["review_list"] = "another-list"
    check["results"] = json.dumps(check["results"])
    if batch:
        content, _, _ = export.render_batch_export([check], fmt, review_lists=selected_lists)
    else:
        content, _, _ = export.render_export(check, fmt, review_lists=selected_lists)
    if fmt == "pdf":
        import fitz
        with fitz.open(stream=content, filetype="pdf") as document:
            text = " ".join(page.get_text() for page in document)
    elif fmt == "docx":
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            text = archive.read("word/document.xml").decode()
    else:
        text = content
    for title in ["Warning citation", "Error citation"]:
        assert title in text
    for title in ["Clean citation", "Missing citation", "Suggested citation"]:
        assert (title in text) == (selected_lists is None)
    if selected_lists and fmt == "md":
        assert "| References | 2 |" in text
        assert "**Verdict:**" in text


def test_custom_list_with_no_references_does_not_fall_back_to_full_report():
    check = _mixed_check()
    check["references"] = check["results"]
    report, _, _ = export.render_export(check, "md", review_lists="empty-list")
    assert "| References | 0 |" in report
    assert "Clean citation" not in report
