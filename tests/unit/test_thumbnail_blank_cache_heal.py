"""Blank text thumbnails cached before the B11 fix must heal themselves (QA B11b).

Before B11, ``insert_textbox`` overflow produced an empty card (~790 B) that is
cached on disk and referenced by ``check_history.thumbnail_path``.  Both the
cache hit in ``get_text_thumbnail`` and the endpoint shortcut kept serving it.
Seeded placeholders (grey skeleton lines) and PDF/arXiv thumbnails must stay
untouched.
"""
import io
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend import main as backend_main
from backend import thumbnail
from backend.auth import UserInfo, require_user
from backend.thumbnail import THUMBNAIL_WIDTH, get_text_thumbnail, get_thumbnail_cache_path
from refchecker.utils import pdfium
from tests.unit.pdf_page_samples import pdf, text_at

OLD_MTIME = 1_600_000_000


def _dark_pixels(path) -> int:
    with Image.open(path) as source:
        image = source.convert("L")
        width, height = image.size
        return sum(
            1
            for y in range(2, height - 2)
            for x in range(2, width - 2)
            if image.getpixel((x, y)) < 160
        )


def _write_blank_card(path: Path) -> None:
    """Reproduce the pre-B11 output: background + frame, no text."""
    path.parent.mkdir(parents=True, exist_ok=True)
    card = Image.new("RGB", (THUMBNAIL_WIDTH, int(THUMBNAIL_WIDTH * 1.4)), (252, 252, 252))
    ImageDraw.Draw(card).rectangle((0, 0, card.width - 1, card.height - 1), outline=(204, 204, 204))
    card.save(path)
    os.utime(path, (OLD_MTIME, OLD_MTIME))
    assert _dark_pixels(path) == 0


def _long_text(tmp_path: Path) -> Path:
    body = "Generative AI tools increasingly assist with academic writing and referencing. " * 6
    text_file = tmp_path / "paper.docx.txt"
    text_file.write_text("\n".join(f"{i}. {body}" for i in range(8)), encoding="utf-8")
    return text_file


def test_cached_blank_text_thumbnail_is_regenerated(tmp_path):
    text_file = _long_text(tmp_path)
    cache_dir = str(tmp_path / "cache")
    cached = Path(get_thumbnail_cache_path(str(text_file), 1, cache_dir=cache_dir))
    _write_blank_card(cached)

    path = get_text_thumbnail(1, "", str(text_file), source_identifier=str(text_file), cache_dir=cache_dir)

    assert path == str(cached)
    assert _dark_pixels(path) > 500
    # Healed file is a normal cache hit afterwards (no second regeneration).
    mtime = os.stat(path).st_mtime_ns
    assert get_text_thumbnail(1, "", str(text_file), source_identifier=str(text_file), cache_dir=cache_dir) == path
    assert os.stat(path).st_mtime_ns == mtime


def test_seeded_placeholder_thumbnail_is_not_regenerated(tmp_path):
    cache_dir = str(tmp_path / "cache")
    placeholder = get_text_thumbnail(4, "", source_identifier="check_4_seeded", cache_dir=cache_dir)
    os.utime(placeholder, (OLD_MTIME, OLD_MTIME))
    before = Path(placeholder).read_bytes()

    again = get_text_thumbnail(4, "", source_identifier="check_4_seeded", cache_dir=cache_dir)

    assert again == placeholder
    assert os.stat(placeholder).st_mtime == OLD_MTIME
    assert Path(placeholder).read_bytes() == before


def test_regeneration_error_falls_back_to_old_file(monkeypatch, tmp_path):
    text_file = _long_text(tmp_path)
    cache_dir = str(tmp_path / "cache")
    cached = Path(get_thumbnail_cache_path(str(text_file), 1, cache_dir=cache_dir))
    _write_blank_card(cached)
    before = cached.read_bytes()

    def _boom(*_args, **_kwargs):
        raise RuntimeError("render failed")

    monkeypatch.setattr(thumbnail, "_draw_text", _boom)

    path = get_text_thumbnail(1, "", str(text_file), source_identifier=str(text_file), cache_dir=cache_dir)

    assert path == str(cached)
    assert cached.read_bytes() == before
    assert not [p for p in cached.parent.iterdir() if p != cached]


def _call_endpoint(monkeypatch, tmp_path, check, update_thumbnail=None):
    cache_dir = tmp_path / "cache"

    async def _fake_owned(check_id, user):
        return {"id": check_id, **check}

    async def _fake_cache_dir():
        cache_dir.mkdir(parents=True, exist_ok=True)
        return str(cache_dir)

    async def _fake_update_thumbnail(*_args, **_kwargs):
        return True

    monkeypatch.setattr(backend_main, "_get_owned_check_or_404", _fake_owned)
    monkeypatch.setattr(backend_main, "_get_configured_cache_dir", _fake_cache_dir)
    monkeypatch.setattr(backend_main.db, "update_check_thumbnail", update_thumbnail or _fake_update_thumbnail)
    backend_main.app.dependency_overrides[require_user] = lambda: UserInfo(id=1, provider="test")
    try:
        return TestClient(backend_main.app).get("/api/thumbnail/7?phase=completed")
    finally:
        backend_main.app.dependency_overrides.clear()


@pytest.mark.parametrize("source_type", ["file", "text"])
def test_endpoint_heals_blank_cached_thumbnail(monkeypatch, tmp_path, source_type):
    text_file = _long_text(tmp_path)
    stale = tmp_path / "old-cache" / "thumbnail.png"
    _write_blank_card(stale)

    calls = []
    original = backend_main.get_text_thumbnail_async

    async def _counting(*args, **kwargs):
        calls.append(args)
        return await original(*args, **kwargs)

    monkeypatch.setattr(backend_main, "get_text_thumbnail_async", _counting)

    resp = _call_endpoint(
        monkeypatch,
        tmp_path,
        {"source_type": source_type, "paper_source": str(text_file), "thumbnail_path": str(stale)},
    )

    assert resp.status_code == 200
    out = tmp_path / "served.png"
    out.write_bytes(resp.content)
    assert _dark_pixels(out) > 500
    assert len(calls) == 1


@pytest.mark.parametrize("source_type", ["file", "text"])
def test_old_nonblank_text_thumbnail_is_redrawn(monkeypatch, tmp_path, source_type):
    text_file = _long_text(tmp_path)
    source = str(text_file) if source_type == "file" else text_file.read_text()
    stale = Path(get_thumbnail_cache_path(source, 7, cache_dir=str(tmp_path / "cache")))
    _write_blank_card(stale)
    with Image.open(stale) as image:
        card = image.copy()
    ImageDraw.Draw(card).rectangle((10, 10, 100, 25), fill="black")
    card.save(stale)
    assert not thumbnail.is_blank_text_thumbnail(stale)

    result = _call_endpoint(
        monkeypatch, tmp_path,
        {"source_type": source_type, "paper_source": source, "thumbnail_path": str(stale)},
    )

    assert result.status_code == 200
    with Image.open(io.BytesIO(result.content)) as image:
        assert image.info.get("Font") == "SourceVerifierDejaVuSans"


@pytest.mark.parametrize("data", [b"", b"\xff"])
def test_nonblank_old_card_survives_without_readable_text(monkeypatch, tmp_path, data):
    text_file = tmp_path / "paper.txt"
    text_file.write_bytes(data)
    stale = tmp_path / "before-cache-move" / "thumbnail.png"
    _write_blank_card(stale)
    with Image.open(stale) as image:
        card = image.copy()
    ImageDraw.Draw(card).rectangle((10, 10, 100, 25), fill="black")
    card.save(stale)

    result = _call_endpoint(monkeypatch, tmp_path, {
        "source_type": "file", "paper_source": str(text_file), "thumbnail_path": str(stale),
    })

    assert result.status_code == 200
    assert result.content == stale.read_bytes()


def _no_regeneration(monkeypatch):
    async def _forbidden(*_args, **_kwargs):
        raise AssertionError("thumbnail must not be regenerated")

    for name in ("get_text_thumbnail_async", "generate_pdf_thumbnail_async", "generate_arxiv_thumbnail_async"):
        monkeypatch.setattr(backend_main, name, _forbidden)


@pytest.mark.parametrize(
    "source_type, paper_source, kind",
    [
        ("file", "paper.docx.txt", "placeholder"),
        ("text", "pasted.txt", "placeholder"),
        ("file", "/uploads/paper.pdf", "blank"),
        ("url", "https://arxiv.org/abs/2301.00001", "blank"),
    ],
)
def test_endpoint_serves_placeholder_and_pdf_thumbnails_unchanged(
    monkeypatch, tmp_path, source_type, paper_source, kind
):
    if kind == "placeholder":
        thumb = Path(get_text_thumbnail(9, "", source_identifier="check_9_seeded", cache_dir=str(tmp_path / "seed")))
    else:
        thumb = tmp_path / "pdf-cache" / "thumbnail.png"
        _write_blank_card(thumb)
    before = thumb.read_bytes()
    _no_regeneration(monkeypatch)

    resp = _call_endpoint(
        monkeypatch,
        tmp_path,
        {"source_type": source_type, "paper_source": paper_source, "thumbnail_path": str(thumb)},
    )

    assert resp.status_code == 200
    assert resp.content == before
    assert thumb.read_bytes() == before


def test_endpoint_falls_back_to_old_file_when_regeneration_fails(monkeypatch, tmp_path):
    text_file = _long_text(tmp_path)
    stale = tmp_path / "old-cache" / "thumbnail.png"
    _write_blank_card(stale)
    before = stale.read_bytes()

    async def _failed(*_args, **_kwargs):
        return None

    monkeypatch.setattr(backend_main, "get_text_thumbnail_async", _failed)

    resp = _call_endpoint(
        monkeypatch,
        tmp_path,
        {"source_type": "file", "paper_source": str(text_file), "thumbnail_path": str(stale)},
    )

    assert resp.status_code == 200
    assert resp.content == before


def test_arxiv_placeholder_gives_way_once_the_page_can_be_drawn(monkeypatch, tmp_path):
    source, cache_dir = "https://arxiv.org/abs/2301.00001", str(tmp_path / "cache")
    Path(thumbnail.get_pdf_storage_path("arxiv_2301.00001", cache_dir=cache_dir)).write_bytes(pdf(text_at(72, 700, "Title")))
    check = {"source_type": "url", "paper_source": source}
    draw = pdfium.render_page

    def busy(*_args):
        raise pdfium.PdfiumUnavailable("PDFium is busy")

    async def remember(_check_id, path):
        check["thumbnail_path"] = path

    monkeypatch.setattr(pdfium, "render_page", busy)
    placeholder = _call_endpoint(monkeypatch, tmp_path, check, remember)
    monkeypatch.setattr(pdfium, "render_page", draw)
    page = _call_endpoint(monkeypatch, tmp_path, check, remember)

    assert placeholder.status_code == page.status_code == 200
    assert Image.open(io.BytesIO(placeholder.content)).size == (200, 280)
    assert Image.open(io.BytesIO(page.content)).size == (200, 259)
