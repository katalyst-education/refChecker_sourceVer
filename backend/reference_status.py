"""Canonical verification-result classification for the web backend.

Turning the checker's raw `(verified_data, errors, url)` tuple into a status and
a sanitized issue list is subtle: the checker signals severity by *which key* it
sets (`error_type` / `warning_type` / `info_type`), and several categories get
reclassified after the fact (timeouts become "unverified", a URL error against a
non-academic link is dropped when the webpage checker already confirmed the
paper, and so on).

This lived inline in `ProgressRefChecker._format_verification_result`, which
meant the single-reference re-verify endpoint in `main.py` had its own
hand-rolled copy. That copy flattened `warning_type` into `error_type` and so
could never return `error` — re-verifying a reference with a genuine author
mismatch silently downgraded it to a warning, while the very same checker output
came back as an error through the normal batch flow.

Both callers now share the implementation below.
"""

from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse


_ACADEMIC_DOMAINS = frozenset({
    'arxiv.org',
    'semanticscholar.org',
    'scholar.google.com',
    'openreview.net',
    'aclanthology.org',
    'proceedings.mlr.press',
    'papers.nips.cc',
    'proceedings.neurips.cc',
    'ieee.org',
    'ieeexplore.ieee.org',
    'acm.org',
    'dl.acm.org',
    'springer.com',
    'link.springer.com',
    'sciencedirect.com',
    'nature.com',
    'wiley.com',
    'onlinelibrary.wiley.com',
    'plos.org',
    'biorxiv.org',
    'medrxiv.org',
    'dblp.org',
    'researchgate.net',
    'academic.oup.com',
    'pubmed.ncbi.nlm.nih.gov',
})


def _is_academic_url(url: str) -> bool:
    """Return whether a URL belongs to a known scholarly source domain."""
    try:
        domain = (urlparse(url).hostname or '').removeprefix('www.').lower()
        return any(domain == item or domain.endswith(f'.{item}') for item in _ACADEMIC_DOMAINS)
    except (TypeError, ValueError):
        return False


def sanitize_errors(errors: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Normalize raw checker findings, preserving their original severity.

    The checker distinguishes severity by key (`error_type` vs `warning_type` vs
    `info_type`); collapsing them all onto `error_type` without recording where
    they came from is what made severity unrecoverable downstream, so the origin
    is kept as the `is_warning` / `is_suggestion` flags.
    """
    sanitized: List[Dict[str, Any]] = []
    for err in (errors or []):
        e_type = err.get('error_type') or err.get('warning_type') or err.get('info_type')
        details = err.get('error_details') or err.get('warning_details') or err.get('info_details')
        if not e_type and not details:
            continue
        is_info = 'info_type' in err
        # Publication-year discrepancies are neutral metadata information: the
        # citation remains verified and the UI renders the source comparison in
        # its dedicated info section. Other legacy info entries retain the
        # existing suggestion behavior.
        is_metadata_info = is_info and e_type in {
            'publication_year_discrepancy', 'metadata_conflict', 'book_publication_dates', 'containing_book_doi',
        }
        is_warning = 'warning_type' in err
        # Backfill actual_value from the typed correction fields: "missing"
        # issues (year/venue/title/authors) populate ONLY ref_*_correct, not
        # actual_value, so the corrected-bibtex builder would otherwise drop
        # exactly the value the warning told the user to add.
        _actual = err.get('actual_value')
        if not _actual:
            _actual = (err.get('ref_year_correct') or err.get('ref_venue_correct')
                       or err.get('ref_title_correct') or err.get('ref_authors_correct')
                       or err.get('ref_doi_correct') or err.get('ref_volume_correct')
                       or err.get('ref_issue_correct') or err.get('ref_pages_correct')
                       or err.get('ref_article_number_correct') or err.get('ref_edition_correct')
                       or err.get('ref_publisher_correct') or err.get('ref_series_correct'))
        _san = {
            # Map 'timeout' to 'unverified' since timeouts mean we couldn't verify.
            "error_type": 'unverified' if e_type == 'timeout' else (e_type or 'unknown'),
            "error_details": details if e_type != 'timeout' else 'Verification timed out',
            "cited_value": err.get('cited_value'),
            "actual_value": _actual,
            "is_suggestion": is_info and not is_metadata_info,
            "is_info": is_metadata_info,
            "is_warning": is_warning,
        }
        if err.get('source_years'):
            _san['source_years'] = err.get('source_years')
        if err.get('metadata_classification'):
            _san['metadata_classification'] = err.get('metadata_classification')
        for field in ('verification_reason', 'http_status', 'access_failure_type', 'sources_checked', 'sources_negative', 'sources_failed', 'locator_recovery', 'correction_supported', 'author_list_diff', 'identifier_assessment', 'type_assessment', 'structure_issue', 'field', 'source_span', 'entry_number', 'pdf_page', 'pdf_pages', 'component', 'ref_host_book_correct'):
            if field in err:
                _san[field] = err[field]
        if err.get('requires_user_confirmation'):
            _san['requires_user_confirmation'] = True
        if err.get('requires_authentication'):
            _san['requires_authentication'] = True
        for _k in ('authentication_domain', 'authentication_url'):
            if err.get(_k):
                _san[_k] = err.get(_k)
        if err.get('match_provenance'):
            _san['match_provenance'] = err.get('match_provenance')
        # Evidence-only catalogue hits (currently EconBiz full-text search)
        # must remain visible to API/WebUI consumers without being promoted to
        # authoritative verification URLs.
        for _k in (
            "supporting_evidence_source",
            "supporting_evidence_url",
            "supporting_evidence_title",
            "supporting_evidence_id",
        ):
            if err.get(_k):
                _san[_k] = err.get(_k)
        # Carry the typed correction fields through so the FE corrected-bibtex
        # builder can recover year/venue/title/authors even when the checker
        # only set the typed field.
        for _k in ("ref_year_correct", "ref_venue_correct", "ref_title_correct",
                   "ref_authors_correct", "ref_doi_correct", "ref_volume_correct",
                   "ref_issue_correct", "ref_pages_correct", "ref_article_number_correct",
                   "ref_edition_correct", "ref_publisher_correct", "ref_series_correct"):
            if err.get(_k):
                _san[_k] = err.get(_k)
        sanitized.append(_san)
    return sanitized


def _is_url_references_paper(entry: Dict[str, Any]) -> bool:
    """A 'url' finding the webpage checker resolved in the reference's favour."""
    return (
        entry.get('error_type') == 'url'
        and 'url references paper' in (entry.get('error_details') or '').lower()
    )


def classify_verification_result(
    reference: Dict[str, Any],
    verified_data: Optional[Dict[str, Any]],
    errors: Optional[List[Dict[str, Any]]],
    url: Optional[str],
) -> Tuple[str, List[Dict[str, Any]]]:
    """Return `(status, sanitized_errors)` for one verified reference.

    `status` is one of: error, warning, suggestion, verified, unverified.
    Precedence: error, then unverified when no record was matched, then
    warning, suggestion, verified.
    """
    sanitized = sanitize_errors(errors)

    has_errors = any(
        e.get('error_type') not in ['unverified']
        and not e.get('is_suggestion')
        and not e.get('is_info')
        and not e.get('is_warning')
        # 'url' errors where the URL references the paper are informational,
        # not real errors — the webpage checker confirmed the cited URL
        # contains the paper title.
        and not _is_url_references_paper(e)
        for e in sanitized
    )
    has_warnings = any(e.get('is_warning') and not e.get('is_suggestion') for e in sanitized)
    has_suggestions = any(e.get('is_suggestion') for e in sanitized)
    is_unverified = any(e.get('error_type') == 'unverified' for e in sanitized)
    url_references_paper = any(
        'url references paper' in (e.get('error_details') or '').lower()
        for e in (errors or [])
    )

    if is_unverified:
        cited_url = reference.get('cited_url') or reference.get('url') or url or ''
        real_errors = [
            e for e in sanitized
            if e.get('error_type') != 'unverified'
            and not e.get('is_suggestion')
            and not e.get('is_info')
            and not e.get('is_warning')
        ]
        cited_url_lower = cited_url.lower()
        is_direct_pdf = cited_url_lower.split('?', 1)[0].endswith('.pdf')
        if (
            real_errors
            and all(e.get('error_type') == 'url' for e in real_errors)
            and not _is_academic_url(cited_url)
            and (not is_direct_pdf or 'openai.com' in cited_url_lower)
        ):
            sanitized = [e for e in sanitized if e.get('error_type') != 'url']
            has_errors = False

    # Nothing was matched: the search outcome is the headline. A drafting note or
    # a malformed author abbreviation is still listed as a warning on the row,
    # but it must not make an unfound reference read as "found, minor issue".
    nothing_matched = is_unverified and not verified_data and not url_references_paper

    if has_errors:
        status = 'error'
    elif nothing_matched:
        status = 'unverified'
    elif has_warnings:
        status = 'warning'
    elif has_suggestions:
        status = 'suggestion'
    elif is_unverified and url_references_paper:
        # The cited URL was checked and confirmed to contain the paper —
        # treat as verified even though it wasn't found in academic databases.
        status = 'verified'
        # Strip the unverified + url-references-paper errors since they're
        # now resolved — the URL confirms the paper exists.
        sanitized = [
            e for e in sanitized
            if e.get('error_type') != 'unverified' and not _is_url_references_paper(e)
        ]
    elif is_unverified:
        status = 'unverified'
    else:
        status = 'verified'

    return status, sanitized


_UNFINISHED_STATUSES = frozenset({'pending', 'checking', 'in_progress', 'queued', 'processing', 'started'})


def _is_unverified_marker(issue: Any) -> bool:
    return isinstance(issue, dict) and str(issue.get('error_type') or '').lower() == 'unverified'


def effective_reference_status(ref: Dict[str, Any], is_complete: bool = True) -> str:
    """Return the status a saved reference row counts and displays as.

    The one definition behind the history counters and the reports; the web UI
    mirrors it in web-ui/src/utils/referenceStatus.js. The precedence is that
    of `classify_verification_result`: error, then unverified when no record
    was matched, then warning, suggestion, verified.
    """
    base_status = str(ref.get('status') or '').strip().lower()
    if base_status == 'unchecked':
        return 'unchecked'
    if any(not _is_unverified_marker(issue) for issue in ref.get('errors') or []):
        return 'error'
    if base_status == 'unverified':
        return 'unverified'
    if ref.get('warnings'):
        return 'warning'
    if ref.get('suggestions'):
        return 'suggestion'
    if base_status in _UNFINISHED_STATUSES:
        return 'unchecked' if is_complete else ('pending' if base_status == 'pending' else 'checking')
    # Also a stored error, warning or suggestion status whose findings are gone
    # (dismissed, corrected, replaced by the user's verdict).
    return 'verified'


# The search could not be completed: a queried source failed or the check ran
# out of time. Anything else an unverified row says is a search that ended.
SOURCE_UNAVAILABLE_REASONS = frozenset({'provider_failure', 'timeout'})


def is_source_unavailable(ref: Dict[str, Any]) -> bool:
    """Whether a row is unverified because a source did not answer.

    Derived, never stored. While the check runs such a row is provisional and
    is checked again before the check completes; afterwards it reads "Source
    unavailable" instead of "not found". Mirrored by isSourceUnavailableReference
    in web-ui/src/utils/referenceStatus.js; both read
    tests/fixtures/source_unavailable_cases.json.
    """
    return effective_reference_status(ref) == 'unverified' and any(
        _is_unverified_marker(issue) and issue.get('verification_reason') in SOURCE_UNAVAILABLE_REASONS
        for issue in ref.get('errors') or []
    )


def split_errors_and_warnings(
    sanitized: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split a sanitized list into the `errors` / `warnings` fields of a row.

    Keeping warnings out of `errors` matters for display as well as counts: the
    status-icon precedence is error > warning, so a warning left
    sitting in `errors` renders an error icon that contradicts the row's own
    status. Unverified findings remain in `errors`: the UI excludes them from
    error severity/counts but needs their details for the "Subreason" line.
    """
    errors = [
        e for e in sanitized
        if e.get('error_type')
        and not e.get('is_warning')
        and not e.get('is_suggestion')
        and not e.get('is_info')
    ]
    warnings = [e for e in sanitized if e.get('is_warning') and not e.get('is_suggestion')]
    return errors, warnings
