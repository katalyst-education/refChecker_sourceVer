"""Filesystem cache for downloaded PDFs and derived artifacts.

When ``--cache <dir>`` is passed on the CLI, the checker stores PDF bytes
and the final parsed reference list under deterministic keys so repeated
runs skip both the download and the (potentially LLM-based) extraction
step.

Directory layout::

    <cache_dir>/
            arxiv_2312.02091/
                paper.pdf
                bibliography_<llm-identity>.json
                thumbnail.png
                preview.png
            openreview_H8tismBT3Q/
                paper.pdf
                bibliography_<llm-identity>.json
      url_<sha256>/
        paper.pdf
                bibliography_<llm-identity>.json

High-level API
--------------
``cached_bibliography(cache_dir, input_spec, llm_identity)``
    Returns cached bibliography list or None.  Single call replaces
    key derivation + load in every call site.

``cache_bibliography(cache_dir, input_spec, bibliography, llm_identity)``
    Saves bibliography list.  Single call replaces key derivation + save.

``cached_pdf(cache_dir, input_spec)``
    Returns cached PDF BytesIO or None.

``cache_pdf(cache_dir, input_spec, pdf_content)``
    Saves PDF bytes.
"""

import hashlib
import json
import logging
import os
import time
import re
from io import BytesIO
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

# Re-extract cached rows for the venue, locator/date and wrapped-hyphen fixes. v15 also drops
# rows cached under v14 while the thesis/report typing and the print variants still changed.
# v16 drops lists cached although LLM blocks of them were lost. v18 drops lists in which works of
# one author were merged, people were lost to a title with a publisher word, or two rows were fused.
BIBLIOGRAPHY_EXTRACTION_CACHE_VERSION = 'refparse-v18'


# The cache is shared, so the entry of a paper may only be filled with that paper.
# These are its usual addresses in full: one that names a second paper, leads
# elsewhere or merely resembles them gets an entry of its own. So does one that the
# command line would take for a link to a PDF although it leads to a page.
_OPENREVIEW_PDF = re.compile(
    r'(?:https?://)?(?:www\.)?openreview\.net/pdf/?\?id=([\w-]{1,100})(?:&referrer=(?!\S*arxiv)[\w%.~()+-]*)?(?:#[\w-]*)?',
    re.IGNORECASE | re.ASCII)
_ARXIV_PAPER = re.compile(
    r'https?://(?:(?:www\.|export\.)?arxiv\.org/(?:abs|html|(pdf))/|(?:dx\.|www\.)?doi\.org/10\.48550/arxiv\.(?=\d))'
    r'(\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v\d{1,3})?(?(1)(?:\.pdf)?)/?'
    r'(?!\S*(?:pdf|bitstreams))(?:\?(?:context=[\w.-]+|download=1))?(?:#[\w.-]*)?',
    re.IGNORECASE | re.ASCII)


def openreview_pdf_address(address: str) -> str:
    """Turn an OpenReview forum address into the PDF of its paper; leave any other as it is.

    The same rule as in every download of a check. Whatever is stored in the cache must
    be loaded from the address this returns, as the entry is named after it.
    """
    if 'openreview.net/forum' in address.lower():
        forum_id = parse_qs(urlparse(address).query).get('id', [None])[0]
        if forum_id:
            return f"https://openreview.net/pdf?id={forum_id}".strip()
    return address


def cache_key_for_spec(input_spec: str) -> str:
    """Derive a stable, filesystem-safe cache key from a paper spec.

    Handles arXiv IDs/URLs, OpenReview forum URLs, other HTTP URLs,
    and local file paths.
    """
    spec = openreview_pdf_address(input_spec.strip())

    openreview_paper = _OPENREVIEW_PDF.fullmatch(spec)
    if openreview_paper:
        return f"openreview_{openreview_paper.group(1)}"

    if spec.startswith('http'):
        arxiv_paper = _ARXIV_PAPER.fullmatch(spec)
        if arxiv_paper:
            return f"arxiv_{arxiv_paper.group(2)}"
        # Generic URL — use sha256 prefix
        url_hash = hashlib.sha256(spec.encode()).hexdigest()[:16]
        return f"url_{url_hash}"

    # Bare arXiv ID (e.g. "2312.02091" or "2312.02091v2")
    if re.match(r'^\d{4}\.\d{4,5}(v\d+)?$', spec):
        return f"arxiv_{spec}"

    # Local file — use basename + content hash if file exists
    expanded = os.path.expanduser(spec)
    if os.path.isfile(expanded):
        file_hash = hashlib.sha256(expanded.encode()).hexdigest()[:16]
        base = os.path.splitext(os.path.basename(expanded))[0]
        # Sanitise the basename for filesystem safety
        safe = re.sub(r'[^\w\-.]', '_', base)[:60]
        return f"file_{safe}_{file_hash}"

    # Fallback: hash the spec itself
    return f"spec_{hashlib.sha256(spec.encode()).hexdigest()[:16]}"


def get_cached_artifact_path(
    cache_dir: Optional[str],
    input_spec: Optional[str],
    filename: str,
    create_dir: bool = False,
) -> Optional[str]:
    """Return the path for a cached artifact under the paper-specific cache entry."""
    if not cache_dir or not input_spec or not filename:
        return None

    entry_dir = os.path.join(cache_dir, cache_key_for_spec(input_spec))
    if create_dir:
        os.makedirs(entry_dir, exist_ok=True)
    return os.path.join(entry_dir, filename)


# Everything the app writes into the cache folder, as name patterns: a dict is a
# folder, None a file. Saving the setting and clearing the cache both rely on it,
# so a new kind of cache file must be added here. Includes names of earlier
# versions and temporary files left by an interrupted write.
_CACHE_ENTRY = {
    r'(paper|paper_body|ai_body)\.pdf': None,
    r'bibliography(_([\w.-]{1,48}_)?[0-9a-f]{16})?\.json': None,
    r'(thumbnail|preview|page_\d{4,})\.png': None,
    r'tmp[a-z0-9_]{8}(\.pdf\.tmp|\.png)': None,
}
_HASHED_JSON = {r'[0-9a-f]{64}\.json': None}
_CACHE_LAYOUT = {
    r'arxiv_\d{4}\.\d{4,5}(v\d+)?': _CACHE_ENTRY,
    r'arxiv_[A-Za-z-]+': {r'\d{7}': _CACHE_ENTRY},
    r'openreview_[\w-]+': _CACHE_ENTRY,
    r'(url|spec|file_[\w.-]{0,60})_[0-9a-f]{16}': _CACHE_ENTRY,
    r'llm_responses': _HASHED_JSON,
    r'api_cache': {r'[a-z_]+': _HASHED_JSON},
    r'paper_text': {
        r'\d+(\.txt|\.txt\.tmp|\.gen\.pdf)': None,
        r'tmp[a-z0-9_]{8}': {r'preview\.pdf': None},
    },
    r'annotated': {r'\d+-(corrections|highlighted)\.pdf': None},
    r'provider_state\.sqlite3(-journal|-wal|-shm)?': None,
}
# Put into any folder by the system or a NAS; neither ours nor a sign of other use.
_SYSTEM_ENTRIES = {'.DS_Store', 'Thumbs.db', 'desktop.ini', 'lost+found', '@eaDir'}


def scan_cache_dir(cache_dir: str, layout: Optional[Dict[str, Any]] = None) -> Tuple[List[str], List[str], bool]:
    """Return our cache files, our folders (innermost first) and whether anything else is there."""
    files: List[str] = []
    folders: List[str] = []
    has_other = False
    with os.scandir(os.path.realpath(cache_dir)) as entries:
        for entry in entries:
            children = next((value for pattern, value in (layout or _CACHE_LAYOUT).items()
                             if re.fullmatch(pattern, entry.name)), False)
            try:
                if children is None and entry.is_file(follow_symlinks=False):
                    files.append(entry.path)
                # realpath differs for symlinks and Windows junctions: never enter those.
                elif children and entry.is_dir() and os.path.realpath(entry.path) == entry.path:
                    inner_files, inner_folders, inner_other = scan_cache_dir(entry.path, children)
                    files += inner_files
                    folders += [*inner_folders, entry.path]
                    has_other = has_other or inner_other
                elif entry.name not in _SYSTEM_ENTRIES:
                    has_other = True
            except OSError:  # unreadable, or a link that leads nowhere
                has_other = True
    return files, folders, has_other


def llm_cache_identity_from_extractor(llm_extractor: Any, extraction_mode: Optional[str] = None) -> str:
    """Return a stable bibliography-cache identity for the extraction LLM."""
    mode_suffix = ''
    if extraction_mode is not None:
        from refchecker.utils.extraction_policy import normalize_extraction_mode
        mode_suffix = f':mode={normalize_extraction_mode(extraction_mode)}'
    provider = getattr(llm_extractor, 'llm_provider', None) if llm_extractor else None
    if not provider:
        return f'no_llm:{BIBLIOGRAPHY_EXTRACTION_CACHE_VERSION}{mode_suffix}'

    provider_name = provider.__class__.__name__
    model = getattr(provider, 'model', None) or getattr(provider, 'model_name', None) or 'default'
    endpoint = getattr(provider, 'endpoint', None) or getattr(provider, 'server_url', None) or ''
    return f'{provider_name}:{model}:{endpoint}:{BIBLIOGRAPHY_EXTRACTION_CACHE_VERSION}{mode_suffix}'


def _safe_cache_component(value: str, max_prefix: int = 48) -> str:
    text = str(value or 'unknown')
    digest = hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]
    prefix = re.sub(r'[^A-Za-z0-9_.-]+', '_', text).strip('_')[:max_prefix]
    return f'{prefix}_{digest}' if prefix else digest


def bibliography_cache_filename(llm_identity: Optional[str]) -> str:
    """Return the LLM-scoped bibliography cache filename."""
    return f'bibliography_{_safe_cache_component(llm_identity or "no_llm")}.json'


# ---------------------------------------------------------------------------
# Bibliography (parsed reference list) cache
# ---------------------------------------------------------------------------

def load_cached_bibliography(cache_dir: str, key: str, llm_identity: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
    """Return the cached bibliography list, or *None* on miss."""
    path = os.path.join(cache_dir, key, bibliography_cache_filename(llm_identity))
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, list) and data:
            logger.info("Cache hit: loaded %d references from %s", len(data), path)
            return data
    except Exception as exc:
        logger.debug("Cache read error for %s: %s", path, exc)
    return None


def save_cached_bibliography(cache_dir: str, key: str, bibliography: List[Dict[str, Any]], llm_identity: Optional[str] = None) -> None:
    """Persist the parsed bibliography list to the cache directory."""
    if not bibliography:
        return
    entry_dir = os.path.join(cache_dir, key)
    os.makedirs(entry_dir, exist_ok=True)
    path = os.path.join(entry_dir, bibliography_cache_filename(llm_identity))
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(bibliography, f, ensure_ascii=False, indent=2)
        logger.debug("Cached %d references to %s", len(bibliography), path)
    except Exception as exc:
        logger.warning("Failed to write bibliography cache %s: %s", path, exc)


# ---------------------------------------------------------------------------
# PDF cache
# ---------------------------------------------------------------------------

def load_cached_pdf(cache_dir: str, key: str) -> Optional[BytesIO]:
    """Return cached PDF bytes as a BytesIO, or *None* on miss."""
    path = os.path.join(cache_dir, key, 'paper.pdf')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'rb') as f:
            data = f.read()
        if data:
            logger.info("Cache hit: loaded PDF from %s (%d bytes)", path, len(data))
            return BytesIO(data)
    except Exception as exc:
        logger.debug("Cache read error for %s: %s", path, exc)
    return None


def save_cached_pdf(cache_dir: str, key: str, pdf_content: BytesIO) -> None:
    """Persist PDF bytes to the cache directory."""
    entry_dir = os.path.join(cache_dir, key)
    os.makedirs(entry_dir, exist_ok=True)
    path = os.path.join(entry_dir, 'paper.pdf')
    try:
        pdf_content.seek(0)
        with open(path, 'wb') as f:
            f.write(pdf_content.read())
        pdf_content.seek(0)
        logger.debug("Cached PDF to %s", path)
    except Exception as exc:
        logger.warning("Failed to write PDF cache %s: %s", path, exc)


# ---------------------------------------------------------------------------
# High-level convenience API (derive key + load/save in one call)
# ---------------------------------------------------------------------------

def cached_bibliography(cache_dir: Optional[str], input_spec: Optional[str], llm_identity: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
    """Return cached bibliography for *input_spec*, or None on miss/disabled."""
    if not cache_dir or not input_spec:
        return None
    return load_cached_bibliography(cache_dir, cache_key_for_spec(input_spec), llm_identity)


def cache_bibliography(cache_dir: Optional[str], input_spec: Optional[str], bibliography: List[Dict[str, Any]], llm_identity: Optional[str] = None) -> None:
    """Save *bibliography* to the cache (no-op when caching is disabled)."""
    if not cache_dir or not input_spec or not bibliography:
        return
    save_cached_bibliography(cache_dir, cache_key_for_spec(input_spec), bibliography, llm_identity)


def cached_pdf(cache_dir: Optional[str], input_spec: Optional[str]) -> Optional[BytesIO]:
    """Return cached PDF for *input_spec*, or None on miss/disabled."""
    if not cache_dir or not input_spec:
        return None
    return load_cached_pdf(cache_dir, cache_key_for_spec(input_spec))


def cache_pdf(cache_dir: Optional[str], input_spec: Optional[str], pdf_content: BytesIO) -> None:
    """Save *pdf_content* to the cache (no-op when caching is disabled)."""
    if not cache_dir or not input_spec or not pdf_content:
        return
    save_cached_pdf(cache_dir, cache_key_for_spec(input_spec), pdf_content)


# ---------------------------------------------------------------------------
# LLM response cache
# ---------------------------------------------------------------------------

def llm_cache_key(model: str, *prompt_parts: str) -> str:
    """Public name of the LLM cache key (used in debug evidence)."""
    return _llm_cache_key(model, *prompt_parts)


def _llm_cache_key(model: str, *prompt_parts: str) -> str:
    """Derive a hex digest from the model name and all prompt parts."""
    h = hashlib.sha256()
    h.update(model.encode())
    for part in prompt_parts:
        h.update(part.encode())
    return h.hexdigest()


def load_cached_llm_response(cache_dir: str, key: str) -> Optional[Dict[str, Any]]:
    """Return cached LLM response dict, or None on miss."""
    path = os.path.join(cache_dir, 'llm_responses', f'{key}.json')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            logger.debug("LLM cache hit: %s", key[:16])
            return data
    except Exception as exc:
        logger.debug("LLM cache read error for %s: %s", key[:16], exc)
    return None


def save_cached_llm_response(cache_dir: str, key: str, response: Dict[str, Any]) -> None:
    """Persist an LLM response dict to the cache."""
    resp_dir = os.path.join(cache_dir, 'llm_responses')
    os.makedirs(resp_dir, exist_ok=True)
    path = os.path.join(resp_dir, f'{key}.json')
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(response, f, ensure_ascii=False)
    except Exception as exc:
        logger.warning("Failed to write LLM cache %s: %s", key[:16], exc)


def cached_llm_response(cache_dir: Optional[str], model: str, *prompt_parts: str) -> Optional[Dict[str, Any]]:
    """Return a cached LLM response, or None on miss/disabled."""
    if not cache_dir:
        return None
    key = _llm_cache_key(model, *prompt_parts)
    return load_cached_llm_response(cache_dir, key)


def cache_llm_response(cache_dir: Optional[str], model: str, *prompt_parts: str, response: Dict[str, Any]) -> None:
    """Save an LLM response (no-op when caching is disabled)."""
    if not cache_dir:
        return
    key = _llm_cache_key(model, *prompt_parts)
    save_cached_llm_response(cache_dir, key, response)


# ---------------------------------------------------------------------------
# External API response cache (Semantic Scholar, CrossRef, OpenAlex, etc.)
# ---------------------------------------------------------------------------

API_CACHE_TTL_ENV = 'REFCHECKER_API_CACHE_TTL_DAYS'
DEFAULT_API_CACHE_TTL_DAYS = 30.0


def api_cache_ttl_days() -> float:
    """Days a stored provider response stays valid (0 or less: never expires)."""
    raw = os.environ.get(API_CACHE_TTL_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_API_CACHE_TTL_DAYS
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_API_CACHE_TTL_DAYS


_CONFIRMED_EMPTY = '__refchecker_confirmed_empty__'
API_CACHE_EMPTY_TTL_ENV = 'REFCHECKER_API_CACHE_EMPTY_TTL_DAYS'
DEFAULT_API_CACHE_EMPTY_TTL_DAYS = 1.0


def api_cache_empty_ttl_days() -> float:
    """How long a confirmed "nothing found" answer is reused (default one day)."""
    try:
        return max(0.0, float(os.environ.get(API_CACHE_EMPTY_TTL_ENV, DEFAULT_API_CACHE_EMPTY_TTL_DAYS)))
    except (TypeError, ValueError):
        return DEFAULT_API_CACHE_EMPTY_TTL_DAYS


def is_empty_api_response(response: Any) -> bool:
    """True for a response that carries no candidates (None, [], {}, '')."""
    return response is None or (isinstance(response, (list, tuple, dict, str)) and len(response) == 0)


def trace_provider_search(trace_logger, tag: str, stage: str, *, cache_hit: bool, query: str,
                          year: Any, results: Any) -> None:
    """Log one provider search with its query and leading candidates.

    Gives Crossref and OpenAlex the same per-request trail the other providers
    write, so a "not found" can be traced to the query that produced it.
    """
    rows = results if isinstance(results, list) else []
    candidates = []
    for row in rows[:3]:
        if not isinstance(row, dict):
            continue
        title = row.get('title') or row.get('display_name') or ''
        if isinstance(title, list):
            title = title[0] if title else ''
        candidates.append({
            'title': str(title)[:120],
            'year': row.get('publication_year') or row.get('year'),
            'doi': row.get('DOI') or row.get('doi'),
        })
    trace_logger.info(
        "[%s] stage=%s cache_hit=%s query=%r year=%r result_count=%d candidates=%r",
        tag, stage, cache_hit, str(query)[:300], year, len(rows), candidates,
    )


def _api_cache_key(service: str, method: str, query: str) -> str:
    """Derive a hex digest from service + method + exact query string."""
    h = hashlib.sha256()
    h.update(service.encode())
    h.update(b'\x00')
    h.update(method.encode())
    h.update(b'\x00')
    h.update(query.encode())
    return h.hexdigest()


def _record_api_response(origin: str, service: str, method: str, query: str, key: str,
                         response: Any, **extra: Any) -> None:
    """Debug evidence: the provider answer a lookup used (from cache or live)."""
    try:
        from refchecker.utils import run_context
        run_context.record('databases', 'api_response', origin=origin, service=service,
                           method=method, query=query, cache_key=key, response=response, **extra)
    except Exception:
        pass


def cached_api_response(cache_dir: Optional[str], service: str, method: str, query: str) -> Optional[Any]:
    """Return a cached API response, or None on miss/disabled.

    Parameters
    ----------
    cache_dir : str or None
        Root cache directory (None disables caching).
    service : str
        Service name (e.g. ``'semantic_scholar'``, ``'crossref'``).
    method : str
        Method name (e.g. ``'search_paper'``, ``'get_by_doi'``).
    query : str
        Exact query string — cache only hits on exact match.
    """
    if not cache_dir:
        return None
    key = _api_cache_key(service, method, query)
    path = os.path.join(cache_dir, 'api_cache', service, f'{key}.json')
    if not os.path.isfile(path):
        return None
    try:
        ttl_days = api_cache_ttl_days()
        if ttl_days > 0 and time.time() - os.path.getmtime(path) > ttl_days * 86400:
            logger.debug("API cache entry expired: %s/%s %s", service, method, key[:12])
            return None
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # An empty answer may be a rate-limited or failed request that an
        # earlier version stored. It is never served: the provider is asked again.
        if is_empty_api_response(data):
            logger.debug("API cache entry is empty, asking again: %s/%s %s", service, method, key[:12])
            return None
        if isinstance(data, dict) and data.get(_CONFIRMED_EMPTY) is True:
            # "The provider answered and found nothing" is trusted only briefly.
            if time.time() - os.path.getmtime(path) > api_cache_empty_ttl_days() * 86400:
                return None
            data = data.get('value')
        logger.debug("API cache hit: %s/%s %s", service, method, key[:12])
        try:
            from refchecker.utils.provider_diagnostics import note_cache_hit
            note_cache_hit(service)
        except Exception:
            pass
        _record_api_response('cache', service, method, query, key, data,
                             age_seconds=round(time.time() - os.path.getmtime(path)))
        return data
    except Exception as exc:
        logger.debug("API cache read error for %s: %s", key[:12], exc)
    return None


def cache_api_response(cache_dir: Optional[str], service: str, method: str, query: str, response: Any,
                       *, confirmed_empty: bool = False) -> None:
    """Save an API response (no-op when caching is disabled).

    An empty response is stored only when the caller vouches for it with
    ``confirmed_empty`` - that is, when its request raises on failure, so an
    empty result really is the provider saying "nothing found". Such an answer
    is kept for a short time only (see ``api_cache_empty_ttl_days``): the
    provider may hold the record tomorrow. Other empty responses are not
    stored, because they cannot be told apart from a throttled request.
    """
    if not cache_dir:
        return
    key = _api_cache_key(service, method, query)
    _record_api_response('live', service, method, query, key, response,
                         confirmed_empty=confirmed_empty if is_empty_api_response(response) else None)
    if is_empty_api_response(response):
        if not confirmed_empty:
            return
        response = {_CONFIRMED_EMPTY: True, 'value': response}
    resp_dir = os.path.join(cache_dir, 'api_cache', service)
    os.makedirs(resp_dir, exist_ok=True)
    path = os.path.join(resp_dir, f'{key}.json')
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(response, f, ensure_ascii=False)
    except Exception as exc:
        logger.warning("Failed to write API cache %s: %s", key[:12], exc)
