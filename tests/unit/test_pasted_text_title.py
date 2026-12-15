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
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from backend.database import Database


def _run(coro):
    return asyncio.run(coro)


PLAIN = (
    "\n\n   References  \n"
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


def test_legacy_row_outside_paste_dir_is_not_read(texts_dir, tmp_path):
    from backend.pasted_text_title import display_pasted_text_title

    other = tmp_path / "secret.txt"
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


def _start_text(api_main, owner, text):
    return _run(api_main.start_check(
        source_type="text", source_value=None, file=None, source_text=text,
        llm_config_id=None, llm_provider="anthropic", llm_model=None, use_llm=True,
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
                        lambda *a: SimpleNamespace(parse_references=lambda text: []))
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
                        lambda *a: SimpleNamespace(parse_references=lambda text: []))
    monkeypatch.setattr(wrapper, "cached_bibliography", lambda *a: [])
    return checker


def test_wrapper_missing_paste_file_never_becomes_title(monkeypatch, tmp_path):
    # Re-check after /tmp was cleared: the stored path must not turn into a title.
    checker = _bare_checker(monkeypatch, tmp_path)
    gone = str(tmp_path / "refchecker_texts" / "pasted_gone.txt")

    result = _run(checker.check_paper(gone, "text"))

    assert result["paper_title"] == "Pasted Text"
    assert "title_updated" not in [c.args[0] for c in checker.emit_progress.call_args_list]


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
