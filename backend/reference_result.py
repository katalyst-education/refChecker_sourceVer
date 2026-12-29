"""Shared WebUI projection for a verifier result.

The initial scan and the per-reference re-verify endpoint both receive the
same raw verifier tuple: ``(verified_data, findings, verified_url)``.  This
module is deliberately the single place that translates that tuple into the
row shape consumed by the React UI.  Keeping the projection here prevents a
fresh "Search all DBs" result from retaining source labels, suggestions, or
other presentation data from a previous verification.
"""

from __future__ import annotations

from copy import deepcopy
import logging
from uuid import uuid4
from typing import Any, Dict, Iterable, List, Optional

from backend.reference_status import classify_verification_result
from backend.reference_urls import build_authoritative_urls
from refchecker.core.retraction import verified_work_doi
from refchecker.utils.author_lists import diff_author_lists
from refchecker.utils.contributors import normalize_contributor_record
from refchecker.utils.correction_patch import build_correction_patch, sanitize_correction_candidate
from refchecker.utils.doi_utils import extract_cited_doi, normalize_doi
from refchecker.utils.publication_years import _coerce_year
from refchecker.utils.reference_metadata import CITED_REFERENCE_FIELDS, REFERENCE_SOURCE_FIELDS
from refchecker.utils.reference_suggestions import suppress_redundant_arxiv_suggestions
from refchecker.utils.text_utils import compare_titles_with_latex_cleaning, titles_align_with_subtitle_tolerance
from refchecker.utils.venue_utils import record_confirms_venue
from refchecker.utils.verification_cache import build_verification_cache_key


logger = logging.getLogger(__name__)


def safe_correction_candidate(candidate: Any, findings: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Project the core's supported correction fields for saved WebUI rows."""
    return sanitize_correction_candidate(candidate, findings)


def derive_corrected_reference(
    reference: Dict[str, Any],
    findings: Iterable[Dict[str, Any]],
    verified_data: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Use the correction patch shared by CLI, bulk, and reports."""
    return build_correction_patch(reference, findings, verified_data) or None


def _format_findings(sanitized: Iterable[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return the UI's errors, warnings, infos, and suggestions lists."""
    formatted_errors: List[Dict[str, Any]] = []
    formatted_warnings: List[Dict[str, Any]] = []
    formatted_infos: List[Dict[str, Any]] = []
    formatted_suggestions: List[Dict[str, Any]] = []

    for err in sanitized:
        err_obj = {
            "error_type": err.get("error_type") or err.get("warning_type") or "unknown",
            "error_details": err.get("error_details", ""),
            "cited_value": err.get("cited_value"),
            "actual_value": err.get("actual_value"),
        }
        for key in (
            "source_years", "metadata_classification", "requires_user_confirmation",
            "requires_authentication", "authentication_domain", "authentication_url",
            "match_provenance", "supporting_evidence_source",
            "supporting_evidence_url", "supporting_evidence_title",
            "supporting_evidence_id", "ref_year_correct", "ref_venue_correct",
            "ref_title_correct", "ref_authors_correct", "ref_doi_correct", "ref_volume_correct",
            "ref_issue_correct", "ref_pages_correct", "ref_article_number_correct",
            "ref_edition_correct", "ref_publisher_correct", "ref_series_correct",
        ):
            if err.get(key):
                err_obj[key] = err[key]
        for key in ('verification_reason', 'http_status', 'access_failure_type', 'sources_checked', 'sources_negative', 'sources_failed', 'locator_recovery', 'correction_supported', 'author_list_diff', 'identifier_assessment', 'type_assessment', 'structure_issue', 'field', 'source_span', 'entry_number', 'pdf_page', 'pdf_pages', 'component', 'ref_host_book_correct'):
            if key in err:
                err_obj[key] = err[key]

        if err.get("is_info"):
            formatted_infos.append({
                "info_type": err.get("error_type") or "info",
                "info_details": err.get("error_details", ""),
                "cited_value": err.get("cited_value"),
                "source_years": err.get("source_years") or [],
                "metadata_classification": err.get("metadata_classification"),
            })
        elif err.get("is_suggestion"):
            formatted_suggestions.append({
                "suggestion_type": err.get("error_type") or "info",
                "suggestion_details": err.get("error_details", ""),
            })
        elif err.get("is_warning"):
            formatted_warnings.append(err_obj)
        else:
            formatted_errors.append(err_obj)

    return formatted_errors, formatted_warnings, formatted_infos, formatted_suggestions


def _build_enrichment(
    reference: Dict[str, Any], verified_data: Optional[Dict[str, Any]], *, enabled: bool,
) -> Dict[str, Any]:
    if not enabled:
        return {}
    try:
        from refchecker.utils.enrichment import backfill_enrichment, build_enrichment

        if isinstance(verified_data, dict):
            backfill_enrichment(verified_data, reference)
        return build_enrichment(verified_data) or {}
    except Exception as exc:  # Display enrichment must never fail verification.
        logger.debug("enrichment build failed: %s", exc)
        return {}


def project_cited_evidence(reference: Dict[str, Any]) -> Dict[str, Any]:
    """Keep citation values independent of display enrichment and lookup results."""
    return {
        "cited_metadata": {
            field: reference[field] for field in CITED_REFERENCE_FIELDS if field in reference
        },
        **{field: reference[field] for field in REFERENCE_SOURCE_FIELDS if field in reference},
    }


def citation_verification_input(reference: Dict[str, Any]) -> Dict[str, Any]:
    """Restore the actual cited fields from a saved row for verification."""
    result = deepcopy(reference)
    cited = result.pop("cited_metadata", None)
    if isinstance(cited, dict):
        for field in CITED_REFERENCE_FIELDS:
            result.pop(field, None)
        result.update(cited)
        # Some verifiers use the canonical venue slot while source parsers
        # can also supply the journal alias.
        if not result.get("venue") and result.get("journal"):
            result["venue"] = result["journal"]
    return result


# Records of these kinds repeat values of the citation, so they confirm none.
_COPIED_EVIDENCE_BASES = {"arxiv_preprint_fallback", "econbiz_fulltext_evidence"}


def _record_years(record: Dict[str, Any]) -> set:
    """The publication years a record carries; Crossref deposits several dates."""
    values = [next((record[key] for key in (
        "publication_year", "year", "pub_year", "publicationDate", "publication_date",
    ) if record.get(key)), None)]
    for key in ("published-print", "published-online", "published", "issued"):
        date = record.get(key)
        parts = date.get("date-parts") if isinstance(date, dict) else None
        if isinstance(parts, list) and parts and isinstance(parts[0], list):
            values.extend(parts[0][:1])
    return {_coerce_year(value) for value in values} - {None}


def _titles_agree(cited_title: Any, record: Dict[str, Any]) -> bool:
    title = record.get("title") or record.get("display_name")
    if not isinstance(cited_title, str) or not isinstance(title, str):
        return False
    titles = [title] + ([f"{title}: {record['subtitle']}"] if isinstance(record.get("subtitle"), str) else [])
    return any(
        cited_title.casefold().split() == value.casefold().split()
        or titles_align_with_subtitle_tolerance(cited_title, value)
        or compare_titles_with_latex_cleaning(cited_title, value) >= 0.9
        for value in titles
    )


def agreed_reference_fields(
    cited: Dict[str, Any], record: Optional[Dict[str, Any]], findings: Iterable[Dict[str, Any]],
) -> List[str]:
    """Name the cited fields that the matched record really confirms.

    A field the record lacks, or whose comparison stayed open, is left out: the
    verified card states this list as fact.
    """
    record = record or {}
    if (record.get("web_metadata") or record.get("pdf_metadata")
            or record.get("_verification_basis") in _COPIED_EVIDENCE_BASES):
        return []
    # OpenReview fills gaps of its record from the citation.
    source = record.get("openreview_metadata") or record
    disputed = {
        str(item.get("error_type") or item.get("warning_type") or "").lower()
        for item in findings if not item.get("is_info") and not item.get("is_suggestion")
    }
    agreed = []

    def add(field: str, confirmed: Any, *kinds: str) -> None:
        if confirmed and not any(kind.startswith(kinds) for kind in disputed):
            agreed.append(field)

    # A bare link was cited without a title or authors of its own.
    named_work = not cited.get("url_reference")
    add("title", named_work and _titles_agree(cited.get("title"), source), "title")

    difference = (record.get("_author_list_diff") or diff_author_lists(cited, source)).get("status")
    roles = (record.get("_contributor_assessment") or {}).get("status")
    # Several databases can confirm the cited authors against the selected one.
    others_confirm = (record.get("_evidence_reconciliation") or {}).get("decision") == "accept_cited_authors"
    add("authors", named_work and cited.get("authors") and roles != "uncertain" and (
        difference == "confirmed" or (difference == "different" and others_confirm)), "author")

    cited_year = _coerce_year(cited.get("year"))
    assessment = record.get("_publication_year_assessment") or {}
    supported_elsewhere = (assessment.get("classification") in {"verified", "metadata_discrepancy"}
                           and _coerce_year(assessment.get("cited_year")) == cited_year)
    add("year", cited_year and (cited_year in _record_years(source) or supported_elsewhere), "year", "publication_year")

    cited_venue = cited.get("venue") or cited.get("journal") or cited.get("booktitle")
    add("venue", record_confirms_venue(cited_venue, source), "venue", "journal", "host_book")
    return agreed


def project_verification_result(
    reference: Dict[str, Any],
    verified_data: Optional[Dict[str, Any]],
    findings: Optional[List[Dict[str, Any]]],
    verified_url: Optional[str],
    *,
    index: Optional[int] = None,
    enrich_enabled: bool = True,
    include_raw_errors: bool = False,
) -> Dict[str, Any]:
    """Project raw verification data into the canonical WebUI reference row.

    ``reference`` remains the citation extracted from the document; canonical
    metadata belongs in ``verified_*`` fields so it never overwrites the cited
    work.  The returned mapping contains all verification-derived display
    fields and can therefore replace a prior projection wholesale.
    """
    cited = dict(reference or {})
    if isinstance(verified_data, dict):
        verified_data = normalize_contributor_record(verified_data)
    findings = findings or []
    status, sanitized = classify_verification_result(cited, verified_data, findings, verified_url)
    formatted_errors, formatted_warnings, formatted_infos, formatted_suggestions = _format_findings(sanitized)
    # Before the display enrichment below adds values from other lookups.
    agreed_fields = agreed_reference_fields(cited, verified_data, sanitized)

    url_references_paper = any(
        "url references paper" in (entry.get("error_details") or "").lower()
        for entry in findings
    )
    verified_via_webpage = (
        status == "verified" and url_references_paper
    ) or bool((verified_data or {}).get("web_metadata"))
    access_prevented_verification = not verified_data and any(
        entry.get('requires_authentication') for entry in sanitized
    )
    authoritative_urls = build_authoritative_urls(
        cited, verified_data, None if access_prevented_verification else verified_url, status=status,
        verified_via_webpage=verified_via_webpage,
    )
    verified = verified_data if isinstance(verified_data, dict) else {}
    is_preprint_evidence = verified.get("_verification_basis") == "arxiv_preprint_fallback"
    enrichment = _build_enrichment(cited, verified_data, enabled=enrich_enabled and not is_preprint_evidence)

    display_authors = None
    try:
        from refchecker.utils.text_utils import recover_full_authors_from_enrichment
        display_authors = recover_full_authors_from_enrichment(
            cited.get("authors"), enrichment.get("authors"),
        )
    except Exception as exc:
        logger.debug("author recovery failed: %s", exc)

    external_ids = {} if is_preprint_evidence else verified.get("externalIds") or {}
    cited_doi = extract_cited_doi(cited) or cited.get("doi") or (
        "" if is_preprint_evidence else cited.get("verified_doi") or ""
    )
    identity_data = {} if is_preprint_evidence else verified
    cited_arxiv = cited.get("arxiv_id") or cited.get("verified_arxiv_id") or ""
    cited_pmid = cited.get("pmid") or cited.get("verified_pmid") or ""
    doi = str(cited_doi).strip().lower() or normalize_doi(str(external_ids.get("DOI") or identity_data.get("doi") or ""))
    arxiv_id = str(cited_arxiv).strip().lower() or str(external_ids.get("ArXiv") or identity_data.get("arxiv_id") or "").strip().lower()
    pmid = str(cited_pmid).strip() or str(external_ids.get("PubMed") or identity_data.get("pmid") or "").strip()

    result: Dict[str, Any] = {
        **project_cited_evidence(cited),
        "verification_cache_key": build_verification_cache_key(cited),
        "index": cited.get("index") if index is None else index,
        "title": cited.get("title") or cited.get("cited_url") or cited.get("url") or "Unknown Title",
        "authors": display_authors or cited.get("authors", []),
        "year": cited.get("year") or None,
        "venue": cited.get("venue"),
        "cited_url": cited.get("cited_url") or cited.get("url"),
        "doi": doi or None,
        "arxiv_id": arxiv_id or None,
        "pmid": pmid or None,
        "status": status,
        "agreed_fields": agreed_fields,
        "errors": formatted_errors,
        "warnings": formatted_warnings,
        "infos": formatted_infos,
        "suggestions": formatted_suggestions,
        "verified_url": verified_url,
        "authoritative_urls": authoritative_urls,
        "matched_database": verified.get("_matched_database") or (
            "Web page" if verified_via_webpage else None
        ),
        "evidence_reconciliation": verified.get("_evidence_reconciliation"),
        "candidate_identity_assessment": verified.get("_candidate_identity_assessment"),
        "source_confirmation_assessments": verified.get("_source_confirmation_assessments"),
        "contributors": verified.get("contributors") or [],
        "contributor_assessment": verified.get("_contributor_assessment"),
        "author_list_diff": verified.get("_author_list_diff"),
        "verification_basis": verified.get("_verification_basis"),
        "locator_recovery": verified.get('_locator_recovery') or next((
            finding['locator_recovery'] for finding in findings if finding.get('locator_recovery')
        ), None),
        "publication_field_assessment": verified.get('_publication_field_assessment'),
        "host_book_assessment": verified.get('_host_book_assessment'),
        "citation_components": verified.get('_citation_components'),
        "citation_structure": verified.get('_citation_structure') or [
            finding for finding in findings if finding.get('metadata_classification') == 'citation_structure'
        ],
        "supporting_evidence": (
            {
                "source": verified.get("supporting_evidence_source"),
                "url": verified.get("supporting_evidence_url"),
                "title": verified.get("supporting_evidence_title"),
                "id": verified.get("supporting_evidence_id"),
            }
            if verified.get("_verification_basis") == "econbiz_fulltext_evidence"
            else None
        ),
        "verified_via_website": verified_via_webpage,
        "enrichment": enrichment,
        "publication_year_assessment": verified.get("_publication_year_assessment"),
        "book_edition_assessment": verified.get("_book_edition_assessment"),
        "corrected_reference": None,
        "citation_contexts": cited.get("citation_contexts") or [],
        "citation_context": cited.get("citation_context"),
        "citation_count": cited.get("citation_count") or 0,
    }
    if is_preprint_evidence:
        result["supporting_evidence"] = {
            "source": verified.get("_matched_database") or "ArXiv",
            "url": verified_url,
            "title": verified.get("title"),
            "id": (verified.get("externalIds") or {}).get("ArXiv"),
        }

    verified_doi = verified_work_doi(identity_data)
    if verified_doi:
        result["verified_doi"] = verified_doi
    for source_key, destination_key in (
        ("title", "verified_title"), ("authors", "verified_authors"),
        ("year", "verified_year"), ("venue", "verified_venue"),
        ("arxiv_id", "verified_arxiv_id"),
    ):
        if identity_data.get(source_key):
            result[destination_key] = identity_data[source_key]

    from refchecker.utils.venue_utils import crossref_container_titles
    venue_candidates = crossref_container_titles(verified, include_short=True)
    if len(venue_candidates) > 1:
        result["verified_venue_candidates"] = venue_candidates

    candidate = None if is_preprint_evidence else derive_corrected_reference(cited, findings, verified)
    if candidate:
        result["corrected_reference"] = candidate

    result = suppress_redundant_arxiv_suggestions(result, result)
    # Keep the shared findings available when the display already includes a suggested URL.
    if include_raw_errors:
        result["_raw_errors"] = findings
    return result


# These must be removed before merging a fresh projection into a persisted row.
VERIFICATION_DERIVED_FIELDS = frozenset({
    "status", "agreed_fields", "errors", "warnings", "infos", "suggestions", "verified_url",
    "authoritative_urls", "matched_database", "matched_db", "evidence_reconciliation",
    "contributors", "contributor_assessment", "author_list_diff",
    "verification_cache_key", "candidate_identity_assessment", "source_confirmation_assessments",
    "host_book_assessment", "citation_components", "citation_structure",
    "verification_basis",
    "supporting_evidence", "verified_via_website", "enrichment",
    "publication_year_assessment", "book_edition_assessment", "corrected_reference",
    "_raw_errors", "from_cache", "from_fuzzy_cache",
    "verification_evidence", "fuzzy_match_score", "verified_title", "verified_authors", "verified_year",
    "verified_venue", "verified_venue_candidates", "verified_doi", "verified_arxiv_id", "verified_pmid",
    # The user's verdict judges one particular result (backend/user_verdict.py).
    "user_verdict",
})


def merge_fresh_verification(
    stored_reference: Dict[str, Any], projection: Dict[str, Any],
) -> Dict[str, Any]:
    """Replace all derived state while retaining stable citation/user fields."""
    merged = {
        key: value for key, value in dict(stored_reference or {}).items()
        if key not in VERIFICATION_DERIVED_FIELDS
    }
    merged.update(projection)
    # A stable database id/index belongs to the history record, not the result.
    for key in ("id", "index"):
        if key in stored_reference:
            merged[key] = stored_reference[key]
    return merged


def mark_reference_unverified(reference: Dict[str, Any]) -> Dict[str, Any]:
    """Return a citation to Unverified without starting a database search."""
    projection = project_verification_result(
        citation_verification_input(reference), None,
        [{"error_type": "unverified", "error_details": "Marked Unverified without a database search."}],
        None, index=reference.get("index"), enrich_enabled=False,
    )
    updated = merge_fresh_verification(reference, projection)
    updated.pop("review_list", None)
    updated["review_revision"] = str(uuid4())
    return updated
