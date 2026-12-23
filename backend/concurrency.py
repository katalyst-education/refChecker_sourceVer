"""
Concurrency limiter for reference checking.

This module provides a per-session semaphore that limits the number
of concurrent reference checks within each paper check session.
Each session gets its own limiter so sessions don't block each other.
"""
import asyncio
from contextvars import ContextVar
from typing import Optional
import logging

logger = logging.getLogger(__name__)

# Max concurrent reference checks of one document, unless the user chose a
# number with the `max_concurrent_checks` setting, which then applies to all.
DEFAULT_MAX_CONCURRENT = 6
# The documents of a batch run side by side. v0.7.47 went from 6 to 4 after an
# 800-paper batch exposed SQLite write contention: every parallel check upserts
# to verified_reference_identity and updates check_history, and /history reads
# stalled behind the writes.
BATCH_MAX_CONCURRENT = 4

# Set by the task that checks a document; the tasks it starts inherit it.
in_batch: ContextVar[bool] = ContextVar('in_batch', default=False)

class SessionConcurrencyLimiter:
    """
    Per-session concurrency limiter for reference checks.
    
    Each paper check session creates its own limiter so that
    concurrent sessions don't compete for slots.
    """
    
    def __init__(self, max_concurrent: int = DEFAULT_MAX_CONCURRENT):
        self._max_concurrent = max_concurrent
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._active_count = 0
        self._lock = asyncio.Lock()
    
    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent
    
    @property
    def active_count(self) -> int:
        return self._active_count
    
    async def acquire(self):
        """Acquire a slot in the concurrency pool."""
        await self._semaphore.acquire()
        async with self._lock:
            self._active_count += 1
            logger.debug(f"Acquired slot, active: {self._active_count}/{self._max_concurrent}")
    
    def release(self):
        """Release a slot back to the concurrency pool."""
        self._semaphore.release()
        self._active_count = max(0, self._active_count - 1)
        logger.debug(f"Released slot, active: {self._active_count}/{self._max_concurrent}")
    
    async def __aenter__(self):
        await self.acquire()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        self.release()
        return False


# The number the user chose via settings, if any
_chosen_max_concurrent: Optional[int] = None


def create_limiter(max_concurrent: Optional[int] = None) -> SessionConcurrencyLimiter:
    """Create a new per-session concurrency limiter."""
    limit = max_concurrent if max_concurrent is not None else get_default_max_concurrent()
    return SessionConcurrencyLimiter(limit)


async def set_default_max_concurrent(value: Optional[int]):
    """Set the limit the user chose for new sessions; None returns to the defaults."""
    global _chosen_max_concurrent
    if value is not None:
        value = min(max(value, 1), 50)
    logger.info(f"Chosen per-session concurrency limit changed from {_chosen_max_concurrent} to {value}")
    _chosen_max_concurrent = value


def get_default_max_concurrent() -> int:
    """Return the limit for the document being checked."""
    if _chosen_max_concurrent is not None:
        return _chosen_max_concurrent
    return BATCH_MAX_CONCURRENT if in_batch.get() else DEFAULT_MAX_CONCURRENT


# Backward-compatible aliases
GlobalConcurrencyLimiter = SessionConcurrencyLimiter

_limiter: Optional[SessionConcurrencyLimiter] = None

def get_limiter() -> SessionConcurrencyLimiter:
    """Get a default limiter instance (for backward compat / settings display)."""
    global _limiter
    if _limiter is None:
        _limiter = create_limiter()
    return _limiter

async def init_limiter(max_concurrent: Optional[int] = None):
    """Initialize the concurrency setting with the number the user chose, if any."""
    await set_default_max_concurrent(max_concurrent)
    global _limiter
    _limiter = create_limiter()
    return _limiter
