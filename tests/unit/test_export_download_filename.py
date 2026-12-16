"""Download names for report exports: an upload title such as "paper.docx"
must not produce "paper.docx.docx" (QA 2026-12-15, Word-Export-Dateiname)."""

import asyncio
import importlib
from types import SimpleNamespace

import pytest


@pytest.fixture
def api_main(monkeypatch):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_export_download_filename")
    return importlib.import_module("backend.main")


@pytest.mark.parametrize("title,ext,expected", [
    ("ICDTE_DE5031_Bigler_chatti.docx", "docx", "ICDTE_DE5031_Bigler_chatti.docx"),
    ("Paper.DOCX", "docx", "Paper.docx"),
    ("paper.pdf", "pdf", "paper.pdf"),
    # Other formats keep the title as before (only an identical extension is dropped).
    ("paper.docx", "html", "paper.docx.html"),
    ("paper.docx", "md", "paper.docx.md"),
    ("My Paper", "docx", "My-Paper.docx"),
    ("docx", "docx", "docx.docx"),  # no dot -> not an extension
    (".docx", "docx", "fallback.docx"),
    (None, "docx", "fallback.docx"),
])
def test_download_filename(api_main, title, ext, expected):
    assert api_main._download_filename(title, "fallback", ext) == expected


@pytest.mark.parametrize("fmt,ext,expected", [
    ("docx", "docx", "Bigler_chatti.docx"),
    ("html", "html", "Bigler_chatti.docx.html"),
])
def test_check_export_header_has_single_extension(api_main, monkeypatch, fmt, ext, expected):
    from backend import export

    async def fake_check(check_id, user):
        return {"id": check_id, "paper_title": "Bigler_chatti.docx", "results": []}

    monkeypatch.setattr(api_main, "_get_accessible_check_or_404", fake_check)
    monkeypatch.setattr(export, "render_export", lambda *a, **k: (b"x", "application/octet-stream", ext))
    resp = asyncio.run(api_main.export_check_file(1, fmt=fmt, corrections=False, download=True, summary=None,
                                                  current_user=SimpleNamespace(id=1), review_lists=None))
    assert resp.headers["content-disposition"] == f'attachment; filename="{expected}"'


def test_batch_export_header_has_single_extension(api_main, monkeypatch):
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
    assert resp.headers["content-disposition"] == 'attachment; filename="Course.docx"'
