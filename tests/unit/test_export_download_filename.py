"""Download names for report exports.

QA 2026-12-15: an upload title such as "paper.docx" must not produce "paper.docx.docx".
QA 2026-12-17 (B26): the Word report must not carry the exact name of the uploaded
manuscript either — every report format gets one distinguishable report name.
"""

import asyncio
import importlib
from types import SimpleNamespace

import pytest


@pytest.fixture
def api_main(monkeypatch):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_export_download_filename")
    return importlib.import_module("backend.main")


@pytest.mark.parametrize("title,ext,expected", [
    # The uploaded manuscript's name is never reproduced, and no extension is doubled.
    ("sv-fixture-paper.docx", "docx", "sv-fixture-paper-SourceVerifier-report.docx"),
    ("sv-fixture-paper.docx", "html", "sv-fixture-paper-SourceVerifier-report.html"),
    ("sv-fixture-paper.docx", "md", "sv-fixture-paper-SourceVerifier-report.md"),
    ("Paper.PDF", "pdf", "Paper-SourceVerifier-report.pdf"),
    ("refs.bib", "docx", "refs-SourceVerifier-report.docx"),
    # Only an upload extension is a file extension; other dotted titles stay intact.
    ("Node.js in practice", "docx", "Node.js-in-practice-SourceVerifier-report.docx"),
    ("My Paper", "html", "My-Paper-SourceVerifier-report.html"),
    (".docx", "docx", "SourceVerifier-report.docx"),
    (None, "md", "SourceVerifier-report.md"),
])
def test_report_filename(api_main, title, ext, expected):
    assert api_main._report_filename(title, ext) == expected


@pytest.mark.parametrize("fmt,ext,expected", [
    ("docx", "docx", "Bigler_chatti-SourceVerifier-report.docx"),
    ("html", "html", "Bigler_chatti-SourceVerifier-report.html"),
])
def test_check_export_header_differs_from_the_upload(api_main, monkeypatch, fmt, ext, expected):
    from backend import export

    async def fake_check(check_id, user):
        return {"id": check_id, "paper_title": "Bigler_chatti.docx", "results": []}

    monkeypatch.setattr(api_main, "_get_accessible_check_or_404", fake_check)
    monkeypatch.setattr(export, "render_export", lambda *a, **k: (b"x", "application/octet-stream", ext))
    resp = asyncio.run(api_main.export_check_file(1, fmt=fmt, corrections=False, download=True, summary=None,
                                                  current_user=SimpleNamespace(id=1), review_lists=None))
    assert resp.headers["content-disposition"] == f'attachment; filename="{expected}"'


def test_batch_export_header_differs_from_the_upload(api_main, monkeypatch):
    from backend import export

    async def fake_batch(batch_id, user):
        return {"batch_label": "Course.docx"}, [{"id": 1}]

    async def fake_check(check_id, user_id=None):
        return {"id": check_id, "paper_title": "T", "results": []}

    monkeypatch.setattr(api_main, "_get_accessible_batch_or_404", fake_batch)
    monkeypatch.setattr(api_main.db, "get_check_by_id", fake_check)
    monkeypatch.setattr(export, "render_batch_export", lambda *a, **k: (b"x", "application/octet-stream", "docx"))
    resp = asyncio.run(api_main.export_batch_file("b" * 16, fmt="docx", current_user=SimpleNamespace(id=1),
                                                  review_lists=None))
    assert resp.headers["content-disposition"] == 'attachment; filename="Course-SourceVerifier-report.docx"'
