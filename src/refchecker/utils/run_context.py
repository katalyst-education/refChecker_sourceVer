"""Per-run evidence recording, shared by every execution path.

A caller that wants the raw evidence of one check (the Web UI debug bundle
today; the CLI and bulk runner can do the same) activates a ``RunRecorder``.
While it is active, the shared core records:

* ``llm``        every LLM call: prompt, system prompt, answer, reasoning text,
                 finish reason, duration, and whether the answer came from the
                 response cache.
* ``databases``  every database attempt with its outcome and the full candidate
                 (also candidates rejected as the wrong work), plus each
                 provider response read from or written to the API cache, with
                 the cache key and age. Together they show what a database
                 actually answered, and make a run replayable after the cache
                 has changed.

Recording is tied to a ``contextvars.ContextVar``, so two checks running at the
same time in one process keep their evidence apart. Thread pools of the core
use ``ContextThreadPoolExecutor`` so work done in worker threads is attributed
to the run that started it.

Nothing in here may raise into the checking code: every failure is swallowed
and reported once at debug level.
"""

from __future__ import annotations

import contextvars
import json
import logging
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

# Large enough for a full bibliography chunk and a long reasoning trace.
MAX_TEXT_CHARS = 200_000
# A runaway run must not fill the disk: beyond this, records are only counted.
MAX_RECORDS_PER_STREAM = 20_000

STREAMS = {
    "llm": "llm.jsonl",
    "databases": "databases.jsonl",
}

_RECORDER: contextvars.ContextVar[Optional["RunRecorder"]] = contextvars.ContextVar(
    "refchecker_run_recorder", default=None)
_LLM_META: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "refchecker_llm_meta", default=None)


def _clip(value: Any) -> Any:
    if isinstance(value, str):
        if len(value) > MAX_TEXT_CHARS:
            return value[:MAX_TEXT_CHARS] + f"... [truncated, {len(value)} chars total]"
        return value
    if isinstance(value, (dict, list, tuple)):
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except Exception:
            return repr(value)[:MAX_TEXT_CHARS]
        if len(text) > MAX_TEXT_CHARS:
            return text[:MAX_TEXT_CHARS] + f"... [truncated JSON, {len(text)} chars total]"
    return value


class RunRecorder:
    """Writes the evidence of one run as JSON lines into ``directory``.

    With ``directory=None`` only the run id is carried (log tagging) and
    records are counted but not stored.
    """

    def __init__(self, run_id: str, directory: Optional[Path] = None):
        self.run_id = str(run_id)
        self.directory = Path(directory) if directory is not None else None
        self.counts: Counter = Counter()
        self._lock = threading.Lock()
        self._seq = 0
        self._files: Dict[str, Any] = {}
        self._failed = False
        self.closed = False

    def record(self, stream: str, kind: str, fields: Dict[str, Any]) -> None:
        with self._lock:
            if self.closed:
                return
            self._seq += 1
            self.counts[f"{stream}.{kind}"] += 1
            if self.directory is None or self._failed:
                return
            if sum(n for key, n in self.counts.items() if key.startswith(stream + ".")) > MAX_RECORDS_PER_STREAM:
                return
            entry = {
                "seq": self._seq,
                "time": round(time.time(), 3),
                "thread": threading.current_thread().name,
                "kind": kind,
            }
            entry.update({key: _clip(value) for key, value in fields.items()})
            try:
                handle = self._files.get(stream)
                if handle is None:
                    handle = open(self.directory / STREAMS.get(stream, f"{stream}.jsonl"),
                                  "a", encoding="utf-8")
                    self._files[stream] = handle
                handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
                handle.flush()
            except Exception:
                self._failed = True
                logger.warning("Could not write run evidence to %s; evidence recording stopped",
                               self.directory, exc_info=True)

    def close(self) -> None:
        with self._lock:
            self.closed = True
            for handle in self._files.values():
                try:
                    handle.close()
                except Exception:
                    pass
            self._files.clear()


# -- activation -----------------------------------------------------------

def activate(recorder: RunRecorder) -> contextvars.Token:
    return _RECORDER.set(recorder)


def deactivate(token: Optional[contextvars.Token]) -> None:
    if token is None:
        return
    try:
        _RECORDER.reset(token)
    except (ValueError, RuntimeError):
        # Reset from another context (e.g. a cancelled task): just clear it.
        _RECORDER.set(None)


def current() -> Optional[RunRecorder]:
    return _RECORDER.get()


def current_run_id() -> Optional[str]:
    recorder = _RECORDER.get()
    return recorder.run_id if recorder is not None else None


def record(stream: str, kind: str, **fields: Any) -> None:
    """Record one piece of evidence for the active run (no-op without one)."""
    recorder = _RECORDER.get()
    if recorder is None:
        return
    try:
        recorder.record(stream, kind, fields)
    except Exception:
        logger.debug("Could not record run evidence", exc_info=True)


# -- LLM details ----------------------------------------------------------

def note_llm_meta(**fields: Any) -> None:
    """Attach provider details (finish reason, reasoning, usage) to the LLM call in progress."""
    meta = _LLM_META.get()
    if meta is not None:
        meta.update({key: value for key, value in fields.items() if value not in (None, "")})


def note_openai_choice(response: Any) -> None:
    """``note_llm_meta`` for an OpenAI-compatible chat completion."""
    try:
        choice = response.choices[0]
        message = choice.message
        usage = getattr(response, "usage", None)
        note_llm_meta(
            finish_reason=getattr(choice, "finish_reason", None),
            reasoning=(getattr(message, "reasoning_content", None)
                       or getattr(message, "reasoning", None)),
            usage=usage.model_dump() if hasattr(usage, "model_dump") else None,
        )
    except Exception:
        logger.debug("Could not read LLM response details", exc_info=True)


def wrap_llm_call(method: Callable[[Any, str], str], provider_name: str) -> Callable[[Any, str], str]:
    """Wrap a provider's ``_call_llm`` so each live call is recorded."""
    if getattr(method, "_run_context_wrapped", False):
        return method

    def wrapper(self, prompt, *args, **kwargs):
        if _RECORDER.get() is None or _LLM_META.get() is not None:
            # No active run, or a nested call of an overriding subclass.
            return method(self, prompt, *args, **kwargs)
        meta: Dict[str, Any] = {}
        token = _LLM_META.set(meta)
        started = time.perf_counter()
        error = None
        answer = None
        try:
            answer = method(self, prompt, *args, **kwargs)
            return answer
        except BaseException as exc:
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            _LLM_META.reset(token)
            try:
                system_prompt = self._get_system_prompt() if hasattr(self, "_get_system_prompt") else None
            except Exception:
                system_prompt = None
            record(
                "llm", "call",
                origin="live",
                provider=provider_name,
                model=getattr(self, "model", None) or getattr(self, "model_name", None),
                temperature=getattr(self, "temperature", None),
                max_tokens=getattr(self, "max_tokens", None),
                duration_ms=round((time.perf_counter() - started) * 1000),
                system_prompt=system_prompt,
                prompt=prompt,
                response=answer,
                error=error,
                **meta,
            )

    wrapper._run_context_wrapped = True  # type: ignore[attr-defined]
    wrapper.__name__ = getattr(method, "__name__", "_call_llm")
    wrapper.__doc__ = getattr(method, "__doc__", None)
    return wrapper


# -- threads --------------------------------------------------------------

class ContextThreadPoolExecutor(ThreadPoolExecutor):
    """A ThreadPoolExecutor whose tasks run in a copy of the submitter's context.

    Keeps run attribution (evidence and log tagging) for work done in worker
    threads; behaves exactly like ThreadPoolExecutor otherwise.
    """

    def submit(self, fn, /, *args, **kwargs):
        context = contextvars.copy_context()
        return super().submit(context.run, fn, *args, **kwargs)


def bind_context(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Bind ``fn`` to the caller's context, e.g. for ``threading.Thread(target=...)``."""
    context = contextvars.copy_context()

    def bound(*args, **kwargs):
        return context.run(fn, *args, **kwargs)

    return bound


# -- logging --------------------------------------------------------------

class RunLogFilter(logging.Filter):
    """Tags records with ``run_id`` and drops those that belong to another run.

    Records emitted outside any run (shared thread pools, startup) are kept and
    tagged ``-``: they cannot be attributed, and dropping them could hide the
    cause of a problem.
    """

    def __init__(self, run_id: str):
        super().__init__()
        self.run_id = str(run_id)

    def filter(self, record: logging.LogRecord) -> bool:
        owner = current_run_id()
        record.run_id = owner or "-"
        return owner is None or owner == self.run_id
