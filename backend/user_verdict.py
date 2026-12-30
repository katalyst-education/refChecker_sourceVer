"""The user's own verdict after "Keep original".

When the user keeps a flagged reference as cited, they also decide whether it
counts as verified or unverified. The checker's finding then moves from the
active fields into ``user_verdict.original`` — the same audit idea as
``dismissed_warnings`` — so every consumer that reads the active fields
(status precedence, history counters, legend filters, "Re-check open
references", exports) agrees without special cases, while Undo restores the
checker's finding exactly (a memento of the replaced fields).

A fresh verification supersedes the verdict: ``user_verdict`` is listed in
``VERIFICATION_DERIVED_FIELDS`` because it judges one particular result.
"""

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Dict, Optional

USER_VERDICTS = ("verified", "unverified")

# Active fields carrying the checker's finding for one reference.
FINDING_FIELDS = ("status", "errors", "warnings", "suggestions", "corrected_reference")

_LABELS = {"verified": "Verified by you", "unverified": "Marked unverified by you"}


def _snapshot(reference: Dict[str, Any]) -> Dict[str, Any]:
    previous = reference.get("user_verdict")
    if isinstance(previous, dict) and isinstance(previous.get("original"), dict):
        # Changing the verdict must not turn the user's own result into the
        # "checker finding" that Undo would restore.
        return deepcopy(previous["original"])
    return {field: deepcopy(reference[field]) for field in FINDING_FIELDS if field in reference}


def apply_user_verdict(reference: Dict[str, Any], verdict: str, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return a copy of *reference* carrying the user's verdict."""
    if verdict not in USER_VERDICTS:
        raise ValueError("Unsupported verdict: %r" % (verdict,))
    original = _snapshot(reference)
    updated = {key: value for key, value in reference.items() if key not in FINDING_FIELDS}
    updated.update(status=verdict, errors=[], warnings=[], suggestions=[])
    if "corrected_reference" in original:
        updated["corrected_reference"] = None
    updated["user_verdict"] = {
        "status": verdict,
        "decided_at": (now or datetime.now(timezone.utc)).isoformat(),
        "original": original,
    }
    return updated


def revert_user_verdict(reference: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of *reference* with the checker's finding restored."""
    verdict = reference.get("user_verdict")
    if not isinstance(verdict, dict) or not isinstance(verdict.get("original"), dict):
        raise LookupError("This reference carries no user decision.")
    restored = {
        key: value for key, value in reference.items()
        if key != "user_verdict" and key not in FINDING_FIELDS
    }
    restored.update(deepcopy(verdict["original"]))
    return restored


def user_verdict_label(reference: Dict[str, Any]) -> Optional[str]:
    """Human-readable decision, or None for rows the user did not judge."""
    verdict = reference.get("user_verdict") if isinstance(reference, dict) else None
    if not isinstance(verdict, dict):
        return None
    return _LABELS.get(verdict.get("status"))


def user_verdict_original_status(reference: Dict[str, Any]) -> Optional[str]:
    verdict = reference.get("user_verdict") if isinstance(reference, dict) else None
    original = verdict.get("original") if isinstance(verdict, dict) else None
    return (original or {}).get("status") if isinstance(original, dict) else None
