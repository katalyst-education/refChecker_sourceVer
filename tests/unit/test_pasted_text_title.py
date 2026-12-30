"""B12: pasted-text checks get a distinguishable history title.

Every pasted-text check used to be stored and shown as the literal
"Pasted Text", so several such runs could not be told apart in the
history. The title is now derived from the pasted body (BibTeX title field or
the first meaningful line, whitespace-normalised, ~60 chars); empty input keeps
the generic fallback. Legacy rows still titled "Pasted Text" get the same
derived label when the history is read, without a migration. The analytics
identity and usage events keep the generic placeholder so no pasted content
reaches the usage log. All fixtures are synthetic.
"""

import asyncio
import importlib
import json
import re
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from backend.database import Database


def _run(coro):
    return asyncio.run(coro)


PLAIN = (
    "\n\n"
    "[1]  Doe,   J. and Roe, R. (2021).  A synthetic study of\tfixture generation "
    "for offline tests. Journal of Examples 12(3):1-10.\n"
    "[2] Other, A. (2020). Another synthetic entry.\n"
)
BIBTEX = (
    "@article{doe2021,\n"
    "  author = {Doe, J.},\n"
    "  title = {{Synthetic} Fixtures for Offline Tests},\n"
    "  year = {2021}\n"
    "}\n"
)
BBL = (
    "\\begin{thebibliography}{9}\n"
    "\\bibitem{doe2021} J. Doe. Synthetic bibliography items. 2021.\n"
    "\\end{thebibliography}\n"
)


# --------------------------------------------------------------------------
# Title derivation
# --------------------------------------------------------------------------

def test_plain_text_uses_first_meaningful_line_truncated():
    from backend.pasted_text_title import derive_pasted_text_title

    title = derive_pasted_text_title(PLAIN)
    assert title.startswith("Doe, J. and Roe, R. (2021). A synthetic study")
    assert "  " not in title and "\t" not in title
    assert len(title) <= 61
    assert title.endswith("\u2026")


REFERENCE_LIST = (
    "References\n"
    "Vaswani, A., et al. Attention is all you need. NeurIPS 2017.\n"
    "Devlin, J., et al. BERT. NAACL 2019.\n"
    "Brown, T., et al. Language models are few-shot learners. NeurIPS 2020.\n"
)


def test_reference_list_under_a_heading_is_titled_by_its_size():
    """V10: a paste starting with "References" is not titled by its first entry."""
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title(REFERENCE_LIST) == "Pasted text \u00b7 3 references"
    assert derive_pasted_text_title("  Literatur:\n\n[1] Doe, J. One.\n    continued.\n[2] Roe, R. Two.\n") == (
        "Pasted text \u00b7 2 references"
    )
    assert derive_pasted_text_title(
        "Bibliography\n\nDoe, J. One,\n  continued.\n\nRoe, R. Two.\n\nPoe, P. Three.\n"
    ) == "Pasted text \u00b7 3 references"
    assert derive_pasted_text_title("References\nDoe, J. Only one.\n") == "Pasted text \u00b7 1 reference"


def test_heading_or_prose_before_the_references_still_names_the_paste():
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title("Seminar paper on transformers\n\nReferences\n" + REFERENCE_LIST) == (
        "Seminar paper on transformers"
    )


def test_short_line_is_kept_verbatim():
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title("  Smith 2020. Short.  ") == "Smith 2020. Short."


def test_bibtex_uses_title_field():
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title(BIBTEX) == "Synthetic Fixtures for Offline Tests"


def test_bbl_skips_environment_and_bibitem_key():
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title(BBL) == "J. Doe. Synthetic bibliography items. 2021."


@pytest.mark.parametrize("text", [None, "", "   \n\t\n", "References\n\n", "----\n%%%%\n"])
def test_empty_or_meaningless_text_falls_back(text):
    from backend.pasted_text_title import PASTED_TEXT_TITLE, derive_pasted_text_title

    assert derive_pasted_text_title(text) == PASTED_TEXT_TITLE == "Pasted Text"


def test_two_pastes_are_distinguishable():
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title("Alpha, A. First paste.") != derive_pasted_text_title(
        "Beta, B. Second paste."
    )


# --------------------------------------------------------------------------
# Legacy rows: read-time label, no migration
# --------------------------------------------------------------------------

@pytest.fixture
def texts_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    d = tmp_path / "refchecker_texts"
    d.mkdir()
    return d


def test_legacy_row_from_saved_paste_file(texts_dir):
    from backend.pasted_text_title import display_pasted_text_title

    f = texts_dir / "pasted_abc.txt"
    f.write_text("Legacy, L. (2019). Old pasted entry.\n", encoding="utf-8")
    row = {"source_type": "text", "paper_title": "Pasted Text", "paper_source": str(f)}
    assert display_pasted_text_title(row) == "Legacy, L. (2019). Old pasted entry."


def test_legacy_row_inline_body(texts_dir):
    from backend.pasted_text_title import display_pasted_text_title

    body = "Inline, I. Pasted body stored in the record. " + "x" * 300
    row = {"source_type": "text", "paper_title": "Pasted Text", "paper_source": body}
    assert display_pasted_text_title(row).startswith("Inline, I. Pasted body")


def test_row_from_a_paste_file_in_the_data_folder(texts_dir, tmp_path, monkeypatch):
    from backend.pasted_text_title import display_pasted_text_title

    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(tmp_path / "data"))
    f = tmp_path / "data" / "uploads" / "texts" / "pasted_abc.txt"
    f.parent.mkdir(parents=True)
    f.write_text("Stored, S. (2024). Pasted entry.\n", encoding="utf-8")
    row = {"source_type": "text", "paper_title": "Pasted Text", "paper_source": str(f)}
    assert display_pasted_text_title(row) == "Stored, S. (2024). Pasted entry."


@pytest.mark.parametrize("place", [
    "secret.txt", "data/secret.txt", "data/uploads/1/upload.txt", "data/uploads/texts/more/secret.txt",
    "data/uploads/texts/../1/upload.txt", "data/uploads/texts/link.txt",
])
def test_legacy_row_outside_paste_dir_is_not_read(texts_dir, tmp_path, monkeypatch, place):
    from backend.pasted_text_title import display_pasted_text_title

    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data" / "uploads" / "texts" / "more").mkdir(parents=True)
    other = tmp_path / place
    if other.name == "link.txt":
        (tmp_path / "secret.txt").write_text("Should never become a title", encoding="utf-8")
        other.symlink_to(tmp_path / "secret.txt")
    else:
        other.resolve().parent.mkdir(exist_ok=True)
        other.write_text("Should never become a title", encoding="utf-8")
    row = {"source_type": "text", "paper_title": "Pasted Text", "paper_source": str(other)}
    assert display_pasted_text_title(row) == "Pasted Text"


@pytest.mark.parametrize("row", [
    {"source_type": "file", "paper_title": "paper.docx", "paper_source": "/x/paper.docx"},
    {"source_type": "url", "paper_title": "https://arxiv.org/abs/1", "paper_source": "https://arxiv.org/abs/1"},
    {"source_type": "text", "paper_title": "Already derived", "paper_source": "/missing"},
    {"source_type": "text", "paper_title": "Pasted Text", "paper_source": "/tmp/refchecker_texts/gone.txt"},
])
def test_other_rows_unchanged(texts_dir, row):
    from backend.pasted_text_title import display_pasted_text_title

    assert display_pasted_text_title(row) == row["paper_title"]


# --------------------------------------------------------------------------
# API: start, history list/detail, wrapper
# --------------------------------------------------------------------------

def _make_request(path="/api/check"):
    return Request({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "http", "path": path,
        "raw_path": path.encode("utf-8"), "query_string": b"",
        "headers": [(b"user-agent", b"pytest-agent")],
        "client": ("203.0.113.10", 12345), "server": ("testserver", 80),
    })


@pytest.fixture
def api_env(tmp_path, monkeypatch, texts_dir):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_pasted_text_title")
    monkeypatch.setenv("REFCHECKER_MULTIUSER", "true")
    usage_log = tmp_path / "usage-events.jsonl"
    monkeypatch.setenv("REFCHECKER_USAGE_LOG_PATH", str(usage_log))
    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(tmp_path / "data"))
    api_main = importlib.reload(importlib.import_module("backend.main"))
    temp_db = Database(str(tmp_path / "b12.db"))
    _run(temp_db.init_db())
    api_main.active_checks.clear()
    monkeypatch.setattr(api_main, "db", temp_db)

    def _fake_create_task(coro):
        coro.close()
        return SimpleNamespace(cancel=lambda: None)

    monkeypatch.setattr(api_main.asyncio, "create_task", _fake_create_task)
    yield api_main, temp_db, usage_log
    api_main.active_checks.clear()


async def _user(api_main, db, pid):
    uid = await db.create_or_update_user(provider="github", provider_id=pid,
                                         email=f"{pid}@example.com", name=pid)
    return api_main.UserInfo(id=uid, email=f"{pid}@example.com", name=pid,
                             provider="github", is_admin=False)


def _start_text(api_main, owner, text, use_llm=True):
    return _run(api_main.start_check(
        source_type="text", source_value=None, file=None, source_text=text,
        llm_config_id=None, llm_provider="anthropic", llm_model=None, use_llm=use_llm,
        api_key=None, semantic_scholar_api_key=None,
        current_user=owner, http_request=_make_request(),
    ))


def test_start_check_stores_derived_title_but_keeps_generic_identity(api_env):
    api_main, db, usage_log = api_env
    owner = _run(_user(api_main, db, "b12-start"))

    result = _start_text(api_main, owner, "Secretive, S. (2022). Distinctive pasted entry.\n")
    check = _run(db.get_check_by_id(result["check_id"], user_id=owner.id))

    assert check["paper_title"] == "Secretive, S. (2022). Distinctive pasted entry."
    assert check["paper_key"] == "title:pasted-text"  # unchanged analytics identity
    logged = usage_log.read_text(encoding="utf-8")
    assert "Secretive" not in logged and "Distinctive" not in logged
    events = [json.loads(line) for line in logged.splitlines()]
    assert events and events[-1]["paper_title"] == "Pasted Text"


def test_history_list_and_detail_label_legacy_rows(api_env, texts_dir):
    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b12-hist"))
    f = texts_dir / "pasted_legacy.txt"
    f.write_text("Legacy, L. (2019). Old pasted entry.\n", encoding="utf-8")
    legacy_id = _run(db.create_pending_check(
        paper_title="Pasted Text", paper_source=str(f), source_type="text", user_id=owner.id))
    file_id = _run(db.create_pending_check(
        paper_title="paper.docx", paper_source="/uploads/1/x_paper.docx",
        source_type="file", user_id=owner.id))

    by_id = {row["id"]: row for row in _run(api_main.get_history(50, owner))}
    assert by_id[legacy_id]["paper_title"] == "Legacy, L. (2019). Old pasted entry."
    assert by_id[file_id]["paper_title"] == "paper.docx"

    detail = _run(api_main.get_check_detail(legacy_id, owner))
    assert detail["paper_title"] == "Legacy, L. (2019). Old pasted entry."
    # Read-time only: the stored row is untouched (no migration).
    assert _run(db.get_check_by_id(legacy_id, user_id=owner.id))["paper_title"] == "Pasted Text"


def test_wrapper_returns_and_announces_derived_title(monkeypatch, tmp_path):
    from backend import refchecker_wrapper as wrapper

    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.checker = object()
    checker.check_id = None
    checker.llm = None
    checker.extraction_mode = "cascade"
    checker.cache_dir = str(tmp_path)
    checker.emit_progress = AsyncMock()
    checker._check_cancelled = AsyncMock()
    checker._bibliography_cache_identity = lambda: "test"
    monkeypatch.setattr(wrapper, "_make_cli_checker",
                        lambda *a: SimpleNamespace(
        parse_references=lambda text: [], incomplete_extraction=None))
    monkeypatch.setattr(wrapper, "cached_bibliography", lambda *a: [])

    paste = tmp_path / "pasted_wrapper.txt"
    paste.write_text("Wrapper, W. Pasted for the wrapper test.", encoding="utf-8")
    result = _run(checker.check_paper(str(paste), "text"))

    assert result["paper_title"] == "Wrapper, W. Pasted for the wrapper test."
    titles = [c.args[1].get("paper_title") for c in checker.emit_progress.call_args_list
              if c.args[0] in ("title_updated", "completed") and c.args[1].get("paper_title")]
    assert "title_updated" in [c.args[0] for c in checker.emit_progress.call_args_list]
    assert titles and all(t == "Wrapper, W. Pasted for the wrapper test." for t in titles)


def _bare_checker(monkeypatch, tmp_path):
    from backend import refchecker_wrapper as wrapper

    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.checker = object()
    checker.check_id = None
    checker.llm = None
    checker.extraction_mode = "cascade"
    checker.cache_dir = str(tmp_path)
    checker.emit_progress = AsyncMock()
    checker._check_cancelled = AsyncMock()
    checker._bibliography_cache_identity = lambda: "test"
    monkeypatch.setattr(wrapper, "_make_cli_checker",
                        lambda *a: SimpleNamespace(
        parse_references=lambda text: [], incomplete_extraction=None))
    monkeypatch.setattr(wrapper, "cached_bibliography", lambda *a: [])
    return checker


def test_wrapper_missing_paste_file_never_becomes_title(monkeypatch, tmp_path):
    # Re-check after /tmp was cleared: the stored path must not turn into a title.
    checker = _bare_checker(monkeypatch, tmp_path)
    gone = str(tmp_path / "refchecker_texts" / "pasted_gone.txt")

    result = _run(checker.check_paper(gone, "text"))

    assert result["paper_title"] == "Pasted Text"
    assert "title_updated" not in [c.args[0] for c in checker.emit_progress.call_args_list]


def test_pasted_text_outlives_the_temp_folder_and_a_cleared_cache(api_env, texts_dir, tmp_path, monkeypatch):
    """A new container keeps the data folder only."""
    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b89-keep"))
    text = "Durable, D. (2024). Pasted entry.\n"
    check_id = _start_text(api_main, owner, text, use_llm=False)["check_id"]

    shutil.rmtree(texts_dir)
    _run(db.set_setting("cache_dir", str(tmp_path / "data")))  # Even next to the other data.
    monkeypatch.setattr(api_main, "_require_admin", lambda user: None)
    _run(api_main.clear_cached_files(owner))

    stored = _run(db.get_check_by_id(check_id, user_id=owner.id))["paper_source"]
    assert _run(api_main.get_pasted_text(check_id, owner)).path == stored
    assert _run(api_main.get_paper_text(check_id, owner))["text"] == text
    thumbnail = _run(api_main.get_thumbnail(check_id, owner)).path
    placeholder = _run(api_main.get_text_thumbnail_async(0, source_identifier="none", cache_dir=str(tmp_path / "seed")))
    assert Path(thumbnail).read_bytes() != Path(placeholder).read_bytes()

    again = _run(api_main.recheck(check_id, owner, _make_request()))["check_id"]
    source = _run(db.get_check_by_id(again, user_id=owner.id))["paper_source"]
    result = _run(_bare_checker(monkeypatch, tmp_path).check_paper(source, "text"))
    assert result["paper_title"] == "Durable, D. (2024). Pasted entry."


def test_a_paste_in_the_former_temp_folder_stays_readable(api_env, texts_dir):
    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b89-old"))
    old = texts_dir / "pasted_old.txt"
    old.write_text("Former, F. (2023). Pasted entry.\n", encoding="utf-8")
    check_id = _run(db.create_pending_check(
        paper_title="Pasted Text", paper_source=str(old), source_type="text", user_id=owner.id))

    assert _run(api_main.get_check_detail(check_id, owner))["paper_title"] == "Former, F. (2023). Pasted entry."
    assert _run(api_main.get_paper_text(check_id, owner))["text"] == "Former, F. (2023). Pasted entry.\n"


def test_a_placeholder_for_a_missing_paste_is_not_remembered(api_env, texts_dir):
    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b89-gone"))
    lost = texts_dir / "pasted_lost.txt"
    check_id = _run(db.create_pending_check(
        paper_title="Lost", paper_source=str(lost), source_type="text", user_id=owner.id))

    placeholder = Path(_run(api_main.get_thumbnail(check_id, owner)).path).read_bytes()
    assert not _run(db.get_check_by_id(check_id, user_id=owner.id))["thumbnail_path"]

    lost.write_text("Restored, R. (2024). Pasted entry.\n", encoding="utf-8")
    drawn = _run(api_main.get_thumbnail(check_id, owner)).path
    assert Path(drawn).read_bytes() != placeholder
    assert _run(db.get_check_by_id(check_id, user_id=owner.id))["thumbnail_path"] == drawn


def test_run_check_does_not_overwrite_stored_text_title():
    # The derived title is stored at creation; run_check must not replace it
    # with the wrapper result (which may be the generic placeholder).
    import inspect
    from backend import main as api_main

    src = inspect.getsource(api_main.run_check)
    assert 'source_type == "text"' in src.split("result_title = result[\"paper_title\"]", 1)[1][:400]


def test_emit_progress_log_does_not_contain_title(caplog):
    from backend import refchecker_wrapper as wrapper

    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.progress_callback = None
    with caplog.at_level("INFO", logger="backend.refchecker_wrapper"):
        _run(checker.emit_progress("title_updated", {"paper_title": "Privatname, P. Geheim"}))
        _run(checker.emit_progress("completed", {"total_refs": 0, "paper_title": "Privatname, P. Geheim"}))
    assert "Privatname" not in caplog.text
    assert "title_updated" in caplog.text


def test_admin_papers_keep_pastes_separate_despite_same_title(tmp_path):
    from backend import admin_insights

    db = Database(str(tmp_path / "admin.db"))
    _run(db.init_db())
    for _ in range(2):
        _run(db.create_pending_check(
            paper_title="Doe, J. Same first line", paper_source="/tmp/refchecker_texts/p.txt",
            source_type="text", paper_key="title:pasted-text"))
    report = _run(admin_insights.get_papers(db.db_path, days=0))
    assert report["total_papers"] == 2


def test_single_line_bibtex_title():
    from backend.pasted_text_title import derive_pasted_text_title

    one = '@inproceedings{k, author={Doe, J.}, title={One-Line Synthetic Title}, year=2020}'
    assert derive_pasted_text_title(one) == "One-Line Synthetic Title"


def test_bibtex_without_title_does_not_use_field_line():
    from backend.pasted_text_title import PASTED_TEXT_TITLE, derive_pasted_text_title

    assert derive_pasted_text_title("@misc{k,\n  author = {Doe, J.},\n  year = {2020}\n}\n") == PASTED_TEXT_TITLE


# --------------------------------------------------------------------------
# B12b: same read-time label on team list, folders and exports
# --------------------------------------------------------------------------

LEGACY_LINE = "Legacy, L. (2019). Old pasted entry."


def _legacy_completed(db, owner, texts_dir, body=LEGACY_LINE + "\n", name="pasted_b12b.txt"):
    import sqlite3

    f = texts_dir / name
    f.write_text(body, encoding="utf-8")
    check_id = _run(db.create_pending_check(
        paper_title="Pasted Text", paper_source=str(f), source_type="text", user_id=owner.id))
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE check_history SET status = 'completed', results_json = '[]' WHERE id = ?",
                     (check_id,))
    return check_id


def _stored_title(db, check_id):
    import sqlite3

    with sqlite3.connect(db.db_path) as conn:
        return conn.execute("SELECT paper_title FROM check_history WHERE id = ?", (check_id,)).fetchone()[0]


def test_team_checks_label_legacy_rows(api_env, texts_dir):
    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b12b-team"))
    legacy_id = _legacy_completed(db, owner, texts_dir)
    file_id = _run(db.create_pending_check(
        paper_title="paper.docx", paper_source="/uploads/1/x_paper.docx",
        source_type="file", user_id=owner.id))
    team = _run(db.create_team("Synthetic Lab", owner.id))
    for cid in (legacy_id, file_id):
        _run(db.set_check_team(cid, team["id"]))

    by_id = {row["id"]: row for row in _run(api_main.list_team_checks(team["id"], owner))["checks"]}

    assert by_id[legacy_id]["paper_title"] == LEGACY_LINE
    assert by_id[file_id]["paper_title"] == "paper.docx"
    assert _stored_title(db, legacy_id) == "Pasted Text"  # read-time only


def test_folder_checks_label_legacy_rows_without_new_fields(api_env, texts_dir):
    import aiosqlite
    from backend import check_folders

    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b12b-folder"))
    legacy_id = _legacy_completed(db, owner, texts_dir)

    async def go():
        async with aiosqlite.connect(db.db_path) as conn:
            folder = await check_folders.create_folder(conn, owner.id, "Course")
            await check_folders.move_checks(conn, owner.id, folder["id"], [legacy_id])
            await conn.commit()
            return await check_folders.list_folder_checks(conn, owner.id, folder["id"])

    rows = _run(go())
    assert [r["paper_title"] for r in rows] == [LEGACY_LINE]
    assert set(rows[0]) == {"id", "status", "paper_title", "total_refs", "timestamp"}  # API shape unchanged
    assert _stored_title(db, legacy_id) == "Pasted Text"


def test_folder_report_export_labels_legacy_rows(api_env, texts_dir):
    import aiosqlite
    from backend import check_folders, export

    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b12b-folder-export"))
    legacy_id = _legacy_completed(db, owner, texts_dir)

    async def go():
        async with aiosqlite.connect(db.db_path) as conn:
            folder = await check_folders.create_folder(conn, owner.id, "Course")
            await check_folders.move_checks(conn, owner.id, folder["id"], [legacy_id])
            await conn.commit()
            return await check_folders.load_report(conn, owner.id, folder["id"])

    label, checks = _run(go())
    content, _, _ = export.render_batch_export(checks, "md", label=label)
    assert LEGACY_LINE in content
    assert "Pasted Text" not in content


@pytest.mark.parametrize("fmt", ["md", "html"])
def test_single_export_content_and_filename_label_legacy_rows(api_env, texts_dir, fmt):
    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b12b-export-" + fmt))
    legacy_id = _legacy_completed(db, owner, texts_dir)

    resp = _run(api_main.export_check_file(legacy_id, fmt=fmt, corrections=False, download=True,
                                           summary=None, current_user=owner, review_lists=None))
    body = resp.body.decode("utf-8")
    assert LEGACY_LINE in body and "Pasted Text" not in body
    assert resp.headers["content-disposition"] == (
        f'attachment; filename="Legacy-L.-2019-.-Old-pasted-entry-SourceVerifier-report.{fmt}"')
    assert _stored_title(db, legacy_id) == "Pasted Text"


def test_html_export_endpoint_filename_labels_legacy_rows(api_env, texts_dir):
    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b12b-export-html"))
    legacy_id = _legacy_completed(db, owner, texts_dir)

    resp = _run(api_main.export_check_html(legacy_id, download=True, current_user=owner))
    assert LEGACY_LINE in resp.body.decode("utf-8")
    assert resp.headers["content-disposition"] == (
        'attachment; filename="Legacy-L.-2019-.-Old-pasted-entry-SourceVerifier-report.html"')


def test_batch_export_labels_legacy_rows(texts_dir):
    from backend import export

    f = texts_dir / "pasted_batch.txt"
    f.write_text(LEGACY_LINE + "\n", encoding="utf-8")
    row = {"id": 1, "paper_title": "Pasted Text", "source_type": "text", "paper_source": str(f),
           "results": []}
    content, _, _ = export.render_batch_export([row], "md", label="Batch")
    assert LEGACY_LINE in content


def test_export_filename_from_hostile_paste_is_safe(api_env, texts_dir):
    api_main, db, _ = api_env
    owner = _run(_user(api_main, db, "b12b-hostile"))
    hostile = '../../etc/passwd"; x=\\evil ' + "A" * 200
    legacy_id = _legacy_completed(db, owner, texts_dir, body=hostile + "\n", name="pasted_hostile.txt")

    resp = _run(api_main.export_check_file(legacy_id, fmt="md", corrections=False, download=True,
                                           summary=None, current_user=owner, review_lists=None))
    disposition = resp.headers["content-disposition"]
    name = disposition.split('filename="', 1)[1][:-1]
    assert re.fullmatch(r"[A-Za-z0-9._-]+\.md", name)
    assert "etc-passwd" in name  # derived from the paste, not the placeholder
    assert not name.startswith(".")  # no hidden/relative-looking name
    assert len(name) <= 80 + len("-SourceVerifier-report.md")


@pytest.mark.parametrize("text,expected", [
    ('@article{k,\n  title = {M{\\"u}ller and Caf\\\'e: Fish \\& Chips},\n}\n', "Müller and Café: Fish & Chips"),
    ('@article{k, title = {\\"{O}l \\\'{e}t\\`a},}', "Öl étà"),
    ("Sch\\\"onberg, A. {\\\"U}ber Tw\\~{a}o 50\\% Off", "Schönberg, A. Über Twão 50% Off"),
    # Known formatting commands are unwrapped; other braces in free text stay as they are.
    ("Smith, J. \\textit{Deep Nets} 2020", "Smith, J. Deep Nets 2020"),
    ("\\bibitem{k} Doe, \\emph{A Title}", "Doe, A Title"),
    ("Doe, J. \\textbf{\\emph{Bold}} and \\textsc{Caps} \\texttt{code}", "Doe, J. Bold and Caps code"),
    ("Doe, J. {\\em Old Style} 1999", "Doe, J. Old Style 1999"),
    ('Doe, \\emph{\\\'E}tude and \\textit{\\"u}ber', "Doe, Étude and über"),  # accent as whole argument
    ('M{\\"u}ller and Caf\\\'{e}', "Müller and Café"),
    ("Set {x | x>0} notes", "Set {x | x>0} notes"),
    ("Doe, J. \\foo{Bar} 2020", "Doe, J. \\foo{Bar} 2020"),  # unknown command: untouched
    ('@article{k, title = {\\textit{Deep} Nets},}', "Deep Nets"),
    ('@article{k, title = {Caf\\\'{e} \\emph{Bar}},}', "Café Bar"),
    # Dotless i: \"{\i}, {\"\i}, \"\i -> ï
    ('Na\\"{\\i}ve and {\\"\\i}', "Naïve and ï"),
    ('Na\\"\\i ve, A.', "Naïve, A."),
])
def test_simple_latex_escapes_are_normalized(text, expected):
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title(text) == expected


# --------------------------------------------------------------------------
# B12b review: accents only for unambiguous LaTeX, not for quote escapes
# --------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    'C:\\"abc"',
    'path C:\\"Users\\" x',
    'He said \\"hi\\" twice',
    "Python 'It\\'s' quoted",
    'Doe \\\\"u escaped backslash',
    'Doe \\" u spaced mark',
])
def test_quote_escapes_are_not_taken_for_accents(text):
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title(text) == text


# --------------------------------------------------------------------------
# B12b review: download names never start with "." (batch + corrections PDF)
# --------------------------------------------------------------------------

def test_batch_export_filename_strips_leading_dots(api_env, monkeypatch):
    api_main, _, _ = api_env

    async def fake_batch(batch_id, user):
        return {"batch_label": "..hidden batch."}, [{"id": 1}]

    async def fake_check(check_id, user_id=None):
        return {"id": check_id, "paper_title": "T", "results": []}

    monkeypatch.setattr(api_main, "_get_accessible_batch_or_404", fake_batch)
    monkeypatch.setattr(api_main.db, "get_check_by_id", fake_check)
    resp = _run(api_main.export_batch_file("b" * 16, fmt="md", current_user=SimpleNamespace(id=1),
                                           review_lists=None))
    assert resp.headers["content-disposition"] == 'attachment; filename="hidden-batch-SourceVerifier-report.md"'


def test_corrections_pdf_filename_strips_leading_dots(api_env, monkeypatch, tmp_path):
    api_main, _, _ = api_env
    out = tmp_path / "annotated.pdf"
    out.write_bytes(b"%PDF-1.4\n%%EOF")
    check = {"id": 7, "paper_title": ".hidden title.", "results": []}

    async def fake_owned(check_id, user):
        return check

    async def fake_cache_dir():
        return str(tmp_path)

    async def fake_resolve(check_, cache_dir):
        return str(out)

    async def fake_text(check_id, check_):
        return ""

    monkeypatch.setattr(api_main, "_get_accessible_check_or_404", fake_owned)
    monkeypatch.setattr(api_main, "_get_owned_check_or_404", fake_owned)
    monkeypatch.setattr(api_main, "_get_configured_cache_dir", fake_cache_dir)
    monkeypatch.setattr(api_main, "_resolve_pdf_path_for_check", fake_resolve)
    monkeypatch.setattr(api_main, "_extract_paper_text_for_check", fake_text)
    monkeypatch.setattr(api_main, "_correction_targets_for_check", lambda c: [{"t": 1}])
    monkeypatch.setattr(api_main, "_annotate_pdf_corrections", lambda *a: str(out))
    resp = _run(api_main.get_corrections_annotated_pdf(7, current_user=SimpleNamespace(id=1)))
    assert resp.headers["content-disposition"] == 'attachment; filename="hidden-title-corrections.pdf"'


# --------------------------------------------------------------------------
# B12b review: generated source PDF of a legacy paste uses the display title
# --------------------------------------------------------------------------

def test_generated_source_pdf_uses_display_title_for_legacy_paste(api_env, texts_dir, monkeypatch, tmp_path):
    from backend import pdf_convert

    api_main, _, _ = api_env
    f = texts_dir / "pasted_gen.txt"
    f.write_text(LEGACY_LINE + "\n", encoding="utf-8")
    check = {"id": 9, "paper_title": "Pasted Text", "source_type": "text", "paper_source": str(f)}
    seen = {}

    async def fake_owned(check_id, user):
        return dict(check)

    async def fake_cache_dir():
        return str(tmp_path / "cache")

    async def fake_text(check_id, check_):
        return LEGACY_LINE

    def fake_text_to_pdf(text, output_path, title=None):
        seen["title"] = title
        import os
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, "wb") as fh:
            fh.write(b"%PDF-1.4\n%%EOF")

    monkeypatch.setattr(api_main, "_get_owned_check_or_404", fake_owned)
    monkeypatch.setattr(api_main, "_get_configured_cache_dir", fake_cache_dir)
    monkeypatch.setattr(api_main, "_extract_paper_text_for_check", fake_text)
    monkeypatch.setattr(pdf_convert, "text_to_pdf", fake_text_to_pdf)
    resp = _run(api_main.get_paper_pdf(9, current_user=SimpleNamespace(id=1)))
    assert resp.media_type == "application/pdf"
    assert seen["title"] == LEGACY_LINE


def test_corrections_pdf_filename_uses_display_title_for_legacy_paste(api_env, texts_dir, monkeypatch, tmp_path):
    api_main, _, _ = api_env
    f = texts_dir / "pasted_corr.txt"
    f.write_text(LEGACY_LINE + "\n", encoding="utf-8")
    out = tmp_path / "annotated.pdf"
    out.write_bytes(b"%PDF-1.4\n%%EOF")
    check = {"id": 8, "paper_title": "Pasted Text", "source_type": "text", "paper_source": str(f), "results": []}

    async def fake_owned(check_id, user):
        return check

    async def fake_cache_dir():
        return str(tmp_path)

    async def fake_resolve(check_, cache_dir):
        return str(out)

    async def fake_text(check_id, check_):
        return ""

    monkeypatch.setattr(api_main, "_get_owned_check_or_404", fake_owned)
    monkeypatch.setattr(api_main, "_get_configured_cache_dir", fake_cache_dir)
    monkeypatch.setattr(api_main, "_resolve_pdf_path_for_check", fake_resolve)
    monkeypatch.setattr(api_main, "_extract_paper_text_for_check", fake_text)
    monkeypatch.setattr(api_main, "_correction_targets_for_check", lambda c: [{"t": 1}])
    monkeypatch.setattr(api_main, "_annotate_pdf_corrections", lambda *a: str(out))
    resp = _run(api_main.get_corrections_annotated_pdf(8, current_user=SimpleNamespace(id=1)))
    assert resp.headers["content-disposition"] == (
        'attachment; filename="Legacy-L.-2019-.-Old-pasted-entry-corrections.pdf"')


# --------------------------------------------------------------------------
# N2: case-protection braces are dropped from free-text titles as well
# --------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("{VerifAI}: A Verifiable Open-Source Search Engine", "VerifAI: A Verifiable Open-Source Search Engine"),
    ("Doe, J. {{BERT}} and {GPT-4} Models", "Doe, J. BERT and GPT-4 Models"),
    ("Deep{N}ets for {Open-Source Search}", "DeepNets for Open-Source Search"),
    ("\\bibitem{k} Doe. \\newblock {VerifAI}: Search", "Doe. \\newblock VerifAI: Search"),
    ('M{\\"u}ller {Caf\\\'e} 2020', "Müller Café 2020"),  # accents still resolved first
    ("Doe, \\textit{{VerifAI} Search}", "Doe, VerifAI Search"),
])
def test_case_protection_braces_are_removed(text, expected):
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title(text) == expected


@pytest.mark.parametrize("text", [
    "Set {x | x>0} notes",
    "Doe, J. \\foo{Bar} 2020",
    "Doe, J. \\cite{key} here",
    "Escaped \\{Brace\\} kept",
    "Sum x_{i} and y^{2} terms",
    "Empty {} and { spaced } groups",
])
def test_non_protection_braces_are_kept(text):
    from backend.pasted_text_title import derive_pasted_text_title

    assert derive_pasted_text_title(text) == text
