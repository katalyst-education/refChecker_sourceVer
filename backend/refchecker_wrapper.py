"""
Wrapper around refchecker library with progress callbacks for real-time updates
"""
import sys
import os
import re
import io
import asyncio
import logging
import math
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import List, Dict, Any, Optional, Callable
from pathlib import Path
from types import SimpleNamespace

# Debug file logging
DEBUG_LOG_FILE = Path(tempfile.gettempdir()) / "refchecker_debug.log"
def debug_log(msg: str):
    from datetime import datetime
    with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now().strftime('%H:%M:%S.%f')[:12]} {msg}\n")

# Add src to path to import refchecker when running from source
# This is only needed when not installed as a package
_src_path = str(Path(__file__).parent.parent / "src")
if _src_path not in sys.path and os.path.exists(_src_path):
    sys.path.insert(0, _src_path)

from backend.check_failures import SourceUnavailableError, UnreadableFileError, without_key
from backend.concurrency import create_limiter, get_default_max_concurrent
from backend.auth import is_multiuser_mode
from backend.database import ensure_reference_uids, get_data_dir
from backend.docx_text import extract_docx_citation_text
from backend.markup_text import MARKUP_SUFFIXES, extract_html_text, has_raised_text
from backend.scan_database_progress import ScanDatabaseProgress, record_scan_database_progress
from backend.pasted_text_title import PASTED_TEXT_TITLE, derive_pasted_text_title

from refchecker.utils.text_utils import extract_latex_references
from refchecker.utils.url_utils import extract_arxiv_id_from_url
from refchecker.utils.bibtex_parser import parse_bibtex_entries
from backend.reference_result import (
    agreed_reference_fields,
    project_cited_evidence,
    project_verification_result,
    safe_correction_candidate,
)
from refchecker.utils.book_editions import is_book_citation
from refchecker.utils.doi_utils import doi_request_path
from refchecker.utils.reference_fixups import fixup_reference_fields
from refchecker.utils.extraction_quality import ground_pdf_references
from refchecker.utils.publication_fields import STRUCTURED_CITATION_BASIS, journal_citation_locator
from refchecker.utils.reference_metadata import attach_bibliography_sources, cited_metadata_changed
from refchecker.utils.reference_metadata import normalize_reference_fields as _normalize_reference_fields
from refchecker.utils.web_citations import mark_url_reference
from refchecker.utils.verification_cache import cached_verification_matches
from refchecker.services.pdf_processor import PDFProcessor
from refchecker.llm.base import create_llm_provider, ReferenceExtractor
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.checkers.webpage_checker import WebPageChecker
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.core.inline_citation_checker import audit_citation_numbering, audit_converted_document_citations
from refchecker.llm.base import error_kind, incomplete_extraction
from refchecker.core.issue_policy import count_raw_errors
from backend.reference_status import effective_reference_status, is_source_unavailable
from refchecker.utils.arxiv_utils import download_arxiv_paper_pdf, get_arxiv_paper_by_id, get_bibtex_content
from refchecker.utils import provider_http
from refchecker.utils.cache_utils import (
    cache_bibliography,
    cached_bibliography,
    get_cached_artifact_path,
    llm_cache_identity_from_extractor,
    openreview_pdf_address,
)
from refchecker.utils.grobid import extract_pdf_references_with_grobid_fallback
import arxiv

logger = logging.getLogger(__name__)



def _audit_docx_citations(source: Path, references: list) -> dict:
    # Re-read Word run formatting only for the fresh audit. Keep the converted
    # plain text unchanged for reference extraction, summary and citation contexts.
    try:
        text, styles_may_superscript = extract_docx_citation_text(source)
    except Exception as exc:  # An unreadable or oversized original must not abort reference checking.
        logger.debug("Could not read DOCX run formatting: %s", exc)
        return audit_converted_document_citations("", references)
    return audit_converted_document_citations(text, references, styles_may_superscript=styles_may_superscript)


def _converted_original(paper_source: str) -> Optional[Path]:
    """The ODT, RTF, Markdown or HTML file that a text was converted from, or that a check names itself."""
    path = Path(paper_source)
    if path.suffix.lower() == ".txt":
        path = path.with_suffix("")
    return path if path.suffix.lower() in MARKUP_SUFFIXES and path.is_file() else None


def _audit_converted_citations(source: Path, text: str, references: list) -> dict:
    # The plain text shows raised digits like all others, so a citation can be missing in it.
    try:
        raised = has_raised_text(source)
    except Exception as exc:  # An unreadable original must not abort reference checking.
        logger.debug("Could not read the formatting of %s: %s", source.suffix, exc)
        raised = True
    if source.suffix.lower() in (".md", ".markdown"):  # "## References" and "**References**" are headings.
        text = re.sub(r"(?m)^(?:#{1,6}[ \t]+(.+?)[ \t]*#*|\*\*([^*\n]+)\*\*)[ \t]*$",
                      lambda match: (match[1] or match[2]).strip("*_ "), text)
    return audit_converted_document_citations(text, references, styles_may_superscript=raised)


def download_pdf(url: str, dest_path: str) -> None:
    """Download a PDF with browser-like headers (avoids 403 from OpenReview etc.)."""
    import tempfile, os
    from refchecker.utils.url_utils import download_pdf_bytes
    data = download_pdf_bytes(url)
    # Write to a temp file first, then atomically rename to avoid race conditions
    # where another thread sees the partially-written file.
    dir_name = os.path.dirname(dest_path)
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix='.pdf.tmp')
    try:
        os.write(fd, data)
        os.close(fd)
        os.replace(tmp_path, dest_path)
    except Exception:
        os.close(fd)
        os.unlink(tmp_path)
        raise


def _make_cli_checker(llm_provider, extraction_mode='cascade'):
    """Create a lightweight ArxivReferenceChecker instance for parsing only.

    We bypass __init__ to avoid heavy setup and set just the fields needed for
    bibliography finding and reference parsing so that logic/order matches CLI.
    """
    cli_checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    cli_checker.llm_extractor = ReferenceExtractor(llm_provider) if llm_provider else None
    cli_checker.llm_enabled = bool(llm_provider)
    cli_checker.debug_mode = False
    cli_checker.used_regex_extraction = False
    cli_checker.used_unreliable_extraction = False
    cli_checker.fatal_error = False
    cli_checker.fatal_error_message = None
    from refchecker.utils.extraction_policy import normalize_extraction_mode
    cli_checker.extraction_mode = normalize_extraction_mode(extraction_mode)
    cli_checker.last_reference_parser_method = None
    cli_checker.last_bibliography_extraction_method = None
    return cli_checker


# Shared per-reference cap for stored citation contexts. Every context source
# (numeric, author-year, title-mention and LLM fallback) and the LLM prompt use
# it, so citation_count (= len(citation_contexts)) is bounded by this value.
# Checks stored before the cap was raised keep their up-to-3 contexts as-is.
MAX_CITATION_CONTEXTS = 12

# All-forms numeric citation marker (brackets / parens / superscripts). Used by
# the author-year detection pass to decide whether a paper's parenthetical
# numerics are equation numbers vs citations. (The per-paper STYLE-AWARE regex
# used for the actual context scan is built locally in _attach_citation_contexts
# from _detect_citation_style.)
_NUMERIC_MARKER_RE = re.compile(
    r"\[\s*\d{1,3}(?:\s*[\-–,;]\s*\d{1,3})*\s*\]"
    r"|\(\s*\d{1,3}(?:\s*[\-–,;]\s*\d{1,3})*\s*\)"
    r"|[⁰-⁹¹²³]+(?:[·,‐-—][⁰-⁹¹²³]+)*"
)

# Common abbreviations whose trailing "." is NOT a sentence terminator —
# kept lowercase for case-insensitive comparison against the last token
# in a candidate split.
_ABBREVIATIONS = frozenset({
    "e.g.", "i.e.", "et al.", "fig.", "eq.", "tab.", "sec.", "app.",
    "ref.", "cf.", "vs.", "no.", "st.", "mr.", "dr.", "mrs.", "ms.",
    "jr.", "sr.", "inc.", "co.", "ltd.", "prof.", "univ.", "dept.",
})


def _sentence_tokenize(text):
    """Sentence-split with abbreviation guards. Python's stdlib `re` only
    supports fixed-width lookbehind, so we split aggressively on
    `[.!?] [A-Z(]` then merge any neighbouring pair whose left half ends
    with one of the known abbreviations (or a single-capital initial like
    'U.'). Good enough for grouping a citation marker with its
    surrounding clause; avoids pulling in a regex backport just for this.

    Multi-word abbreviations like "et al." are matched against the
    trailing two tokens, not just the last one — otherwise
    "Vaswani et al. (2017)" splits at the period (because the
    open-paren in the lookahead triggers a sentence break) and
    "al." alone isn't in the abbreviation list.
    """
    import re
    raw = re.split(r"(?<=[.!?])\s+(?=[A-Z\(])", text)
    if len(raw) <= 1:
        return raw
    merged = [raw[0]]
    for piece in raw[1:]:
        prev = merged[-1]
        # Find the last whitespace-separated token in prev — that's the
        # candidate "word." that triggered the split.
        last_token = prev.rsplit(" ", 1)[-1] if " " in prev else prev
        lt_lower = last_token.lower()
        # Multi-word abbreviation check: also peek at the last two tokens
        # joined so phrases like "et al." (whose last single token is
        # "al.") get caught.
        tail_two = " ".join(prev.rsplit(" ", 2)[-2:]).lower() if " " in prev else ""
        is_abbrev = lt_lower in _ABBREVIATIONS or tail_two in _ABBREVIATIONS
        # Single-capital + period (initials in author names: "J. Smith").
        is_initial = (
            len(last_token) >= 2
            and last_token[-1] == "."
            and last_token[-2].isalpha()
            and last_token[:-1].isupper()
            and len(last_token) <= 3
        )
        if is_abbrev or is_initial:
            merged[-1] = prev + " " + piece
        else:
            merged.append(piece)
    return merged


def _shared_title_similarity(a: str, b: str):
    """Use the same title scorer as live verification on cache hits."""
    try:
        from refchecker.utils.text_utils import calculate_title_similarity
        return calculate_title_similarity((a or "").lower(), (b or "").lower())
    except Exception:
        logger.debug("shared title similarity unavailable", exc_info=True)
        return None


def _title_match_threshold() -> float:
    try:
        from refchecker.config.settings import get_config
        return float(get_config()["text_processing"]["similarity_threshold"])
    except Exception:
        return 0.8


_TITLE_MATCH_THRESHOLD = _title_match_threshold()
_TITLE_MISMATCH_THRESHOLD = _TITLE_MATCH_THRESHOLD * 0.5


def _cached_author_evidence(cached_result):
    """Restore structured author evidence retained by the shared verifier."""
    difference = cached_result.get('author_list_diff') or {}
    authors = cached_result.get('verified_authors')
    if not isinstance(authors, list) or not authors:
        authors = difference.get('actual_authors')
    if not isinstance(authors, list) or not authors:
        return None
    evidence = {'authors': authors}
    if cached_result.get('contributors'):
        evidence['contributors'] = cached_result['contributors']
        if isinstance(cached_result.get('contributor_assessment'), dict):
            evidence['_contributor_assessment'] = cached_result['contributor_assessment']
    if difference.get('actual_complete') is not None:
        evidence['author_list_complete'] = difference['actual_complete']
    elif difference.get('actual_truncated'):
        evidence['author_list_complete'] = False
    return evidence


def _diff_cited_vs_truth(reference, truth):
    """Compare a cited reference against a known-verified truth row.

    v0.7.50: no field comparison is silent anymore. If the cited ref
    is missing a field the cached truth has, that becomes a warning —
    same way a fresh verification would flag "year missing in
    citation". The previous (v0.7.49) version silently skipped any
    comparison where one side was empty, which meant a citation that
    had typed `Smith (n.d.) Title` got the cache's clean status even
    though the year was wrong (missing instead of typo'd).

    Returns (errors, warnings) — lists of dicts in the same shape
    `_format_verification_result` produces. Style-aware filtering on
    the FE still applies, so e.g. a venue acronym vs full-name diff
    that the active citation style accepts will still be suppressed
    at render time.
    """
    import re as _re_dvt
    errors = []
    warnings = []

    # Diacritic/unicode folding so a field that matches the cached truth
    # modulo accents/encoding (e.g. venue "Émergent" vs "Emergent", author
    # "Béngio" vs "Bengio", or "Łukasz" vs "Lukasz") is NOT flagged as a
    # mismatch. Without this, the raw lower()-only comparison below treated
    # those as genuine differences and emitted a spurious venue/author
    # "mismatch" warning on a reference whose fields actually agree — which is
    # the false-positive that surfaced as the confusing "Unknown mismatch"
    # badge. REAL DATA ONLY: this only suppresses warnings when the values are
    # genuinely the same string after accent/case/whitespace folding; true
    # differences still warn.
    #
    # NOTE: normalize_diacritics uses GERMAN-style transliteration (ü -> "ue",
    # ö -> "oe", ß -> "ss"), so it does NOT collapse every PDF-split accent
    # back to its base letter. A combining-diaeresis split like "Z̈ugner"
    # folds to "zugner" while precomposed "Zügner" folds to "zuegner" — those
    # still differ and will (correctly, conservatively) warn rather than be
    # silently equated. The win here is the common Latin accent-strip cases
    # above, not exhaustive German↔base reconciliation.
    try:
        from refchecker.utils.text_utils import normalize_diacritics as _fold_diacritics
    except Exception:  # pragma: no cover - util import shouldn't fail
        _fold_diacritics = None

    def _norm(s):
        if s is None:
            return ""
        s = str(s).strip()
        if _fold_diacritics is not None:
            try:
                # normalize_diacritics folds accents but is CASE-PRESERVING
                # (e.g. "NeurIPS" -> "NeurIPS", and German ü -> "ue"), so we
                # MUST lowercase after folding — otherwise a case-only difference
                # ("NeurIPS" vs "neurips") would wrongly trip the mismatch guard,
                # re-introducing the spurious "Unknown mismatch" this fold fixes.
                s = _fold_diacritics(s).lower()
            except Exception:
                s = s.lower()
        else:
            s = s.lower()
        return _re_dvt.sub(r"\s+", " ", s).strip()

    # ── Title ─────────────────────────────────────────────────────────
    # A fuzzy hit landed us here; if the fuzzy 60–80 char prefix match
    # had divergent suffix the cited paper might not actually be the
    # cached paper. Cache replay must use the same title scorer and acceptance
    # threshold as the live checkers so WebUI, CLI, and bulk results agree.
    cited_title = reference.get("title") or ""
    truth_title = truth.get("title") or ""
    # v0.7.68: short-circuit when the cited title differs from the cached
    # truth only by a subtitle ("X: subtitle" vs "X", or vice versa). DOI
    # already says it's the same paper; emitting "Title mismatch" here
    # would be a false positive.
    try:
        from refchecker.utils.text_utils import titles_align_with_subtitle_tolerance
        _subtitle_ok = titles_align_with_subtitle_tolerance(cited_title, truth_title)
    except Exception:
        _subtitle_ok = False
    if cited_title and truth_title and not _subtitle_ok:
        sim = _shared_title_similarity(cited_title, truth_title)
        if sim is not None and sim < _TITLE_MATCH_THRESHOLD:
            if sim < _TITLE_MISMATCH_THRESHOLD:
                errors.append({
                    "error_type": "title",
                    "error_details": (
                        f"Cited title differs sharply from the cached "
                        f"verification of this paper (similarity {sim:.2f}). "
                        f"The cache may have matched a similarly-titled "
                        f"but distinct work."
                    ),
                    "cited_value": cited_title[:200],
                    "actual_value": truth_title[:200],
                })
            else:
                warnings.append({
                    "warning_type": "title",
                    "warning_details": (
                        f"Cited title differs slightly from the cached "
                        f"truth (similarity {sim:.2f})."
                    ),
                    "cited_value": cited_title[:200],
                    "actual_value": truth_title[:200],
                })

    # ── Year ──────────────────────────────────────────────────────────
    try:
        cited_year = int(reference.get("year")) if reference.get("year") else None
    except Exception:
        cited_year = None
    try:
        truth_year = int(truth.get("year")) if truth.get("year") else None
    except Exception:
        truth_year = None
    if cited_year is None and truth_year is not None:
        warnings.append({
            "warning_type": "year",
            "warning_details": f"Year missing from citation; cached verification has {truth_year}",
            "cited_value": "",
            "actual_value": str(truth_year),
        })
    elif cited_year is not None and truth_year is None:
        # Cache is incomplete — surface as a low-stakes warning so the
        # reviewer can decide whether to trust it.
        warnings.append({
            "warning_type": "year_unverified",
            "warning_details": f"Citation year {cited_year} couldn't be cross-checked (cached record has no year)",
            "cited_value": str(cited_year),
            "actual_value": "",
        })
    elif cited_year is not None and truth_year is not None and cited_year != truth_year:
        delta = abs(cited_year - truth_year)
        details = f"Year mismatch: cited {cited_year}, verified {truth_year}"
        if delta > 1:
            errors.append({
                "error_type": "year",
                "error_details": details,
                "cited_value": str(cited_year),
                "actual_value": str(truth_year),
            })
        else:
            warnings.append({
                "warning_type": "year",
                "warning_details": details,
                "cited_value": str(cited_year),
                "actual_value": str(truth_year),
            })

    # ── Authors ───────────────────────────────────────────────────────
    from refchecker.utils.contributors import assess_contributors, contributor_name
    cited_authors = reference.get('authors') or []
    cached_authors = truth.get('authors') or []
    cited_list = cited_authors if isinstance(cited_authors, list) else [cited_authors]
    cited_display = ', '.join(filter(None, (contributor_name(author) for author in cited_list)))
    ambiguous_legacy_authors = isinstance(cached_authors, str) and ',' in cached_authors
    if ambiguous_legacy_authors:
        # Legacy SQL rows flatten list separators and surname commas together.
        # Equal displays preserve the original evidence; changed citations
        # require structured provider names before author identity comparison.
        if cited_display and _norm(cited_display) != _norm(cached_authors):
            warnings.append({
                'warning_type': 'authors',
                'warning_details': 'Cached author boundaries require confirmation from structured source metadata.',
                'metadata_classification': 'author_list_unverified',
                'cited_value': cited_authors,
                'actual_value': cached_authors,
                'correction_supported': False,
            })
    else:
        _, author_findings = assess_contributors(reference, truth, [])
        for finding in author_findings:
            (warnings if finding.get('warning_type') else errors).append(finding)

    # ── Venue ─────────────────────────────────────────────────────────
    from refchecker.utils.venue_abbreviations import container_title_candidate, matches_cited_venue
    cited_venue = reference.get("venue") or ""
    truth_venue = truth.get("venue") or ""
    venue_candidates = truth.get("venue_candidates") or [truth_venue]
    if not cited_venue and truth_venue:
        warnings.append({
            "warning_type": "venue",
            "warning_details": f"Venue missing from citation; cached verification has '{truth_venue}'",
            "cited_value": "",
            "actual_value": truth_venue,
            "ref_venue_correct": truth_venue,
        })
    elif cited_venue and not truth_venue:
        warnings.append({
            "warning_type": "venue_unverified",
            "warning_details": "Citation venue couldn't be cross-checked (cached record has none)",
            "cited_value": cited_venue,
            "actual_value": "",
        })
    # Same strict check as the fresh Crossref venue check (crossref.py,
    # venues_core_match), on top of the diacritics-tolerant equality. The
    # lenient are_venues_substantially_different would hide real mismatches
    # ('Nature' vs 'Nature Communications'). A cited venue that names only a
    # publishing house ('Springer International Publishing, Cham') names no
    # container the cached record could contradict.
    elif (cited_venue and truth_venue and _norm(cited_venue) != _norm(truth_venue)
          and container_title_candidate(cited_venue)
          and not matches_cited_venue(cited_venue, venue_candidates)):
        actual_venue = " / ".join(venue_candidates)
        finding = {
            "warning_type": "venue",
            "warning_details": f"Venue mismatch: cited '{cited_venue}', verified '{actual_venue}'",
            "cited_value": cited_venue,
            "actual_value": actual_venue,
        }
        if len(venue_candidates) == 1:
            finding["ref_venue_correct"] = truth_venue
        else:
            finding["correction_supported"] = False
        warnings.append(finding)

    # ── DOI ───────────────────────────────────────────────────────────
    cited_doi = (reference.get("doi") or "").strip().lower()
    truth_doi = (truth.get("doi") or "").strip().lower()
    if not cited_doi and truth_doi:
        warnings.append({
            "warning_type": "doi",
            "warning_details": f"DOI missing from citation; cached verification has {truth.get('doi')}",
            "cited_value": "",
            "actual_value": truth.get("doi"),
        })
    elif cited_doi and not truth_doi:
        warnings.append({
            "warning_type": "doi_unverified",
            "warning_details": f"Citation DOI {reference.get('doi')} couldn't be cross-checked (cached record has none)",
            "cited_value": reference.get("doi"),
            "actual_value": "",
        })
    elif cited_doi and truth_doi and cited_doi != truth_doi:
        errors.append({
            "error_type": "doi",
            "error_details": f"DOI mismatch: cited '{reference.get('doi')}', verified '{truth.get('doi')}'",
            "cited_value": reference.get("doi"),
            "actual_value": truth.get("doi"),
        })

    # ── arXiv ID ──────────────────────────────────────────────────────
    cited_arxiv = (reference.get("arxiv_id") or "").strip().lower()
    truth_arxiv = (truth.get("arxiv_id") or "").strip().lower()
    if cited_arxiv and truth_arxiv and cited_arxiv != truth_arxiv:
        errors.append({
            "error_type": "arxiv_id",
            "error_details": f"arXiv ID mismatch: cited '{reference.get('arxiv_id')}', verified '{truth.get('arxiv_id')}'",
            "cited_value": reference.get("arxiv_id"),
            "actual_value": truth.get("arxiv_id"),
        })
    elif cited_arxiv and not truth_arxiv and not cited_doi:
        # Only flag missing-truth arXiv when there's no DOI either — a
        # paper rarely has both, so a missing arXiv on the cached side
        # isn't surprising when the cache has the DOI instead.
        warnings.append({
            "warning_type": "arxiv_id_unverified",
            "warning_details": f"Citation arXiv ID {reference.get('arxiv_id')} couldn't be cross-checked",
            "cited_value": reference.get("arxiv_id"),
            "actual_value": "",
        })
    elif not cited_arxiv and truth_arxiv and not cited_doi:
        warnings.append({
            "warning_type": "arxiv_id",
            "warning_details": f"arXiv ID missing from citation; cached verification has {truth.get('arxiv_id')}",
            "cited_value": "",
            "actual_value": truth.get("arxiv_id"),
        })
    return errors, warnings


def _detect_citation_style(text, num_refs=0):
    """Identify the article's DOMINANT inline-citation marker form so the
    context scanner matches ONLY that form.

    Mixing forms is what let table / statistics numbers masquerade as citations:
    a bracket-style paper is full of '(1–2)', '(3–4)', '(50–99)', 'n (%)' in its
    tables and confidence intervals, and the generic '(N)' branch spliced those
    table rows into the citation context. Brackets and superscripts are
    UNAMBIGUOUS citation markers; bare parens are stat-ambiguous, so they are
    only chosen when no bracket/superscript markers exist (true AMA style).

    Returns 'bracket' | 'superscript' | 'paren' | None.
    """
    import re as _re
    cap = num_refs if (num_refs and num_refs > 0) else 999

    def _plausible(markers):
        n = 0
        for mtxt in markers:
            digits = [int(d) for d in _re.findall(r"\d{1,3}", mtxt)]
            if digits and all(1 <= d <= cap for d in digits):
                n += 1
        return n

    brackets = _plausible(_re.findall(r"\[\s*\d{1,3}(?:\s*[\-–,;]\s*\d{1,3})*\s*\]", text))
    supers = len(_re.findall(r"(?<=\w)[⁰-⁹¹²³]+", text))
    parens = _plausible(_re.findall(r"(?<=\s)\(\s*\d{1,3}(?:\s*[\-–,;]\s*\d{1,3})*\s*\)", text))

    # Priority order: prefer the unambiguous forms. Brackets/superscripts win
    # even when parens-noise is higher (tables inflate the parens count).
    if brackets >= 3:
        return "bracket"
    if supers >= 3:
        return "superscript"
    if parens >= 5:          # higher bar — parens are stat-ambiguous
        return "paren"
    if brackets >= 1:
        return "bracket"
    if supers >= 1:
        return "superscript"
    # Parens are the ONLY marker form present (true AMA/Vancouver-parens papers,
    # e.g. citations written as "(1)", "(2)"). Include them even for a single
    # plausible marker — the _plausible() filter already drops years/out-of-range
    # numbers, the author-year pass + suppress_parenthetical_numeric_markers
    # drops equation-number parens in author-year papers, and bracket papers
    # never reach here (so their prose stats like "(3–4)" stay excluded).
    if parens >= 1:
        return "paren"
    return None


_TABLE_NOISE_RE = re.compile(r"(?i)\b(?:table|fig(?:ure)?|appendix|supplementary)\s*\d")


def _is_table_noise(text):
    """True when a candidate context sentence is really a table / figure row,
    not prose — so we don't show table data ('Age, years, median [Q1, Q3] 75
    [69, 82] (50–99) … Female 1,125 (64.9)') as a citation context.
    """
    if not text or len(text) < 40:
        return False
    digits = len(re.findall(r"\d", text))
    # A 'Table N'/'Fig N' caption with many numbers is a table block.
    if _TABLE_NOISE_RE.search(text) and digits > 12:
        return True
    letters = len(re.findall(r"[A-Za-z]", text))
    if letters and digits / float(digits + letters) > 0.32:
        return True
    # Dense run of "n (%)" / "[lo, hi]" statistical cells.
    stat_cells = len(re.findall(r"\d+\s*\(\s*\d", text)) + len(re.findall(r"\[\s*\d+\s*[,–-]", text))
    if stat_cells >= 3:
        return True
    return False


def _extract_clause_containing_marker(sentence, marker):
    """For bracket-style citations, return the CLAUSE that actually contains the
    marker rather than the whole (possibly sentence-tokeniser-merged) string —
    so a context like 'X was done [15]. Table 2 Baseline …' yields just
    'X was done [15]'. Falls back to the full sentence whenever it can't
    confidently isolate a clause (so it never DROPS or over-trims a context).
    """
    if not sentence or not marker:
        return sentence
    idx = sentence.find(marker)
    if idx < 0:
        return sentence
    # Clause start: just after the last sentence terminator before the marker.
    start = 0
    for m in re.finditer(r"(?<=[.!?])\s+", sentence[:idx]):
        start = m.end()
    # Clause end: the first terminator at/after the marker.
    end = len(sentence)
    tail = re.search(r"[.!?](?:\s|$)", sentence[idx + len(marker):])
    if tail:
        end = idx + len(marker) + tail.end()
    clause = sentence[start:end].strip()
    # Conservative guard: keep the full sentence if the clause is suspiciously
    # short or somehow lost the marker.
    if len(clause) < 30 or marker not in clause:
        return sentence
    return clause


NEIGHBOUR_SENTENCES = 2
# Two neighbours over 450 chars each would add >900 chars on one side alone;
# keep only the closer sentence in that case. The higher cap is a last-resort
# guard for unusually long sentences (e.g. extracted text without punctuation).
LONG_NEIGHBOUR_CHARS = 450
NEIGHBOUR_CHARS = 1200


# Citing-sentence caps: marker/LLM contexts and title-mention contexts.
CONTEXT_SENTENCE_CHARS = 420
TITLE_SENTENCE_CHARS = 400
LEGACY_SENTENCE_CHARS = 240

# PDF line-wrap hyphenation: a letter, "-", whitespace, then the rest of the word
# ("estab- lished"). The look-ahead captures that word so the join can be vetoed.
_LINE_BREAK_HYPHEN_RE = re.compile(r"(?<=[^\W\d_])-\s+(?=([^\W\d_]+))")
# Suspended hyphens ("pre- and post-test", "Vor- und Nachteile") are real text.
_SUSPENDED_HYPHEN_WORDS = frozenset({"and", "or", "nor", "to", "versus", "vs", "und", "oder", "bis", "sowie"})


def _join_line_break_hyphen(match):
    word = match.group(1)
    # Same rule as the viewer's matcher (textOccurrence.js LINE_BREAK_HYPHEN):
    # only a lowercase continuation is a wrapped word; "Hilbert- Schmidt" stays.
    if not word[0].islower() or word.lower() in _SUSPENDED_HYPHEN_WORDS:
        return match.group(0)
    return ""


def _normalize_context_text(text):
    """Display/matching form of every context text (sentence, before, after):
    whitespace runs become one space, and PDF line-break hyphenation
    ("estab- lished") is joined. Idempotent."""
    return _LINE_BREAK_HYPHEN_RE.sub(_join_line_break_hyphen, _normalize_ws(text))


def _word_safe_slice(text, start, end):
    """Trim a normalized window inward to whole whitespace-delimited tokens."""
    if start >= end:
        return ""
    if start > 0 and not text[start - 1].isspace() and not text[start].isspace():
        space = text.find(" ", start, end)
        if space == -1:
            return ""
        start = space + 1
    if end < len(text) and not text[end].isspace() and not text[end - 1].isspace():
        end = text.rfind(" ", start, end)
        if end == -1:
            return ""
    return text[start:end].strip()


def _clip_before(text):
    """Preceding-context snippet: keep its END, which leads into the citing
    sentence, and mark a cut with a leading ellipsis (whole words only)."""
    text = _normalize_context_text(text)
    if len(text) <= NEIGHBOUR_CHARS:
        return text
    return "…" + _word_safe_slice(text, len(text) - NEIGHBOUR_CHARS, len(text))


def _clip_after(text):
    """Following-context snippet: keep its START (it follows the citing
    sentence), and mark a cut with a trailing ellipsis (whole words only)."""
    text = _normalize_context_text(text)
    if len(text) <= NEIGHBOUR_CHARS:
        return text
    return _word_safe_slice(text, 0, NEIGHBOUR_CHARS) + "…"


def _clip_sentence(text, limit, marker="", marker_at=None):
    """Cap a citing sentence at ``limit`` characters, ellipses included.

    Cuts fall on word boundaries and are marked with "…". When ``marker``
    occurs in the text, it stays visible: the start is kept if the marker fits
    there, otherwise a window around the marker. ``text`` should already be
    normalized (``_normalize_context_text``); only outer whitespace is trimmed
    here so a caller's marker-preserving form is not changed again."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    at = marker_at if marker_at is not None else (text.find(marker) if marker else -1)
    if at < 0:
        return _word_safe_slice(text, 0, limit - 1) + "…"

    # Keep complete tokens containing the marker, including attached punctuation.
    marker_start = text.rfind(" ", 0, at) + 1
    marker_end = text.find(" ", at + len(marker))
    if marker_end == -1:
        marker_end = len(text)
    if marker_end <= limit - 1:
        return _word_safe_slice(text, 0, limit - 1) + "…"
    marker_width = marker_end - marker_start
    budget = limit - 2
    if marker_width > budget:
        if marker_end == len(text) and marker_width == limit - 1:
            return "…" + text[marker_start:marker_end]
        # A marker that cannot fit is left out entirely, not cut mid-marker.
        return _word_safe_slice(text, 0, min(marker_start, limit - 1)) + "…"
    end = min(len(text), marker_end + min(80, budget - marker_width))
    start = end - (limit - 1 if end == len(text) else budget)
    piece = _word_safe_slice(text, start, end)
    return ("…" if start > 0 else "") + piece + ("…" if end < len(text) else "")


def _context_sentence(text, marker, limit=CONTEXT_SENTENCE_CHARS, clause=False, marker_at=None):
    """``(sentence, marker)`` for display: normalized, optionally reduced to
    the marker's clause (bracket papers), clipped to ``limit``.

    The returned marker is a substring of the display sentence (as the
    UI expects for bolding). If hyphen repair would break the marker, the
    sentence keeps whitespace-only normalization; if the marker is not found
    at all it is returned unchanged (previous behaviour). A marker omitted
    because it does not fit is cleared."""
    marker = marker or ""
    sentence = _normalize_context_text(text)
    shown = _normalize_ws(marker)

    def normalized_offset(form, normalize):
        if not shown:
            return -1
        if marker_at is None:
            return form.find(shown)
        prefix = normalize(text[:marker_at])
        # Prefix normalization strips its trailing space; in the full sentence
        # that space still separates it from the marker.
        offset = len(prefix) + int(bool(prefix) and text[marker_at - 1].isspace())
        return offset if form.startswith(shown, offset) else -1

    at = normalized_offset(sentence, _normalize_context_text)
    if shown and at < 0:
        ws_only = _normalize_ws(text)
        at = normalized_offset(ws_only, _normalize_ws)
        if at >= 0:
            sentence = ws_only
        else:
            shown = marker
    if clause:
        sentence = _extract_clause_containing_marker(sentence, shown)
        at = sentence.find(shown) if shown else -1
    clipped = _clip_sentence(sentence, limit, shown, marker_at=at)
    return clipped, "" if shown in sentence and shown not in clipped else shown


def _legacy_citation_context(contexts):
    """Keep the old two-preview string, using one ellipsis at the join."""
    previews = [
        _clip_sentence(c["sentence"], LEGACY_SENTENCE_CHARS, c["marker"])
        for c in contexts[:2]
    ]
    if len(previews) == 1:
        return previews[0]
    first, second = previews
    return " ".join(part for part in (first.removesuffix("…"), "…", second.removeprefix("…")) if part)


def _context_window(sentences, i, neighbour_text):
    """``(before, after)`` for sentence ``i``: up to NEIGHBOUR_SENTENCES
    whole sentences on each side in reading order. Prefer the closer sentence
    if both are very long; clip at a word boundary only as a last resort.

    ``neighbour_text(j)`` returns the usable text of sentence j or "" (out of
    range or page-header / table noise). A noisy or missing neighbour is
    skipped, never replaced by one further away, so the window stays at most
    NEIGHBOUR_SENTENCES positions wide and is simply shorter at the document
    start/end."""
    def side(direction, clip):
        # Collect closest first, so dropping the farthest never leaves a gap.
        neighbours = [
            _normalize_context_text(neighbour_text(i + direction * offset))
            for offset in range(1, NEIGHBOUR_SENTENCES + 1)
        ]
        neighbours = [text for text in neighbours if text]
        if not neighbours:
            return ""
        if len(neighbours[0]) > NEIGHBOUR_CHARS:
            # Clipping the nearest sentence makes the farther one non-contiguous.
            return clip(neighbours[0])
        if len(neighbours) == 2 and all(len(text) > LONG_NEIGHBOUR_CHARS for text in neighbours):
            neighbours.pop()
        # Keep the original reading order, with clipping only on the outer edge.
        neighbours[-1] = clip(neighbours[-1])
        if direction < 0:
            neighbours.reverse()
        return " ".join(neighbours)

    return side(-1, _clip_before), side(1, _clip_after)


def _normalize_ws(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def _title_phrase_contexts(ref, sentences, limit=MAX_CITATION_CONTEXTS, is_header_noise=None):
    """Fallback context finder for references with no in-text marker.

    Matches a reference by a 5-consecutive-word slice of its title appearing
    verbatim in a body sentence — i.e. a narrative / title-mention citation
    ("Building on <Exact Title Phrase>, we ..."). The 5-word window keeps this
    conservative: a single shared keyword can't trigger it, so it adds
    coverage without fabricating contexts. Returns up to ``limit`` contexts in
    the same ``{sentence, marker, before, after}`` shape as the marker passes.
    ``is_header_noise`` (the caller's running-header check) also drops page
    headers from the neighbour snippets, as the marker passes do.
    """
    title = (ref.get("title") or "").strip()
    if not title:
        return []
    norm = re.sub(r"[^a-z0-9 ]+", " ", title.lower())
    words = [w for w in norm.split() if w]
    if len(words) < 5:
        return []
    grams = {" ".join(words[i:i + 5]) for i in range(0, len(words) - 4)}
    def neighbour_text(j):
        if not 0 <= j < len(sentences):
            return ""
        text = (sentences[j] or "").strip()
        if not text or _is_table_noise(text) or (is_header_noise and is_header_noise(text)):
            return ""
        return text

    out = []
    for i, sent in enumerate(sentences):
        s = (sent or "").strip()
        # Deliberately no header check on the candidate sentence itself: a
        # 5-word title phrase almost never lands in a running header, and
        # dropping the whole candidate would lose a real mention merged with
        # a header line. Table noise plus a length floor is enough here;
        # ``is_header_noise`` only filters the neighbour snippets.
        if not s or len(s) < 25 or _is_table_noise(s):
            continue
        clean = _normalize_context_text(s)
        # Match the raw and the de-hyphenated text: "self- reported" must still
        # match a "Self-reported ..." title, "estab- lished" an "established" one.
        variants = {s, clean}
        if any(g in _normalize_ws(re.sub(r"[^a-z0-9 ]+", " ", v.lower())) for v in variants for g in grams):
            before, after = _context_window(sentences, i, neighbour_text)
            out.append({
                "sentence": _clip_sentence(clean, TITLE_SENTENCE_CHARS),
                "marker": "(title mention)",
                "before": before,
                "after": after,
            })
            if len(out) >= limit:
                break
    return out


def _unique_quote_sentence_index(sentences, quote):
    """Anchor a quote only to an unambiguous full normalized sentence."""
    index = None
    for i, sentence in enumerate(sentences):
        if sentence != quote:
            continue
        if index is not None:
            return None
        index = i
    return index


def _neighbour_sentences(sentences, i, header_noise_re):
    """Return the usable neighbours of a located quote."""
    def neighbour(j):
        if not 0 <= j < len(sentences):
            return ""
        text = sentences[j]
        if not text or _is_table_noise(text) or (len(text) >= 12 and header_noise_re.search(text)):
            return ""
        return text

    return _context_window(sentences, i, neighbour)


def _citing_text(text: str) -> str:
    """Prose that can cite references: BibTeX entries are bibliography, not body text.

    Pure BibTeX (pasted, or fetched from a .bib URL) leaves nothing; a manuscript
    with a BibTeX appendix keeps its body. Entries come in document order, so
    one left-to-right pass cuts them out (linear instead of one full-text
    replace per entry).
    """
    text = text or ''
    pieces, position = [], 0
    for entry in parse_bibtex_entries(text):
        raw = entry['raw_text']
        start = text.find(raw, position) if raw else -1
        if start < 0:
            continue
        pieces.extend((text[position:start], '\n'))
        position = start + len(raw)
    pieces.append(text[position:])
    text = ''.join(pieces)
    return text if text.strip() else ''


def _attach_citation_contexts(references, paper_text):
    """Find the sentences in the paper where each reference is cited.

    Two heuristics — numeric ``[N]`` markers (IEEE / ACM style) and
    author-year markers like ``(Smith et al., 2020)`` / ``Smith (2020)``
    (APA / Chicago style).

    For every reference whose `index` matches a `[N]` marker (or whose
    (first-author surname, year) matches an author-year marker) in the
    body text, attaches:

    - ``citation_count``  — how many times the ref is cited
    - ``citation_contexts`` — list of ``{sentence, marker, before, after}``
      where each entry is one occurrence with its surrounding clause and
      the literal marker text (so the frontend can render it bold). Up to
      ``MAX_CITATION_CONTEXTS`` occurrences per ref.
    - ``citation_context`` — legacy single-string field, kept so older UI
      paths that haven't migrated still render something. Joined with " … ".

    Heuristic only — no LLM call, runs in O(sentences × markers) and adds
    a few ms per reference for a typical paper. The sentence tokenizer
    guards against fragmenting on "et al.", "e.g.", initials, etc., so
    citation contexts read naturally instead of cutting mid-clause.
    """
    if not references or not paper_text:
        return
    import re
    # v0.7.67 (Issue 5): page-header / running-foot noise that PDF text
    # extractors interleave with body text. When the marker scan grabs a
    # sentence that's really a page header ("Page 2 of 8 Yan et al. BMC
    # Musculoskeletal Disorders (2026) 27:194"), we end up displaying
    # journal furniture as "citation context", which is just confusing.
    # The patterns below drop any candidate sentence whose run-of-text
    # matches the typical header shapes. Conservative — only filters
    # things that are clearly publisher boilerplate, not real body text.
    _HEADER_NOISE_RE = re.compile(
        r"(?ix)"
        r"(?:^|[\s,;:])page\s+\d+\s+of\s+\d+"          # "Page N of M"
        r"|\bdoi\s*[:\s]\s*10\.\d{3,}/\S+"             # bare DOI noise
        r"|\b(?:bmc|plos|nature|frontiers|jama|lancet|cell|science|"
        r"european|american|british|international|annals)\b[^.]{0,80}\(\d{4}\)\s*\d+[:;\(]"
        # journal-name + (year) + volume:page → running header
    )
    def _is_header_noise(text: str) -> bool:
        return bool(text and _HEADER_NOISE_RE.search(text))
    # v0.7.66 (Issue A1): truncate paper_text at the bibliography heading
    # before running the marker scan. The full input includes the
    # references section, where lines like
    #     "Radiology. 2015;276(2):553–61. 9. Smith J. ..."
    # contain `(2)` (journal issue) and `9.` (the next ref index) that
    # the marker regex would otherwise mis-attribute as citations to
    # refs #2 and #9. Restrict the scan to body text only when a header
    # is clearly identifiable; if no header is found, leave behavior
    # unchanged (some papers don't have one, and body-text `[12]`
    # markers can legitimately appear near the very end).
    _BIB_HEADER_RE = re.compile(
        r"(?im)^\s*("
        r"references"
        r"|bibliography"
        r"|literature\s+cited"
        r"|cited\s+literature"
        r"|works\s+cited"
        r"|reference\s+list"
        r")\s*[:.]?\s*$"
    )
    _header_match = _BIB_HEADER_RE.search(paper_text)
    if _header_match:
        paper_text = paper_text[: _header_match.start()]
        if not paper_text.strip():
            return
    # Pre-assign 1-based positional indexes to any refs that don't
    # already carry one. This function runs BEFORE the per-ref
    # verification pipeline (which uses enumerate-order for its own
    # index events), so refs straight out of `cli_checker.parse_references`
    # or the LLM extractor arrive here without an `index` field. The
    # numeric-marker pass keys by `ref.get("index")` — without this
    # assignment, every ref looked up as index=0 and the function
    # silently attached nothing. That's why .docx case-reports with
    # Vancouver-style `[1]`, `[2]` markers showed no inline citation
    # contexts under the References tab, even though the markers were
    # plainly extractable from the body text. Idempotent: refs that
    # already have an `index` are left alone, so this is safe to re-run.
    for i, ref in enumerate(references):
        try:
            existing_idx = int(ref.get("index") or 0)
        except Exception:
            existing_idx = 0
        if existing_idx <= 0:
            ref["index"] = i + 1
    # Build the numeric-marker regex from the article's DETECTED citation style
    # so we match ONLY that form. A bracket-style paper's tables/CIs are full of
    # '(1–2)', '(3–4)', '(50–99)' that the generic '(N)' branch used to match —
    # splicing table rows into the citation context. Matching just '[N]' for a
    # bracket paper (or just superscripts / just parens for those styles)
    # eliminates that whole class of false context.
    _num_refs = len(references)
    _style = _detect_citation_style(paper_text, _num_refs)
    _BRACKET_PAT = r"\[\s*\d{1,3}(?:\s*[\-–,;]\s*\d{1,3})*\s*\]"
    _PAREN_PAT = r"\(\s*\d{1,3}(?:\s*[\-–,;]\s*\d{1,3})*\s*\)"
    _SUPER_PAT = r"[⁰-⁹¹²³]+(?:[·,‐-—][⁰-⁹¹²³]+)*"
    if _style == "superscript":
        _marker_pat = _SUPER_PAT
    elif _style == "paren":
        _marker_pat = _PAREN_PAT
    elif _style == "bracket":
        _marker_pat = _BRACKET_PAT
    else:
        # Unknown / author-year dominant: brackets + superscripts only, never the
        # ambiguous bare-parens form, so table stats can't fabricate citations.
        _marker_pat = _BRACKET_PAT + "|" + _SUPER_PAT
    _numeric_marker_re = re.compile(_marker_pat)

    # A line-start page counter is a boundary even after a heading without a
    # full stop. Do not treat other PDF line breaks as sentence breaks.
    page_counter = r"page[ \t]+\d+[ \t]+of[ \t]+\d+(?=[ \t\r\n]|$)"
    page_break = re.compile(rf"(?im)(?=^[ \t]*{page_counter})")
    page_prefix = re.compile(rf"(?i)^[ \t]*{page_counter}[ \t]*")
    journal_suffix = re.compile(
        r"\(\d{4}\)[ \t]*\d+[ \t]*:[ \t]*\d+(?:[-–]\d+)?"
        rf"(?:[ \t]*(?:{_NUMERIC_MARKER_RE.pattern}))?\.?$"
    )

    def page_remainder(text):
        prefix = page_prefix.match(text)
        return text[prefix.end():].strip() if prefix else None

    def is_page_furniture(remainder):
        return not remainder or bool(journal_suffix.search(remainder))

    sentences = []
    for block in page_break.split(paper_text):
        first_line, _, rest = block.partition("\n")
        remainder = page_remainder(first_line)
        if remainder is not None and is_page_furniture(remainder):
            # Keep the header out of the scan, including when it has no period
            # separating it from the next line. Leave its slot in the window.
            sentences.append("")
            block = rest
        for sentence in _sentence_tokenize(block):
            if not sentence.strip():
                continue
            # A counter can also share the line with prose. Check its suffix
            # before stripping it so an unlisted journal cannot become a citation.
            remainder = page_remainder(sentence)
            if remainder is not None:
                if is_page_furniture(remainder) or _is_header_noise(remainder):
                    sentence = ""
                elif re.match(r"[A-Z][a-z]+\s", remainder):
                    sentence = remainder
            sentences.append(sentence)

    def _build_author_year_lookup():
        lookup = {}
        for ref in references:
            try:
                ref_idx = int(ref.get("index") or 0)
            except Exception:
                continue
            if ref_idx <= 0:
                continue
            authors = ref.get("authors") or []
            if not isinstance(authors, list) or not authors:
                continue
            year = ref.get("year")
            try:
                year_int = int(year) if year else 0
            except Exception:
                year_int = 0
            if not year_int:
                continue
            first = (authors[0] or "").strip()
            if not first:
                continue
            if "," in first:
                last_name = first.split(",", 1)[0].strip()
            else:
                last_name = first.split()[-1] if first.split() else first
            last_name = re.sub(r"[^A-Za-z\-]", "", last_name).lower()
            if len(last_name) < 2:
                continue
            key = (last_name, year_int)
            if key not in lookup or ref_idx < lookup[key]:
                lookup[key] = ref_idx
        return lookup

    author_year_lookup = _build_author_year_lookup()
    au_yr_patterns = [
        re.compile(r"\[\s*([A-Z][A-Za-z\-']+)(?:\s+et\s+al\.?|\s+(?:and|&)\s+[A-Z][A-Za-z\-']+)?[\s,]+(\d{4})[a-z]?(?:\s*[,;]\s*[A-Z][A-Za-z\-' ]*?(?:\d{4})[a-z]?)*\s*\]"),
        re.compile(r"\(\s*([A-Z][A-Za-z\-']+)(?:\s+et\s+al\.?|\s+(?:and|&)\s+[A-Z][A-Za-z\-']+)?[\s,]+(\d{4})[a-z]?\s*\)"),
        re.compile(r"\b([A-Z][A-Za-z\-']+)(?:\s+et\s+al\.?|\s+(?:and|&)\s+[A-Z][A-Za-z\-']+)?\s*[\(\[](\d{4})[a-z]?[\)\]]"),
    ]
    inner_au_yr = re.compile(
        r"([A-Z][A-Za-z\-']+)(?:\s+et\s+al\.?|\s+(?:and|&)\s+[A-Z][A-Za-z\-']+)?[\s,]+(\d{4})[a-z]?"
    )
    bracket_scan_pattern = re.compile(r"\[([^\[\]]{3,300})\]")

    author_year_refs_seen = set()
    has_non_paren_numeric_marker = False
    if author_year_lookup:
        for sent in sentences:
            stripped = sent.strip()
            if not stripped or _is_header_noise(stripped):
                continue
            for m in _NUMERIC_MARKER_RE.finditer(stripped):
                marker_text = m.group(0)
                if not (marker_text.startswith("(") and marker_text.endswith(")")):
                    has_non_paren_numeric_marker = True
                    break
            for pat in au_yr_patterns:
                for m in pat.finditer(stripped):
                    name = re.sub(r"[^A-Za-z\-]", "", m.group(1)).lower()
                    try:
                        yr = int(m.group(2))
                    except Exception:
                        continue
                    ref_idx = author_year_lookup.get((name, yr))
                    if ref_idx:
                        author_year_refs_seen.add(ref_idx)
            for bm in bracket_scan_pattern.finditer(stripped):
                inner = bm.group(1)
                if re.fullmatch(r"\s*\d{1,3}(?:\s*[\-–,;]\s*\d{1,3})*\s*", inner):
                    continue
                for im in inner_au_yr.finditer(inner):
                    name = re.sub(r"[^A-Za-z\-]", "", im.group(1)).lower()
                    try:
                        yr = int(im.group(2))
                    except Exception:
                        continue
                    ref_idx = author_year_lookup.get((name, yr))
                    if ref_idx:
                        author_year_refs_seen.add(ref_idx)

    suppress_parenthetical_numeric_markers = (
        len(author_year_refs_seen) >= 2 and not has_non_paren_numeric_marker
    )

    # For each numeric index N, collect a list of
    #   {sentence, marker, before, after}
    # entries — one per occurrence, with surrounding sentences trimmed
    # so the UI has a small context window without spilling the whole
    # paragraph.
    def _neighbour_text(j):
        """Neighbour sentence j, or "" when it is out of range or page-header /
        table / figure noise (never the matched sentence) — worst case a
        slightly shorter context, never a dropped citation."""
        if not 0 <= j < len(sentences):
            return ""
        text = sentences[j].strip()
        if not text or _is_header_noise(text) or _is_table_noise(text):
            return ""
        return text

    def _neighbours(i):
        """(before, after) snippets, filtered and clipped alike for every pass."""
        return _context_window(sentences, i, _neighbour_text)

    by_index = {}
    for i, sent in enumerate(sentences):
        stripped = sent.strip()
        if not stripped:
            continue
        # v0.7.67 (Issue 5): skip page-header / running-foot lines
        if _is_header_noise(stripped):
            continue
        # Skip table / figure rows so their data cells aren't shown as context.
        if _is_table_noise(stripped):
            continue
        for m in _numeric_marker_re.finditer(stripped):
            marker_text = m.group(0)
            # v0.7.66 (Issue A2): if this is the `(N)` parens form, reject
            # contexts that look like volume(issue) notation. Diagnostic
            # signals — preceded by a digit ("276(2)" / "43(2)"), or
            # followed by a colon ("(2):553") — and require it sit at a
            # natural word boundary on both sides (sentence-start /
            # whitespace before; space, period, comma, semicolon, or
            # end-of-line after). The `[N]` form stays unambiguous, and
            # the superscript form has its own >200 guard below.
            if marker_text.startswith("(") and marker_text.endswith(")"):
                if suppress_parenthetical_numeric_markers:
                    continue
                _start = m.start()
                _end = m.end()
                _prev_ch = stripped[_start - 1] if _start > 0 else ""
                _next_ch = stripped[_end] if _end < len(stripped) else ""
                if _prev_ch.isdigit():
                    continue  # volume(issue) like 276(2)
                if _next_ch == ":":
                    continue  # issue:pagerange like (2):553
                if _prev_ch and not _prev_ch.isspace():
                    continue  # not at a word boundary
                if _next_ch and _next_ch not in " .,;\n\r\t":
                    continue  # not followed by punctuation/whitespace/EOL
            # Translate Unicode superscripts to ASCII so the digit
            # extractor below works uniformly across [N] / (N) / ¹²³.
            _sup_trans = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
            marker_ascii = marker_text.translate(_sup_trans)
            nums_in_marker = [int(n) for n in re.findall(r"\d{1,3}", marker_ascii)]
            # Heuristic guard: a bare-superscript marker is only valid
            # if it appears immediately after a word character (not
            # after whitespace). Footnote-style superscripts can also be
            # numeric, so we don't treat raw years (4 digits) as refs.
            if marker_text != marker_ascii and len(nums_in_marker) == 1 and nums_in_marker[0] > 200:
                # Way out of typical ref-list range; skip.
                continue
            # Expand `[12-15]` and `[12–15]` into a contiguous range so
            # the readers see the citation even for inclusive ranges.
            expanded = set()
            range_match = re.match(r"\s*(\d+)\s*[\-–]\s*(\d+)\s*$", marker_ascii.strip("[]()"))
            if range_match:
                lo, hi = sorted((int(range_match.group(1)), int(range_match.group(2))))
                # Cap the expansion so a typo `[1-999]` doesn't blow up.
                if hi - lo <= 50:
                    expanded.update(range(lo, hi + 1))
            for n in nums_in_marker:
                expanded.add(n)
            # A real citation can only point at a reference we actually have:
            # bound the marker numbers by the reference count so a table cell
            # like '[69, 82]' (range/CI) or '(50–99)' can't attach to a ref.
            if _num_refs > 0:
                expanded = {n for n in expanded if 1 <= n <= _num_refs}
            if not expanded:
                continue
            # Trim the sentence aggressively but keep enough on either
            # side of the marker that the citation reads naturally.
            # Bracket papers: isolate the clause that actually holds the marker
            # so a context can't bleed into a following table/figure caption.
            sent_clean, shown_marker = _context_sentence(
                stripped, marker_text, clause=_style == "bracket", marker_at=m.start(),
            )
            before, after = _neighbours(i)
            for n in expanded:
                lst = by_index.setdefault(n, [])
                # One context per sentence and reference: "[1] … [1]" or
                # "[1], [1-3]" in the same sentence must not list it twice.
                if any(existing["_pos"] == i for existing in lst):
                    continue
                lst.append({
                    "sentence": sent_clean,
                    "marker": shown_marker,
                    "before": before,
                    "after": after,
                    "_pos": i,
                })

    # Second pass: author-year markers (APA / Chicago / natbib).
    # Handles "(Smith et al., 2024)", "Smith et al. (2024)", "(Smith and
    # Jones, 2024)", "(Smith, 2024)", "Smith (2024)". Many papers use
    # these instead of [N] markers, and the original numeric-only
    # extractor silently returned zero contexts for them. Lookup builds
    # a {(last_name_lower, year_int): ref_index} table from the
    # references list, then scans body sentences for the patterns.
    if author_year_lookup:
        # Patterns covering the common citation forms. Each one captures
        # the surface name and the year as separate groups so we can
        # look up the ref. `et al.` and `and X` are absorbed into the
        # "name" group via a non-capturing extension so the lookup only
        # sees the first author's last name.
        # natbib \citep style: "[Arditi et al., 2024]" /
        # "[Wang et al., 2022, Gurnee et al., 2023]" / "[Anthropic, 2025]"
        # is covered by au_yr_patterns[0]. Brackets + author-year is the
        # dominant CS/ML preprint convention but wasn't covered by the
        # earlier parenthetical patterns.
        # Inner pattern for splitting multi-citation brackets like
        # "[Wang et al., 2022; Gurnee et al., 2023]" — each chunk is
        # one Name(, et al.)? + Year. The bracketed group pattern above
        # only grabs the FIRST author/year; this second scanner sweeps
        # the entire bracket content for additional citations.
        for i, sent in enumerate(sentences):
            stripped = sent.strip()
            if not stripped:
                continue
            # v0.7.67 (Issue 5): skip page-header / running-foot lines
            if _is_header_noise(stripped):
                continue
            for pat in au_yr_patterns:
                for m in pat.finditer(stripped):
                    name = re.sub(r"[^A-Za-z\-]", "", m.group(1)).lower()
                    try:
                        yr = int(m.group(2))
                    except Exception:
                        continue
                    ref_idx = author_year_lookup.get((name, yr))
                    if not ref_idx:
                        continue
                    sent_clean, shown_marker = _context_sentence(stripped, m.group(0))
                    lst = by_index.setdefault(ref_idx, [])
                    # Skip if this source sentence was already attributed to
                    # this ref via the numeric pass (avoid dupes when a
                    # paper uses both styles).
                    if any(existing["_pos"] == i for existing in lst):
                        continue
                    before, after = _neighbours(i)
                    lst.append({
                        "sentence": sent_clean,
                        "marker": shown_marker,
                        "before": before,
                        "after": after,
                        "_pos": i,
                    })

            # Multi-citation bracket sweep: "[Wang et al., 2022;
            # Gurnee et al., 2023]" packs two citations into one
            # bracket. The per-pattern matchers above caught the first
            # author/year; this scanner finds the rest. Skips brackets
            # we've already scored a hit inside (avoids dupes when the
            # bracket only had one citation).
            for bm in bracket_scan_pattern.finditer(stripped):
                inner = bm.group(1)
                # Skip purely numeric brackets ([12], [12, 14]) — those
                # are handled by the numeric-marker pass above.
                if re.fullmatch(r"\s*\d{1,3}(?:\s*[\-–,;]\s*\d{1,3})*\s*", inner):
                    continue
                for im in inner_au_yr.finditer(inner):
                    name = re.sub(r"[^A-Za-z\-]", "", im.group(1)).lower()
                    try:
                        yr = int(im.group(2))
                    except Exception:
                        continue
                    ref_idx = author_year_lookup.get((name, yr))
                    if not ref_idx:
                        continue
                    sent_clean, shown_marker = _context_sentence(stripped, bm.group(0))
                    lst = by_index.setdefault(ref_idx, [])
                    if any(existing["_pos"] == i for existing in lst):
                        continue
                    before, after = _neighbours(i)
                    lst.append({
                        "sentence": sent_clean,
                        "marker": shown_marker,
                        "before": before,
                        "after": after,
                        "_pos": i,
                    })

    for ref in references:
        ref.setdefault("is_inline_cited", False)
        try:
            idx = int(ref.get("index") or 0)
        except Exception:
            continue
        if idx <= 0:
            continue
        hits = by_index.get(idx)
        if hits:
            # The passes (numeric, author-year, bracket) append one after
            # another; with mixed citation styles that is not reading order.
            # Sort by sentence position, then cap, so the first contexts shown
            # are always the earliest in the paper.
            hits = sorted(hits, key=lambda h: h["_pos"])[:MAX_CITATION_CONTEXTS]
            for h in hits:
                h.pop("_pos", None)
        if not hits:
            # Fallback for references that carry no numeric / author-year
            # marker in the body — narrative or title-mention citations
            # ("As demonstrated in <Title>, ..."). Conservative: requires a
            # 5-consecutive-word slice of the reference title to appear in a
            # sentence, so we don't fabricate contexts.
            hits = _title_phrase_contexts(ref, sentences, is_header_noise=_is_header_noise)
            if not hits:
                continue
        ref["citation_contexts"] = hits
        ref["citation_count"] = len(hits)
        # A reference is "inline cited" when we located it anywhere in the
        # body (marker- or title-based). Powers the verified-cited badge.
        ref["is_inline_cited"] = True
        # Legacy single-string field — kept so consumers that don't yet
        # know about citation_contexts still see something useful.
        ref["citation_context"] = _legacy_citation_context(hits)


def _extract_pdf_text_cli_style(pdf_path: str, llm_provider) -> str:
    """Extract PDF text using the same method as the CLI checker.

    This keeps WebUI text extraction behavior aligned with CLI/bulk and avoids
    path-specific PDF parsing differences before bibliography detection.
    """
    cli_checker = _make_cli_checker(llm_provider)
    with open(pdf_path, 'rb') as pdf_file:
        return cli_checker.extract_text_from_pdf(io.BytesIO(pdf_file.read()))


# Default max concurrent reference checks (similar to CLI default)
# This value is now managed by the global concurrency limiter
DEFAULT_MAX_CONCURRENT_CHECKS = 6
REFERENCE_TIMEOUT_SECONDS = 120.0
# Before a scan completes, references whose sources did not answer are checked
# again: in at most this many rounds, all waiting and checking together within
# this many seconds.
RECHECK_MAX_ROUNDS = 2
RECHECK_BUDGET_SECONDS = 600.0
_RECHECK_CANCEL_POLL_SECONDS = 0.5
# A row carrying one of these was edited, judged or moved to a list by the user.
_USER_CHANGE_FIELDS = ('user_verdict', 'review_list', 'review_revision', 'correction_applied', 'manual_edit')


async def _recheck_sleep(seconds):
    await asyncio.sleep(seconds)


def _recheck_cooldown_remaining():
    return max(provider_http.cooldown_remaining().values(), default=0.0)


def _scan_cooldown_for_row(row, time_left=math.inf):
    failed_sources = {provider for issue in row.get('errors') or []
                      for provider in issue.get('sources_failed') or []}
    # arXiv is asked during its cooldown too, so one that outlasts the budget
    # must not cost the row the answer of another source.
    if len(failed_sources) > 1 and provider_http.scan_retry_after_remaining(('arxiv_citation',)) >= time_left:
        failed_sources.discard('arxiv_citation')
    return provider_http.scan_retry_after_remaining(failed_sources)


def _page_asked_to_wait(row, cited_url):
    """Whether the row is open because its cited page answered HTTP 429 and named a pause."""
    return (any(issue.get('http_status') == 429 for issue in row.get('errors') or [])
            and provider_http.scan_retry_after_until((cited_url,)) > 0)


def _page_pause_until(cited_url):
    """End of the pause the scan noted for the cited page or its site, over or not; 0 without one."""
    return provider_http.scan_retry_after_until((cited_url, provider_http.page_provider(cited_url)))


def _recheck_wait(row, cited_url, rounds, now, deadline):
    """Seconds until the row is checked again; never if that is not before the deadline.

    ``rounds`` holds when its earlier rounds started.
    """
    wait = max(_recheck_cooldown_remaining(), _scan_cooldown_for_row(row, deadline - now))
    page_until = _page_pause_until(cited_url)
    if not page_until:
        return wait
    page_wait = max(0.0, page_until - now)
    if now + wait >= deadline:
        # The page can still confirm the row. One round is enough unless it asked for another pause.
        return wait if rounds and page_until <= rounds[-1] else page_wait
    issues = row.get('errors') or []
    # A failure that names no source is a cited page that was not requested.
    only_page_open = _page_asked_to_wait(row, cited_url) or (
        any(issue.get('verification_reason') == 'provider_failure' for issue in issues)
        and not any(issue.get('sources_failed') for issue in issues))
    last_round = len(rounds) == RECHECK_MAX_ROUNDS - 1 and page_until < deadline
    return max(wait, page_wait) if only_page_open or last_round else wait


def _contain_unexpected_error(check, *args):
    """Run the check of one reference so that its failure stays with that reference.

    An error outside ``Exception`` passes every handler of the scan and would end
    it for all references. Requests to stop still pass.
    """
    try:
        return check(*args)
    except (Exception, asyncio.CancelledError, KeyboardInterrupt, SystemExit):
        raise
    except BaseException as error:
        raise RuntimeError(f"Unexpected {type(error).__name__}: {error}") from error


async def _run_reference_check(check, *args):
    """Run the check of one reference in a worker thread, for REFERENCE_TIMEOUT_SECONDS at most.

    The thread of a check that timed out runs on. The deadline travels with
    the context (to_thread copies it, as it copies the scan recorder), so such
    a check no longer waits for or sends to providers that honor the scope.
    """
    with provider_http.request_scope(deadline=time.monotonic() + REFERENCE_TIMEOUT_SECONDS):
        return await asyncio.wait_for(
            asyncio.to_thread(_contain_unexpected_error, check, *args), timeout=REFERENCE_TIMEOUT_SECONDS)


class ProgressRefChecker:
    """
    SourceVerifier wrapper with progress callbacks for real-time updates
    """

    # The lost and total LLM blocks of the reference list read last, None if it is complete.
    _incomplete_extraction = None

    def __init__(self,
                 llm_provider: Optional[str] = None,
                 llm_model: Optional[str] = None,
                 api_key: Optional[str] = None,
                 endpoint: Optional[str] = None,
                 use_llm: bool = True,
                 progress_callback: Optional[Callable] = None,
                 cancel_event: Optional[asyncio.Event] = None,
                 check_id: Optional[int] = None,
                 title_update_callback: Optional[Callable] = None,
                 bibliography_source_callback: Optional[Callable] = None,
                 semantic_scholar_api_key: Optional[str] = None,
                 google_books_api_key: Optional[str] = None,
                 db_path: Optional[str] = None,
                 db_paths: Optional[Dict[str, str]] = None,
                 cache_dir: Optional[str] = None,
                 paperclip_api_key: Optional[str] = None,
                 reasoning_effort: Optional[str] = None,
                 max_tokens: Optional[int] = None,
                 context_length: Optional[int] = None,
                 timeout_seconds: Optional[int] = None,
                 enrich_enabled: bool = True,
                 extraction_mode: Optional[str] = None,
                 springer_nature_api_key: Optional[str] = None,
                 health_db_paths: Optional[Dict[str, str]] = None):
        """
        Initialize the progress-aware refchecker

        Args:
            llm_provider: LLM provider (anthropic, openai, google, etc.)
            llm_model: Specific model to use
            api_key: API key for the LLM provider
            reasoning_effort: Optional provider reasoning level (LM Studio defaults to none)
            max_tokens: Maximum generated tokens for one extraction call
            context_length: Requested LM Studio loaded-model context length
            timeout_seconds: Maximum duration of one LM Studio generation request
            use_llm: Whether to use LLM for reference extraction
            progress_callback: Async callback for progress updates
            check_id: Database ID for this check (for updating title)
            title_update_callback: Async callback to update title in DB
            bibliography_source_callback: Async callback to save bibliography source content
        """
        self.llm_provider = llm_provider
        self.llm_model = llm_model
        self.api_key = api_key
        self.endpoint = endpoint
        self.use_llm = use_llm
        from refchecker.utils.extraction_policy import normalize_extraction_mode
        self.extraction_mode = normalize_extraction_mode(extraction_mode)
        self._last_reference_parser_method = None
        self.progress_callback = progress_callback
        self.cancel_event = cancel_event
        self.check_id = check_id
        self.title_update_callback = title_update_callback
        self.bibliography_source_callback = bibliography_source_callback
        self.cache_dir = cache_dir or str(get_data_dir() / "cache")
        Path(self.cache_dir).mkdir(parents=True, exist_ok=True)

        self.paperclip_api_key = paperclip_api_key
        self.google_books_api_key = google_books_api_key
        self.springer_nature_api_key = springer_nature_api_key
        # Cross-source enrichment backfill is ON by default (mirrors the web/API
        # default). The CLI exposes a `--no-enrich` opt-out which sets this to
        # False so verification results carry no backfilled counts/abstract/tldr.
        self.enrich_enabled = bool(enrich_enabled)

        # Initialize LLM if requested
        self.llm = None
        if use_llm and llm_provider:
            if is_multiuser_mode() and llm_provider.strip().lower() in {"vllm", "lmstudio"}:
                raise ValueError(f"{llm_provider} is only supported in single-user local deployments")
            try:
                # Build config dict for the LLM provider
                llm_config = {}
                if llm_model:
                    llm_config['model'] = llm_model
                if api_key:
                    llm_config['api_key'] = api_key
                if endpoint:
                    llm_config['endpoint'] = endpoint
                if reasoning_effort:
                    llm_config['reasoning_effort'] = reasoning_effort
                if max_tokens:
                    llm_config['max_tokens'] = max_tokens
                if context_length:
                    llm_config['context_length'] = context_length
                if timeout_seconds:
                    llm_config['timeout_seconds'] = timeout_seconds
                logger.info(f"Creating LLM provider '{llm_provider}' with api_key={'present' if api_key else 'MISSING'}, model={llm_model}")
                provider = create_llm_provider(
                    provider_name=llm_provider,
                    config=llm_config
                )
                if provider.is_available():
                    provider.cache_dir = cache_dir
                    self.llm = provider
                    logger.info(f"LLM provider '{llm_provider}' initialized and available")
                else:
                    logger.warning(f"LLM provider '{llm_provider}' created but NOT available (no valid API key). "
                                   f"Checked: config api_key={'present' if api_key else 'MISSING'}, "
                                   f"env REFCHECKER_ANTHROPIC_API_KEY={'set' if os.getenv('REFCHECKER_ANTHROPIC_API_KEY') else 'unset'}, "
                                   f"env ANTHROPIC_API_KEY={'set' if os.getenv('ANTHROPIC_API_KEY') else 'unset'}")
            except Exception as e:
                logger.error(f"Failed to initialize LLM: {e}")

        # Initialize reference checker
        # Web UI Semantic Scholar keys are supplied per request from the browser.
        ss_api_key = semantic_scholar_api_key
        if ss_api_key:
            logger.info("Semantic Scholar API key configured")
        self._database_progress = None
        self.checker = EnhancedHybridReferenceChecker(
            progress_callback=record_scan_database_progress,
            semantic_scholar_api_key=ss_api_key,
            paperclip_api_key=self.paperclip_api_key,
            google_books_api_key=self.google_books_api_key,
            springer_nature_api_key=self.springer_nature_api_key,
            db_path=db_path,
            db_paths=db_paths,
            debug_mode=False,
            cache_dir=cache_dir,
            llm_provider=self.llm,
            # Crossref and OpenAlex give identified clients a higher request
            # allowance; without this the web UI always used the anonymous one.
            # Read per check, so a change in the settings applies to the next one.
            contact_email=os.environ.get("REFCHECKER_CONTACT_EMAIL") or None,
        )
        if db_path:
            logger.info(f"Using local Semantic Scholar database at {db_path}")
        self.checker.health_db_paths = dict(health_db_paths if health_db_paths is not None else (db_paths or {}))
        if db_path:
            self.checker.health_db_paths.setdefault("s2", db_path)

    async def _collect_provider_health(self) -> List[Dict[str, Any]]:
        """Publish the shared functional probes as soon as their snapshot is ready."""
        from refchecker.utils.provider_health import check_providers, health_message

        try:
            providers = await asyncio.to_thread(check_providers, self.checker)
            self.provider_health = providers
            await self.emit_progress("provider_health", {
                "providers": providers,
                "message": health_message(providers),
            })
            return providers
        except Exception:
            logger.warning("Database availability check could not complete", exc_info=True)
            return []

    def _format_verification_result(self, *args, **kwargs):
        """Format a result; its card-detail lookups use this check's Semantic Scholar key."""
        from refchecker.utils.semantic_scholar_rate_limiter import key_of_checker, use_semantic_scholar_key
        with use_semantic_scholar_key(key_of_checker(getattr(self, 'checker', None))):
            return self._format_verification_result_with_key(*args, **kwargs)

    def _format_verification_result_with_key(
        self,
        reference: Dict[str, Any],
        index: int,
        verified_data: Optional[Dict[str, Any]],
        errors: List[Dict[str, Any]],
        url: Optional[str]
    ) -> Dict[str, Any]:
        """
        Format verification result into a standardized response.
        
        Shared by both async and sync verification methods.
        """
        # The per-reference re-verify route uses this same projection.  Keep
        # verification-result shaping out of the scan orchestration so both
        # flows persist and render the same row for an identical raw tuple.
        return project_verification_result(
            reference,
            verified_data,
            errors,
            url,
            index=index,
            enrich_enabled=getattr(self, "enrich_enabled", True),
            include_raw_errors=True,
        )

    def _format_error_result(
        self,
        reference: Dict[str, Any],
        index: int,
        error: Exception
    ) -> Dict[str, Any]:
        """Format an error result when verification fails."""
        return {
            **project_cited_evidence(reference),
            "index": index,
            "title": reference.get('title') or reference.get('cited_url') or reference.get('url') or 'Unknown',
            "authors": reference.get('authors', []),
            "year": reference.get('year'),
            "venue": reference.get('venue'),
            "cited_url": reference.get('cited_url') or reference.get('url'),
            "status": "error",
            "errors": [{
                "error_type": "check_failed",
                "error_details": str(error)
            }],
            "warnings": [],
            "infos": [],
            "suggestions": [],
            "authoritative_urls": [],
            "corrected_reference": None,
            "citation_contexts": reference.get('citation_contexts') or [],
            "citation_context": reference.get('citation_context'),
            "citation_count": reference.get('citation_count') or 0,
        }

    async def emit_progress(self, event_type: str, data: Dict[str, Any]):
        """Emit progress event to callback.

        Side effect for ``reference_result`` events: persist the verified
        reference into the global identity cache (DOI / arXiv / normalized
        title key) BEFORE emitting. Every code path that surfaces a
        verified ref to the UI flows through here, so this single hook
        guarantees the cache stays in sync no matter which downstream
        rewriter or context attacher was
        the last to touch the result.
        """
        if event_type == "reference_result" and isinstance(data, dict):
            try:
                # Absolute import matches the rest of this module — the
                # relative form fails when refchecker_wrapper is imported
                # as a top-level script (sidecar PyInstaller bundle path),
                # which silently skipped every Seen-Refs write.
                from backend.database import db as _db
                # Pass the source check_id + paper title so the seen-refs
                # row remembers WHERE this ref was last seen. The Seen
                # References tab uses these to link each row back to
                # the originating check.
                # A command line run has no stored check; it counts here instead.
                if not hasattr(self, "_library_keys_this_run"):
                    self._library_keys_this_run = set()
                run_key = _db.reference_identity_key(data)
                upsert_key = await _db.upsert_verified_reference(
                    data,
                    check_id=getattr(self, "check_id", None),
                    paper_title=getattr(self, "_current_paper_title", None) or getattr(self, "paper_title", None),
                    already_counted=run_key in self._library_keys_this_run,
                )
                self._library_keys_this_run.add(run_key)
                if upsert_key is not None:
                    if not hasattr(self, "_global_cache_writes"):
                        self._global_cache_writes = 0
                    self._global_cache_writes += 1
            except Exception as _e:
                logger.warning("Global cache upsert failed in emit_progress: %s", _e)
        # Titles may hold the head of a pasted body; keep them out of the log (B12).
        logged = {**data, "paper_title": "<redacted>"} if isinstance(data, dict) and "paper_title" in data else data
        logger.info(f"Emitting progress: {event_type} - {str(logged)[:200]}")
        if self.progress_callback:
            await self.progress_callback(event_type, data)

    def discard_database_progress(self):
        sink = getattr(self, "_database_progress", None)
        if sink is not None:
            sink.discard()

    async def _check_cancelled(self):
        if self.cancel_event and self.cancel_event.is_set():
            raise asyncio.CancelledError()

    def _bibliography_cache_identity(self) -> str:
        return llm_cache_identity_from_extractor(
            SimpleNamespace(llm_provider=self.llm) if self.llm else None,
            self.extraction_mode,
        )

    async def _attach_citation_contexts_via_llm(
        self, references: List[Dict[str, Any]], paper_text: str
    ) -> int:
        """LLM fallback for refs the regex pass missed.

        Prompts the configured LLM with the paper text and the
        unmatched refs, asks it to return the sentences in the paper
        where each ref is cited. Merges results into each ref's
        ``citation_contexts`` field.

        Returns the number of refs that picked up at least one
        context from this LLM pass. Soft-fails — never raises.
        """
        if not references or not paper_text or not self.llm:
            return 0

        # Build the candidate list: only refs that have NO contexts yet.
        missed = []
        for ref in references:
            try:
                idx = int(ref.get("index") or 0)
            except Exception:
                continue
            if idx <= 0:
                continue
            existing = ref.get("citation_contexts") or []
            if existing:
                continue
            # Skip refs that don't carry enough metadata for the LLM
            # to match — no title AND no author makes the lookup
            # untenable.
            title = (ref.get("title") or "").strip()
            authors = ref.get("authors") or []
            if not title and not authors:
                continue
            first_author = ""
            if isinstance(authors, list) and authors:
                first_author = str(authors[0])
            elif isinstance(authors, str):
                first_author = authors.split(",")[0].strip()
            missed.append({
                "ref_id": str(idx),
                "title": title[:140] or "(no title)",
                "first_author": first_author[:80],
                "year": ref.get("year") or "",
            })

        if not missed:
            return 0

        # Cap the LLM payload — full paper text would blow the context.
        # Take the body up to a generous limit; the prompt only needs
        # the prose around citation markers, not appendix detail.
        max_chars = 60_000
        paper_excerpt = paper_text[:max_chars]
        # Cap refs too — beyond 60 refs the response shape gets
        # impractical and the cost stops being worth it.
        missed = missed[:60]

        prompt = (
            "You are extracting inline citation contexts from an "
            "academic paper. Given the paper body and a list of cited "
            "references (by ref_id, title, first author, year), find "
            f"up to {MAX_CITATION_CONTEXTS} sentences in the paper where each reference is "
            "cited. Return STRICT JSON: an array of objects with "
            "{ref_id: string, sentences: [string]}. Skip refs you "
            "can't find. Do not include refs with no matches.\n\n"
            "PAPER BODY:\n"
            f"{paper_excerpt}\n\n"
            "REFERENCES TO LOCATE:\n"
            + "\n".join(
                f"- ref_id={m['ref_id']} | {m['first_author']} ({m['year']}) | {m['title']}"
                for m in missed
            )
            + "\n\nRespond with ONLY the JSON array, no prose."
        )

        try:
            raw = await asyncio.to_thread(self.llm._call_llm, prompt)
        except Exception as e:
            logger.debug("LLM context call failed: %s", error_kind(e))
            return 0

        if not raw:
            return 0

        import json as _json
        import re as _re

        # Strip code fences / prose around the JSON.
        text = raw.strip()
        m = _re.search(r"\[.*\]", text, _re.DOTALL)
        if m:
            text = m.group(0)
        try:
            parsed = _json.loads(text)
        except Exception as e:
            logger.debug("LLM context JSON parse failed: %s", e)
            return 0
        if not isinstance(parsed, list):
            return 0

        # Quote positions and neighbours come from the same excerpt the LLM read.
        # Normalize the excerpt's sentences once rather than once per quote.
        paper_sentences = [_normalize_context_text(s) for s in _sentence_tokenize(paper_excerpt)]

        # Build a refs-by-index map for fast assignment.
        refs_by_index: Dict[int, Dict[str, Any]] = {}
        for ref in references:
            try:
                idx = int(ref.get("index") or 0)
            except Exception:
                continue
            if idx > 0:
                refs_by_index[idx] = ref

        added_refs = 0
        for item in parsed:
            if not isinstance(item, dict):
                continue
            try:
                ref_idx = int(item.get("ref_id"))
            except (TypeError, ValueError):
                continue
            ref = refs_by_index.get(ref_idx)
            if not ref:
                continue
            sentences = item.get("sentences") or []
            if not isinstance(sentences, list):
                continue
            # v0.7.67 (Issue 5): same page-header noise pattern used by
            # the heuristic pass — keep the LLM-attached contexts free
            # of journal furniture too. Cheap to compile here; runs once
            # per LLM-augment pass per paper.
            import re as _re_hdr
            _hdr_re = _re_hdr.compile(
                r"(?ix)"
                r"(?:^|[\s,;:])page\s+\d+\s+of\s+\d+"
                r"|\bdoi\s*[:\s]\s*10\.\d{3,}/\S+"
                r"|\b(?:bmc|plos|nature|frontiers|jama|lancet|cell|science|"
                r"european|american|british|international|annals)\b[^.]{0,80}\(\d{4}\)\s*\d+[:;\(]"
            )
            seen = set()
            located, unlocated = [], []
            for s in sentences:
                if not isinstance(s, str) or not s.strip():
                    continue
                clean = s.strip()
                if len(clean) >= 12 and _hdr_re.search(clean):
                    continue
                # The LLM may quote one sentence twice; list it once (a repeat
                # does not use up the cap).
                key = _normalize_context_text(clean)
                if key in seen:
                    continue
                seen.add(key)
                sentence_index = _unique_quote_sentence_index(paper_sentences, key)
                if sentence_index is None:
                    unlocated.append((key, None))
                else:
                    located.append((sentence_index, key))

            # Cap after sorting: keep the earliest located quotes. Retain any
            # remaining unlocated quotes in response order, without neighbours.
            ordered = [(quote, i) for i, quote in sorted(located)] + unlocated
            contexts = []
            for quote, i in ordered[:MAX_CITATION_CONTEXTS]:
                before, after = "", ""
                if i is not None and len(quote) >= 25:
                    before, after = _neighbour_sentences(paper_sentences, i, _hdr_re)
                contexts.append({
                    "sentence": _clip_sentence(quote, CONTEXT_SENTENCE_CHARS),
                    "marker": "",  # LLM doesn't return a literal marker
                    "before": before,
                    "after": after,
                })
            if not contexts:
                continue
            ref["citation_contexts"] = contexts
            ref["citation_count"] = len(contexts)
            ref["citation_context"] = _legacy_citation_context(contexts)
            added_refs += 1

        return added_refs

    async def check_paper(self, paper_source: str, source_type: str) -> Dict[str, Any]:
        """
        Check a paper and emit progress updates

        Args:
            paper_source: URL, ArXiv ID, or file path
            source_type: 'url' or 'file'

        Returns:
            Dictionary with paper title, references, and results
        """
        provider_health_task = None
        self.provider_health = []
        try:
            self._global_cache_writes = 0

            # Step 1: Get paper content
            await self.emit_progress("started", {
                "message": "Starting reference check...",
                "source": paper_source
            })
            # A scan does not start a database health check of its own: the
            # check costs one request per database and is started by hand.

            paper_title = "Unknown Paper"
            paper_text = ""
            title_updated = False
            pdf_path_for_fallback = None

            async def update_title_if_needed(title: str):
                nonlocal title_updated
                if not title_updated and title and title != "Unknown Paper":
                    title_updated = True
                    if self.title_update_callback and self.check_id:
                        await self.title_update_callback(self.check_id, title)
                    # Also emit via WebSocket so frontend can update
                    await self.emit_progress("title_updated", {"paper_title": title})

            await self._check_cancelled()
            # Track if we got references from ArXiv source files and the extraction method.
            # extraction_method describes the operational path and may become 'cache'.
            # bibliography_source_kind preserves the original provenance for UI display.
            arxiv_source_references = None
            extraction_method = None  # 'bbl', 'bib', 'pdf', 'llm', 'cache', or None
            bibliography_source_kind = None

            def set_extraction_method(method: Optional[str]) -> None:
                nonlocal extraction_method, bibliography_source_kind
                extraction_method = method
                if not method:
                    return
                normalized = method.lower()
                if normalized == 'cache':
                    return
                bibliography_source_kind = 'pdf' if normalized in {'file', 'pdf', 'grobid'} else normalized

            bibliography_cache_identity = self._bibliography_cache_identity()

            async def maybe_update_title_from_direct_pdf(pdf_url: str) -> None:
                nonlocal paper_title
                if paper_title != "Unknown Paper":
                    return

                if 'openreview.net' in pdf_url.lower():
                    try:
                        from refchecker.checkers.openreview_checker import OpenReviewReferenceChecker
                        or_checker = OpenReviewReferenceChecker(request_delay=0.0)
                        or_checker.cache_dir = self.cache_dir
                        or_id = or_checker.extract_paper_id(pdf_url)
                        if or_id:
                            or_meta = await asyncio.to_thread(or_checker.get_paper_metadata, or_id)
                            if or_meta and or_meta.get('title'):
                                paper_title = or_meta['title']
                                await update_title_if_needed(paper_title)
                                logger.info(f"Got title from OpenReview metadata: {paper_title}")
                                return
                    except Exception as e:
                        logger.debug(f"Could not get OpenReview metadata: {e}")

                cached_pdf_path = get_cached_artifact_path(self.cache_dir, pdf_url, 'paper.pdf')
                if cached_pdf_path and os.path.exists(cached_pdf_path) and os.path.getsize(cached_pdf_path) > 0:
                    try:
                        pdf_processor = PDFProcessor()
                        extracted_title = await asyncio.to_thread(pdf_processor.extract_title_from_pdf, cached_pdf_path)
                        if extracted_title:
                            paper_title = extracted_title
                            await update_title_if_needed(paper_title)
                            logger.info(f"Extracted title from cached PDF: {paper_title}")
                    except Exception as e:
                        logger.warning(f"Could not extract title from cached PDF: {e}")
            
            if source_type == "url":
                # Check if this is an OpenReview URL — convert to PDF download
                if 'openreview.net/forum' in paper_source.lower():
                    from urllib.parse import urlparse, parse_qs
                    parsed = urlparse(paper_source)
                    params = parse_qs(parsed.query)
                    or_paper_id = params.get('id', [None])[0]
                    if or_paper_id:
                        paper_source = f"https://openreview.net/pdf?id={or_paper_id}"
                    else:
                        raise ValueError(f"Could not extract paper ID from OpenReview URL: {paper_source}")

                # Check if this is a direct PDF URL (not arXiv)
                is_direct_pdf_url = (
                    (paper_source.lower().endswith('.pdf') or 'openreview.net/pdf' in paper_source.lower()) and 
                    'arxiv.org' not in paper_source.lower()
                )
                
                if is_direct_pdf_url:
                    # Check bibliography cache first — avoids PDF download
                    # entirely when references are already cached.
                    cached_bib = cached_bibliography(self.cache_dir, paper_source, bibliography_cache_identity)
                    if cached_bib is not None:
                        logger.info(f"Cache hit: loaded {len(cached_bib)} references for {paper_source}")
                        bibliography_source_kind = 'pdf'
                        set_extraction_method('cache')
                        await maybe_update_title_from_direct_pdf(paper_source)
                        # A cache hit gives us the bibliography but NOT the
                        # manuscript body — yet inline citation contexts need
                        # it. If the PDF was
                        # downloaded on a prior run it's still on disk, so
                        # extract the body locally (no network) here. Before this
                        # fix paper_text stayed empty on every cache hit, so
                        # _attach_citation_contexts had nothing to scan and the
                        # references silently lost their "cited in: …" context.
                        # (The _fetch_body_text recovery further
                        # down is the network fallback for when the PDF is gone.)
                        try:
                            cached_pdf = get_cached_artifact_path(self.cache_dir, paper_source, 'paper.pdf')
                            if cached_pdf and os.path.exists(cached_pdf) and os.path.getsize(cached_pdf) > 0:
                                paper_text = await asyncio.to_thread(self._extract_pdf_text, cached_pdf)
                                if paper_text:
                                    pdf_path_for_fallback = cached_pdf
                                    logger.info("Cache hit: recovered %d chars of body text from the cached PDF for citation contexts", len(paper_text))
                        except Exception as _body_e:  # noqa: BLE001
                            logger.debug("Cache-hit body extraction skipped: %s", _body_e)

                    # Handle direct PDF URLs (e.g., Microsoft Research PDFs)
                    else:
                        await self.emit_progress("extracting", {
                            "message": "Downloading PDF from URL..."
                        })

                        # Download PDF from URL
                        pdf_path = get_cached_artifact_path(self.cache_dir, paper_source, 'paper.pdf', create_dir=True)

                        if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
                            await asyncio.to_thread(download_pdf, paper_source, pdf_path)

                        # For OpenReview PDFs, try to get metadata from the API
                        await maybe_update_title_from_direct_pdf(paper_source)

                        pdf_path_for_fallback = pdf_path
                        set_extraction_method('pdf')
                        pdf_processor = PDFProcessor()
                        paper_text = await asyncio.to_thread(self._extract_pdf_text, pdf_path)

                        # Try to extract the paper title from the PDF content
                        # (only if we don't already have a title from the API)
                        if paper_title == "Unknown Paper":
                            try:
                                extracted_title = await asyncio.to_thread(pdf_processor.extract_title_from_pdf, pdf_path)
                                if extracted_title:
                                    paper_title = extracted_title
                                    await update_title_if_needed(paper_title)
                                    logger.info(f"Extracted title from PDF URL: {paper_title}")
                                else:
                                    # Fallback to URL filename
                                    from urllib.parse import urlparse, unquote
                                    url_path = urlparse(paper_source).path
                                    pdf_filename = unquote(url_path.split('/')[-1])
                                    if pdf_filename and pdf_filename.lower() not in ('pdf', 'download', 'content'):
                                        paper_title = pdf_filename.replace('.pdf', '').replace('_', ' ').replace('-', ' ')
                                        await update_title_if_needed(paper_title)
                            except Exception as e:
                                logger.warning(f"Could not extract title from PDF: {e}")
                elif (
                    paper_source.lower().startswith(('http://', 'https://'))
                    and 'arxiv.org' not in paper_source.lower()
                    and not extract_arxiv_id_from_url(paper_source)
                ):
                    # v0.7.53: HTML article URL (journal pages, repos,
                    # etc.). Before this, non-PDF non-arXiv URLs fell
                    # into the arXiv branch below, the lookup 404'd, and
                    # the check completed silently with 0 refs.
                    #
                    # v0.7.54 (per ML review): try Crossref by DOI FIRST.
                    # Most journal URLs either ARE a doi.org link or
                    # contain a `10.xxxx/` pattern. Crossref's
                    # /works/{doi} returns the structured `reference`
                    # array — zero LLM tokens, deterministic, accurate.
                    # Fall through to HTML+LLM only when Crossref has no
                    # data. Single biggest cost-saver on bulk batches.
                    # v0.7.55 (per ML review): tightened regex. The old
                    # pattern `10\.\d{4,9}/[\w.\-;()/:%]+` greedily ate
                    # `;jsessionid=...`, query strings, fragment anchors,
                    # and trailing punctuation. New version stops at
                    # whitespace/?/#/&/ then trims trailing punct.
                    import re as _re_doi
                    doi_match = _re_doi.search(
                        r"10\.\d{4,9}/[^\s?#&]+",
                        paper_source,
                    )
                    extracted_doi = doi_match.group(0).rstrip(".,;)]}'\"") if doi_match else None
                    # Additional defence: split off semicolon-prefixed
                    # session tags (jsessionid, sessionId, sid) inside
                    # the path portion before the genuine DOI slash.
                    if extracted_doi and ";" in extracted_doi:
                        # Find the first ';' AFTER the required `/`; cut.
                        slash_idx = extracted_doi.find("/")
                        if slash_idx > 0:
                            semi_idx = extracted_doi.find(";", slash_idx)
                            if semi_idx > 0:
                                extracted_doi = extracted_doi[:semi_idx]
                    crossref_refs = None
                    doi_path = doi_request_path(extracted_doi)
                    if doi_path:
                        try:
                            await self.emit_progress("extracting", {
                                "message": f"Fetching references from Crossref for DOI {extracted_doi}…"
                            })
                            cr_resp = await asyncio.to_thread(
                                provider_http.get,
                                f"https://api.crossref.org/works/{doi_path}",
                                **{
                                    "headers": {"User-Agent": "SourceVerifier/0.1.0 (mailto:moniriario@gmail.com)"},
                                    "timeout": 15,
                                },
                            )
                            if cr_resp.status_code == 200:
                                cr_json = cr_resp.json() or {}
                                msg = cr_json.get("message", {}) or {}
                                cr_refs = msg.get("reference") or []
                                if cr_refs:
                                    # Re-shape Crossref refs into the
                                    # checker's standard dict format.
                                    crossref_refs = []
                                    for entry in cr_refs:
                                        if not isinstance(entry, dict):
                                            continue
                                        # Crossref returns either:
                                        # - structured fields (DOI, year,
                                        #   author, article-title, journal-title)
                                        # - OR unstructured text only
                                        title = (
                                            entry.get("article-title")
                                            or entry.get("series-title")
                                            or entry.get("volume-title")
                                            or entry.get("unstructured")
                                            or ""
                                        )
                                        year = entry.get("year")
                                        try:
                                            year_int = int(year) if year else None
                                        except Exception:
                                            year_int = None
                                        # v0.7.55 (per ML review): Crossref's
                                        # `author` in a reference entry is a
                                        # single string like "Smith, J." for
                                        # the FIRST author only. Splitting
                                        # on comma fragmented the surname
                                        # from the initial and produced two
                                        # fake authors. Keep the whole
                                        # string as one entry.
                                        authors_str = entry.get("author") or ""
                                        if isinstance(authors_str, str) and authors_str.strip():
                                            authors_list = [authors_str.strip()]
                                        else:
                                            authors_list = []
                                        venue = (
                                            entry.get("journal-title")
                                            or entry.get("series-title")
                                            or ""
                                        )
                                        crossref_refs.append(_normalize_reference_fields({
                                            "title": title,
                                            "authors": authors_list,
                                            "year": year_int,
                                            "venue": venue,
                                            "doi": entry.get("DOI"),
                                            "raw_text": entry.get("unstructured") or "",
                                        }))
                                    # Also pull the paper title from
                                    # Crossref while we're here.
                                    cr_title_arr = msg.get("title") or []
                                    if cr_title_arr and cr_title_arr[0]:
                                        paper_title = cr_title_arr[0]
                                        await update_title_if_needed(paper_title)
                                    arxiv_source_references = crossref_refs
                                    set_extraction_method('crossref')
                                    paper_text = ""  # bypass LLM
                                    logger.info(
                                        "Crossref returned %d references for %s — skipping LLM extraction",
                                        len(crossref_refs), extracted_doi,
                                    )
                        except Exception as _cr_err:
                            logger.debug("Crossref lookup failed for %s: %s", extracted_doi, _cr_err)
                    # Only fetch HTML if Crossref didn't give us refs.
                    if not crossref_refs:
                        await self.emit_progress("extracting", {
                            "message": f"Fetching {paper_source[:80]}…"
                        })
                        from refchecker.utils.url_utils import get_public_url
                        try:
                            # get_public_url validates the URL and every
                            # redirect target against the SSRF rules.
                            resp = await asyncio.to_thread(
                                get_public_url,
                                paper_source,
                                **{
                                    "headers": {
                                        # Springer/BMC/Elsevier gate HTML on
                                        # a User-Agent check — empty UA gets
                                        # a 403. Send a realistic browser UA.
                                        "User-Agent": (
                                            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) "
                                            "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                                            "Version/17.0 Safari/605.1.15 SourceVerifier/0.1.0"
                                        ),
                                        "Accept": "text/html,application/xhtml+xml",
                                    },
                                    "timeout": 30,
                                },
                            )
                            resp.raise_for_status()
                            html_text = resp.text
                        except Exception as _fetch_err:
                            raise SourceUnavailableError(f"Could not fetch URL: {_fetch_err}") from _fetch_err
                        try:
                            from bs4 import BeautifulSoup
                            soup = BeautifulSoup(html_text, "html.parser")
                            # Title: prefer citation_title meta over <title>.
                            for selector, attr in [
                                ('meta[name="citation_title"]', 'content'),
                                ('meta[property="og:title"]', 'content'),
                                ('meta[name="DC.Title"]', 'content'),
                                ('title', None),
                            ]:
                                el = soup.select_one(selector)
                                if el:
                                    val = el.get(attr) if attr else el.get_text(strip=True)
                                    if val and len(val) > 4:
                                        paper_title = val.strip()
                                        await update_title_if_needed(paper_title)
                                        break
                            # v0.7.54 (per ML review): broader publisher-
                            # specific selector list. BMC/Springer, Nature,
                            # Elsevier/ScienceDirect, Wiley, PMC each have
                            # their own ad/chrome class patterns that the
                            # generic list missed.
                            for noisy in soup.select(
                                "script, style, nav, header, footer, aside, "
                                "figure, figcaption, "
                                "[class*='cookie'], [class*='ad-'], "
                                "[role='navigation'], [role='banner'], [role='contentinfo'], "
                                "[aria-hidden='true'], "
                                # BMC / Springer
                                ".c-article-author-list, .c-article-info-details, "
                                ".c-pdf-download, .app-card-service, .c-pdf-button, "
                                ".c-article-recommendations, .c-article-metrics-bar, "
                                ".c-author-list, "
                                # Elsevier / ScienceDirect
                                ".PdfDownloadButton, .Banner, .Breadcrumbs, "
                                "#mathjax-container, .author-group, "
                                # Wiley
                                ".article-citation, .coversheet, .related-content, "
                                ".access-options, "
                                # PMC / NLM
                                ".usa-banner, .pmc-sidebar, .fm-citation, .figpopup, "
                                # generic
                                "[id*='supplementary']"
                            ):
                                noisy.decompose()
                            paper_text = extract_html_text(str(soup))
                        except Exception as _parse_err:
                            logger.warning("HTML parse failed (%s); using raw text", _parse_err)
                            paper_text = html_text
                        set_extraction_method('html')
                        # paper_text is set; the standard `_extract_references`
                        # call below (with v0.7.52's full-text LLM fallback)
                        # will find references regardless of explicit heading.
                else:
                    # Handle ArXiv URLs/IDs
                    arxiv_id = extract_arxiv_id_from_url(paper_source)
                    if not arxiv_id:
                        arxiv_id = paper_source  # Assume it's already an ID

                    await self.emit_progress("extracting", {
                        "message": f"Fetching ArXiv paper {arxiv_id}..."
                    })

                    # Download from ArXiv - run in thread to avoid blocking event loop.
                    # Newer arxiv lib (>=2.0) removed Search.results() — use the
                    # Client.results(search) idiom instead.
                    def fetch_arxiv():
                        return get_arxiv_paper_by_id(arxiv_id)
                    
                    paper = await asyncio.to_thread(fetch_arxiv)
                    if not paper:
                        raise SourceUnavailableError(f"ArXiv paper not found: {arxiv_id}")
                    paper_title = paper.title
                    await update_title_if_needed(paper_title)

                    # Try to get BibTeX content from ArXiv source files first
                    # This uses the .bbl file preference logic for papers with large .bib files
                    await self.emit_progress("extracting", {
                        "message": f"Checking ArXiv source for bibliography files..."
                    })
                    
                    bibtex_content = await asyncio.to_thread(get_bibtex_content, paper)
                    
                    if bibtex_content:
                        logger.info(f"Found BibTeX/BBL content from ArXiv source for {arxiv_id}")
                        # Save the bibliography content for later viewing
                        if self.bibliography_source_callback and self.check_id:
                            await self.bibliography_source_callback(self.check_id, bibtex_content, arxiv_id)
                        # Extract references from the BibTeX content (returns tuple)
                        result = await self._extract_references_from_bibtex(bibtex_content)
                        arxiv_source_references, extracted_method = result
                        set_extraction_method(extracted_method)
                        if arxiv_source_references:
                            logger.info(f"Extracted {len(arxiv_source_references)} references from ArXiv source files (method: {extraction_method})")
                        else:
                            logger.warning("Could not extract references from ArXiv source, falling back to PDF")
                    
                    # Fall back to PDF extraction if no references from source files
                    if not arxiv_source_references:
                        # Download PDF - run in thread (use cross-platform temp directory).
                        # arxiv lib's Result.download_pdf has been deprecated/removed in
                        # newer versions ("Use result.pdf_url directly"). Pull the URL
                        # off the Result and run it through our own downloader instead.
                        pdf_path = get_cached_artifact_path(self.cache_dir, paper_source, 'paper.pdf', create_dir=True)
                        if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
                            await asyncio.to_thread(download_arxiv_paper_pdf, paper, pdf_path, arxiv_id)

                        pdf_path_for_fallback = pdf_path
                        set_extraction_method('pdf')
                        # Extract text using the same CLI path for parity.
                        paper_text = await asyncio.to_thread(self._extract_pdf_text, pdf_path)
                    else:
                        # References came from the .bbl/.bib source files, so LLM
                        # reference extraction is skipped — but we still need the
                        # manuscript BODY for inline citation contexts AND the
                        # downstream body-text processing. Always extract the PDF (cached);
                        # Citation contexts are a core feature.
                        # This does not change the reference-extraction method.
                        try:
                            pdf_path = get_cached_artifact_path(self.cache_dir, paper_source, 'paper.pdf', create_dir=True)
                            if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
                                await asyncio.to_thread(download_arxiv_paper_pdf, paper, pdf_path, arxiv_id)
                            pdf_path_for_fallback = pdf_path
                            paper_text = await asyncio.to_thread(self._extract_pdf_text, pdf_path)
                            logger.info(
                                "Extracted PDF body text for citation contexts after %s source extraction (%d chars)",
                                extraction_method,
                                len(paper_text or ""),
                            )
                        except Exception as e:
                            logger.warning(
                                "Could not extract PDF body text for citation contexts after %s source extraction: %s",
                                extraction_method,
                                e,
                            )
                            paper_text = ""

            elif source_type == "file":
                set_extraction_method('file')
                await self.emit_progress("extracting", {
                    "message": "Extracting text from file..."
                })

                # Handle uploaded file - run PDF processing in thread
                if paper_source.lower().endswith('.pdf'):
                    pdf_processor = PDFProcessor()
                    pdf_path_for_fallback = paper_source
                    paper_text = await asyncio.to_thread(self._extract_pdf_text, paper_source)
                    
                    # Try to extract the paper title from the PDF
                    try:
                        extracted_title = await asyncio.to_thread(pdf_processor.extract_title_from_pdf, paper_source)
                        if extracted_title:
                            paper_title = extracted_title
                            await update_title_if_needed(paper_title)
                            logger.info(f"Extracted title from PDF: {paper_title}")
                    except Exception as e:
                        logger.warning(f"Could not extract title from PDF: {e}")
                elif paper_source.lower().endswith(('.tex', '.txt', '.bib')):
                    def read_file():
                        with open(paper_source, 'r', encoding='utf-8') as f:
                            return f.read()
                    paper_text = await asyncio.to_thread(read_file)
                    
                    # For .bib files, extract references directly using BibTeX parser
                    if paper_source.lower().endswith('.bib'):
                        logger.info("Processing uploaded .bib file as BibTeX")
                        refs_result = await self._extract_references_from_bibtex(paper_text)
                        if refs_result and refs_result[0]:
                            arxiv_source_references = refs_result[0]
                            set_extraction_method('bib')
                            logger.info(f"Extracted {len(arxiv_source_references)} references from .bib file")
                    # For .txt files, treat entire content as bibliography
                    # (matching CLI behavior for text files with no section header)
                    elif paper_source.lower().endswith('.txt'):
                        logger.info("Processing uploaded .txt file as plain text references")
                        cli_checker = _make_cli_checker(self.llm, self.extraction_mode)
                        refs = await asyncio.to_thread(cli_checker.parse_references, paper_text)
                        self._incomplete_extraction = cli_checker.incomplete_extraction
                        if refs:
                            arxiv_source_references = [_normalize_reference_fields(r) for r in refs]
                            set_extraction_method('text')
                            logger.info(f"Extracted {len(arxiv_source_references)} references from .txt file")
                else:
                    # Office/markup uploads arrive here only when their text
                    # conversion failed, e.g. a damaged DOCX.
                    raise UnreadableFileError(
                        "The file could not be read. It may be damaged or not match its file type."
                    )
            elif source_type == "text":
                await self.emit_progress("extracting", {
                    "message": "Preparing pasted text..."
                })
                # paper_source is now a file path - read the actual text content
                if os.path.exists(paper_source):
                    def read_text_file():
                        with open(paper_source, 'r', encoding='utf-8') as f:
                            return f.read()
                    paper_text = await asyncio.to_thread(read_text_file)
                    # Stored at check creation already; only tell the UI (B12).
                    # Derived only from a read paste file, never from a stale path.
                    paper_title = derive_pasted_text_title(paper_text)
                    if paper_title != PASTED_TEXT_TITLE:
                        await self.emit_progress("title_updated", {"paper_title": paper_title})
                else:
                    # Fallback: paper_source is the actual text (legacy behavior)
                    paper_text = paper_source
                    paper_title = PASTED_TEXT_TITLE
                set_extraction_method('text')
                
                # Check if the pasted text is LaTeX thebibliography format (.bbl)
                if '\\begin{thebibliography}' in paper_text and '\\bibitem' in paper_text:
                    logger.info("Detected LaTeX thebibliography format in pasted text")
                    # Use the BibTeX extraction method instead
                    refs_result = await self._extract_references_from_bibtex(paper_text)
                    if refs_result and refs_result[0]:
                        arxiv_source_references = refs_result[0]
                        set_extraction_method('bbl')  # Mark as bbl extraction
                        logger.info(f"Extracted {len(arxiv_source_references)} references from pasted .bbl content")
                # Check if the pasted text is BibTeX format (@article, @misc, @inproceedings, etc.)
                elif re.search(r'@\s*(article|book|inproceedings|incollection|misc|techreport|phdthesis|mastersthesis|conference|inbook|proceedings)\s*\{', paper_text, re.IGNORECASE):
                    logger.info("Detected BibTeX format in pasted text")
                    refs_result = await self._extract_references_from_bibtex(paper_text)
                    if refs_result and refs_result[0]:
                        arxiv_source_references = refs_result[0]
                        set_extraction_method('bib')  # Mark as bib extraction
                        logger.info(f"Extracted {len(arxiv_source_references)} references from pasted BibTeX content")
                # Fallback: Try BibTeX parsing anyway for partial/malformed content
                # This handles cases like incomplete paste, or BibTeX-like content without standard entry types
                elif any(marker in paper_text for marker in ['title={', 'author={', 'year={', 'eprint={', '@']):
                    logger.info("Detected possible BibTeX-like content, attempting parse")
                    refs_result = await self._extract_references_from_bibtex(paper_text)
                    if refs_result and refs_result[0]:
                        arxiv_source_references = refs_result[0]
                        set_extraction_method('bib')
                        logger.info(f"Extracted {len(arxiv_source_references)} references from partial BibTeX content")
                    else:
                        logger.warning("BibTeX-like content detected but parsing failed, will try LLM extraction")
                # For plain text without any structured format markers, treat
                # the entire text as bibliography content (matching CLI behavior
                # for .txt files).  This avoids find_bibliography_section failing
                # on text that has no "References" section header.
                if not arxiv_source_references:
                    logger.info("Plain text input — treating entire text as bibliography")
                    cli_checker = _make_cli_checker(self.llm, self.extraction_mode)
                    refs = await asyncio.to_thread(cli_checker.parse_references, paper_text)
                    self._incomplete_extraction = cli_checker.incomplete_extraction
                    if refs:
                        arxiv_source_references = [_normalize_reference_fields(r) for r in refs]
                        set_extraction_method('text')
                        logger.info(f"Extracted {len(arxiv_source_references)} references from plain text")
            else:
                raise ValueError(f"Unsupported source type: {source_type}")

            # Step 2: Extract references (check disk cache first)
            references = cached_bibliography(self.cache_dir, paper_source, bibliography_cache_identity)
            _from_cache = references is not None
            if _from_cache:
                self._incomplete_extraction = None  # only complete lists are cached
                set_extraction_method('cache')
                logger.info(f"Cache hit: loaded {len(references)} references for {paper_source}")
            else:
                await self.emit_progress("extracting", {
                    "message": "Extracting references from paper...",
                    "paper_title": paper_title,
                    "extraction_method": extraction_method
                })

                # Use ArXiv source references if available, otherwise extract from text
                if arxiv_source_references:
                    references = arxiv_source_references
                    logger.info(f"Using {len(references)} references from ArXiv source files (method: {extraction_method})")
                else:
                    if pdf_path_for_fallback:
                        references, pdf_method = await self._extract_references_from_pdf(
                            pdf_path_for_fallback,
                            paper_text,
                            failure_message=(
                                "No parser, LLM, or GROBID service could extract "
                                "references from this PDF."
                            ),
                        )
                        set_extraction_method(pdf_method)
                    else:
                        references = await self._extract_references(paper_text)
                        if self._last_reference_parser_method:
                            set_extraction_method(self._last_reference_parser_method)

                # Save to disk cache. Done BEFORE citation-context
                # attachment so cached bibliographies stay compact (a
                # paragraph-of-text per ref bloats the cache and ties
                # the cache to the specific paper body, defeating its
                # cross-rerun share). A list with gaps is read again next time.
                if references and not self._incomplete_extraction:
                    cache_bibliography(self.cache_dir, paper_source, references, bibliography_cache_identity)

            # Citation context attachment runs on BOTH cache-hit and
            # cache-miss paths so the UI always shows the inline "cited
            # in: …" sentence per ref. Before v0.7.37 this whole block
            # lived inside the `else` (cache-miss branch) — re-running
            # the same .docx returned cached refs that had never had
            # contexts attached, and the References tab showed no
            # citation sentences. The function is cheap (regex over the
            # body text, no LLM), idempotent on refs that already have
            # contexts, and a no-op when paper_text is empty.
            # If references were read from a structured source (Crossref DOI,
            # .bbl/.bib) so paper_text is empty, but the manuscript PDF is still
            # fetchable (e.g. an open-access PDF URL), download + extract the body
            # now — so the inline citation CONTEXTS below get the article text.
            # URL/DOI checks may otherwise have no body text for citation
            # contexts. The fetch is cached, so the cost is paid once.
            if not (paper_text or "").strip():
                fetched_body = await self._fetch_body_text(paper_source)
                if fetched_body:
                    paper_text = fetched_body
                    logger.info("Recovered %d chars of body text for citation contexts (source=%s)", len(fetched_body), extraction_method)
                else:
                    # No body text anywhere → citation contexts can't run.
                    # Make it visible instead of silently dropping every context.
                    logger.warning("No body text available for citation contexts (source=%s, refs=%d) — inline 'cited in' contexts will be empty for this article", extraction_method, len(references or []))
            # The converter keeps the original next to its generated text.
            docx_source = (
                Path(paper_source).with_suffix("")
                if source_type == "file" and paper_source.lower().endswith(".docx.txt") else None
            )
            if docx_source is not None and docx_source.is_file():
                citation_order = await asyncio.to_thread(_audit_docx_citations, docx_source, references)
            elif source_type == "file" and (original := _converted_original(paper_source)):
                citation_order = await asyncio.to_thread(_audit_converted_citations, original, paper_text, references)
            elif (
                source_type == "file" and paper_source.lower().endswith((".bib", ".txt"))
                or source_type == "text" and bibliography_source_kind in {"bib", "bbl"}
            ):
                citation_order = await asyncio.to_thread(audit_citation_numbering, "", references)
            else:
                citation_order = await asyncio.to_thread(audit_citation_numbering, paper_text, references)
            # Standalone BibTeX contains bibliography fields, not a manuscript body.
            # Keep paper_text for the original document view; URL checks may still have a real PDF body.
            standalone_bib = source_type == 'file' and paper_source.lower().endswith('.bib')
            # Both scans grow with text × references: keep them off the event loop.
            context_text = '' if standalone_bib else (
                await asyncio.to_thread(_citing_text, paper_text) if source_type in {'text', 'url'} else paper_text)
            await asyncio.to_thread(_attach_citation_contexts, references, context_text)
            _ctx_attached = sum(1 for r in (references or []) if r.get("citation_context"))
            logger.info(
                "Citation contexts: %d/%d refs got an inline sentence (context_text=%d chars, from_cache=%s)",
                _ctx_attached, len(references or []), len(context_text or ""), _from_cache,
            )

            # LLM fallback for citation contexts. When the
            # regex-based attachment caught fewer than 30% of refs
            # AND we have an LLM configured AND paper_text exists,
            # ask the LLM to identify where each missed ref is
            # cited. Soft-fails: an LLM error doesn't block the
            # check from completing — the user just sees fewer
            # contexts. Skipped on cache-hit if every ref already
            # has a context (no work to do).
            try:
                total_refs_for_ctx = len(references or [])
                if (
                    total_refs_for_ctx > 0
                    and _ctx_attached / max(1, total_refs_for_ctx) < 0.3
                    and self.llm
                    and context_text and len(context_text) > 500
                ):
                    added = await self._attach_citation_contexts_via_llm(
                        references, context_text,
                    )
                    if added:
                        logger.info(
                            "Citation contexts (LLM fallback): added %d more refs (total now %d/%d)",
                            added, _ctx_attached + added, total_refs_for_ctx,
                        )
            except Exception as e:
                logger.debug("LLM citation-context fallback skipped: %s", e)


            if provider_health_task is not None:
                try:
                    await asyncio.wait_for(provider_health_task, timeout=30)
                except Exception:
                    logger.warning("Database health check did not finish", exc_info=True)

            if not references:
                # Diagnostic: log every signal that helps explain why
                # extraction returned empty. v0.7.51 added this after
                # a user reported "can't extract references at all" —
                # without these breadcrumbs we couldn't tell whether it
                # was a missing LLM key, a paper-text extraction
                # failure, or a real bibliography-less document.
                logger.warning(
                    "No references extracted: paper_text=%d chars, "
                    "extraction_method=%s, llm_available=%s, "
                    "arxiv_source_count=%s",
                    len(paper_text or ""),
                    extraction_method,
                    bool(self.llm),
                    len(arxiv_source_references) if arxiv_source_references else None,
                )
                detail_msg = "No references could be extracted from this paper."
                if not self.llm and extraction_method in ('pdf', 'file', 'text'):
                    detail_msg += " No LLM is configured — set one up in Settings → LLM provider to enable LLM-assisted extraction."
                elif not paper_text or len(paper_text or "") < 200:
                    detail_msg += " The file's text content looks empty or too short."
                await self.emit_progress("completed", {
                    "total_refs": 0,
                    "errors_count": 0,
                    "warnings_count": 0,
                    "suggestions_count": 0,
                    "unverified_count": 0,
                    "verified_count": 0,
                    "extraction_method": extraction_method,
                    "message": detail_msg,
                    "check_id": self.check_id,
                })
                no_ref_result = {
                    "paper_title": paper_title,
                    "paper_source": paper_source,
                    "extraction_method": extraction_method,
                    "bibliography_source_kind": bibliography_source_kind,
                    "references": [],
                    "citation_order": citation_order,
                    "provider_health": self.provider_health,
                    "summary": {
                        "total_refs": 0,
                        "errors_count": 0,
                        "warnings_count": 0,
                        "suggestions_count": 0,
                        "unverified_count": 0,
                        "verified_count": 0
                    }
                }
                return no_ref_result

            # Step 3: Check references in parallel (like CLI)
            # total_refs MUST reflect the real, final reference count — this is
            # the authoritative count the whole progress stream divides by. It
            # is recomputed from len(references) here (after all extraction /
            # de-dup / merge passes have run) so processed can never overshoot
            # an early estimate and push the bar past 100% ("28/23 · 122%").
            references = [mark_url_reference(ref) for ref in ensure_reference_uids(references)]
            total_refs = len(references)
            await self.emit_progress("references_extracted", {
                "total_refs": total_refs,
                "extraction_method": extraction_method,
                "incomplete_extraction": self._incomplete_extraction,
                "references": [
                    {
                        "index": idx,
                        "ref_uid": ref["ref_uid"],
                        # The printed bibliography label is not the stream index.
                        "entry_number": ref.get("entry_number"),
                        "title": ref.get("title") or ref.get("cited_url") or ref.get("url") or "Unknown Title",
                        "authors": ref.get("authors", []),
                        "year": ref.get("year"),
                        "venue": ref.get("venue"),
                        "cited_url": ref.get("cited_url") or ref.get("url")
                    }
                    for idx, ref in enumerate(references, 1)
                ]
            })
            limiter = create_limiter()
            await self.emit_progress("progress", {
                "current": 0,
                "total": total_refs,
                "message": f"Checking {total_refs} references..."
            })


            if getattr(self, "progress_callback", None):
                self._database_progress = ScanDatabaseProgress(self.emit_progress)

            # Process references in parallel.
            # `extraction_method` is the bibliography-extraction stage we
            # took (bbl / bib / pdf / file / text / llm / cache / None).
            # _check_references_parallel uses it for the Summary chip's
            # Regex-vs-LLM split. Pass it explicitly — earlier the method
            # read it as a closure-free free name and crashed with
            # NameError on every text-paste run.
            results, errors_count, warnings_count, suggestions_count, unverified_count, verified_count, refs_with_errors, refs_with_warnings_only, refs_with_suggestions_only, refs_verified = \
                await self._check_references_parallel(references, total_refs, extraction_method=extraction_method)

            # Per-stage extraction counts for the Summary chip. Deterministic
            # parsers count as regex and the LLM extractor counts as llm.
            # Deterministic / structural extraction stages all bucket as
            # "regex" for the Summary chip. The LLM bucket is reserved for
            # paths that actually invoke the LLM extractor.
            _regex_methods = {"bbl", "bib", "regex", "grobid", "text", "pdf", "file"}
            if extraction_method == "llm":
                regex_count = 0
                llm_count = total_refs
            elif extraction_method in _regex_methods:
                regex_count = total_refs
                llm_count = 0
            else:
                # 'cache' / None — we don't know the split. Attribute to
                # regex so the chip isn't a confusing all-zero display.
                regex_count = total_refs
                llm_count = 0

            # Step 4: Return final results
            # Reconcile the reported total to the REAL final reference count.
            # `results` is the verified reference list actually streamed to the
            # UI; if it ever carries more entries than the early `total_refs`
            # estimate (de-dup/merge/re-extraction), raise the total so
            # processed_refs == total_refs and progress lands exactly at 100%
            # rather than overshooting.
            final_total_refs = max(total_refs, len(results))
            final_result = {
                "paper_title": paper_title,
                "paper_source": paper_source,
                "extraction_method": extraction_method,
                "bibliography_source_kind": bibliography_source_kind,
                "references": results,
                "citation_order": citation_order,
                "incomplete_extraction": self._incomplete_extraction,
                "provider_health": self.provider_health,
                "summary": {
                    "total_refs": final_total_refs,
                    "processed_refs": final_total_refs,
                    "errors_count": errors_count,
                    "warnings_count": warnings_count,
                    "suggestions_count": suggestions_count,
                    "unverified_count": unverified_count,
                    "regex_count": regex_count,
                    "llm_count": llm_count,
                    "verified_count": verified_count,
                    "refs_with_errors": refs_with_errors,
                    "refs_with_warnings_only": refs_with_warnings_only,
                    "refs_with_suggestions_only": refs_with_suggestions_only,
                    "refs_verified": refs_verified,
                    "progress_percent": 100.0,
                    "extraction_method": extraction_method
                }
            }


            if getattr(self, "_database_progress", None) is not None:
                await self._database_progress.close()
            await self.emit_progress("completed", {**final_result["summary"], "check_id": self.check_id, "paper_title": paper_title})

            return final_result

        except Exception as e:
            if getattr(self, "_database_progress", None) is not None:
                await self._database_progress.abort()
            message = without_key(str(e), getattr(self, "api_key", None))
            logger.error("Error checking paper: %s\n%s", message, without_key(traceback.format_exc(), getattr(self, "api_key", None)))
            await self.emit_progress("error", {
                "message": message,
                "details": type(e).__name__
            })
            raise
        finally:
            if getattr(self, "_database_progress", None) is not None:
                await self._database_progress.abort()
                self._database_progress = None
            if provider_health_task is not None and not provider_health_task.done():
                provider_health_task.cancel()
                await asyncio.gather(provider_health_task, return_exceptions=True)

    async def _download_and_extract_pdf_body(self, url: str) -> str:
        """Download a single URL and, if it is a PDF, extract its text.

        Returns "" for non-PDF (HTML/paywall) responses or any failure. Caches
        the downloaded PDF under the artifact cache so repeat runs are cheap.
        Never raises.
        """
        try:
            src = openreview_pdf_address(str(url or "").strip())
            if not src.lower().startswith(("http://", "https://")):
                return ""
            pdf_path = get_cached_artifact_path(self.cache_dir, src, "paper_body.pdf", create_dir=True)
            if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
                from refchecker.utils.url_utils import get_public_url
                resp = await asyncio.to_thread(
                    get_public_url, src,
                    headers={
                        # Some publishers (Springer/BMC) 403 a bare UA; send a
                        # realistic browser UA while still identifying ourselves.
                        "User-Agent": (
                            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) "
                            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
                            "Safari/605.1.15 SourceVerifier/0.1.0 (mailto:moniriario@gmail.com)"
                        ),
                        "Accept": "application/pdf,*/*",
                    },
                    timeout=60,
                )
                if resp.status_code != 200:
                    return ""
                content = resp.content or b""
                ctype = (resp.headers.get("Content-Type") or "").lower()
                is_pdf = content[:5] == b"%PDF-" or "pdf" in ctype or src.lower().endswith(".pdf")
                if not is_pdf:
                    return ""  # HTML / paywalled — let the honest "no body" message stand
                with open(pdf_path, "wb") as fh:
                    fh.write(content)
            text = await asyncio.to_thread(self._extract_pdf_text, pdf_path)
            logger.info("Document body fetch: extracted %d chars from %s", len(text or ""), src)
            return text or ""
        except Exception as exc:  # noqa: BLE001
            logger.warning("Document body fetch failed for %s: %s", url, exc)
            return ""

    async def _resolve_doi_to_pdf_urls(self, doi: str) -> List[str]:
        """Resolve a DOI to candidate open-access PDF URLs (best-effort).

        Tries Crossref `message.link[content-type=application/pdf]` first
        (deterministic, no key), then Unpaywall `best_oa_location.url_for_pdf`.
        Returns an ordered, de-duplicated list of URLs to try. Never raises.
        """
        urls: List[str] = []
        doi_path = doi_request_path(doi)
        if not doi_path:
            return urls
        try:
            import requests as _req
            try:
                cr = await asyncio.to_thread(
                    provider_http.get,
                    f"https://api.crossref.org/works/{doi_path}",
                    headers={"User-Agent": "SourceVerifier/0.1.0 (mailto:moniriario@gmail.com)"},
                    timeout=15,
                )
                if cr.status_code == 200:
                    msg = (cr.json() or {}).get("message", {}) or {}
                    for link in (msg.get("link") or []):
                        if not isinstance(link, dict):
                            continue
                        if "pdf" in str(link.get("content-type", "")).lower():
                            u = link.get("URL")
                            if u:
                                urls.append(u)
            except Exception as _cr_err:  # noqa: BLE001
                logger.debug("Crossref PDF-link lookup failed for %s: %s", doi, _cr_err)
            try:
                uw = await asyncio.to_thread(
                    _req.get,
                    f"https://api.unpaywall.org/v2/{doi_path}?email=moniriario@gmail.com",
                    timeout=20,
                )
                if uw.status_code == 200:
                    loc = (uw.json() or {}).get("best_oa_location") or {}
                    pdf = loc.get("url_for_pdf")
                    if pdf:
                        urls.append(pdf)
            except Exception as _uw_err:  # noqa: BLE001
                logger.debug("Unpaywall lookup failed for %s: %s", doi, _uw_err)
        except Exception as exc:  # noqa: BLE001
            logger.warning("DOI->PDF resolution failed for %s: %s", doi, exc)
        # De-dup, preserve order.
        seen = set()
        ordered: List[str] = []
        for u in urls:
            if u and u not in seen:
                seen.add(u)
                ordered.append(u)
        return ordered

    async def _fetch_body_text(self, paper_source: Optional[str]) -> str:
        """Best-effort fetch of the manuscript body when references came from a
        structured source (Crossref DOI / .bbl) so paper_text is empty.

        Covers every input "page type" that otherwise yields no body text:
          • a direct PDF link (open-access publisher PDF URL) — download it;
          • a DOI link or a bare DOI (`10.xxxx/…`, `doi.org/…`) — resolve the
            DOI to an open-access PDF via Crossref/Unpaywall, then download it;
          • a publisher landing-page URL that embeds a DOI — same DOI path.
        HTML/paywalled bodies are intentionally NOT scraped here (unreliable),
        so closed-access inputs correctly fall back to the honest "no body
        text available" message. Never raises.
        """
        try:
            src = str(paper_source or "").strip()
            if not src:
                return ""

            # 1) Direct PDF URL (the common "paste a PDF link" case).
            if src.lower().startswith(("http://", "https://")):
                text = await self._download_and_extract_pdf_body(src)
                if text.strip():
                    return text

            # 2) DOI input (bare `10.xxxx/…`, a doi.org link, or a publisher
            #    URL that embeds a DOI) — resolve to an OA PDF and download it.
            import re as _re_doi
            doi_match = _re_doi.search(r"10\.\d{4,9}/[^\s?#&]+", src)
            doi = doi_match.group(0).rstrip(".,;)]}'\"") if doi_match else None
            if doi:
                for pdf_url in await self._resolve_doi_to_pdf_urls(doi):
                    text = await self._download_and_extract_pdf_body(pdf_url)
                    if text.strip():
                        logger.info("Document body: resolved DOI %s -> %s", doi, pdf_url)
                        return text
            return ""
        except Exception as exc:  # noqa: BLE001
            logger.warning("Document body fallback failed: %s", exc)
            return ""

    def _parse_llm_reference(self, ref_string: str) -> Optional[Dict[str, Any]]:
        """Parse a single LLM reference string into a structured dict.
        
        LLM returns strings in format: Authors#Title#Venue#Year#URL
        Authors are separated by asterisks (*).
        Also handles plain text references that don't follow the format.
        """
        import re
        
        if not ref_string:
            return None
        
        # If it's already a dict, return as-is
        if isinstance(ref_string, dict):
            return ref_string
            
        if not isinstance(ref_string, str):
            ref_string = str(ref_string)
        
        ref_string = ref_string.strip()
        if not ref_string:
            return None
        
        # Skip LLM explanatory responses (not actual references)
        skip_patterns = [
            r'^I cannot extract',
            r'^No valid.*references',
            r'^This text (does not|doesn\'t) contain',
            r'^The (provided|given) text',
            r'^I was unable to',
            r'^There are no.*references',
            r'^I don\'t see any',
            r'^Unable to extract',
            r'^No references found',
            r'^This appears to be',
            r'^This section',
            r'^The text (appears|seems) to',
        ]
        for pattern in skip_patterns:
            if re.match(pattern, ref_string, re.IGNORECASE):
                logger.debug(f"Skipping LLM explanatory text: {ref_string[:60]}...")
                return None
        
        # Check if this looks like a citation key (e.g., "JLZ+22", "ZNIS23")
        # Citation keys are typically short alphanumeric strings, possibly with + or -
        citation_key_pattern = r'^[A-Za-z]+[+\-]?\d{2,4}$'
        is_citation_key = bool(re.match(citation_key_pattern, ref_string.replace('#', '').replace(' ', '')))
        
        # Check if it follows the # format
        parts = ref_string.split('#')
        
        if len(parts) >= 2:
            # Parse parts: Authors#Title#Venue#Year#URL
            authors_str = parts[0].strip() if len(parts) > 0 else ''
            title = parts[1].strip() if len(parts) > 1 else ''
            venue = parts[2].strip() if len(parts) > 2 else ''
            year_str = parts[3].strip() if len(parts) > 3 else ''
            url = parts[4].strip() if len(parts) > 4 else ''
            
            # Check if this is a malformed reference (citation key with empty fields)
            # If most fields are empty and authors looks like a citation key, skip it
            non_empty_fields = sum(1 for f in [title, venue, year_str, url] if f)
            authors_is_citation_key = bool(re.match(citation_key_pattern, authors_str.replace(' ', '')))
            
            if non_empty_fields == 0 and authors_is_citation_key:
                # This is just a citation key, not a real reference - skip it
                logger.debug(f"Skipping malformed reference (citation key only): {ref_string}")
                return None
            
            # Also skip if title is just a citation key or year
            if title and re.match(citation_key_pattern, title.replace(' ', '')):
                logger.debug(f"Skipping reference with citation key as title: {ref_string}")
                return None
            
            # Skip if title looks like it's just a year
            if title and re.match(r'^\d{4}$', title.strip()):
                logger.debug(f"Skipping reference with year as title: {ref_string}")
                return None
            
            # Parse authors (separated by *)
            authors = []
            if authors_str:
                # Don't treat citation keys as authors
                if not authors_is_citation_key:
                    authors = [a.strip() for a in authors_str.split('*') if a.strip()]
            
            # Parse year as integer
            year_int = None
            if year_str:
                year_match = re.search(r'\b(19|20)\d{2}\b', year_str)
                if year_match:
                    year_int = int(year_match.group())
            
            # Ensure we have a valid title - don't use the raw string if it's mostly separators
            if not title:
                # If there's no title and no meaningful content, skip this reference
                if non_empty_fields == 0:
                    return None
                # Otherwise try to clean up the raw string for display
                clean_raw = ref_string.replace('#', ' ').strip()
                clean_raw = re.sub(r'\s+', ' ', clean_raw)
                title = clean_raw[:100] if len(clean_raw) > 100 else clean_raw
            
            return {
                'title': title,
                'authors': authors,
                'year': year_int,
                'venue': venue or None,
                'url': url or None,
                'raw_text': ref_string
            }
        else:
            # Not in expected format, parse as plain text reference
            
            # Skip very short strings (likely citation keys or garbage)
            if len(ref_string) < 15:
                logger.debug(f"Skipping short string: {ref_string}")
                return None
            
            # Try to extract structured data from plain text
            title = ref_string
            authors = []
            year_int = None
            venue = None
            url = None
            
            # Try to extract year from plain text
            year_match = re.search(r'\b(19|20)\d{2}\b', ref_string)
            if year_match:
                year_int = int(year_match.group())
            
            # Try to extract URL from plain text
            url_match = re.search(r'https?://[^\s]+', ref_string)
            if url_match:
                url = url_match.group()
            
            # Clean up title - remove year and URL if found
            if year_match:
                title = title.replace(year_match.group(), '').strip()
            if url_match:
                title = title.replace(url_match.group(), '').strip()
            
            # Remove common delimiters from start/end
            title = title.strip('.,;:-() ')
            
            return {
                'title': title if title else ref_string[:100],
                'authors': authors,
                'year': year_int,
                'venue': venue,
                'url': url,
                'raw_text': ref_string
            }

    async def _extract_reference(self, paper_text: str, reference_number, *, pdf_path=None):
        """Re-extract a selected entry through the shared core parser."""
        cli_checker = _make_cli_checker(self.llm, self.extraction_mode)

        def extract():
            bibliography = cli_checker.find_bibliography_section(paper_text)
            if not pdf_path:
                return cli_checker.parse_reference_entry(bibliography, reference_number)
            try:
                reference = cli_checker.parse_reference_entry(bibliography, reference_number)
            except ValueError as exc:
                error = exc
                reference = None
            else:
                error = None
            references = [reference] if reference else []
            ground_pdf_references(
                references, paper_text, pdf_path=pdf_path, extraction_mode=self.extraction_mode,
                bibliography_text=bibliography, reference_numbers=[reference_number],
            )
            if references:
                return references[0]
            if error:
                raise error
            return None

        reference = await asyncio.to_thread(extract)
        return _normalize_reference_fields(reference) if reference else None

    async def _extract_references_for_reverification(self, paper_text, reference_numbers, *, pdf_path=None):
        """Reuse one fresh source parse and repair only selected source entries."""
        cli_checker = _make_cli_checker(self.llm, self.extraction_mode)
        bibliography = await asyncio.to_thread(cli_checker.find_bibliography_section, paper_text)
        entries = cli_checker._split_numbered_reference_entries(bibliography, include_invalid=True)
        if not entries:
            references = await self._extract_references(paper_text)
            if pdf_path:
                await asyncio.to_thread(
                    ground_pdf_references, references, paper_text, pdf_path=pdf_path,
                    bibliography_text=bibliography, reference_numbers=reference_numbers,
                    extraction_mode=self.extraction_mode,
                )
            return references, []
        parsed = []
        if self.extraction_mode == 'cascade':
            parsed = await asyncio.to_thread(cli_checker._parse_references_regex, '\n'.join(entries))
        references, failures = [], []

        def extract(number):
            return cli_checker.parse_reference_entry(bibliography, number, parsed_references=parsed)

        for position, number in enumerate(reference_numbers):
            if self.cancel_event and self.cancel_event.is_set():
                from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled
                raise VerificationCancelled('Reference re-extraction cancelled')
            try:
                reference = await asyncio.to_thread(extract, number)
                if reference:
                    references.append(_normalize_reference_fields(reference))
                else:
                    failures.append({'index': number, 'message': 'Source entry could not be located safely.'})
            except Exception as exc:
                failures.append({'index': number, 'message': str(exc)})
            await self.emit_progress('extracting', {
                'message': f'Re-extracting flagged references ({position + 1}/{len(reference_numbers)})…',
            })
        if pdf_path:
            await asyncio.to_thread(
                ground_pdf_references, references, paper_text, pdf_path=pdf_path,
                bibliography_text=bibliography, reference_numbers=reference_numbers,
                extraction_mode=self.extraction_mode,
            )
            recovered = {reference.get('entry_number') for reference in references}
            failures = [failure for failure in failures if failure['index'] not in recovered]
            references = [_normalize_reference_fields(reference) for reference in references]
        return references, failures

    async def _extract_references(self, paper_text: str) -> List[Dict[str, Any]]:
        """Extract references using the same pipeline/order as the CLI."""
        try:
            cli_checker = _make_cli_checker(self.llm, self.extraction_mode)

            # Step 1: find bibliography section (CLI logic) - run in thread
            await self.emit_progress("extracting", {
                "message": "Finding bibliography section..."
            })
            bib_section = await asyncio.to_thread(cli_checker.find_bibliography_section, paper_text)
            if not bib_section:
                # v0.7.52: heading-finder fallback. The regex-based
                # `find_bibliography_section` looks for "References" /
                # "Bibliography" / "Works Cited" headings, but a lot of
                # .docx files (especially Word-converted case reports
                # and journal manuscripts) lack a clean heading — the
                # references just follow the body text. Old behaviour:
                # silently return []. New: fall through to the LLM with
                # the whole paper text, which can find the
                # bibliography from the citation-marker pattern even
                # without a header anchor. Costs more tokens but lets
                # the extraction succeed instead of failing.
                if self.llm and paper_text and len(paper_text) > 300:
                    logger.info(
                        "No bibliography heading found in %d-char paper; "
                        "falling back to LLM-over-full-text extraction",
                        len(paper_text),
                    )
                    await self.emit_progress("extracting", {
                        "message": "No bibliography heading found — using LLM to extract references from the full text…"
                    })
                    bib_section = paper_text
                else:
                    logger.warning(
                        "Could not find bibliography section in paper "
                        "(paper_text=%d chars, llm_available=%s)",
                        len(paper_text or ""), bool(self.llm),
                    )
                    await self.emit_progress("extracting", {
                        "message": "Could not find bibliography section in paper. Configure an LLM in Settings → LLM provider to enable header-free extraction."
                    })
                    return []

            logger.info(f"Found bibliography section ({len(bib_section)} chars)")
            await self.emit_progress("extracting", {
                "message": "Found bibliography section. Parsing references..."
            })

            # Create a thread-safe callback to emit chunk progress back to the event loop
            loop = asyncio.get_event_loop()

            def _chunk_progress(completed: int, total: int):
                if total > 1:
                    asyncio.run_coroutine_threadsafe(
                        self.emit_progress("extracting", {
                            "message": f"Extracting references via LLM (chunk {completed}/{total})..."
                        }),
                        loop,
                    )

            # Step 2: parse references (CLI logic, including LLM and post-processing) - run in thread.
            refs = await asyncio.to_thread(
                cli_checker.parse_references, bib_section, progress_callback=_chunk_progress,
            )
            self._last_reference_parser_method = cli_checker.last_reference_parser_method
            self._incomplete_extraction = cli_checker.incomplete_extraction
            if cli_checker.fatal_error:
                logger.error("Reference parsing failed (CLI fatal_error)")
                return []
            if refs:
                logger.info(f"Extracted {len(refs)} references via CLI parser")
                # DEBUG: Log problematic references where year looks like title
                for idx, ref in enumerate(refs):
                    title = ref.get('title', '')
                    if title and (title.isdigit() or len(title) < 10):
                        debug_log(f"PARSE ISSUE ref {idx+1}: title='{title}' authors={ref.get('authors', [])[:2]} year={ref.get('year')}")
                # Normalize field names (journal -> venue)
                refs = [_normalize_reference_fields(ref) for ref in refs]
                return refs

            logger.warning("No references could be extracted")
            return []
        except Exception as e:
            error_msg = without_key(str(e), getattr(self, "api_key", None))
            logger.error(f"Error extracting references: {error_msg}")
            # Surface quota/rate-limit errors clearly so the user knows why extraction failed
            error_lower = error_msg.lower()
            if "429" in error_msg or "quota" in error_lower or "rate" in error_lower or "exceeded" in error_lower:
                user_msg = "LLM API quota exceeded — your API key is valid but the account has insufficient quota. Check your billing details."
            elif "401" in error_msg or "unauthorized" in error_lower:
                user_msg = "LLM API key is invalid or expired. Please update your API key in Settings."
            else:
                user_msg = f"Failed to extract references: {error_msg}"
            # Emit error to frontend
            await self.emit_progress("error", {
                "message": user_msg,
                "details": type(e).__name__
            })
            raise

    async def _extract_references_from_pdf(
        self,
        pdf_path: str,
        paper_text: str,
        *,
        failure_message: Optional[str] = None,
    ) -> tuple[List[Dict[str, Any]], Optional[str]]:
        """Run the shared, validated PDF cascade.

        A non-empty GROBID response is only a candidate: it must pass strict
        per-reference validation and, for numbered bibliographies, match the
        count visible in the extracted text.  Weak candidates continue through
        the same deterministic/LLM parser used by CLI and bulk.  If no better
        parser is available, the GROBID candidate remains a best-effort fallback.

        Both the initial WebUI check and per-reference document re-extraction
        call this method so they cannot silently choose different PDF parsers.
        """
        cli_checker = _make_cli_checker(self.llm, self.extraction_mode)
        bibliography_text = await asyncio.to_thread(
            cli_checker.find_bibliography_section, paper_text
        )
        if self.extraction_mode == 'llm-only':
            references = await self._extract_references(paper_text)
            await asyncio.to_thread(
                ground_pdf_references, references, paper_text, pdf_path=pdf_path,
                bibliography_text=bibliography_text, extraction_mode=self.extraction_mode,
            )
            return references, self._last_reference_parser_method or 'llm'

        from refchecker.utils.extraction_quality import (
            merge_grounded_reference_candidates,
            strict_numbered_text_candidate,
        )
        deterministic_candidate, expected_count = await asyncio.to_thread(
            strict_numbered_text_candidate,
            cli_checker,
            bibliography_text,
        )

        grobid_candidate = None
        grobid_error = None
        try:
            grobid_candidate, _ = await asyncio.to_thread(
                extract_pdf_references_with_grobid_fallback,
                pdf_path=pdf_path,
                llm_available=bool(self.llm),
                extraction_mode=self.extraction_mode,
                failure_message=failure_message,
                return_weak_candidate=True,
            )
        except ValueError as exc:
            # A deterministic text parse can still succeed when GROBID is not
            # installed, so defer this error until all cheap options are tried.
            grobid_error = exc

        if grobid_candidate:
            from refchecker.utils.text_utils import validate_parsed_references

            validation = await asyncio.to_thread(
                validate_parsed_references,
                grobid_candidate,
                require_all=True,
                expected_count=expected_count,
            )
            if validation['is_valid']:
                if deterministic_candidate:
                    grobid_candidate = merge_grounded_reference_candidates(
                        grobid_candidate, deterministic_candidate,
                    )
                attach_bibliography_sources(grobid_candidate, bibliography_text, 'grobid')
                await asyncio.to_thread(
                    ground_pdf_references, grobid_candidate, paper_text, pdf_path=pdf_path,
                    bibliography_text=bibliography_text, extraction_mode=self.extraction_mode,
                )
                return [_normalize_reference_fields(ref) for ref in grobid_candidate], 'grobid'
            logger.info(
                "GROBID candidate rejected by PDF cascade (quality %.2f, "
                "parsed=%d, expected=%s, bad=%d)",
                validation['quality_score'],
                len(grobid_candidate),
                expected_count,
                len(validation['invalid_indices']),
            )

        parsed_references = await self._extract_references(paper_text)
        await asyncio.to_thread(
            ground_pdf_references, parsed_references, paper_text, pdf_path=pdf_path,
            bibliography_text=bibliography_text, extraction_mode=self.extraction_mode,
        )
        if parsed_references:
            return [_normalize_reference_fields(ref) for ref in parsed_references], self._last_reference_parser_method or 'pdf'

        if grobid_candidate:
            logger.warning("Using weak GROBID candidate because no parser produced a replacement")
            attach_bibliography_sources(grobid_candidate, bibliography_text, 'grobid')
            await asyncio.to_thread(
                ground_pdf_references, grobid_candidate, paper_text, pdf_path=pdf_path,
                bibliography_text=bibliography_text, extraction_mode=self.extraction_mode,
            )
            return [_normalize_reference_fields(ref) for ref in grobid_candidate], 'grobid'
        if grobid_error is not None:
            raise grobid_error
        return [], self._last_reference_parser_method

    def _extract_pdf_text(self, pdf_path: str) -> str:
        return _extract_pdf_text_cli_style(pdf_path, self.llm)

    async def _extract_references_from_bibtex(self, bibtex_content: str) -> tuple:
        """Extract references from BibTeX/BBL content (from ArXiv source files).

        Honors the user-set extraction_mode:
          - 'cascade' (default): try the deterministic LaTeX/BibTeX parser
            first; only fall back to the LLM when the parser fails OR the
            parsed output looks low-quality (validate_parsed_references).
          - 'llm-only': skip the deterministic parser entirely and send
            the raw content straight to the LLM. Costs more tokens but
            handles weirdly-formatted .bib files the parser chokes on.

        Returns (references list, extraction_method) where extraction_method
        is one of 'bbl', 'bib', 'llm', or None.
        """
        try:
            cli_checker = _make_cli_checker(self.llm, self.extraction_mode)
            extraction_mode = self.extraction_mode
            if extraction_mode == 'llm-only' and self.llm:
                logger.info("extraction_mode=llm-only: bypassing deterministic bibtex/bbl parser")
                try:
                    llm_refs = await asyncio.to_thread(cli_checker.llm_extractor.extract_references, bibtex_content)
                    if llm_refs:
                        processed = await asyncio.to_thread(cli_checker._process_llm_extracted_references, llm_refs)
                        self._incomplete_extraction = incomplete_extraction(llm_refs)
                        return processed, 'llm'
                except Exception as e:
                    logger.warning(f"llm-only extraction failed: {error_kind(e)}")
                return [], 'llm'
            if extraction_mode == 'llm-only':
                logger.warning("extraction_mode=llm-only but no LLM is configured")
                return [], None

            # Check if this is LaTeX thebibliography format (e.g., from .bbl files)
            if '\\begin{thebibliography}' in bibtex_content and '\\bibitem' in bibtex_content:
                logger.info("Detected LaTeX thebibliography format from .bbl file")
                # Use extract_latex_references for .bbl format
                refs = await asyncio.to_thread(extract_latex_references, bibtex_content, None)
                
                if refs:
                    # Validate the parsed references
                    from refchecker.utils.text_utils import validate_parsed_references
                    validation = await asyncio.to_thread(
                        validate_parsed_references, refs, require_all=True
                    )
                    
                    if not validation['is_valid'] and self.llm:
                        logger.debug(f"LaTeX parsing validation failed (quality: {validation['quality_score']:.2f}), trying LLM fallback")
                        # Try LLM fallback
                        try:
                            llm_refs = await asyncio.to_thread(cli_checker.llm_extractor.extract_references, bibtex_content)
                            if llm_refs:
                                # DEBUG: Log raw LLM output
                                debug_log(f"LLM raw output ({len(llm_refs)} refs):")
                                for i, r in enumerate(llm_refs[:5]):
                                    debug_log(f"  [{i+1}] {str(r)[:150]}")
                                processed_refs = await asyncio.to_thread(cli_checker._process_llm_extracted_references, llm_refs)
                                # DEBUG: Log processed refs with potential issues
                                for idx, ref in enumerate(processed_refs):
                                    title = ref.get('title', '')
                                    if title and (title.isdigit() or len(title) < 10):
                                        debug_log(f"PARSE ISSUE after LLM ref {idx+1}: title='{title}' authors={ref.get('authors', [])[:2]}")
                                llm_validation = await asyncio.to_thread(validate_parsed_references, processed_refs)
                                if llm_validation['quality_score'] > validation['quality_score']:
                                    logger.info(f"LLM extraction improved quality ({llm_validation['quality_score']:.2f})")
                                    # Normalize field names (journal -> venue)
                                    processed_refs = [_normalize_reference_fields(ref) for ref in processed_refs]
                                    self._incomplete_extraction = incomplete_extraction(llm_refs)
                                    return (processed_refs, 'llm')
                        except Exception as e:
                            error_msg = str(e)
                            error_lower = error_msg.lower()
                            logger.warning(f"LLM fallback failed: {error_kind(e)}")
                            # Surface quota/auth errors so the user knows
                            if "429" in error_msg or "quota" in error_lower or "rate" in error_lower or "exceeded" in error_lower:
                                await self.emit_progress("extracting", {
                                    "message": "LLM extraction skipped — API quota exceeded. Using standard parser instead."
                                })
                            elif "401" in error_msg or "unauthorized" in error_lower:
                                await self.emit_progress("extracting", {
                                    "message": "LLM extraction skipped — invalid API key. Using standard parser instead."
                                })
                    
                    logger.info(f"Extracted {len(refs)} references from .bbl content")
                    # Normalize field names (journal -> venue)
                    refs = [_normalize_reference_fields(ref) for ref in refs]
                    return (refs, 'bbl')
            else:
                # Parse as BibTeX format
                logger.info("Detected BibTeX format from .bib file")
                refs = await asyncio.to_thread(cli_checker.parse_references, bibtex_content)
                self._incomplete_extraction = cli_checker.incomplete_extraction
                if cli_checker.fatal_error:
                    logger.error("BibTeX parsing failed")
                    return ([], None)
                if refs:
                    logger.info(f"Extracted {len(refs)} references from .bib content")
                    # Normalize field names (journal -> venue)
                    refs = [_normalize_reference_fields(ref) for ref in refs]
                    return (refs, 'bib')
            
            return ([], None)
        except Exception as e:
            logger.error(f"Error extracting references from BibTeX: {e}")
            return ([], None)

    async def _check_reference(self, reference: Dict[str, Any], index: int) -> Dict[str, Any]:
        """Check a single reference and format result"""
        try:
            # Global cache short-circuit: if this reference has been verified
            # before (DOI / arXiv / title+year match), reuse the stored result
            # rather than re-hitting external APIs.
            try:
                from .database import db as _db
                cached = await _db.lookup_verified_reference(reference)
                if cached and isinstance(cached.get("result"), dict) and cached["result"]:
                    cached_result = dict(cached["result"])
                    if self._can_reuse_cached_result(cached_result) and cached_verification_matches(reference, cached_result):
                        cached_result.update(project_cited_evidence(reference))
                        cached_result["index"] = index
                        cached_result["from_cache"] = True
                        return cached_result
            except Exception as _e:
                logger.debug("Global cache lookup skipped: %s", _e)

            # Run verification in a thread with timeout and keep run attribution.
            try:
                verified_data, errors, url = await _run_reference_check(self._verify_reference, reference)
            except asyncio.TimeoutError:
                logger.warning(f"Reference {index} verification timed out")
                verified_data = None
                errors = [{"error_type": "unverified", "error_details": "Verification timed out",
                           "verification_reason": "timeout"}]
                url = None

            return self._format_verification_result(reference, index, verified_data, errors, url)

        except Exception as e:
            logger.error(f"Error checking reference {index}: {e}")
            return self._format_error_result(reference, index, e)

    def _verify_reference(self, reference: Dict[str, Any]):
        """Run shared CLI orchestration with the WebUI's hybrid checker.

        WebUI used to call the hybrid checker directly, bypassing the common
        cited-webpage dispatch.  That made a missing webpage appear as a
        failed scholarly-paper search only in the WebUI.
        """
        shared_checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
        shared_checker.non_arxiv_checker = self.checker
        errors, url, verified_data = shared_checker.verify_reference_standard(
            None,
            reference,
        )
        return verified_data, errors, url

    def _check_reference_sync(self, reference: Dict[str, Any], index: int) -> Dict[str, Any]:
        """Synchronous version of reference checking for thread pool"""
        try:
            # Run verification with timeout (handled by caller)
            verified_data, errors, url = self._verify_reference(reference)
            return self._format_verification_result(reference, index, verified_data, errors, url)
        except UnicodeEncodeError as e:
            # Handle Windows encoding issues with special characters (e.g., Greek letters in titles)
            logger.warning(f"Unicode encoding error checking reference {index}: {e}")
            return self._format_error_result(reference, index, 
                Exception(f"Unicode encoding error - title may contain special characters"))
        except Exception as e:
            logger.error(f"Error checking reference {index}: {e}")
            return self._format_error_result(reference, index, e)


    @staticmethod
    def _compute_ref_stats(result: Dict[str, Any], is_complete: bool = True) -> Dict[str, int]:
        """Compute one reference's contribution to aggregate counters."""
        num_errors, _, _ = count_raw_errors(result.get('errors', []))
        num_warnings = len(result.get('warnings', []))
        num_suggestions = len(result.get('suggestions', []))
        status = effective_reference_status(result, is_complete)
        is_verified = status in {'verified', 'suggestion'}
        return {
            'errors_count': num_errors,
            'warnings_count': num_warnings,
            'suggestions_count': num_suggestions,
            'unverified_count': int(status == 'unverified'),
            'verified_count': int(is_verified),
            'refs_verified': int(is_verified),
            'refs_with_errors': int(status == 'error'),
            'refs_with_warnings_only': int(status == 'warning'),
            'refs_with_suggestions_only': int(status == 'suggestion'),
        }

    @staticmethod
    def _can_reuse_cached_result(cached_result: Dict[str, Any]) -> bool:
        """Only reuse settled cache entries.

        Unverified and in-progress entries must be
        reprocessed so newer verification logic (for example direct website
        rechecks) can upgrade them and refresh the cache.
        """
        if not isinstance(cached_result, dict) or not cached_result:
            return False

        status = str(cached_result.get('status') or '').strip().lower()
        if status in {'', 'pending', 'checking', 'checked', 'unchecked', 'unverified'}:
            return False


        if any(
            str(error.get('error_type') or '').strip().lower() == 'unverified'
            for error in (cached_result.get('errors') or [])
        ):
            return False

        # Results cached before publication-year reconciliation may still carry
        # the old single-source "Year mismatch" warning/error. Refresh those
        # DOI/PMID-addressable entries once so the new cross-database policy can
        # classify them as verified, metadata discrepancy, or likely error.
        has_stable_identifier = bool(cached_result.get('doi') or cached_result.get('pmid'))
        year_issues = (cached_result.get('errors') or []) + (cached_result.get('warnings') or [])
        has_year_issue = any(
            str(issue.get('error_type') or issue.get('warning_type') or '').strip().lower()
            in {'year', 'publication_year'}
            for issue in year_issues
            if isinstance(issue, dict)
        )
        if (
            has_stable_identifier
            and has_year_issue
            and not cached_result.get('publication_year_assessment')
        ):
            return False

        return True

    async def _check_single_reference_with_limit(
        self,
        reference: Dict[str, Any],
        idx: int,
        total_refs: int,
        loop: asyncio.AbstractEventLoop,
        limiter=None,
        recheck_until: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Check a single reference with per-session concurrency limiting.
        
        First checks the verification cache for a previous result.
        Acquires a slot from the session limiter before starting the check,
        and releases it when done. Stores result in cache on success.

        ``recheck_until`` (a ``time.monotonic()`` value) marks the check of a
        row that already shows a provisional result: the row is not announced
        as being checked, and a check whose turn comes after that time is not
        started and returns None.
        """
        if limiter is None:
            limiter = create_limiter()
        
        # Wait for a slot in the session queue
        async with limiter:
            # Check for cancellation before starting
            await self._check_cancelled()

            if recheck_until is None:
                # Emit that this reference is now being checked
                await self.emit_progress("checking_reference", {
                    "index": idx + 1,
                    "ref_uid": reference.get("ref_uid"),
                    "title": reference.get("title") or reference.get("cited_url") or reference.get("url") or "Unknown Title",
                    "total": total_refs
                })
            elif time.monotonic() + (0 if _page_pause_until(WebPageChecker.reference_url(reference))
                                     else _recheck_cooldown_remaining()) >= recheck_until:
                return None

            # Global cache short-circuit before kicking off network checks.
            # Two layers: strict identity match first (DOI / arXiv /
            # normalized title+year keyed), then a v0.7.48 fuzzy match
            # that catches re-cited papers with minor formatting drift
            # (typo in title, comma/period in authors; the year must match)
            # — drops LLM + Crossref + S2 traffic on batches that cite
            # the same seminal papers across many documents.
            try:
                from .database import db as _db
                cached = await _db.lookup_verified_reference(reference)
                locator = journal_citation_locator(reference)
                if not locator and not any(reference.get(field) for field in (
                    'volume', 'issue', 'pages', 'article_number', 'edition', 'publisher', 'series',
                )) and not is_book_citation(reference) and not (
                    cached and isinstance(cached.get("result"), dict) and cached["result"]
                ):
                    fuzzy = await _db.find_verified_by_fuzzy(reference)
                    if (
                        fuzzy and isinstance(fuzzy.get("result"), dict) and fuzzy["result"]
                        and fuzzy["result"].get("verification_basis") != STRUCTURED_CITATION_BASIS
                        and not fuzzy["result"].get("book_edition_assessment")
                    ):
                        cached = fuzzy
                        logger.debug(
                            "Fuzzy cache hit (score=%s) for ref '%s' — short-circuited LLM/network",
                            fuzzy.get("_fuzzy_match_score"), (reference.get("title") or "")[:80],
                        )
                if cached and isinstance(cached.get("result"), dict) and cached["result"]:
                    cached_result = dict(cached["result"])
                    same_cited_snapshot = isinstance(cached_result.get('cited_metadata'), dict) and not cited_metadata_changed(
                        cached_result['cited_metadata'], reference,
                    )
                    cached_author_evidence = _cached_author_evidence(cached_result)
                    if not self._can_reuse_cached_result(cached_result) or not cached_verification_matches(reference, cached_result) or (
                        cached_result.get("verification_basis") == STRUCTURED_CITATION_BASIS and not locator
                    ) or (
                        "_fuzzy_match_score" not in cached and cited_metadata_changed(
                            cached_result.get("cited_metadata", reference), reference,
                        )
                    ) or (
                        '_fuzzy_match_score' in cached and not same_cited_snapshot
                        and reference.get('authors') and cached_author_evidence is None
                    ):
                        cached = None
                    else:
                        cached_result["index"] = idx + 1
                        cached_result["from_cache"] = True
                if cached and isinstance(cached.get("result"), dict) and cached["result"]:
                    cached_result.update(project_cited_evidence(reference))
                    # ── Fuzzy cache hit: validate cited fields against
                    # the cached ground truth (v0.7.49) ─────────────────
                    # User's note: "if any issues should mark, not just
                    # match title and pass since error could be someplace
                    # else rather than title". So treat the cached entry
                    # as the authoritative reference and re-derive
                    # cited-vs-actual errors/warnings against the cited
                    # ref's other fields. Strict-identity hits
                    # (lookup_verified_reference) already store the
                    # cited-vs-verified diffs that the original check
                    # produced; we only need this for fuzzy hits.
                    if "_fuzzy_match_score" in cached:
                        cached_result["from_fuzzy_cache"] = True
                        cached_result["fuzzy_match_score"] = cached["_fuzzy_match_score"]
                    if "_fuzzy_match_score" in cached and not same_cited_snapshot:
                        cached_result['authors'] = reference.get('authors') or []
                        # Build a verified-truth dict from the cached
                        # entry and walk the cited ref against it. We
                        # don't trust the cached_result's stale
                        # errors/warnings list — they were derived for a
                        # PREVIOUSLY-cited paper's metadata, not this
                        # one — so we wipe it and rebuild.
                        verified_truth = {
                            "title": cached.get("title"),
                            "authors": cached.get("authors"),
                            "year": cached.get("year"),
                            "venue": cached.get("venue"),
                            "venue_candidates": cached_result.get("verified_venue_candidates"),
                            "doi": cached.get("doi"),
                            "arxiv_id": cached.get("arxiv_id"),
                        }
                        if cached_author_evidence is not None:
                            verified_truth.update(cached_author_evidence)
                        fresh_errors, fresh_warnings = _diff_cited_vs_truth(
                            reference, verified_truth,
                        )
                        cached_result["errors"] = fresh_errors
                        cached_result["warnings"] = fresh_warnings
                        # The cached year and venue are an earlier citation's own
                        # values, so they only count where its record agreed.
                        if "agreed_fields" in cached_result:
                            agreed = agreed_reference_fields(
                                reference, verified_truth, [*fresh_errors, *fresh_warnings],
                            )
                            cached_result["agreed_fields"] = [
                                field for field in agreed if field in cached_result["agreed_fields"]
                            ]
                        from refchecker.utils.author_lists import diff_author_lists
                        cached_result['author_list_diff'] = diff_author_lists(reference, verified_truth)
                        # Status follows the same precedence the
                        # standard verifier uses: errors → error,
                        # warnings → warning, else → verified.
                        if fresh_errors:
                            cached_result["status"] = "error"
                        elif fresh_warnings:
                            cached_result["status"] = "warning"
                        else:
                            cached_result["status"] = "verified"
                        # Re-derive the corrected_reference from the
                        # cached truth so Apply Fix in the Corrections
                        # tab gets the right values to merge in.
                        cached_result["corrected_reference"] = {
                            k: v for k, v in verified_truth.items()
                            if k in {'title', 'year', 'venue', 'doi', 'arxiv_id'}
                            and v not in (None, "")
                        }
                    # Merge in citation contexts from the fresh reference —
                    # the global cache stores verification metadata only
                    # and predates the contexts attached for THIS paper
                    # body. Without this overlay, every cache-hit ref
                    # rendered without its inline "Cited in:" sentences
                    # in the References tab.
                    if reference.get('citation_contexts'):
                        cached_result['citation_contexts'] = reference['citation_contexts']
                    if reference.get('citation_context'):
                        cached_result['citation_context'] = reference['citation_context']
                    if reference.get('citation_count'):
                        cached_result['citation_count'] = reference['citation_count']
                    # Suggestions are citation-specific, while the identity cache
                    # is paper-specific. Re-evaluate optional arXiv URL advice
                    # against THIS citation so a stale cache row cannot suggest
                    # the exact URL the current paper already contains.
                    from refchecker.utils.reference_suggestions import suppress_redundant_arxiv_suggestions
                    cached_result = suppress_redundant_arxiv_suggestions(
                        cached_result, reference,
                    )
                    if cached_result.get("corrected_reference"):
                        cached_result["corrected_reference"] = safe_correction_candidate(
                            cached_result["corrected_reference"],
                            [*(cached_result.get("errors") or []), *(cached_result.get("warnings") or [])],
                        )
                    return await self._add_citation_comparisons(reference, cached_result)
            except Exception as _e:
                logger.debug("Global cache lookup skipped: %s", _e)

            database_progress = getattr(self, "_database_progress", None)
            uid = reference.get("ref_uid")
            verify, args = self._check_reference_sync, (reference, idx + 1)
            if database_progress is not None and uid:
                database_progress.start(uid)
                verify, args = database_progress.run, (uid, verify, *args)
            try:
                # to_thread copies the scan recorder context; run adds the row
                # UID before the checker submits its own provider tasks.
                result = await _run_reference_check(verify, *args)
            except asyncio.TimeoutError:
                result = {
                    "index": idx + 1,
                    "title": reference.get('title') or reference.get('cited_url') or reference.get('url') or 'Unknown',
                    "authors": reference.get('authors', []),
                    "year": reference.get('year'),
                    "venue": reference.get('venue'),
                    "cited_url": reference.get('cited_url') or reference.get('url'),
                    "status": "unverified",
                    "errors": [{
                        "error_type": "unverified",
                        "error_details": "Verification timed out",
                        "verification_reason": "timeout",
                    }],
                    "warnings": [],
                    "suggestions": [],
                    "authoritative_urls": [],
                    "corrected_reference": None,
                    "citation_contexts": reference.get('citation_contexts') or [],
                    "citation_context": reference.get('citation_context'),
                    "citation_count": reference.get('citation_count') or 0,
                }
            except asyncio.CancelledError:
                raise  # Re-raise cancellation
            except Exception as e:
                logger.error(f"Error checking reference {idx + 1}: {e}")
                result = {
                    "index": idx + 1,
                    "title": reference.get('title', 'Unknown'),
                    "authors": reference.get('authors', []),
                    "year": reference.get('year'),
                    "venue": reference.get('venue'),
                    "cited_url": reference.get('url'),
                    "status": "error",
                    "errors": [{
                        "error_type": "check_failed",
                        "error_details": str(e)
                    }],
                    "warnings": [],
                    "authoritative_urls": [],
                    "corrected_reference": None,
                    "citation_contexts": reference.get('citation_contexts') or [],
                    "citation_context": reference.get('citation_context'),
                    "citation_count": reference.get('citation_count') or 0,
                }

            finally:
                if database_progress is not None and uid:
                    database_progress.finish(uid)

        # ── Cross-check against Seen-Refs cache (v0.7.43) ──────────────
        # For every checked ref, scan the global Seen-Refs cache for
        # entries with the same normalized title and flag any that
        # disagree on identifying metadata (DOI, arXiv, year, first
        # author surname, venue). Catches inconsistencies across
        # uploads — the same paper cited with wrong author/year in a
        # newer document — which is a strong tell for typos, swapped
        # citations, or inconsistent metadata. Soft-fails: errors here
        # never block the verification result.
        return await self._add_citation_comparisons(reference, result)

    async def _add_citation_comparisons(self, reference, result):
        """Apply account history choices for fresh results and cache replay."""
        result.pop('citation_choices', None)
        result.pop('preferred_citation', None)
        old_warnings = result.get('warnings') or []
        result['warnings'] = [w for w in old_warnings
                              if (w.get('warning_type') or w.get('error_type')) != 'cache_inconsistency']
        if old_warnings and not result['warnings'] and not result.get('errors') and result.get('status') == 'warning':
            result['status'] = 'suggestion' if result.get('suggestions') else 'verified'
        try:
            from .database import db as _db
            owner_id = await _db.get_check_owner_id(self.check_id) if self.check_id else None
            if not is_multiuser_mode():
                owner_id = 0
            xcheck = await _db.cross_check_seen_refs(reference, user_id=owner_id)
            if xcheck:
                warnings_list = result.setdefault("warnings", [])
                field_labels = {
                    "doi": "DOI",
                    "arxiv_id": "arXiv ID",
                    "year": "year",
                    "authors": "authors",
                    "venue": "venue",
                }
                for entry in xcheck[:3]:
                    field_summaries = []
                    for d in entry.get("diffs") or []:
                        field = d.get("field")
                        label = field_labels.get(field, field)
                        field_summaries.append(
                            f"{label} — here: {d.get('cited')} / previously: {d.get('cached')}"
                        )
                    warnings_list.append({
                        "warning_type": "cache_inconsistency",
                        "warning_details": (
                            "You cited this same title differently in an earlier "
                            "check. Confirm which version is correct. "
                            + "; ".join(field_summaries)
                        ),
                        "cached_title": entry.get("cached_title"),
                        "cached_identity": entry.get("cached_identity"),
                        "diffs": entry.get("diffs"),
                        "current_citation": entry.get("current_citation"),
                        "previous_citation": entry.get("previous_citation"),
                        "preferred_citation": entry.get("preferred_citation"),
                    })
                if not result.get('errors') and result.get('status') in ('verified', 'suggestion'):
                    result['status'] = 'warning'
        except Exception as _xc_err:
            logger.debug("cross_check_seen_refs skipped: %s", _xc_err)

        return result

    async def _recheck_unavailable_references(self, references, results, total_refs, summary_fields):
        """Check once more the references whose sources did not answer; update ``results`` in place.

        Only rows that are unverified because a source failed or the check
        timed out (is_source_unavailable), or because the cited page asked for
        a pause, and that the user has not changed. The latter keep their
        finding about the page unless the new check reaches a result.
        Each takes the path of the scan itself, so the result is the one a scan
        with answering sources gives. A row is retried only after the cooldowns
        that apply to it expire and only within budget. A cooldown for one
        catalogue must not block an unrelated row. The last round of a row also
        waits until its cited page may be requested. What is still unanswered
        stays unverified with its reason and is final. A result replaces its row
        through the events of the scan: reference_result, then summary_update.
        """
        deadline = time.monotonic() + RECHECK_BUDGET_SECONDS
        loop = asyncio.get_event_loop()

        async def recheck(idx):
            return await self._check_single_reference_with_limit(
                references[idx], idx, total_refs, loop, limiter=limiter, recheck_until=deadline)

        rounds = {idx: [] for idx in results}
        cited_urls = [WebPageChecker.reference_url(reference) for reference in references]
        while True:
            now = time.monotonic()
            open_rows = {}
            ready_in = []
            for idx, row in sorted(results.items()):
                if (len(rounds[idx]) >= RECHECK_MAX_ROUNDS
                        or not (is_source_unavailable(row) or _page_asked_to_wait(row, cited_urls[idx]))
                        or any(row.get(field) for field in _USER_CHANGE_FIELDS)):
                    continue
                wait = _recheck_wait(row, cited_urls[idx], rounds[idx], now, deadline)
                if now + wait >= deadline:
                    continue
                if wait > 0:
                    ready_in.append(wait)
                else:
                    open_rows[idx] = row
            if not open_rows and not ready_in:
                return
            await self._check_cancelled()
            if not open_rows:
                await _recheck_sleep(min(min(ready_in), _RECHECK_CANCEL_POLL_SECONDS))
                continue

            for idx in open_rows:
                rounds[idx].append(now)
            limiter = create_limiter()
            # Checks still running when the budget ends send nothing more to
            # the paced providers; the tasks copy this scope.
            with provider_http.request_scope(deadline=deadline):
                tasks = {asyncio.create_task(recheck(idx), name=f"ref-recheck-{idx}"): idx for idx in open_rows}
            try:
                pending = set(tasks)
                while pending:
                    await self._check_cancelled()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return
                    done, pending = await asyncio.wait(
                        pending, timeout=min(remaining, _RECHECK_CANCEL_POLL_SECONDS),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for finished in sorted(done, key=tasks.__getitem__):
                        await self._check_cancelled()
                        if time.monotonic() >= deadline:
                            return
                        idx = tasks[finished]
                        try:
                            result = finished.result()
                        except asyncio.CancelledError:
                            raise
                        except Exception as e:
                            logger.error(f"Unexpected error while rechecking a reference: {e}")
                            continue
                        current = results.get(idx)
                        if (result is None or current is not open_rows[idx]
                                or any(current.get(field) for field in _USER_CHANGE_FIELDS)):
                            continue
                        if _page_asked_to_wait(current, cited_urls[idx]) and (
                                is_source_unavailable(result)
                                or any(issue.get('error_type') == 'check_failed' for issue in result.get('errors') or [])):
                            continue
                        if references[idx].get("ref_uid"):
                            result["ref_uid"] = references[idx]["ref_uid"]
                        if not result.get('year'):
                            result['year'] = None
                        results[idx] = result
                        await self.emit_progress("reference_result", result)
                        await self.emit_progress("summary_update", {
                            "total_refs": total_refs,
                            "processed_refs": len(results),
                            **summary_fields,
                            **self._sum_ref_stats(results.values(), is_complete=False),
                            "progress_percent": round((len(results) / total_refs) * 100, 1),
                        })
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    @classmethod
    def _sum_ref_stats(cls, rows, is_complete: bool = True) -> Dict[str, int]:
        """Add up the counters of settled rows."""
        totals: Dict[str, int] = {}
        for row in rows:
            for name, value in cls._compute_ref_stats(row, is_complete).items():
                totals[name] = totals.get(name, 0) + value
        return totals

    async def _check_references_parallel(
        self,
        references: List[Dict[str, Any]],
        total_refs: int,
        extraction_method: Optional[str] = None,
    ) -> tuple:
        """
        Check references in parallel using per-session concurrency limiting.
        
        Each paper check session gets its own concurrency limiter, so
        concurrent sessions don't block each other.
        
        Emits progress updates as results come in.
        Only marks references as 'checking' when they actually start.
        Returns results list and counts.
        """
        results = {}
        errors_count = 0
        warnings_count = 0
        suggestions_count = 0
        unverified_count = 0
        verified_count = 0
        refs_with_errors = 0
        refs_with_warnings_only = 0
        refs_with_suggestions_only = 0
        refs_verified = 0
        processed_count = 0
        checked_count = 0  # Tracks references that finished verification.

        # Per-stage extraction counts surfaced in the Summary chip
        # (Regex / LLM). Deterministic / structural
        # parsers (bbl, bib, grobid, regex, raw pdf/file/text) bucket as
        # "regex"; only the LLM extractor counts as "llm".
        _regex_methods = {"bbl", "bib", "regex", "grobid", "text", "pdf", "file"}
        if extraction_method == "llm":
            regex_count = 0
            llm_count = total_refs
        elif extraction_method in _regex_methods:
            regex_count = total_refs
            llm_count = 0
        else:
            # 'cache' / None — attribute to regex so the chip isn't an
            # all-zero display (cached runs preserved the original refs).
            regex_count = total_refs
            llm_count = 0

        loop = asyncio.get_event_loop()
        
        start_time = time.time()
        debug_log(f"[TIMING] Starting parallel check of {total_refs} references")
        
        # Create tasks for all references - they will be rate-limited by the per-session semaphore
        session_limiter = create_limiter()
        tasks = []
        scan_retry_after = provider_http.ScanRetryAfter()
        with scan_retry_after.track():
            for idx, ref in enumerate(references):
                task = asyncio.create_task(
                    self._check_single_reference_with_limit(ref, idx, total_refs, loop, limiter=session_limiter),
                    name=f"ref-check-{idx}"
                )
                tasks.append((idx, task))
        
        task_creation_time = time.time()
        debug_log(f"[TIMING] Tasks created in {task_creation_time - start_time:.3f}s")
        
        # Process results as they complete
        pending_tasks = {task for _, task in tasks}
        task_to_idx = {task: idx for idx, task in tasks}
        
        iteration = 0
        while pending_tasks:
            iteration += 1
            iter_start = time.time()
            
            # Check for cancellation
            try:
                await self._check_cancelled()
            except asyncio.CancelledError:
                # Cancel all pending tasks
                for task in pending_tasks:
                    task.cancel()
                raise
            
            # Wait for some tasks to complete - no timeout needed, just wait for first completed
            done, pending_tasks = await asyncio.wait(
                pending_tasks,
                return_when=asyncio.FIRST_COMPLETED
            )
            
            wait_time = time.time() - iter_start
            debug_log(f"[TIMING] Iteration {iteration}: wait took {wait_time:.3f}s, {len(done)} done, {len(pending_tasks)} pending")
            
            for task in sorted(done, key=task_to_idx.__getitem__):
                idx = task_to_idx[task]
                
                try:
                    result = task.result()
                except asyncio.CancelledError:
                    # Task was cancelled, create cancelled result
                    result = {
                        "index": idx + 1,
                        "title": references[idx].get('title', 'Unknown'),
                        "authors": references[idx].get('authors', []),
                        "year": references[idx].get('year'),
                        "venue": references[idx].get('venue'),
                        "cited_url": references[idx].get('url'),
                        "status": "cancelled",
                        "errors": [],
                        "warnings": [],
                        "authoritative_urls": [],
                        "corrected_reference": None
                    }
                except Exception as e:
                    logger.error(f"Unexpected error for reference {idx + 1}: {e}")
                    result = {
                        "index": idx + 1,
                        "title": references[idx].get('title', 'Unknown'),
                        "authors": references[idx].get('authors', []),
                        "year": references[idx].get('year'),
                        "venue": references[idx].get('venue'),
                        "cited_url": references[idx].get('url'),
                        "status": "error",
                        "errors": [{
                            "error_type": "unexpected_error",
                            "error_details": str(e)
                        }],
                        "warnings": [],
                        "authoritative_urls": [],
                        "corrected_reference": None
                    }
                
                # Keep the settled identity even on timeout/cache/error paths.
                if references[idx].get("ref_uid"):
                    result["ref_uid"] = references[idx]["ref_uid"]
                results[idx] = result

                # Sanitize year: never send 0 to the frontend
                if not result.get('year'):
                    result['year'] = None

                # Count individual issues (not just references)

                # Always count stats for all refs so the UI updates progressively.
                # Use the shared _compute_ref_stats to avoid duplicated logic.
                checked_count += 1
                processed_count += 1
                d = self._compute_ref_stats(result, is_complete=False)
                errors_count += d['errors_count']
                warnings_count += d['warnings_count']
                suggestions_count += d['suggestions_count']
                unverified_count += d['unverified_count']
                verified_count += d['verified_count']
                refs_verified += d['refs_verified']
                refs_with_errors += d['refs_with_errors']
                refs_with_warnings_only += d['refs_with_warnings_only']
                refs_with_suggestions_only += d['refs_with_suggestions_only']

                # Emit result immediately. emit_progress() now upserts
                # the verified ref into the global identity cache as a
                # side effect, so we no longer need to do it here.
                emit_start = time.time()
                await self.emit_progress("reference_result", result)
                await self.emit_progress("progress", {
                    "current": checked_count,
                    "total": total_refs
                })
                await self.emit_progress("summary_update", {
                    "total_refs": total_refs,
                    "processed_refs": checked_count,
                    "errors_count": errors_count,
                    "warnings_count": warnings_count,
                    "suggestions_count": suggestions_count,
                    "unverified_count": unverified_count,
                    "regex_count": regex_count,
                    "llm_count": llm_count,
                    "verified_count": verified_count,
                    "refs_with_errors": refs_with_errors,
                    "refs_with_warnings_only": refs_with_warnings_only,
                    "refs_with_suggestions_only": refs_with_suggestions_only,
                    "refs_verified": refs_verified,
                    "progress_percent": round((checked_count / total_refs) * 100, 1)
                })
                emit_time = time.time() - emit_start
                if emit_time > 0.1:
                    debug_log(f"[TIMING] Emit for ref {idx + 1} took {emit_time:.3f}s")
                
                # Yield to event loop to allow WebSocket messages to flush
                # This prevents stalls when many cache hits complete rapidly
                await asyncio.sleep(0)
        
        with scan_retry_after.track():
            await self._recheck_unavailable_references(
                references, results, total_refs, {"regex_count": regex_count, "llm_count": llm_count})

        total_time = time.time() - start_time
        debug_log(f"[TIMING] Total parallel check completed in {total_time:.3f}s for {total_refs} refs")
        
        # Build the final ordered reference list.
        # Convert dict to ordered list
        results_list = [results.get(i) for i in range(total_refs)]

        # Final aggregates should be derived from the settled reference objects,
        # not only from incremental deltas emitted during streaming.
        errors_count = warnings_count = suggestions_count = 0
        unverified_count = verified_count = 0
        refs_with_errors = refs_with_warnings_only = refs_with_suggestions_only = refs_verified = 0
        for result in results_list:
            if not result:
                continue
            d = self._compute_ref_stats(result)
            errors_count += d['errors_count']
            warnings_count += d['warnings_count']
            suggestions_count += d['suggestions_count']
            unverified_count += d['unverified_count']
            verified_count += d['verified_count']
            refs_verified += d['refs_verified']
            refs_with_errors += d['refs_with_errors']
            refs_with_warnings_only += d['refs_with_warnings_only']
            refs_with_suggestions_only += d['refs_with_suggestions_only']
        
        return results_list, errors_count, warnings_count, suggestions_count, unverified_count, verified_count, refs_with_errors, refs_with_warnings_only, refs_with_suggestions_only, refs_verified

