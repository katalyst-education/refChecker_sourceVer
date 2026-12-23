"""Retraction signal for cited references, from OpenAlex's real `is_retracted`.

Honesty rules (no fabricated retractions):
  * A reference is flagged "retracted" ONLY when OpenAlex reports
    is_retracted == true for its DOI.
  * No DOI            -> "no_doi"  (cannot be checked).
  * DOI not in OpenAlex -> "unknown" (absence of evidence, never "clean").
  * DOI present, not retracted -> "clean".

The HTTP fetch is injectable for tests. OPENALEX_API_KEY is optional.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, List, Optional

from refchecker.utils.doi_utils import extract_cited_doi
from refchecker.utils import provider_http

_OPENALEX = "https://api.openalex.org/works"
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+", re.IGNORECASE)


def normalize_doi(raw: Any) -> Optional[str]:
    if not raw:
        return None
    s = str(raw).strip().lower()
    for pre in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if s.startswith(pre):
            s = s[len(pre):]
    m = _DOI_RE.search(s)
    if not m:
        return None
    return m.group(0).rstrip(".,;)")


def _default_fetch(dois: List[str]) -> Dict[str, Dict[str, Any]]:
    """Batch-query OpenAlex for is_retracted. Returns {doi: {is_retracted, title}}."""
    out: Dict[str, Dict[str, Any]] = {}
    # A '|' in a DOI would corrupt the OR-filter; such a value is not a valid
    # DOI anyway (normalize_doi would not have produced one), so drop defensively.
    dois = [d for d in dois if "|" not in d]
    api_key = os.environ.get("OPENALEX_API_KEY")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    for i in range(0, len(dois), 40):
        chunk = dois[i:i + 40]
        params = {
            "filter": "doi:" + "|".join(chunk),
            "select": "doi,is_retracted,display_name",
            "per_page": 50,
        }
        try:
            r = provider_http.get(_OPENALEX, params=params, headers=headers, timeout=20.0)
            if r.status_code != 200:
                continue
            for w in (r.json().get("results") or []):
                d = normalize_doi(w.get("doi"))
                if d and isinstance(w.get("is_retracted"), bool):
                    out[d] = {"is_retracted": w["is_retracted"],
                              "title": w.get("display_name")}
        except provider_http.RateLimited:
            break  # the remaining DOIs would be refused as well
        except Exception:
            continue
    return out


def verified_work_doi(verified_data):
    """Extract the DOI of a work matched by verification."""
    data = verified_data or {}
    if data.get("_verification_basis") == "arxiv_preprint_fallback":
        return None
    return normalize_doi(data.get("doi")) or normalize_doi((data.get("externalIds") or {}).get("DOI"))


def retraction_doi(reference):
    return normalize_doi(reference.get("verified_doi")) or normalize_doi(
        reference.get("doi") or extract_cited_doi(reference)
    )


def retraction_reference(reference, verified_data, index):
    """Retain the cited identity and any DOI recovered during core verification."""
    return {
        "index": reference.get("entry_number") or reference.get("ref_num") or reference.get("index") or index,
        "title": reference.get("title"),
        "doi": reference.get("doi") or extract_cited_doi(reference),
        "verified_doi": verified_work_doi(verified_data),
    }


def retraction_dois(references):
    dois = (retraction_doi(ref) for ref in references if isinstance(ref, dict))
    return list(dict.fromkeys(doi for doi in dois if doi))


def lookup_retractions(dois, fetch=None):
    """Record every attempted DOI, including those OpenAlex could not resolve."""
    found = (fetch or _default_fetch)(dois) if dois else {}
    return {doi: found.get(doi) or {} for doi in dois}


def retraction_report(references, lookup):
    """Project saved DOI results onto the current bibliography."""
    refs = references if isinstance(references, list) else []
    items: List[Dict[str, Any]] = []
    for idx, ref in enumerate(refs):
        if not isinstance(ref, dict):
            continue
        doi = retraction_doi(ref)
        items.append({
            "index": ref.get("entry_number") or ref.get("ref_num") or ref.get("index") or (idx + 1),
            "title": ref.get("title") or "",
            "doi": doi,
            "status": "no_doi",
        })
    dois = list(dict.fromkeys(it["doi"] for it in items if it["doi"]))
    counts = dict.fromkeys(("retracted", "clean", "unknown", "pending", "no_doi"), 0)
    for it in items:
        d = it["doi"]
        if d:
            if d not in lookup:
                it["status"] = "pending"
            else:
                work = lookup[d]
                retracted = work.get("is_retracted")
                if retracted is True:
                    it["status"] = "retracted"
                elif retracted is False:
                    it["status"] = "clean"
                else:
                    it["status"] = "unknown"
                if retracted is True and work.get("title"):
                    it["openalex_title"] = work["title"]
        counts[it["status"]] += 1
    return {
        "checked": len(items),
        "with_doi": len(dois),
        **counts,
        "results": items,
        "source": "openalex",
    }


def check_retractions(references: Any,
                      fetch: Optional[Callable[[List[str]], Dict[str, Dict[str, Any]]]] = None) -> Dict[str, Any]:
    refs = references if isinstance(references, list) else []
    return retraction_report(refs, lookup_retractions(retraction_dois(refs), fetch))


def retraction_summary(report):
    """Format the result for terminal output."""
    return (
        f"Retractions: {report['retracted']} flagged, {report['clean']} clear, "
        f"{report['unknown']} unknown, {report['no_doi']} without DOI (OpenAlex)"
    )
