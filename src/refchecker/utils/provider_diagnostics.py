"""Why a database request failed, and how each database did during a run.

Checkers used to report a failed search as "rate limit or connection error"
without the HTTP status, so a rejected request, a rate limit and a network
fault looked the same in the scan log. Every answer is noted here: failures
are logged with their status, rate-limit headers and the start of the body,
and a per-database tally is written when the scan ends.
"""

import logging
import re
import threading
from collections import Counter, defaultdict
from typing import Any, Dict

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_TALLY: Dict[str, Counter] = defaultdict(Counter)
_SECRET_PARAM = re.compile(r'(?i)\b(api[_-]?key|key|token|mailto|email)=[^&\s]+')
_RATE_HEADER = re.compile(r'(?i)(rate-?limit|retry-after|concurrency|quota|credits?)')
_BODY_LIMIT = 300
# Each distinct failure is written in full a few times; the tally keeps counting.
_DETAIL_LIMIT = 5


def _count(provider: str, outcome: str) -> int:
    with _LOCK:
        _TALLY[provider][outcome] += 1
        return _TALLY[provider][outcome]


def _safe_url(url: Any) -> str:
    return _SECRET_PARAM.sub(lambda match: f"{match.group(1)}=***", str(url or ''))[:500]


def note_response(provider: str, stage: str, response: Any) -> None:
    """Record one HTTP answer; log it in detail when it is a failure."""
    try:
        status = getattr(response, 'status_code', None)
        if not isinstance(status, int):
            return
        if status < 400:
            _count(provider, 'ok')
            return
        seen = _count(provider, f'http_{status}')
        if seen > _DETAIL_LIMIT:
            return
        headers = getattr(response, 'headers', None) or {}
        try:
            limits = {name: value for name, value in dict(headers).items() if _RATE_HEADER.search(str(name))}
        except (TypeError, ValueError):
            limits = {}
        body = getattr(response, 'text', '')
        body = ' '.join(body.split())[:_BODY_LIMIT] if isinstance(body, str) else ''
        logger.warning(
            "[PROVIDER_FAILURE] provider=%s stage=%s http_status=%s occurrence=%d "
            "limits=%r body=%r url=%r",
            provider, stage, status, seen, limits, body,
            _safe_url(getattr(response, 'url', '')),
        )
    except Exception:  # diagnostics must never break a lookup
        logger.debug("Could not record a provider response", exc_info=True)


def note_exception(provider: str, stage: str, error: BaseException) -> None:
    """Record a request that produced no HTTP answer (timeout, DNS, TLS, ...)."""
    try:
        if getattr(getattr(error, 'response', None), 'status_code', None) is not None:
            return  # an HTTP error: already recorded by note_response
        kind = type(error).__name__
        seen = _count(provider, f'error_{kind}')
        if seen <= _DETAIL_LIMIT:
            logger.warning(
                "[PROVIDER_FAILURE] provider=%s stage=%s http_status=None occurrence=%d error=%s detail=%r",
                provider, stage, seen, kind, _safe_url(error),
            )
    except Exception:
        logger.debug("Could not record a provider error", exc_info=True)


def note_cache_hit(provider: str) -> None:
    _count(provider, 'cache_hit')


def session_hook(provider: str, stage: str = 'request'):
    """A ``requests`` response hook that notes every answer of a session."""
    def hook(response, *args, **kwargs):
        note_response(provider, stage, response)
        return response
    return hook


def reset() -> None:
    with _LOCK:
        _TALLY.clear()


def summary() -> Dict[str, Dict[str, int]]:
    with _LOCK:
        return {provider: dict(counts) for provider, counts in _TALLY.items()}


def log_summary(target: logging.Logger = logger) -> None:
    """One line per database: answers, cache hits and each kind of failure."""
    for provider, counts in sorted(summary().items()):
        failures = {name: count for name, count in sorted(counts.items()) if name not in ('ok', 'cache_hit')}
        target.info(
            "[PROVIDER_SUMMARY] provider=%s ok=%d cache_hits=%d failed=%d failures=%r",
            provider, counts.get('ok', 0), counts.get('cache_hit', 0), sum(failures.values()), failures,
        )
