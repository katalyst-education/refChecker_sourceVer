"""Failed checks store a readable failure class instead of a Python exception name (QA B23)."""
import asyncio
from unittest.mock import AsyncMock

import pytest
import requests

from backend import main, refchecker_wrapper as wrapper


def _broken_docx_error(tmp_path):
    path = tmp_path / "broken.docx"
    path.write_bytes(b"this is not a zip archive")
    assert main._maybe_convert_to_text(path) is None  # conversion gives up
    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.check_id = None
    checker.llm = None
    checker.extraction_mode = "cascade"
    checker.cache_dir = None
    checker.emit_progress = AsyncMock()
    checker._check_cancelled = AsyncMock()
    with pytest.raises(Exception) as exc:
        asyncio.run(checker.check_paper(str(path), "file"))
    error_events = [call.args[1] for call in checker.emit_progress.await_args_list if call.args[0] == "error"]
    return exc.value, error_events, str(path)


def test_broken_docx_fails_as_unreadable_file_with_a_readable_message(tmp_path):
    error, events, path = _broken_docx_error(tmp_path)

    from backend.check_failures import classify_failure
    assert classify_failure(error) == "unreadable_file"
    assert len(events) == 1
    assert path not in events[0]["message"]
    assert "could not be read" in events[0]["message"]


def test_failures_are_classified_without_exception_names():
    from backend.check_failures import SourceUnavailableError, UnreadableFileError, classify_failure

    assert classify_failure(UnreadableFileError("x")) == "unreadable_file"
    assert classify_failure(SourceUnavailableError("x")) == "source_unavailable"
    assert classify_failure(requests.exceptions.HTTPError("404")) == "source_unavailable"
    assert classify_failure(requests.exceptions.ReadTimeout("slow")) == "timeout"
    assert classify_failure(asyncio.TimeoutError()) == "timeout"
    assert classify_failure(ValueError("anything else")) == "other"
