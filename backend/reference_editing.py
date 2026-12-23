"""Validation, provenance, and undo helpers for user-edited citations."""

from datetime import datetime, timezone
from copy import deepcopy
import json
from typing import Any, Dict, Optional

from refchecker.utils.correction_patch import CORRECTION_FIELDS, CORRECTION_FIELD_ALIASES, apply_correction_patch


EDITABLE_REFERENCE_FIELDS = (*CORRECTION_FIELDS, "cited_url", "chapter")
UNCHECKED_REFERENCE_STATUSES = frozenset({"pending", "checking", "in_progress", "queued", "processing", "started", "unchecked"})
_FIELD_ALIASES = {alias: field for field, aliases in CORRECTION_FIELD_ALIASES.items() for alias in aliases}


def apply_reference_overrides(reference, overrides, *, replace_components=False):
    """Apply chosen citation fields and synchronize their existing aliases."""
    selected = {field: deepcopy(overrides[field]) for field in EDITABLE_REFERENCE_FIELDS if field in overrides}
    patch = {field: value for field, value in selected.items() if field in CORRECTION_FIELDS}
    if 'cited_url' in selected and 'url' not in selected:
        patch['url'] = selected['cited_url']
    updated = apply_correction_patch(reference, patch, allow_empty=True, replace_components=replace_components)
    if 'cited_url' in selected:
        updated['cited_url'] = selected['cited_url']
    if 'chapter' in selected:
        chapter = selected['chapter']
        updated['chapter'] = deepcopy(chapter)
        if isinstance(chapter, dict):
            identity = {field: chapter[field] for field in ('title', 'authors', 'year', 'doi', 'pages')
                        if field in chapter and field not in selected}
            updated = apply_correction_patch(updated, identity, allow_empty=True)
    reference.clear()
    reference.update(updated)


def _resolve_edited_source_review(reference, overrides):
    provenance = reference.get('extraction_provenance')
    review = provenance.get('review') if isinstance(provenance, dict) else None
    if not isinstance(review, dict):
        return []
    resolved = {field for field, value in overrides.items()
                if field not in {'host_book', 'chapter'} or not isinstance(value, dict)}
    resolved.update(_FIELD_ALIASES.get(field, field) for field in list(resolved))
    resolved.update('chapter.' + field for field in ('title', 'authors', 'pages', 'doi', 'year') if field in overrides)
    for component in ('host_book', 'chapter'):
        value = overrides.get(component)
        if not isinstance(value, dict):
            continue
        resolved.update(component + '.' + field for field in value)
        resolved.update(value if component == 'chapter' else
                        ('venue' if field == 'title' else field for field in value))
    for field in ('edition', 'publisher', 'series', 'isbn', 'volume'):
        if field in overrides:
            resolved.add('host_book.' + field)
    removed = [field for field in review if field != 'source' and (
        field in resolved or _FIELD_ALIASES.get(field, field) in resolved
    )]
    for field in removed:
        review.pop(field)
    return removed


def reference_metadata_snapshot(reference: Dict[str, Any]) -> Dict[str, Any]:
    """Return a JSON-safe snapshot of all user-editable cited fields."""
    return {
        field: json.loads(json.dumps(reference.get(field), default=str))
        for field in EDITABLE_REFERENCE_FIELDS
    }


def normalize_manual_reference_overrides(overrides: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize metadata entered in the reference editor."""
    normalized: Dict[str, Any] = {}
    for field in EDITABLE_REFERENCE_FIELDS:
        if field not in overrides:
            continue
        value = overrides[field]
        if field in {"host_book", "chapter"}:
            if value is None:
                normalized[field] = None
                continue
            if not isinstance(value, dict):
                raise ValueError(f"{field.replace('_', ' ').capitalize()} must be supplied as structured metadata.")
            normalized[field] = json.loads(json.dumps(value))
        elif field == "authors":
            if value is None:
                normalized[field] = []
                continue
            if not isinstance(value, list):
                raise ValueError("Authors must be supplied as a list of names.")
            authors = []
            for author in value:
                if isinstance(author, dict):
                    author = author.get("name") or " ".join(
                        str(author.get(key) or "").strip()
                        for key in ("givenName", "familyName")
                    )
                name = " ".join(str(author or "").split()).strip()
                if name:
                    authors.append(name)
            normalized[field] = authors
        elif field == "year":
            if value in (None, ""):
                normalized[field] = None
                continue
            try:
                year = int(str(value).strip())
            except (TypeError, ValueError) as exc:
                raise ValueError("Year must be a whole number.") from exc
            if year < 1 or year > 9999:
                raise ValueError("Year must be between 1 and 9999.")
            normalized[field] = year
        else:
            # Shared checkers treat cited text fields as strings and several
            # call ``.strip()`` directly. Empty editor inputs therefore remain
            # empty strings rather than becoming None.
            normalized[field] = " ".join(str(value or "").split()).strip()
    return normalized


def clear_previous_reference_verification(reference: Dict[str, Any]) -> None:
    """Drop state derived from metadata that is about to be replaced."""
    for field in (
        "corrected_reference", "dismissed_corrected_reference",
        "verified_title", "verified_authors", "verified_year", "verified_venue", "verified_venue_candidates",
        "verified_doi", "verified_arxiv_id", "verified_url", "authoritative_urls",
        "matched_db", "matched_database", "enrichment", "errors", "warnings",
        "infos", "suggestions", "agreed_fields",
        "publication_year_assessment", "book_edition_assessment", "match_decision", "user_verdict",
        "host_book_assessment", "citation_components", "citation_structure", "verification_cache_key",
    ):
        reference.pop(field, None)


def apply_manual_reference_edit(
    reference: Dict[str, Any],
    overrides: Dict[str, Any],
    *,
    edited_by: Optional[int] = None,
    original_library_key: Optional[str] = None,
) -> None:
    """Apply a manual edit while retaining the first extracted field values."""
    existing = reference.get("manual_edit")
    status = reference.get("status")
    original_was_unchecked = isinstance(status, str) and status in UNCHECKED_REFERENCE_STATUSES
    if isinstance(existing, dict):
        # A later edit must not replace the first verified identity with the edit's own key.
        original_library_key = existing.get("original_library_key")
        original_was_unchecked = bool(existing.get("original_was_unchecked"))
    original = (
        existing.get("original")
        if isinstance(existing, dict) and isinstance(existing.get("original"), dict)
        else reference_metadata_snapshot(reference)
    )
    original_review = deepcopy(existing.get('original_source_review')) if isinstance(existing, dict) and 'original_source_review' in existing else deepcopy(
        (reference.get('extraction_provenance') or {}).get('review') or {}
    )
    resolved_fields = set(existing.get('resolved_source_fields') or []) if isinstance(existing, dict) else set()
    normalized = normalize_manual_reference_overrides(overrides)
    if not normalized:
        raise ValueError("No editable reference fields were supplied.")
    apply_reference_overrides(reference, normalized)
    resolved_fields.update(_resolve_edited_source_review(reference, normalized))
    clear_previous_reference_verification(reference)
    edited_fields = [
        field for field in EDITABLE_REFERENCE_FIELDS
        if reference.get(field) != original.get(field)
    ]
    if edited_fields or resolved_fields:
        reference["manual_edit"] = {
            "original": original,
            "edited_fields": edited_fields,
            "edited_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "edited_by": edited_by,
            "original_source_review": original_review,
            "resolved_source_fields": sorted(resolved_fields),
        }
        if original_was_unchecked:
            reference["manual_edit"]["original_was_unchecked"] = True
        elif original_library_key:
            reference["manual_edit"]["original_library_key"] = original_library_key
    else:
        # Manually changing every field back to the extracted values is
        # equivalent to Undo and should not leave a misleading edit badge.
        reference.pop("manual_edit", None)


def restore_extracted_reference_metadata(reference: Dict[str, Any]) -> None:
    """Restore the persistent pre-edit snapshot for a manually edited row."""
    manual_edit = reference.get("manual_edit")
    original = manual_edit.get("original") if isinstance(manual_edit, dict) else None
    if not isinstance(original, dict):
        raise ValueError("This reference has no saved extracted metadata to restore.")
    overrides = {field: deepcopy(original.get(field)) if field in ("authors", "year", "host_book", "chapter")
                 else str(original.get(field) or "") for field in EDITABLE_REFERENCE_FIELDS}
    apply_reference_overrides(reference, overrides, replace_components=True)
    if 'original_source_review' in manual_edit:
        provenance = reference.setdefault('extraction_provenance', {})
        provenance['review'] = deepcopy(manual_edit['original_source_review'])
    reference.pop("manual_edit", None)
    clear_previous_reference_verification(reference)
