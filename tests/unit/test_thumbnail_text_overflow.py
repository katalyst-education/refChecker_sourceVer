"""Text thumbnails must show content even when the excerpt overflows the box.

The former ``insert_textbox`` wrote nothing when the text did not fit, so a
DOCX (long paragraphs) or a large .bib produced a blank card (QA B11).
"""
import os
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import main as backend_main
from backend.auth import UserInfo, require_user
from backend.thumbnail import get_text_preview, get_text_thumbnail


def _dark_pixels(path: str) -> int:
    with Image.open(path).convert("L") as image:
        width, height = image.size
        # Skip the 2px frame; count clearly dark (text) pixels only.
        return sum(
            1
            for y in range(2, height - 2)
            for x in range(2, width - 2)
            if image.getpixel((x, y)) < 160
        )


def _docx_paragraphs() -> list[str]:
    body = (
        "Generative AI tools increasingly assist with academic writing, yet the "
        "references they produce are frequently fabricated, incomplete or attributed "
        "to the wrong authors. This mapping study collects evidence on how reliable "
        "referencing can be ensured and which verification strategies are proposed. "
    )
    return [
        "A Synthetic Mapping Study of Reliable Referencing",
        "Reliable Referencing in the Age of Generative AI",
        "Jane Doe",
        "Example University, Faculty of Computer Science",
        *[f"{i}. {body * 2}" for i in range(1, 8)],
    ]


def _write_docx(path: Path, paragraphs: list[str]) -> None:
    paras = "".join(f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paras}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml)


def test_text_thumbnail_renders_overflowing_paragraph_text(tmp_path):
    text_file = tmp_path / "paper.docx.txt"
    text_file.write_text("\n".join(_docx_paragraphs()), encoding="utf-8")

    path = get_text_thumbnail(
        1, "", str(text_file), source_identifier=str(text_file), cache_dir=str(tmp_path / "cache")
    )

    assert path and Path(path).exists()
    assert _dark_pixels(path) > 500


def test_text_thumbnail_renders_long_bib_with_many_short_lines(tmp_path):
    bib = tmp_path / "large.bib"
    bib.write_text(
        "\n".join(
            f"@article{{key{i},\n  title={{Short title {i}}},\n  author={{A and B}},\n  year={{2020}}}}"
            for i in range(40)
        ),
        encoding="utf-8",
    )

    path = get_text_thumbnail(2, "", str(bib), source_identifier=str(bib), cache_dir=str(tmp_path / "cache"))

    assert path and Path(path).exists()
    assert _dark_pixels(path) > 500


def test_text_thumbnail_short_text_and_placeholder_still_render(tmp_path):
    short = tmp_path / "mini.bib"
    short.write_text("@article{a,\n  title={Attention is all you need},\n  year={2017}}\n", encoding="utf-8")
    text_path = get_text_thumbnail(3, "", str(short), source_identifier=str(short), cache_dir=str(tmp_path / "c1"))
    placeholder_path = get_text_thumbnail(4, "", source_identifier="check_4_seeded", cache_dir=str(tmp_path / "c2"))

    assert _dark_pixels(text_path) > 100
    # Placeholder skeleton ("T" icon + grey lines) is still drawn.
    assert Path(placeholder_path).exists()
    with Image.open(placeholder_path).convert("L") as image:
        assert min(image.getdata()) < 200


@pytest.mark.parametrize("text", ["a" * 3000, "ü" * 3000, "漢" * 3000, "a漢" * 1500])
def test_long_words_are_drawn_inside_the_card(tmp_path, text):
    image = Image.open(get_text_preview(1, text, cache_dir=str(tmp_path / "cache"))).convert("L")

    left, top, right, bottom = image.point(lambda value: 255 * (value < 120)).getbbox()
    assert left >= 40 and top >= 40 and right <= image.width - 40 and bottom > 100


def test_every_character_has_its_own_look(tmp_path):
    def card(text):
        return Path(get_text_preview(1, text, source_identifier=text, cache_dir=str(tmp_path / "cache"))).read_bytes()

    letters = "aäöüßéł€„–ΩЖ中한か\ufffd"
    assert len({card(letter) for letter in letters}) == len(letters)
    assert card("\U0001f680") == card("\ufffd"), "a character without a glyph is marked as such"
    assert card("\U0001d465") == card("x")


def test_preview_drawn_with_an_older_font_is_drawn_again(tmp_path):
    text_file = tmp_path / "paper.txt"
    text_file.write_text("„Größe“ – Ελληνικά", encoding="utf-8")

    def preview():
        return Path(get_text_preview(1, "", str(text_file), source_identifier="paper", cache_dir=str(tmp_path / "cache")))

    current = preview().read_bytes()
    Image.new("RGB", (1600, 2240), "white").save(preview())
    assert preview().read_bytes() == current

    os.utime(preview(), (1_600_000_000, 1_600_000_000))
    assert preview().stat().st_mtime == 1_600_000_000, "a current card is not drawn again"

    Image.new("RGB", (1600, 2240), "white").save(preview())
    pasted = get_text_preview(1, text_file.read_text(encoding="utf-8"), source_identifier="paper", cache_dir=str(tmp_path / "cache"))
    assert Path(pasted).read_bytes() == current

    text_file.unlink()
    Image.new("RGB", (1600, 2240), "white").save(preview())
    old = preview().read_bytes()
    assert preview().read_bytes() == old, "without the text the old card is better than none"


def test_thumbnail_endpoint_shows_docx_text(monkeypatch, tmp_path):
    docx_path = tmp_path / "paper.docx"
    _write_docx(docx_path, _docx_paragraphs())
    converted = docx_path.with_suffix(".docx.txt")
    cache_dir = tmp_path / "cache"

    async def _fake_owned(check_id, user):
        return {"id": check_id, "source_type": "file", "paper_source": str(converted)}

    async def _fake_cache_dir():
        cache_dir.mkdir(parents=True, exist_ok=True)
        return str(cache_dir)

    async def _fake_update_thumbnail(*_args, **_kwargs):
        return True

    monkeypatch.setattr(backend_main, "_get_owned_check_or_404", _fake_owned)
    monkeypatch.setattr(backend_main, "_get_configured_cache_dir", _fake_cache_dir)
    monkeypatch.setattr(backend_main.db, "update_check_thumbnail", _fake_update_thumbnail)
    backend_main.app.dependency_overrides[require_user] = lambda: UserInfo(id=1, provider="test")
    try:
        resp = TestClient(backend_main.app).get("/api/thumbnail/4?phase=completed")
    finally:
        backend_main.app.dependency_overrides.clear()

    assert resp.status_code == 200
    out = tmp_path / "thumb.png"
    out.write_bytes(resp.content)
    assert _dark_pixels(str(out)) > 500
