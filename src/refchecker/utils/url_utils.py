#!/usr/bin/env python3
"""
URL Utilities for Reference Checking

This module provides utilities for URL construction, validation, and manipulation
related to academic references.
"""

import logging
import ipaddress
import os
import re
import socket
import threading
import time
from typing import List, Optional
from urllib.parse import parse_qs, urljoin, urlparse

import requests
import urllib3

from .citation_urls import strip_citation_url_punctuation
from .doi_utils import normalize_doi
from .web_access_errors import PinnedFetchProxyRequired, ResponseTooLarge

logger = logging.getLogger(__name__)

_PDF_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36',
    'Accept': 'application/pdf,application/octet-stream;q=0.9,text/html;q=0.8,*/*;q=0.5',
    'Accept-Language': 'en-US,en;q=0.9',
}

_BLOCKED_HOSTS = {
    'localhost',
    'metadata',
    'metadata.google.internal',
}
_BLOCKED_HOST_SUFFIXES = (
    '.internal',
    '.local',
    '.localhost',
)
_MAX_REDIRECTS = 5
# Limits for one response body, counted after decompression.
MAX_WEBPAGE_BYTES = 10 * 1024 * 1024
MAX_PDF_BYTES = 100 * 1024 * 1024
MAX_READ_SECONDS = 600.0  # as long as download_pdf_bytes keeps retrying by default
_MIN_PDF_READ_SECONDS = 60.0  # one attempt gets this long even if the retry budget is shorter
_READ_CHUNK_BYTES = 16 * 1024
_PDF_PROBE_BYTES = 1024
_NAT64_WELL_KNOWN_PREFIX = ipaddress.IPv6Network('64:ff9b::/96')


def _ensure_public_ip(ip_text: str) -> None:
    ip_obj = ipaddress.ip_address(ip_text)
    if ip_obj in _NAT64_WELL_KNOWN_PREFIX:
        ip_obj = ipaddress.IPv4Address(int(ip_obj) & 0xFFFFFFFF)
    if not ip_obj.is_global:
        raise ValueError(f"Refusing to fetch non-public address: {ip_text}")


def remote_fetch_endpoint(url: str) -> tuple[str, int]:
    """Validate URL authority and return its normalized host and port without DNS."""
    parsed = urlparse(url)
    scheme = (parsed.scheme or '').lower()
    if scheme not in {'http', 'https'}:
        raise ValueError("Only HTTP(S) URLs are supported")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URLs with embedded credentials are not allowed")

    hostname = (parsed.hostname or '').rstrip('.').lower()
    if not hostname:
        raise ValueError("URL is missing a hostname")
    if hostname in _BLOCKED_HOSTS or hostname.endswith(_BLOCKED_HOST_SUFFIXES):
        raise ValueError(f"Refusing to fetch blocked host: {hostname}")
    return hostname, parsed.port or (443 if scheme == 'https' else 80)


def _resolve_remote_fetch_addresses(url: str) -> List[str]:
    """Return the numeric addresses of one lookup, rejecting the URL if any is non-public."""
    hostname, port = remote_fetch_endpoint(url)

    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            addresses = dict.fromkeys(
                info[4][0]
                for info in socket.getaddrinfo(
                    hostname, port, type=socket.SOCK_STREAM,
                )
            )
        except socket.gaierror as exc:
            raise ValueError(f"Could not resolve host: {hostname}") from exc

        if not addresses:
            raise ValueError(f"Could not resolve host: {hostname}")
        for address in addresses:
            _ensure_public_ip(address)
        return list(addresses)
    else:
        _ensure_public_ip(str(ip_obj))
        return [str(ip_obj)]


def validate_remote_fetch_url(url: str) -> str:
    """Validate that a URL points to a public HTTP(S) endpoint before fetching it."""
    _resolve_remote_fetch_addresses(url)
    return url


def is_pdf_payload(content_type: Optional[str], payload: bytes) -> bool:
    """Whether a body is a PDF, judged by its first bytes and then by its content type."""
    start = payload.lstrip()
    if start.startswith((b'%PDF-', b'<')):
        return start.startswith(b'%')
    return (content_type or '').split(';', 1)[0].strip().lower() == 'application/pdf'


def _read_limited(response, *, max_bytes, max_read_seconds, pdf_probe_only) -> None:
    """Load the body into ``response`` piece by piece, then close its connection.

    An oversized error body is cut, because only its status matters; any other
    raises ResponseTooLarge. A redirect body is never read.
    """
    expired = threading.Event()

    def expire():
        expired.set()
        try:
            response.raw.shutdown()
        except (OSError, RuntimeError, ValueError):
            pass  # the connection is already released

    # The read timeout restarts with every byte. Only ending the connection from
    # outside also stops a single read that a trickling server keeps alive.
    timer = threading.Timer(max_read_seconds, expire)
    timer.daemon = True
    body, start = bytearray(), b''  # start: the first bytes behind leading white space
    try:
        timer.start()
        for chunk in () if _is_redirect_response(response.status_code) else response.iter_content(_READ_CHUNK_BYTES):
            body += chunk
            if len(start) < _PDF_PROBE_BYTES:
                start = (start + chunk).lstrip()[:_PDF_PROBE_BYTES]
            is_pdf = bool(start) and is_pdf_payload(response.headers.get('content-type'), start)
            if pdf_probe_only and is_pdf and len(start) == _PDF_PROBE_BYTES:
                break
            limit = max(max_bytes, MAX_PDF_BYTES) if is_pdf else max_bytes
            if max(len(body), response.raw.length_remaining or 0) > limit:
                if response.status_code < 400:
                    raise ResponseTooLarge()
                del body[limit:]
                break
    except Exception:
        if not expired.is_set():
            raise
    finally:
        timer.cancel()
        response.close()
    if expired.is_set():
        raise requests.exceptions.ReadTimeout('The response was not complete before the read deadline')
    response._content = bytes(body)
    response._content_consumed = True


class _PinnedAddressAdapter(requests.adapters.HTTPAdapter):
    """Connect to the validated IP, but authenticate the original authority."""

    address: Optional[str] = None
    read_limits: dict

    def send(self, request, **kwargs):
        request.headers['Host'] = urlparse(request.url).netloc
        response = super().send(request, **kwargs)
        # Read here: Session would load every body in full, a redirect's even with stream=True.
        _read_limited(response, **self.read_limits)
        return response

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        if self.address is None:
            raise ValueError("Remote fetch requires a validated address")
        host, tls = super().build_connection_pool_key_attributes(request, verify, cert)
        if host['scheme'] == 'https':
            authority = urlparse(request.url).hostname.rstrip('.')
            tls.update(server_hostname=authority, assert_hostname=authority)
        host['host'] = self.address
        return host, tls


def _is_redirect_response(status_code: int) -> bool:
    return status_code in {301, 302, 303, 307, 308}


def _no_connection_was_established(error: requests.exceptions.ConnectionError) -> bool:
    """True for an unreachable or unresponsive address, not for TLS or mid-transfer failures."""
    if isinstance(error, requests.exceptions.ConnectTimeout):
        return True
    cause = error.args[0] if error.args else None
    return isinstance(getattr(cause, 'reason', None), urllib3.exceptions.NewConnectionError)


def _get_from_pinned_addresses(session, adapter, url, addresses, *, headers, timeout) -> requests.Response:
    """GET one hop, trying its already validated addresses in order.

    A host may answer with an address this machine cannot reach (e.g. IPv6
    without a route). The other answers of the same lookup are tried without
    resolving again; all attempts share the caller's connect timeout.
    """
    connect, read = timeout if isinstance(timeout, tuple) else (timeout, timeout)
    deadline = None if connect is None else time.monotonic() + connect
    unreachable = None
    for index, address in enumerate(addresses):
        attempt_timeout = connect
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0 and unreachable is not None:
                break
            # Reserve time for addresses we haven't tried. A fast refusal
            # gives its unused time back to the remaining attempts.
            attempt_timeout = remaining / (len(addresses) - index)
        adapter.address = address
        try:
            return session.get(url, timeout=(attempt_timeout, read), headers=headers, allow_redirects=False)
        except requests.exceptions.ConnectionError as exc:
            if not _no_connection_was_established(exc):
                raise
            unreachable = exc
    raise unreachable


def get_public_url(url: str, *, headers: Optional[dict] = None, timeout=30, max_bytes: int = MAX_WEBPAGE_BYTES,
                   max_read_seconds: float = MAX_READ_SECONDS, pdf_probe_only: bool = False) -> requests.Response:
    """GET *url* and follow redirects by hand, validating every hop.

    A body longer than *max_bytes* (for a PDF MAX_PDF_BYTES, if that is more)
    raises ResponseTooLarge, one that takes longer than *max_read_seconds*
    ReadTimeout. With *pdf_probe_only* a PDF is cut after its first bytes, for
    callers that only need to recognize it.

    Resolve and pin a public address separately for each hop. This prevents
    a second hostname lookup from changing the destination of the fetch.
    Raises PinnedFetchProxyRequired if the configured route requires a proxy,
    ValueError for an invalid endpoint, or TooManyRedirects at the redirect limit.
    """
    current_url = url
    with requests.Session() as session:
        # A proxy would choose the connection target instead of the adapter.
        session.trust_env = False
        # A custom trust store changes certificate verification, not routing.
        ca_bundle = os.environ.get('REQUESTS_CA_BUNDLE') or os.environ.get('CURL_CA_BUNDLE')
        if ca_bundle:
            session.verify = ca_bundle
        adapter = _PinnedAddressAdapter()
        adapter.read_limits = dict(
            max_bytes=max_bytes, max_read_seconds=max_read_seconds, pdf_probe_only=pdf_probe_only)
        session.mount('http://', adapter)
        session.mount('https://', adapter)
        for _ in range(_MAX_REDIRECTS + 1):
            # Inspect the route Requests would select, including URL normalization,
            # without giving its environment settings control of the transport.
            prepared_url = requests.Request('GET', current_url).prepare().url
            if requests.utils.select_proxy(prepared_url, requests.utils.get_environ_proxies(prepared_url)):
                raise PinnedFetchProxyRequired()
            response = _get_from_pinned_addresses(
                session, adapter, current_url, _resolve_remote_fetch_addresses(current_url),
                headers=headers, timeout=timeout,
            )
            location = (response.headers.get('location') or '').strip()
            if 300 <= response.status_code < 400 and not location:
                raise requests.HTTPError(
                    f"HTTP {response.status_code} response has no Location header", response=response,
                )
            if not _is_redirect_response(response.status_code):
                return response
            current_url = urljoin(current_url, location)
    raise requests.exceptions.TooManyRedirects(f"Too many redirects for URL: {url}")


def _build_pdf_candidate_urls(url: str) -> List[str]:
    """Build a list of candidate PDF download URLs for a given URL."""
    candidates = [url]
    if 'openreview.net/forum' in url:
        parsed = urlparse(url)
        paper_id = parse_qs(parsed.query).get('id', [None])[0]
        if paper_id:
            candidates.insert(0, f"https://openreview.net/pdf?id={paper_id}")
    return candidates


def download_pdf_bytes(url: str, timeout: int = 60, max_retry_seconds: float = 600.0) -> bytes:
    """Download a PDF from *url* with browser-like headers.

    Tries candidate URLs (e.g. OpenReview forum → pdf) in order and returns
    the raw PDF bytes on the first success.  Retries with exponential backoff
    on 403/429 responses (common with OpenReview rate limiting) and on
    connection/timeout errors until *max_retry_seconds* have elapsed.
    Raises on failure; a proxy policy refusal stops the download immediately.
    """
    import time as _time

    headers = dict(_PDF_HEADERS)
    if 'openreview.net' in url.lower():
        headers['Referer'] = 'https://openreview.net/'

    candidates = _build_pdf_candidate_urls(url)
    # Use shorter connect timeout per attempt so retries don't take forever
    connect_timeout = min(timeout, 15)

    deadline = _time.monotonic() + max_retry_seconds
    last_exc: Optional[Exception] = None
    for candidate_url in dict.fromkeys(candidates):
        attempt = 0
        while True:
            remaining = deadline - _time.monotonic()
            if remaining <= 0 and attempt > 0:
                logger.error(
                    "PDF download for %s exceeded %.0fs retry budget after %d attempts",
                    candidate_url, max_retry_seconds, attempt,
                )
                break  # try next candidate URL
            try:
                response = get_public_url(candidate_url, headers=headers, timeout=(connect_timeout, timeout),
                                          max_bytes=MAX_PDF_BYTES,
                                          max_read_seconds=min(MAX_READ_SECONDS, max(remaining, _MIN_PDF_READ_SECONDS)))

                # Retry on 403/429 with exponential backoff
                if response.status_code in (403, 429):
                    retry_after = response.headers.get('Retry-After')
                    try:
                        backoff = float(retry_after) if retry_after else 0.0
                    except (ValueError, TypeError):
                        backoff = 0.0
                    backoff = max(backoff, 5.0 * (2 ** min(attempt, 4)))  # 5s … 80s
                    backoff = min(backoff, 60.0)  # cap at 60 seconds
                    if _time.monotonic() + backoff > deadline:
                        logger.error(
                            "PDF download got HTTP %d for %s; no time left for retry (attempt %d, %.0fs budget)",
                            response.status_code, candidate_url, attempt + 1, max_retry_seconds,
                        )
                        last_exc = requests.exceptions.HTTPError(
                            f"HTTP {response.status_code} for {candidate_url} (retry budget exhausted)",
                            response=response,
                        )
                        break  # try next candidate URL
                    logger.error(
                        "PDF download got HTTP %d for %s; retrying in %.0fs (attempt %d, %.0fs remaining)",
                        response.status_code, candidate_url, backoff, attempt + 1, remaining,
                    )
                    _time.sleep(backoff)
                    attempt += 1
                    continue

                response.raise_for_status()

                content_type = response.headers.get('content-type', '').lower()
                if 'application/pdf' not in content_type and not response.url.lower().endswith('.pdf'):
                    logger.warning(f"URL might not be a PDF. Content-Type: {content_type}")

                return response.content
            except PinnedFetchProxyRequired:
                raise  # A routing policy refusal is terminal, even with other candidates.
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
                # Connection-level failures: retry with backoff
                last_exc = exc
                backoff = 5.0 * (2 ** min(attempt, 4))
                backoff = min(backoff, 60.0)
                if _time.monotonic() + backoff > deadline:
                    logger.error(
                        "PDF download connection error for %s: %s; no time left for retry (attempt %d)",
                        candidate_url, type(exc).__name__, attempt + 1,
                    )
                    break  # try next candidate URL
                logger.error(
                    "PDF download connection error for %s: %s; retrying in %.0fs (attempt %d, %.0fs remaining)",
                    candidate_url, type(exc).__name__, backoff, attempt + 1, remaining,
                )
                _time.sleep(backoff)
                attempt += 1
            except (requests.exceptions.RequestException, ValueError) as exc:
                # Non-retryable request errors (e.g. invalid URL)
                last_exc = exc
                logger.error(f"Failed to download PDF from URL {candidate_url}: {exc}")
                break  # Don't retry non-transient errors

    raise last_exc  # type: ignore[misc]


def construct_doi_url(doi: str) -> str:
    """
    Construct a proper DOI URL from a DOI string.
    
    Args:
        doi: DOI string
        
    Returns:
        Full DOI URL
    """
    if not doi:
        return ""
    
    # Normalize the DOI first
    normalized_doi = normalize_doi(doi)
    
    # Construct URL
    return f"https://doi.org/{normalized_doi}"


def extract_arxiv_id_from_url(url: str) -> Optional[str]:
    """
    Extract ArXiv ID from an ArXiv URL or text containing ArXiv reference.
    
    This is the common function that handles all ArXiv ID extraction patterns:
    - URLs: https://arxiv.org/abs/1234.5678, https://arxiv.org/pdf/1234.5678.pdf, https://arxiv.org/html/1234.5678
    - Text references: arXiv:1234.5678, arXiv preprint arXiv:1234.5678
    - Version handling: removes version numbers (v1, v2, etc.)
    
    Args:
        url: ArXiv URL or text containing ArXiv reference
        
    Returns:
        ArXiv ID (without version) if found, None otherwise
    """
    if not url or not isinstance(url, str):
        return None
    
    # Pattern 1: arXiv: format (e.g., "arXiv:1610.10099" or "arXiv preprint arXiv:1610.10099")
    arxiv_text_match = re.search(r'arXiv:\s*(\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?!\d)', url, re.IGNORECASE)
    if arxiv_text_match:
        arxiv_id = arxiv_text_match.group(1)
        # Remove version number if present
        return re.sub(r'v\d+$', '', arxiv_id)

    arxiv_doi_match = re.search(r'10\.48550/arxiv[.:](\d{4}\.\d{4,5})(?!\d)', url, re.IGNORECASE)
    if arxiv_doi_match:
        return arxiv_doi_match.group(1)
    
    # Pattern 2: Old-style arXiv URLs with category (e.g. arxiv.org/abs/astro-ph/9901001)
    arxiv_old_match = re.search(r'arxiv\.org/(?:abs|pdf|html)/([a-z-]+/\d{7})(?:v\d+)?', url, re.IGNORECASE)
    if arxiv_old_match:
        return arxiv_old_match.group(1)
    
    # Pattern 3: arxiv.org URLs (abs, pdf, html) - new-style numeric IDs
    # Handle URLs with version numbers and various formats
    arxiv_url_match = re.search(r'arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?(?:[?\#]|$)', url, re.IGNORECASE)
    if arxiv_url_match:
        return arxiv_url_match.group(1)
    
    # Pattern 4: Fallback for simpler URL patterns (only numeric IDs)
    fallback_match = re.search(r'arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})', url, re.IGNORECASE)
    if fallback_match:
        return fallback_match.group(1)
    
    return None


# A bare arXiv identifier: new style (2401.12345, optional version) or old
# style with archive and optional subject class (hep-th/9901001, math.GT/0309136).
_BARE_ARXIV_ID = re.compile(r'(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?', re.IGNORECASE)


_LOCAL_PATH = re.compile(r'(?:[a-z]:)?[\\/]|~|\.{1,2}[\\/]|file:', re.IGNORECASE)


def is_local_path(value: str) -> bool:
    """Whether a source given as a link is written as a file or network path, by its form alone."""
    return bool(_LOCAL_PATH.match((value or '').strip()))


def paper_source_problem(value: str) -> Optional[str]:
    """Explain why a bulk entry is neither an HTTP(S) URL nor an arXiv identifier.

    Returns None for an acceptable entry. This is a syntax check only and
    gives no SSRF protection: callers must still run validate_remote_fetch_url
    on HTTP(S) entries (start_batch_check does), and fetches must use
    get_public_url so that redirect targets are validated too.
    """
    entry = (value or '').strip()
    if not entry:
        return "The entry is empty"
    try:
        parsed = urlparse(entry)
        hostname = parsed.hostname
    except ValueError:  # e.g. an unclosed IPv6 bracket: 'http://[abc'
        return "The URL has no valid host name"
    if (parsed.scheme or '').lower() in {'http', 'https'}:
        return None if hostname else "The URL has no valid host name"
    if not is_local_path(entry) and (extract_arxiv_id_from_url(entry) or _BARE_ARXIV_ID.fullmatch(entry)):
        return None
    return "Not a URL (http:// or https://) or an arXiv ID"


def construct_arxiv_url(arxiv_id: str, url_type: str = "abs") -> str:
    """
    Construct an ArXiv URL from an ArXiv ID.
    
    Args:
        arxiv_id: ArXiv identifier
        url_type: Type of URL ('abs' for abstract, 'pdf' for PDF)
        
    Returns:
        Full ArXiv URL
    """
    if not arxiv_id:
        return ""
    
    # Remove version number if present for consistency
    clean_id = arxiv_id.replace('v1', '').replace('v2', '').replace('v3', '')
    
    if url_type == "pdf":
        return f"https://arxiv.org/pdf/{clean_id}.pdf"
    else:
        return f"https://arxiv.org/abs/{clean_id}"


def construct_semantic_scholar_url(paper_id: str) -> str:
    """
    Construct a Semantic Scholar URL from a paper ID.
    
    Args:
        paper_id: Semantic Scholar paper ID — either a 40-character hex hash
                  (paperId) or a numeric string (CorpusId).
        
    Returns:
        Full Semantic Scholar URL
    """
    if not paper_id:
        return ""
    
    # Numeric IDs are CorpusIds — use the API redirect URL which resolves
    # to the correct paper page.  The web /paper/ path only works with
    # 40-char SHA-hash paperIds.
    if paper_id.isdigit():
        return f"https://api.semanticscholar.org/CorpusID:{paper_id}"
    
    return f"https://www.semanticscholar.org/paper/{paper_id}"


def construct_openalex_url(work_id: str) -> str:
    """
    Construct an OpenAlex URL from a work ID.
    
    Args:
        work_id: OpenAlex work identifier
        
    Returns:
        Full OpenAlex URL
    """
    if not work_id:
        return ""
    
    # Remove prefix if present
    clean_id = work_id.replace('https://openalex.org/', '')
    
    return f"https://openalex.org/{clean_id}"


def construct_pubmed_url(pmid: str) -> str:
    """
    Construct a PubMed URL from a PMID.
    
    Args:
        pmid: PubMed identifier
        
    Returns:
        Full PubMed URL
    """
    if not pmid:
        return ""
    
    # Remove PMID prefix if present
    clean_pmid = pmid.replace('PMID:', '').strip()
    
    return f"https://pubmed.ncbi.nlm.nih.gov/{clean_pmid}/"


def get_best_available_url(external_ids: dict, open_access_pdf: Optional[str] = None, paper_id: Optional[str] = None) -> Optional[str]:
    """
    Get the best available URL from a paper's external IDs and open access information.
    Priority: Open Access PDF > DOI > ArXiv > Semantic Scholar > OpenAlex > PubMed
    
    Args:
        external_ids: Dictionary of external identifiers
        open_access_pdf: Open access PDF URL if available
        paper_id: Semantic Scholar paperId (SHA hash) if available
        
    Returns:
        Best available URL or None if no valid URL found
    """
    # Priority 1: Open access PDF
    if open_access_pdf:
        return open_access_pdf
    
    # Priority 2: DOI URL
    if external_ids.get('DOI'):
        return construct_doi_url(external_ids['DOI'])
    
    # Priority 3: ArXiv URL
    if external_ids.get('ArXiv'):
        return construct_arxiv_url(external_ids['ArXiv'])
    
    # Priority 4: Semantic Scholar URL (using paperId, not CorpusId)
    if paper_id:
        return construct_semantic_scholar_url(paper_id)
    
    # Priority 5: OpenAlex URL
    if external_ids.get('OpenAlex'):
        return construct_openalex_url(external_ids['OpenAlex'])
    
    # Priority 6: PubMed URL
    if external_ids.get('PubMed'):
        return construct_pubmed_url(external_ids['PubMed'])
    
    return None


def validate_url_format(url: str) -> bool:
    """
    Basic validation of URL format.
    
    Args:
        url: URL to validate
        
    Returns:
        True if URL appears to be valid, False otherwise
    """
    if not url:
        return False
    
    # Basic URL format check
    return url.startswith(('http://', 'https://')) and '.' in url


def clean_url(url: str) -> str:
    """
    Clean a URL by removing common issues like extra spaces, fragments, malformed LaTeX, etc.
    
    This function handles:
    - Whitespace trimming
    - Malformed LaTeX URL wrappers like \\url{https://...}
    - Markdown-style links like [text](url)
    - Trailing punctuation from academic references
    - DOI URL query parameter cleanup
    
    Args:
        url: URL to clean
        
    Returns:
        Cleaned URL
    """
    url = clean_url_punctuation(url)
    
    # Note: Preserving query parameters for all URLs now
    # Previously this function removed query parameters for non-DOI URLs,
    # but this was causing issues with OpenReview and other URLs that need their parameters
    # Only remove query parameters for DOI URLs where they're typically not needed
    if '?' in url and 'doi.org' in url:
        base_url, params = url.split('?', 1)
        url = base_url
    
    return url


def clean_url_punctuation(url: str) -> str:
    """
    Clean trailing punctuation from URLs that often gets included during extraction.
    
    This function removes trailing punctuation that commonly gets extracted with URLs
    from academic references (periods, commas, semicolons, etc.) while preserving
    legitimate URL characters including query parameters.
    
    Args:
        url: URL string that may have trailing punctuation
        
    Returns:
        Cleaned URL with trailing punctuation removed
    """
    if not url:
        return ""
    
    # Remove leading/trailing whitespace
    url = url.strip()
    
    # Handle malformed URLs that contain \\url{} wrappers within the URL text
    # e.g., "https://\\url{https://www.example.com/}" -> "https://www.example.com/"
    url_pattern = r'https?://\\url\{(https?://[^}]+)\}'
    url_match = re.search(url_pattern, url)
    if url_match:
        url = url_match.group(1)
    
    # Handle markdown-style links like [text](url) or [url](url)
    # e.g., "[https://example.com](https://example.com)" -> "https://example.com"
    markdown_pattern = r'\[[^\]]*\]\((https?://\S+)\)(?=\s|[.,;!?]*$)'
    markdown_match = re.search(markdown_pattern, url)
    if markdown_match:
        # Use the URL from parentheses
        url = markdown_match.group(1)
    
    url = _strip_glued_pdf_citation_tail(url)

    # Remove trailing punctuation that's commonly part of sentence structure
    # but preserve legitimate URL characters
    return strip_citation_url_punctuation(url)


def _strip_glued_pdf_citation_tail(url: str) -> str:
    """Trim a next-reference citation accidentally appended after a PDF URL."""
    if not url:
        return ""

    match = re.search(r'(?i)(\.pdf)(?:%20|\s).+$', url)
    if not match:
        return url

    return url[:match.end(1)]
