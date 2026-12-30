"""Best-effort live database progress, separate from verification results."""

import asyncio
import logging
import threading
from contextvars import ContextVar

logger = logging.getLogger(__name__)

_live_reference = ContextVar("scan_database_progress_reference", default=None)
_ACTIVE = frozenset({"searching", "retry_wait"})


def record_scan_database_progress(event):
    """Synchronous callback, including on the hybrid checker's provider threads."""
    current = _live_reference.get()
    if current is not None:
        sink, uid = current
        sink.record(uid, event)


class ScanDatabaseProgress:
    def __init__(self, emit, *, interval=0.2, send_timeout=0.25, schedule=None):
        self._loop = asyncio.get_running_loop()
        self._schedule = schedule if schedule is not None else self._loop.call_later
        self._emit = emit
        self._interval = interval
        self._send_timeout = send_timeout
        self._lock = threading.Lock()
        self._rows = {}
        self._dirty = set()
        self._scheduled = False
        self._timer = None
        self._task = None
        self._closed = False
        self._sequence = 0
        self._muted_until = 0.0

    def run(self, uid, verify, *args):
        """Bind the immutable row UID to this worker and its descendant calls."""
        token = _live_reference.set((self, uid))
        try:
            return verify(*args)
        finally:
            _live_reference.reset(token)

    def start(self, uid):
        with self._lock:
            if not self._closed and len(self._rows) < 128:
                self._rows.setdefault(uid, {})

    def record(self, uid, event):
        source, status = event.get("database"), event.get("status")
        if not isinstance(source, str) or not source or not isinstance(status, str) or not status:
            return
        done = status not in _ACTIVE
        with self._lock:
            row = self._rows.get(uid)
            if row is None or (source not in row and len(row) >= 32) or row.get(source) == done:
                return
            row[source] = done
            self._dirty.add(uid)
            if not self._scheduled:
                self._scheduled = True
                self._loop.call_soon_threadsafe(self._arm)

    def _arm(self):
        if not self._closed:
            self._timer = self._schedule(self._interval, self._tick)

    def _tick(self):
        self._timer = None
        self._task = self._loop.create_task(self._flush_tick())

    async def _flush_tick(self):
        try:
            await self._flush()
        finally:
            with self._lock:
                self._scheduled = not self._closed and bool(self._dirty)
            if self._scheduled:
                self._arm()

    async def _flush(self):
        with self._lock:
            if self._closed or not self._dirty:
                return
            rows = [dict(ref_uid=uid, done=sum(states.values()), total=len(states))
                    for uid, states in sorted(self._rows.items()) if states]
            self._dirty.clear()
        if rows and self._loop.time() >= self._muted_until:
            self._sequence += 1
            try:
                await asyncio.wait_for(self._emit("reference_database_progress", {
                    "sequence": self._sequence, "references": rows,
                }), timeout=self._send_timeout)
            except asyncio.TimeoutError:
                self._muted_until = self._loop.time() + 1.0
                logger.debug("Temporarily muting stalled scan database progress")
            except Exception:
                logger.debug("Skipping undeliverable scan database progress", exc_info=True)

    def finish(self, uid):
        # A verdict supersedes telemetry. Closing a row never sends or waits.
        with self._lock:
            self._rows.pop(uid, None)
            self._dirty.discard(uid)

    def _seal(self):
        with self._lock:
            self._closed = True
            self._rows.clear()
            self._dirty.clear()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    async def close(self):
        # Successful termination drains a send already under way, never emits
        # a new frame for finished rows. The transport timeout bounds the wait.
        self._seal()
        if self._task is not None:
            await self._task

    def discard(self):
        self._seal()
        if self._task is not None and not self._task.done():
            self._task.cancel()

    async def abort(self):
        self.discard()
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
