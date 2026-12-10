"""Compatibility imports for the shared inline-citation checker."""

from refchecker.core.inline_citation_checker import (
    _count_alpha_key,
    inline_citation_report,
    renumber_preview,
)

__all__ = ["inline_citation_report", "renumber_preview"]
