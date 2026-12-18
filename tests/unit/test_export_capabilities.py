"""The PDF capability check and renderer agree on missing or incompatible engines."""

import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize("engine,reason", [
    (None, "PDF engine (PyMuPDF) is unavailable — choose HTML or Markdown."),
    (SimpleNamespace(), "PDF engine (PyMuPDF) is too old to render reports — choose HTML or Markdown."),
    (SimpleNamespace(Story=object, DocumentWriter=object, paper_rect=object), None),
])
def test_export_capabilities_agree_with_pdf_export(monkeypatch, engine, reason):
    from backend import main

    monkeypatch.setitem(sys.modules, "fitz", engine)
    user = SimpleNamespace(id=1)
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: user)
    response = TestClient(main.app).get("/api/export/capabilities")
    assert response.status_code == 200
    assert response.json() == {"pdf": reason is None, "pdf_reason": reason}
    if reason is None:
        return

    async def fake_check(check_id, user):
        return {"id": check_id, "paper_title": "Paper", "results": []}

    monkeypatch.setattr(main, "_get_accessible_check_or_404", fake_check)
    response = TestClient(main.app).get("/api/export/1/file?fmt=pdf")
    assert response.status_code == 501
    assert response.json() == {"detail": reason}


def paged_pdf_engine(pages_needed):
    """Stand-in for PyMuPDF whose story fills exactly ``pages_needed`` pages."""
    class Writer:
        def __init__(self, buffer):
            self.buffer = buffer

        def begin_page(self, mediabox):
            return self

        def end_page(self):
            self.buffer.write(b"page;")

        def close(self):
            pass

    class Story:
        def __init__(self, html):
            self.left = pages_needed

        def place(self, where):
            self.left -= 1
            return (1 if self.left > 0 else 0), None

        def draw(self, device):
            pass

    return SimpleNamespace(paper_rect=lambda name: (0, 0, 595, 842), DocumentWriter=Writer, Story=Story)


def test_pdf_renderer_refuses_to_cut_a_report_off_at_the_page_limit(monkeypatch):
    from backend import export

    monkeypatch.setitem(sys.modules, "fitz", paged_pdf_engine(export.PDF_PAGE_LIMIT))
    assert export._render_pdf_from_html("<p>report</p>") == b"page;" * export.PDF_PAGE_LIMIT

    monkeypatch.setitem(sys.modules, "fitz", paged_pdf_engine(export.PDF_PAGE_LIMIT + 1))
    with pytest.raises(export.PdfPageLimitError) as refused:
        export._render_pdf_from_html("<p>report</p>")
    assert str(export.PDF_PAGE_LIMIT) in str(refused.value)
    assert "HTML" in str(refused.value)


@pytest.mark.parametrize("path", ["/api/export/1/file?fmt=pdf", "/api/export/batch/b1/file?fmt=pdf"])
def test_too_long_pdf_export_is_an_explicit_error_not_a_truncated_download(monkeypatch, path):
    from backend import export, main

    check = {"id": 1, "paper_title": "Paper", "results": []}

    async def fake_check(check_id, user=None, **_):
        return check

    async def fake_batch(batch_id, user):
        return {"batch_label": "Batch"}, [check]

    monkeypatch.setitem(sys.modules, "fitz", paged_pdf_engine(export.PDF_PAGE_LIMIT + 1))
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: SimpleNamespace(id=1))
    monkeypatch.setattr(main, "_get_accessible_check_or_404", fake_check)
    monkeypatch.setattr(main, "_get_accessible_batch_or_404", fake_batch)
    monkeypatch.setattr(main.db, "get_check_by_id", fake_check)

    response = TestClient(main.app).get(path)

    assert response.status_code == 422
    assert response.json() == {"detail": (
        "This report is longer than the 200 pages a PDF export can hold. Choose HTML, Markdown or Word instead."
    )}
