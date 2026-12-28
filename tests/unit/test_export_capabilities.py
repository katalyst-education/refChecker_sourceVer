"""The capability check and renderer agree on missing PDF dependencies."""

import builtins
import io
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from backend import export


@pytest.mark.parametrize("missing,reason", [
    ("engine", "PDF engine (ReportLab) is unavailable — choose HTML or Markdown."),
    ("fonts", "PDF report fonts (DejaVu Sans) are unavailable — choose HTML or Markdown."),
    (None, None),
])
def test_export_capabilities_agree_with_pdf_export(monkeypatch, tmp_path, missing, reason):
    from backend import main, pdf_report

    if missing == "engine":
        real_import = builtins.__import__

        def without_pdf_engine(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "backend" and "pdf_report" in (fromlist or ()):
                raise ImportError("ReportLab unavailable")
            return real_import(name, globals, locals, fromlist, level)

        monkeypatch.setattr(builtins, "__import__", without_pdf_engine)
    elif missing == "fonts":
        monkeypatch.setattr(pdf_report, "_FONT_DIR", tmp_path)

    user = SimpleNamespace(id=1)
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: user)
    client = TestClient(main.app)
    response = client.get("/api/export/capabilities")
    assert response.status_code == 200
    assert response.json() == {"pdf": reason is None, "pdf_reason": reason}

    async def fake_check(check_id, user):
        return {"id": check_id, "paper_title": "Paper", "results": []}

    monkeypatch.setattr(main, "_get_accessible_check_or_404", fake_check)
    response = client.get("/api/export/1/file?fmt=pdf")
    if reason is None:
        assert response.status_code == 200
        assert response.content.startswith(b"%PDF-")
    else:
        assert response.status_code == 501
        assert response.json() == {"detail": reason}
        assert "Paper" in client.get("/api/export/1/file?fmt=md").text


def test_pdf_renderer_accepts_exactly_the_page_limit(monkeypatch):
    monkeypatch.setattr(export, "PDF_PAGE_LIMIT", 2)
    check = {"paper_title": "Paper", "results": []}
    pdf = export.render_batch_to_pdf([check])
    assert len(PdfReader(io.BytesIO(pdf)).pages) == 2


@pytest.mark.parametrize("path", ["/api/export/1/file?fmt=pdf", "/api/export/batch/b1/file?fmt=pdf"])
def test_too_long_pdf_export_is_an_explicit_error_not_a_truncated_download(monkeypatch, path):
    from backend import main

    check = {"id": 1, "paper_title": "Paper", "results": [{"title": "LongWord" * 850}]}

    async def fake_check(check_id, user=None, **_):
        return check

    async def fake_batch(batch_id, user):
        return {"batch_label": "Batch"}, [check]

    monkeypatch.setattr(export, "PDF_PAGE_LIMIT", 1)
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: SimpleNamespace(id=1))
    monkeypatch.setattr(main, "_get_accessible_check_or_404", fake_check)
    monkeypatch.setattr(main, "_get_accessible_batch_or_404", fake_batch)
    monkeypatch.setattr(main.db, "get_check_by_id", fake_check)

    response = TestClient(main.app).get(path)

    assert response.status_code == 422
    assert response.json() == {"detail": str(export.PdfPageLimitError())}
