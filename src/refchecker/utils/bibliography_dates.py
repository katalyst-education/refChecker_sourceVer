"""Shared plausibility bounds for explicitly printed bibliography years."""

from datetime import date


MIN_BIBLIOGRAPHY_YEAR = 1000
MAX_FUTURE_PUBLICATION_YEARS = 5


def plausible_bibliography_year(value, *, current_year=None):
    """Accept historical publication years and a bounded forthcoming horizon."""
    current_year = date.today().year if current_year is None else current_year
    return (isinstance(value, int) and not isinstance(value, bool)
            and MIN_BIBLIOGRAPHY_YEAR <= value <= current_year + MAX_FUTURE_PUBLICATION_YEARS)
