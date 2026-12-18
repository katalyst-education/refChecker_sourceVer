"""Failure classes stored in check_history.failure_class for failed checks.

The class is a stable key the UI can explain (statistics, failed check
detail); raw Python exception names are never stored.
"""
import asyncio

import requests


class UnreadableFileError(ValueError):
    """The uploaded file cannot be turned into text."""

    failure_class = "unreadable_file"


class SourceUnavailableError(ValueError):
    """The URL or arXiv ID could not be fetched."""

    failure_class = "source_unavailable"


def classify_failure(error: BaseException) -> str:
    """Map an exception that stopped a check to its failure class."""
    known = getattr(error, "failure_class", None)
    if known:
        return known
    if isinstance(error, (TimeoutError, asyncio.TimeoutError, requests.exceptions.Timeout)):
        return "timeout"
    if isinstance(error, requests.exceptions.RequestException):
        return "source_unavailable"
    return "other"
