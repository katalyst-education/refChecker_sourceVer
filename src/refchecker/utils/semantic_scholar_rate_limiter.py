"""
Shared Semantic Scholar Rate Limiter utility.

Semantic Scholar allows 1 request/second across all endpoints.
This singleton enforces that limit proactively across all checkers.
"""
import contextvars
import time
import threading
import logging
from contextlib import contextmanager
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class SemanticScholarRateLimiter:
    _instance = None
    _lock = threading.Lock()
    DEFAULT_DELAY = 1.1  # Slightly above 1.0s for safety margin

    def __init__(self, delay: float = DEFAULT_DELAY):
        self._delay = delay
        self._last_request_time: float = 0.0
        self._request_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> "SemanticScholarRateLimiter":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset singleton (for testing)."""
        with cls._lock:
            cls._instance = None

    def wait(self, max_wait: Optional[float] = None) -> Optional[float]:
        """Block until it is this caller's turn. Returns the seconds waited.

        Turns are handed out one configured delay apart, in the order callers
        arrive, whichever thread or checker asks. With ``max_wait`` a caller
        whose turn would come later than that takes none and gets ``None``.
        """
        with self._request_lock:
            now = time.monotonic()
            turn = max(now, self._last_request_time + self._delay)
            wait_time = turn - now
            if max_wait is not None and wait_time > max_wait:
                return None
            self._last_request_time = turn
        if wait_time > 0:
            logger.debug(f"SemanticScholarRateLimiter: waiting {wait_time:.3f}s")
            time.sleep(wait_time)
        return wait_time

    def set_delay(self, delay: float) -> None:
        """Update the minimum delay. Called when the setting changes"""
        with self._request_lock:
            self._delay = max(1.0, delay)   # never go below SS hard limit of 1.0 s
            logger.info(f"SemanticScholarRateLimiter: delay updated to {self._delay}s")


# --- Lookups outside the checker (card details, publication year) -----------------------
#
# Semantic Scholar counts one request per second per key across all endpoints,
# so these lookups use the key of the running check and take a turn in the
# same queue. They only add detail to a result that already exists: when the
# queue is longer than LOOKUP_MAX_WAIT the lookup is left out, not waited for.

LOOKUP_MAX_WAIT = 5.0
_lookup_key: contextvars.ContextVar = contextvars.ContextVar('semantic_scholar_lookup_key', default=None)


def set_semantic_scholar_key(api_key: Optional[str]) -> None:
    """Name the key for lookups made later in this task or thread."""
    _lookup_key.set(api_key or None)


@contextmanager
def use_semantic_scholar_key(api_key: Optional[str]):
    """Name the key for lookups made inside the block."""
    token = _lookup_key.set(api_key or None)
    try:
        yield
    finally:
        _lookup_key.reset(token)


def current_semantic_scholar_key() -> Optional[str]:
    return _lookup_key.get()


def key_of_checker(checker) -> Optional[str]:
    """The key a hybrid or Semantic Scholar checker sends, if it has one."""
    semantic_scholar = getattr(checker, 'semantic_scholar', checker)
    for holder in (getattr(semantic_scholar, '_session', None), semantic_scholar):
        headers = getattr(holder, 'headers', None)
        if hasattr(headers, 'get') and headers.get('x-api-key'):
            return headers.get('x-api-key')
    return None


def semantic_scholar_headers(api_key: Optional[str] = None) -> Optional[Dict[str, str]]:
    api_key = api_key or current_semantic_scholar_key()
    return {'x-api-key': api_key} if api_key else None


def semantic_scholar_turn(max_wait: Optional[float] = LOOKUP_MAX_WAIT) -> bool:
    """Wait for a turn in the shared queue. False when it would take too long."""
    return SemanticScholarRateLimiter.get_instance().wait(max_wait=max_wait) is not None
