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
