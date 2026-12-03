"""Per-run evidence recording (src/refchecker/utils/run_context.py)."""

import asyncio
import json
import logging
import threading
from types import SimpleNamespace

from refchecker.utils import run_context
from refchecker.utils.cache_utils import cache_api_response, cached_api_response
from refchecker.utils.run_context import (
    ContextThreadPoolExecutor, RunLogFilter, RunRecorder, bind_context,
)


def _lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_record_is_noop_without_active_run(tmp_path):
    run_context.record("llm", "call", prompt="x")  # must not raise
    assert run_context.current_run_id() is None


def test_records_go_to_stream_files(tmp_path):
    recorder = RunRecorder("7", tmp_path)
    token = run_context.activate(recorder)
    try:
        run_context.record("llm", "call", prompt="p", response="r")
        run_context.record("databases", "attempt", database="crossref", candidate={"title": "T"})
    finally:
        recorder.close()
        run_context.deactivate(token)
    assert run_context.current() is None
    (llm,) = _lines(tmp_path / "llm.jsonl")
    assert llm["kind"] == "call" and llm["prompt"] == "p" and llm["response"] == "r"
    (db,) = _lines(tmp_path / "databases.jsonl")
    assert db["database"] == "crossref" and db["candidate"] == {"title": "T"}
    assert recorder.counts == {"llm.call": 1, "databases.attempt": 1}


def test_long_text_is_truncated(tmp_path, monkeypatch):
    monkeypatch.setattr(run_context, "MAX_TEXT_CHARS", 10)
    recorder = RunRecorder("1", tmp_path)
    token = run_context.activate(recorder)
    try:
        run_context.record("llm", "call", prompt="x" * 50, response={"a": "y" * 50})
    finally:
        recorder.close()
        run_context.deactivate(token)
    (entry,) = _lines(tmp_path / "llm.jsonl")
    assert entry["prompt"].startswith("x" * 10) and "truncated" in entry["prompt"]
    assert isinstance(entry["response"], str) and "truncated JSON" in entry["response"]


def test_context_executor_and_bound_threads_keep_the_run(tmp_path):
    recorder = RunRecorder("42", None)
    token = run_context.activate(recorder)
    try:
        with ContextThreadPoolExecutor(max_workers=2) as pool:
            seen = [f.result() for f in [pool.submit(run_context.current_run_id) for _ in range(4)]]
        box = []
        thread = threading.Thread(target=bind_context(lambda: box.append(run_context.current_run_id())))
        thread.start()
        thread.join()
    finally:
        run_context.deactivate(token)
    assert seen == ["42"] * 4 and box == ["42"]


def test_concurrent_runs_keep_their_evidence_apart(tmp_path):
    async def one_run(run_id, directory):
        recorder = RunRecorder(run_id, directory)
        token = run_context.activate(recorder)
        try:
            for i in range(3):
                await asyncio.sleep(0)
                await asyncio.to_thread(run_context.record, "llm", "call", prompt=f"{run_id}-{i}")
        finally:
            recorder.close()
            run_context.deactivate(token)

    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()

    async def main():
        await asyncio.gather(asyncio.create_task(one_run("A", a)), asyncio.create_task(one_run("B", b)))

    asyncio.run(main())
    assert {e["prompt"] for e in _lines(a / "llm.jsonl")} == {"A-0", "A-1", "A-2"}
    assert {e["prompt"] for e in _lines(b / "llm.jsonl")} == {"B-0", "B-1", "B-2"}


def test_log_filter_drops_other_runs_and_tags_unattributed(tmp_path):
    log_filter = RunLogFilter("5")
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "msg", None, None)
    assert log_filter.filter(record) and record.run_id == "-"
    for owner, kept in (("5", True), ("6", False)):
        token = run_context.activate(RunRecorder(owner, None))
        try:
            record = logging.LogRecord("x", logging.INFO, __file__, 1, "msg", None, None)
            assert log_filter.filter(record) is kept
        finally:
            run_context.deactivate(token)


def test_llm_wrapper_records_live_call_with_reasoning(tmp_path):
    class Provider:
        model = "m1"
        temperature = 0.0
        max_tokens = 4000

        def _get_system_prompt(self):
            return "SYSTEM"

        def _call_llm(self, prompt):
            response = SimpleNamespace(
                choices=[SimpleNamespace(finish_reason="stop",
                                         message=SimpleNamespace(content="", reasoning_content="thinking..."))],
                usage=None,
            )
            run_context.note_openai_choice(response)
            return ""

    Provider._call_llm = run_context.wrap_llm_call(Provider._call_llm, "Provider")
    recorder = RunRecorder("9", tmp_path)
    token = run_context.activate(recorder)
    try:
        assert Provider()._call_llm("bibliography chunk") == ""
    finally:
        recorder.close()
        run_context.deactivate(token)
    (entry,) = _lines(tmp_path / "llm.jsonl")
    assert entry["origin"] == "live" and entry["model"] == "m1"
    assert entry["prompt"] == "bibliography chunk" and entry["response"] == ""
    assert entry["system_prompt"] == "SYSTEM"
    assert entry["finish_reason"] == "stop" and entry["reasoning"] == "thinking..."


def test_real_providers_are_wrapped():
    from refchecker.llm.providers import AnthropicProvider, LMStudioProvider, OpenAIProvider, vLLMProvider
    for cls in (OpenAIProvider, AnthropicProvider, vLLMProvider, LMStudioProvider):
        assert getattr(cls._call_llm, "_run_context_wrapped", False), cls.__name__


def test_api_cache_reads_and_writes_are_recorded(tmp_path):
    cache = tmp_path / "cache"
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    recorder = RunRecorder("3", evidence)
    token = run_context.activate(recorder)
    try:
        cache_api_response(str(cache), "crossref", "search", "q=title", [{"title": "Hit"}])
        assert cached_api_response(str(cache), "crossref", "search", "q=title") == [{"title": "Hit"}]
        cache_api_response(str(cache), "crossref", "search", "q=empty", [])  # not stored, still recorded
    finally:
        recorder.close()
        run_context.deactivate(token)
    live, hit, empty = _lines(evidence / "databases.jsonl")
    assert live["origin"] == "live" and live["response"] == [{"title": "Hit"}]
    assert hit["origin"] == "cache" and hit["cache_key"] == live["cache_key"] and hit["age_seconds"] >= 0
    assert empty["response"] == [] and empty["confirmed_empty"] is False
