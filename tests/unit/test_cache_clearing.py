import asyncio
import os
import sqlite3
import sys
import tempfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import backend.main as api_main
from backend import thumbnail
from backend.database import Database
from backend.main import _clear_cache_directory
from refchecker.checkers.springer_nature import SpringerNatureReferenceChecker
from refchecker.utils import cache_utils

ADMIN = SimpleNamespace(is_admin=True)
REFUSED = "This folder contains other files. Choose an empty folder or an existing SourceVerifier cache."
LLM_FILE = "a" * 64 + ".json"


def _put(path, content="foreign"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _tree(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in Path(root).rglob("*")
    }


def _files(root):
    return {path for path in Path(root).rglob("*") if path.is_file() or path.is_symlink()}


def _fake_fitz():
    """Just enough PyMuPDF for the corrections writer to save its file."""
    annot = SimpleNamespace(set_info=lambda **_: None, update=lambda: None)
    page = SimpleNamespace(
        search_for=lambda _: [SimpleNamespace(x1=1, y0=1)],
        add_strikeout_annot=lambda _: None,
        add_text_annot=lambda *_: annot,
    )

    class Document(list):
        def save(self, path, **_):
            Path(path).write_bytes(b"%PDF")

        def close(self):
            pass

    return SimpleNamespace(open=lambda _: Document([page]), Point=lambda *_: None)


def _fill_cache(cache_dir, monkeypatch):
    """Write every kind of cache file, through the production writers."""
    root = str(cache_dir)
    upload = _put(cache_dir.parent / "my päper (1).pdf")
    specs = (
        "2312.02091v2",
        "https://arxiv.org/abs/astro-ph/9901001",
        "https://openreview.net/forum?id=H8tismBT3Q",
        "https://example.org/paper.pdf",
        str(upload),
        "10.1000/some-doi",
    )
    for spec in specs:
        cache_utils.cache_pdf(root, spec, BytesIO(b"%PDF"))
        cache_utils.cache_bibliography(root, spec, [{"title": "T"}], "Provider:model/x:http://host:1")
        cache_utils.cache_bibliography(root, spec, [{"title": "T"}])
        for path in (
            thumbnail.get_thumbnail_cache_path(spec, cache_dir=root),
            thumbnail.get_preview_cache_path(spec, cache_dir=root),
            thumbnail.get_pdf_page_preview_cache_path(spec, 3, cache_dir=root),
            cache_utils.get_cached_artifact_path(root, spec, "paper_body.pdf"),
            # Names written by earlier versions.
            cache_utils.get_cached_artifact_path(root, spec, "bibliography.json"),
            cache_utils.get_cached_artifact_path(root, spec, "ai_body.pdf"),
        ):
            _put(path, "cached")
    # Left behind when the app stops during a write.
    entry = cache_dir / cache_utils.cache_key_for_spec(specs[0])
    for suffix in (".pdf.tmp", ".png"):
        os.close(tempfile.mkstemp(dir=entry, suffix=suffix)[0])
    _put(Path(tempfile.mkdtemp(dir=_put(cache_dir / "paper_text" / "7.txt.tmp").parent)) / "preview.pdf")

    cache_utils.cache_llm_response(root, "model", "prompt", response={"text": "x"})
    for service in ("semantic_scholar", "crossref", "dnb"):
        cache_utils.cache_api_response(root, service, "search", "q", {"a": 1})
    checker = SpringerNatureReferenceChecker(api_key="k")
    checker.cache_dir = root
    monkeypatch.delenv("REFCHECKER_SPRINGER_NATURE_QUOTA_STATE", raising=False)
    checker._reserve_request_sqlite(1.0)

    api_main._write_cached_paper_text(str(cache_dir / "paper_text" / "12.txt"), "body")
    api_main._publish_preview_pdf(
        lambda _source, out, _title: _put(out), "source", str(cache_dir / "paper_text" / "12.gen.pdf"), None)
    monkeypatch.setitem(sys.modules, "fitz", _fake_fitz())
    assert api_main._annotate_pdf_corrections(
        "x.pdf", [], [{"marker": "[9]", "new_marker": "[10]"}], root, 12)
    _put(cache_dir / "annotated" / "12-highlighted.pdf")  # earlier versions


@pytest.fixture
def app(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(data_dir))
    monkeypatch.delenv("REFCHECKER_CACHE_DIR", raising=False)
    database = Database(str(api_main.get_data_dir() / "refchecker_history.db"))
    asyncio.run(database.init_db())
    monkeypatch.setattr(api_main, "db", database)

    def save(value):
        return asyncio.run(api_main.update_setting(
            "cache_dir", api_main.SettingUpdate(value=str(value)), ADMIN))

    return SimpleNamespace(
        data_dir=data_dir,
        db=database,
        save=save,
        saved=lambda: asyncio.run(database.get_setting("cache_dir")),
        clear=lambda: asyncio.run(api_main.clear_cached_files(ADMIN)),
    )


def test_clear_cache_directory_removes_cached_files_but_preserves_protected_database(tmp_path):
    cache_dir = tmp_path / "cache"
    ai_cache = _put(cache_dir / "llm_responses" / LLM_FILE, "cached")
    reference_cache = _put(cache_dir / "arxiv_1234.5678" / "bibliography.json", "cached")
    database_file = _put(cache_dir / "nested" / "refchecker.db", "cached")
    odd_database = _put(cache_dir / "provider_state.sqlite3", "cached")

    removed = _clear_cache_directory(cache_dir, [database_file, odd_database])

    assert removed == 2
    assert not ai_cache.exists()
    assert not reference_cache.exists()
    assert database_file.read_text(encoding="utf-8") == "cached"
    assert odd_database.exists()


def test_clear_cached_files_keeps_api_keys_and_check_history(tmp_path, monkeypatch):
    database = Database(str(tmp_path / "refchecker.db"))
    asyncio.run(database.init_db())
    asyncio.run(database.set_setting("semantic_scholar_api_key", "secret-key"))
    check_id = asyncio.run(
        database.create_pending_check("Paper", "paper.pdf", "file")
    )

    cache_dir = tmp_path / "cache"
    cached_response = _put(cache_dir / "llm_responses" / LLM_FILE, "cached")

    async def configured_cache_dir():
        return str(cache_dir)

    monkeypatch.setattr(api_main, "db", database)
    monkeypatch.setattr(api_main, "_get_configured_cache_dir", configured_cache_dir)

    result = asyncio.run(api_main.clear_cached_files(ADMIN))

    assert result["disk_count"] == 1
    assert not cached_response.exists()
    assert asyncio.run(database.get_setting("semantic_scholar_api_key")) == "secret-key"
    with sqlite3.connect(database.db_path) as connection:
        assert connection.execute(
            "SELECT id FROM check_history WHERE id = ?", (check_id,)
        ).fetchone() == (check_id,)


def test_clearing_removes_every_cache_kind_and_the_cache_stays_usable(app, tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _fill_cache(cache_dir, monkeypatch)
    count = len(_files(cache_dir))
    app.save(cache_dir)  # recognised as our own cache

    assert app.clear()["disk_count"] == count
    assert _tree(cache_dir) == {}

    app.save(cache_dir)
    cache_utils.cache_llm_response(str(cache_dir), "model", "prompt", response={"text": "new"})
    assert cache_utils.cached_llm_response(str(cache_dir), "model", "prompt") == {"text": "new"}


def test_clearing_keeps_foreign_files_next_to_and_inside_cache_folders(app, tmp_path, monkeypatch):
    cache_dir = tmp_path / "mixed"
    cache_dir.mkdir()
    _fill_cache(cache_dir, monkeypatch)
    count = len(_files(cache_dir))
    foreign = [_put(cache_dir / name) for name in (
        "thesis.docx",
        "paper.pdf",
        "photos/2024/a.jpg",
        "photos/llm_responses/" + LLM_FILE,
        "annotated/my notes.pdf",
        "annotated/2024/12-corrections.pdf",
        "paper_text/draft.txt",
        "paper_text/old/12.txt",
        "llm_responses/notes.json",
        "api_cache/readme.txt",
        "api_cache/crossref/mine.json",
        "arxiv_2312.02091v2/my review.docx",
        "arxiv_2312.02091v2/figures/preview.png",
        "url_shortener/paper.pdf",
        "file_backup/paper.pdf",
        "spec_sheet/paper.pdf",
    )]
    monkeypatch.setenv("REFCHECKER_CACHE_DIR", str(cache_dir))

    assert app.clear()["disk_count"] == count
    assert _files(cache_dir) == set(foreign)


def test_clearing_the_data_folder_keeps_user_data(app, monkeypatch):
    kept = [_put(app.data_dir / name) for name in (
        "uploads/1/abc_paper.pdf", "uploads/bibliography/x.bib", ".secret_key",
        "auth_config.env", "provider_health.json", "logs/app.log", "databases/crossref.db",
    )]
    asyncio.run(app.db.set_setting("cache_dir", str(app.data_dir)))  # saved by an earlier version
    cached = _put(app.data_dir / "llm_responses" / LLM_FILE)

    assert app.clear()["disk_count"] == 1
    assert not cached.exists()
    assert all(path.exists() for path in kept)
    assert app.saved() == str(app.data_dir)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_clearing_never_follows_or_removes_links(app, tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    cache_dir = tmp_path / "cache"
    targets = [_put(outside / name) for name in (LLM_FILE, "paper.pdf", "12.txt")]
    _put(cache_dir / "arxiv_2312.02091" / "bibliography.json")
    links = [cache_dir / name for name in ("llm_responses", "arxiv_1234.56789", "paper_text")]
    for link in links:
        link.symlink_to(outside, target_is_directory=True)
    file_link = cache_dir / "arxiv_2312.02091" / "paper.pdf"
    file_link.symlink_to(targets[1])
    monkeypatch.setenv("REFCHECKER_CACHE_DIR", str(cache_dir))

    assert app.clear()["disk_count"] == 1
    assert all(path.read_text(encoding="utf-8") == "foreign" for path in targets)
    assert all(link.is_symlink() for link in [*links, file_link])


@pytest.mark.parametrize("name", [
    "thesis.docx", "photos/a.jpg", "annotated/my notes.pdf", "paper_text/draft.txt", "arxiv_2312.02091/review.docx",
])
def test_saving_refuses_a_folder_with_other_files(app, tmp_path, name):
    folder = tmp_path / "mixed"
    _put(folder / name)
    _put(folder / "llm_responses" / LLM_FILE)
    before = _tree(folder)

    with pytest.raises(HTTPException) as refused:
        app.save(folder)

    assert (refused.value.status_code, refused.value.detail) == (400, REFUSED)
    assert _tree(folder) == before
    assert not app.saved()


@pytest.mark.parametrize("name", [
    "openreview_my papers/paper.pdf", "openreview_a.b/paper.pdf", "url_0123456789abcdef-old/paper.pdf",
    "arxiv_2312.02091/paper.pdf.bak", "llm_responses/" + LLM_FILE + ".bak",
])
def test_a_name_that_only_resembles_ours_is_foreign(app, tmp_path, name):
    mixed = tmp_path / "mixed"
    foreign = _put(mixed / name)
    assert cache_utils.scan_cache_dir(str(mixed))[2]
    assert _clear_cache_directory(mixed) == 0 and foreign.read_text(encoding="utf-8") == "foreign"


def test_folders_of_the_system_neither_refuse_nor_leave_the_cache(app, tmp_path):
    cache = tmp_path / "cache"
    own = _put(cache / "arxiv_2312.02091" / "paper.pdf")
    kept = [_put(cache / "@eaDir" / "index"), _put(cache / "arxiv_2312.02091" / "@eaDir" / "index")]
    (cache / "lost+found").mkdir()
    app.save(cache)
    assert _clear_cache_directory(cache) == 1 and not own.exists() and all(path.exists() for path in kept)
    app.save(tmp_path / "other")
    app.save(cache)  # still recognized


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
@pytest.mark.parametrize("name", ["annotated", "api_cache/crossref"])
def test_a_link_to_itself_is_foreign_and_does_not_stop_the_clearing(tmp_path, name):
    cache = tmp_path / "cache"
    own = [_put(cache / "arxiv_2312.02091" / "paper.pdf"), _put(cache / "api_cache" / "openalex" / LLM_FILE)]
    link = cache / name
    link.symlink_to(link)
    assert cache_utils.scan_cache_dir(str(cache))[2]
    assert _clear_cache_directory(cache) == 2 and not any(path.exists() for path in own) and link.is_symlink()


def test_an_unreadable_folder_is_foreign_and_does_not_stop_the_clearing(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    own = _put(cache / "arxiv_2312.02091" / "paper.pdf")
    locked = _put(cache / "annotated" / "3-corrections.pdf")
    scandir = os.scandir

    def deny(path):
        if str(path).endswith("annotated"):
            raise PermissionError(path)
        return scandir(path)

    monkeypatch.setattr(cache_utils.os, "scandir", deny)
    assert cache_utils.scan_cache_dir(str(cache))[2]
    assert _clear_cache_directory(cache) == 1 and not own.exists() and locked.exists()


def test_saving_refuses_the_data_folder(app):
    with pytest.raises(HTTPException) as refused:
        app.save(app.data_dir)
    assert refused.value.detail == REFUSED


def test_saving_accepts_empty_new_and_older_cache_folders(app, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    _put(empty / ".DS_Store")
    new = tmp_path / "new" / "cache"
    old = tmp_path / "old"
    _put(old / "arxiv_2312.02091" / "bibliography.json")
    _put(old / "url_0123456789abcdef" / "ai_body.pdf")

    for folder in (empty, new, old):
        app.save(folder)
        assert app.saved() == str(folder)
        assert folder.is_dir()


def test_a_mixed_folder_in_use_can_be_saved_again(app, tmp_path, monkeypatch):
    stored = _put(tmp_path / "stored" / "thesis.docx").parent
    from_env = _put(tmp_path / "env" / "thesis.docx").parent
    asyncio.run(app.db.set_setting("cache_dir", str(stored)))
    app.save(f"{stored}{os.sep}")
    monkeypatch.setenv("REFCHECKER_CACHE_DIR", str(from_env))
    app.save(from_env)
    assert app.saved() == str(from_env)


def test_empty_value_and_default_folder_still_work(app):
    default = app.data_dir / "cache"
    _put(default / "thesis.docx")

    app.save(default)
    assert app.save("")["value"] == ""
    result = asyncio.run(api_main.auto_create_path_setting(
        api_main._AutoPathRequest(setting="cache_dir"), ADMIN))
    assert result["path"] == app.saved() == str(default)


def test_saving_expands_the_home_folder(app, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    app.save("~/my-cache")

    assert app.saved() == str(tmp_path / "my-cache")
    assert (tmp_path / "my-cache").is_dir()
    assert not (tmp_path / "~").exists()
