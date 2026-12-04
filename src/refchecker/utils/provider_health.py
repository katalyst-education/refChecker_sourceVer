"""Functional database availability checks shared by every execution path.

Each online check asks for a known record using the configured adapter's
endpoint, credentials, pacing and parser. Requests bypass reference caches and
bibliographic scoring. Local probes use SQLite read-only connections.
Observations are stored by effective connection settings (endpoint, credentials,
transport), so every user with the same connection sees the latest one.
The availability view reuses an observation for 24 hours; scans accept one
that is at most a minute old, and a scan's newer observation replaces the
stored one. Explicit refreshes respect rate-limit cooldowns. A server can keep
the observations across restarts with ``configure_persistence``.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import logging
import math
import os
import tempfile
import re
import sqlite3
import threading
import time
import unicodedata
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

import requests

from refchecker.checkers.provider_retry import ProviderUnavailable, retry_after_seconds
from refchecker.utils.database_config import DATABASE_LABELS, DATABASE_LOOKUP_ORDER, resolve_db_file
from refchecker.utils.doi_utils import normalize_doi

logger = logging.getLogger(__name__)
DEFAULT_TIMEOUT_SECONDS = 25.0
# How old an observation a scan accepts; also the fallback rate-limit delay.
DEFAULT_CACHE_TTL_SECONDS = 60.0
# How long an observation is stored and reused by the availability view.
STORED_OBSERVATION_TTL_SECONDS = 24 * 60 * 60.0
REQUEST_TIMEOUT_SECONDS = 5.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_WORKERS = 6
LOCAL_SNAPSHOT_STALE_AFTER_DAYS = 90

# These fixtures identify works from each provider's own collection. Specialist
# indexes use their own record identifiers. The source URL documents identity.
ARTICLE_PROBE = {
    'title': 'Deep learning', 'authors': ['Yann LeCun', 'Yoshua Bengio', 'Geoffrey Hinton'],
    'year': 2015, 'journal': 'Nature', 'doi': '10.1038/nature14539',
    'source_url': 'https://www.nature.com/articles/nature14539',
}
BOOK_PROBE = {
    'title': 'Halbleiter-Schaltungstechnik', 'authors': ['Ulrich Tietze', 'Christoph Schenk'],
    'year': 2002, 'isbn': '9783540428497', 'isbn10': '3540428496', 'bibtex_type': 'book',
    'source_url': 'https://books.google.com/books?id=i2_iwAEACAAJ',
}
ATTENTION_PROBE = {
    'title': 'Attention Is All You Need', 'authors': ['Ashish Vaswani'], 'year': 2017,
    'arxiv_id': '1706.03762', 'dblp_key': 'conf/nips/VaswaniSPUJGKP17',
    'source_url': 'https://arxiv.org/abs/1706.03762',
}
PROVIDERS = (
    ('crossref', 'CrossRef', ARTICLE_PROBE),
    ('openalex', 'OpenAlex', ARTICLE_PROBE),
    ('semantic_scholar', 'Semantic Scholar', ATTENTION_PROBE),
    ('dblp', 'DBLP', ATTENTION_PROBE),
    ('springer_nature', 'Springer Nature', ARTICLE_PROBE),
    ('dnb', 'DNB Catalogue', BOOK_PROBE),
    ('tib', 'TIB Catalogue', BOOK_PROBE),
    ('open_library', 'Open Library', {
        'title': 'The Hobbit', 'open_library_key': '/works/OL27482W',
        'source_url': 'https://openlibrary.org/works/OL27482W',
    }),
    ('arxiv_citation', 'arXiv', ATTENTION_PROBE),
    ('econbiz', 'EconBiz', {
        'title': 'The paradox of investment : a contribution to the theory of demand-led economic growth',
        'econbiz_id': '10014546193',
        'source_url': 'https://www.econbiz.de/Record/-/10014546193',
    }),
    ('zdb', 'ZDB Catalogue', {
        'title': 'Nature', 'issn': '0028-0836',
        'source_url': 'https://portal.issn.org/resource/ISSN/0028-0836',
    }),
    ('google_books', 'Google Books', BOOK_PROBE),
    ('openreview', 'OpenReview', {
        'title': 'DINOv2: Learning Robust Visual Features without Supervision',
        'openreview_id': 'a68SUt6zFt',
        'source_url': 'https://openreview.net/forum?id=a68SUt6zFt',
    }),
    ('acl_anthology', 'ACL Anthology', {
        'title': 'Bleu: a Method for Automatic Evaluation of Machine Translation',
        'acl_id': 'P02-1040', 'doi': '10.3115/1073083.1073135',
        'source_url': 'https://aclanthology.org/P02-1040/',
    }),
    ('datacite', 'DataCite', {
        'title': 'DataCite Metadata Schema Documentation for the Publication and Citation of Research Data and Other Research Outputs',
        'doi': '10.14454/qdd3-ps68',
        'source_url': 'https://support.datacite.org/docs/api-get-doi',
    }),
    ('paperclip', 'Paperclip', ATTENTION_PROBE),
)

_LOCK = threading.Lock()
# scope -> (wall-clock time observed, result). Wall-clock so that persisted
# observations keep their age across restarts.
_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}
_MAX_STORED = 512
_STORE_PATH: Optional[Path] = None
_IN_FLIGHT: Dict[str, Future] = {}
_POOL = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix='ProviderHealth')
_CROSSREF_PUBLIC_GATE = threading.BoundedSemaphore(1)
_CROSSREF_POLITE_GATE = threading.BoundedSemaphore(3)


def _base_result(status: str, detail: str, **extra: Any) -> Dict[str, Any]:
    checked_at = datetime.now(timezone.utc)
    return {
        'status': status, 'detail': detail, 'duration_ms': 0,
        'checked_at': checked_at.isoformat(),
        'expires_at': (checked_at + timedelta(seconds=STORED_OBSERVATION_TTL_SECONDS)).isoformat(),
        'cached': False, **extra,
    }


def _probe_info(reference: Mapping[str, Any], provider: Optional[str] = None) -> Dict[str, Any]:
    preferred = {'dblp': 'dblp_key', 'arxiv_citation': 'arxiv_id', 'semantic_scholar': 'arxiv_id',
                 'acl_anthology': 'acl_id', 'open_library': 'open_library_key',
                 'openreview': 'openreview_id', 'econbiz': 'econbiz_id'}.get(provider)
    identifier = str(reference[preferred]) if preferred and reference.get(preferred) else next((str(reference[key]) for key in (
        'doi', 'isbn', 'issn', 'arxiv_id', 'dblp_key', 'open_library_key', 'openreview_id', 'acl_id', 'econbiz_id',
    ) if reference.get(key)), None)
    return {'title': reference['title'], 'identifier': identifier, 'source_url': reference.get('source_url')}


def _headers(instance: Any) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    for candidate in (getattr(instance, 'session', None), getattr(instance, '_session', None)):
        if candidate is not None:
            headers.update(dict(getattr(candidate, 'headers', {}) or {}))
    headers.update(dict(getattr(instance, 'headers', {}) or {}))
    return headers


def _scope_key(name: str, instance: Any) -> str:
    settings = {'provider': name, 'class': type(instance).__module__ + '.' + type(instance).__qualname__}
    for key in ('base_url', 'BASE_URL', 'SEARCH_URL', 'api_url', 'api_v2_url', 'api_key', 'sources'):
        value = getattr(instance, key, None)
        if value is not None:
            settings[key] = value
    settings['headers'] = _headers(instance)
    for candidate in (getattr(instance, 'session', None), getattr(instance, '_session', None)):
        if candidate is not None:
            for key in ('proxies', 'verify', 'cert', 'trust_env', 'auth'):
                settings[key] = str(getattr(candidate, key, None))
            settings['params'] = dict(getattr(candidate, 'params', {}) or {})
            cookies = getattr(candidate, 'cookies', None)
            settings['cookies'] = [(cookie.name, cookie.value, cookie.domain, cookie.path) for cookie in cookies] if cookies is not None else []
    if not type(instance).__module__.startswith('refchecker.checkers.'):
        settings['instance'] = id(instance)
    if name == 'paperclip':
        settings['credential_fingerprint'] = getattr(instance, '_health_credential_fingerprint', None)
    return hashlib.sha256(json.dumps(settings, sort_keys=True, default=str).encode()).hexdigest()


def clear_health_cache() -> None:
    """Clear completed observations after configuration changes or in tests."""
    with _LOCK:
        _CACHE.clear()
        _save_locked()


def configure_persistence(path: Optional[os.PathLike | str]) -> None:
    """Keep observations in ``path`` (JSON) and load the ones still valid.

    Only scope fingerprints (SHA-256) and probe results are written, never
    credentials. Pass None to keep observations in memory only.
    """
    global _STORE_PATH
    with _LOCK:
        _STORE_PATH = Path(path) if path else None
        if _STORE_PATH is None:
            return
        try:
            saved = json.loads(_STORE_PATH.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            logger.warning('Saved database availability could not be read; starting empty')
            return
        cutoff = time.time() - STORED_OBSERVATION_TTL_SECONDS
        for scope, entry in (saved.get('observations') or {}).items() if isinstance(saved, dict) else ():
            try:
                observed, result = float(entry['observed']), entry['result']
            except (KeyError, TypeError, ValueError):
                continue
            if isinstance(result, dict) and observed > cutoff and scope not in _CACHE:
                _CACHE[scope] = (observed, result)


def _save_locked() -> None:
    """Write the stored observations; the caller holds _LOCK."""
    if _STORE_PATH is None:
        return
    cutoff = time.time() - STORED_OBSERVATION_TTL_SECONDS
    payload = {'version': 1, 'observations': {
        scope: {'observed': observed, 'result': result}
        for scope, (observed, result) in _CACHE.items() if observed > cutoff
    }}
    try:
        _STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=_STORE_PATH.parent, prefix='.provider_health.', suffix='.tmp')
        try:
            with os.fdopen(handle, 'w', encoding='utf-8') as stream:
                json.dump(payload, stream)
            os.replace(temporary, _STORE_PATH)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    except OSError:
        logger.warning('Database availability could not be saved', exc_info=True)


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Availability check timed out')
    return remaining


def _paced(instance: Any, name: str, deadline: float) -> None:
    _remaining(deadline)
    if name == 'semantic_scholar':
        instance._ss_limiter.wait()
    elif name == 'arxiv_citation':
        instance.rate_limiter.wait()
    else:
        pace = getattr(instance, '_wait_for_slot', None) or getattr(instance, '_throttle', None)
        if callable(pace):
            pace()
    _remaining(deadline)


def _request(instance: Any, name: str, url: str, params: Optional[dict], deadline: float) -> requests.Response:
    """Use isolated transport settings and a small bounded uncached response."""
    _paced(instance, name, deadline)
    session = requests.Session()
    source = getattr(instance, 'session', None) or getattr(instance, '_session', None)
    if source is not None:
        for attribute in ('proxies', 'verify', 'cert', 'trust_env', 'auth'):
            if hasattr(source, attribute):
                setattr(session, attribute, copy.copy(getattr(source, attribute)))
        session.cookies.update(getattr(source, 'cookies', {}) or {})
        session.params.update(dict(getattr(source, 'params', {}) or {}))
    session.headers.update(_headers(instance))
    response = None
    try:
        remaining = _remaining(deadline)
        transport = session.post if name == 'openreview' else session.get
        arguments = {'json': params} if name == 'openreview' else {'params': params}
        read_timeout = instance.REQUEST_TIMEOUT if name == 'dblp' else REQUEST_TIMEOUT_SECONDS
        response = transport(url, **arguments,
                             timeout=(min(3.05, remaining), min(read_timeout, remaining)),
                             stream=True, allow_redirects=False)
        # Google and OpenReview expose configuration/challenge failures through
        # structured codes. Read bounded error bodies and emit fixed messages.
        if response.status_code != 200:
            if ((name == 'google_books' and response.status_code in {400, 403, 429})
                    or (name == 'openreview' and response.status_code == 403)):
                chunks, size = [], 0
                for chunk in response.iter_content(chunk_size=8192):
                    _remaining(deadline)
                    size += len(chunk)
                    if size > 65536:
                        break
                    chunks.append(chunk)
                else:
                    response._content = b''.join(chunks)
                    response._content_consumed = True
            return response
        chunks, size = [], 0
        for chunk in response.iter_content(chunk_size=8192):
            _remaining(deadline)
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise ValueError('Availability response exceeded the size limit')
            chunks.append(chunk)
        response._content = b''.join(chunks)
        response._content_consumed = True
        return response
    finally:
        if response is not None:
            response.close()
        session.close()


def _request_plan(name: str, instance: Any, reference: dict) -> tuple[str, Optional[dict]]:
    """Keep tiny health requests aligned with each adapter's lookup routes."""
    base = str(getattr(instance, 'base_url', '')).rstrip('/')
    doi = reference.get('doi')
    if name == 'crossref':
        return f'{base}/works/{quote(doi, safe="/")}', None
    if name == 'openalex':
        return f'{base}/works/doi:{quote(doi, safe="/")}', {'select': 'id,doi,display_name'}
    if name == 'semantic_scholar':
        return f'{base}/paper/ARXIV:{reference["arxiv_id"]}', {'fields': 'title,externalIds,paperId'}
    if name == 'dblp':
        return instance.search_request(reference['title'], max_hits=3)
    if name == 'springer_nature':
        return base, {'api_key': instance.api_key, 'q': instance._query_for_reference(reference), 's': 1, 'p': 1}
    if name in {'dnb', 'tib', 'zdb'}:
        return base, {'version': '1.1', 'operation': 'searchRetrieve',
                      'query': instance._queries_for_reference(reference)[0],
                      'recordSchema': instance.record_schema, 'maximumRecords': 3}
    if name == 'open_library':
        return f'{base}/search.json', {'q': 'The Hobbit', 'limit': 3, 'fields': 'key,title,author_name'}
    if name == 'arxiv_citation':
        return f'{base}/{reference["arxiv_id"]}', None
    if name == 'econbiz':
        return f'{base}/search', {'q': reference['title'], 'fulltext': 'false', 'size': 3, 'sort': 'score desc'}
    if name == 'google_books':
        return base, {'q': f'isbn:{reference["isbn"]}', 'maxResults': 1, 'printType': 'books', 'projection': 'full'}
    if name == 'openreview':
        return instance.metadata_request(reference['openreview_id'])
    if name == 'datacite':
        from refchecker.checkers.datacite import API_BASE
        return f'{API_BASE}/{quote(doi, safe="/")}', None
    raise ValueError('Unsupported provider health lookup')


def _records(name: str, instance: Any, response: requests.Response) -> List[dict]:
    """Validate the response envelope and reuse existing catalogue parsers."""
    if name in {'dnb', 'tib', 'zdb'}:
        root = ElementTree.fromstring(response.content)
        if root.tag != '{http://www.loc.gov/zing/srw/}searchRetrieveResponse':
            raise ValueError('Invalid SRU response')
        return instance._parse_response(response.content)
    if name == 'arxiv_citation':
        if not response.text.lstrip().startswith('@'):
            raise ValueError('Invalid BibTeX response')
        record = instance.parse_bibtex(response.text)
        if not isinstance(record, dict) or not record.get('title'):
            raise ValueError('Invalid BibTeX record')
        return [record]
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError('Invalid JSON response envelope')
    if name == 'crossref':
        records = [payload['message']] if isinstance(payload.get('message'), dict) else None
    elif name == 'openalex':
        records = [payload] if 'id' in payload else None
    elif name == 'semantic_scholar':
        records = [payload] if 'paperId' in payload else None
    elif name == 'dblp':
        records = [row['info'] for row in instance.parse_search_response(response)]
    elif name == 'springer_nature':
        records = payload.get('records')
    elif name == 'open_library':
        records = payload.get('docs')
    elif name == 'econbiz':
        hits = payload.get('hits')
        records = hits.get('hits') if isinstance(hits, dict) else None
        if isinstance(records, list):
            records = [row.get('_source', row) for row in records if isinstance(row, dict)]
    elif name == 'google_books':
        records = payload.get('items', []) if 'totalItems' in payload or 'items' in payload else None
        if isinstance(records, list):
            records = [row.get('volumeInfo', {}) for row in records if isinstance(row, dict)]
    elif name == 'openreview':
        records = [dict(instance._parse_api_response(row), _health_note_id=row.get('id'))
                   for row in instance.parse_notes_response(response)]
    elif name == 'datacite':
        data = payload.get('data')
        records = [data['attributes']] if isinstance(data, dict) and isinstance(data.get('attributes'), dict) else None
    else:
        records = None
    if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
        raise ValueError('Invalid provider response envelope')
    return records


def _normalized_text(value: Any) -> str:
    if isinstance(value, list):
        value = next(iter(value), '')
    return re.sub(r'[^a-z0-9]', '', unicodedata.normalize('NFKD', str(value or '')).casefold())


def _matches(name: str, record: dict, reference: dict) -> bool:
    title = record.get('title') or record.get('display_name')
    if name == 'datacite':
        title = next((row.get('title') for row in record.get('titles', []) if isinstance(row, dict)), None)
    if not title:
        return False
    if name in {'crossref', 'openalex', 'springer_nature', 'datacite'}:
        external = record.get('externalIds') or {}
        actual = record.get('doi') or record.get('DOI') or external.get('DOI')
        return normalize_doi(actual) == normalize_doi(reference['doi'])
    if name == 'semantic_scholar':
        arxiv_id = str((record.get('externalIds') or {}).get('ArXiv') or '')
        return (arxiv_id.split('v')[0] == reference['arxiv_id']
                and _normalized_text(title) == _normalized_text(reference['title']))
    if name == 'econbiz':
        return str(record.get('id') or '') == reference['econbiz_id']
    if name == 'dblp':
        key = record.get('key') or urlsplit(str(record.get('url') or '')).path.removeprefix('/rec/').removesuffix('.html')
        return key == reference['dblp_key']
    if name == 'acl_anthology':
        return (record.get('id') == reference['acl_id']
                and normalize_doi(record.get('doi')) == normalize_doi(reference['doi']))
    if name == 'open_library':
        return record.get('key') == reference['open_library_key']
    if name == 'openreview':
        return record.get('_health_note_id') == reference['openreview_id']
    if name == 'zdb':
        return _normalized_text(record.get('issn')) == _normalized_text(reference['issn'])
    if name in {'dnb', 'tib', 'google_books'}:
        isbns = {_normalized_text(reference['isbn']), _normalized_text(reference.get('isbn10'))} - {''}
        identifiers = [record.get('isbn')]
        identifiers.extend(row.get('identifier') for row in record.get('industryIdentifiers', []) if isinstance(row, dict))
        return any(isbn in _normalized_text(value) for value in identifiers if value for isbn in isbns)
    if name == 'arxiv_citation':
        arxiv_id = str(record.get('arxiv_id') or record.get('eprint')
                       or (record.get('externalIds') or {}).get('ArXiv') or '')
        return (arxiv_id.split('v')[0] == reference['arxiv_id']
                and _normalized_text(title) == _normalized_text(reference['title']))
    return _normalized_text(title) == _normalized_text(reference['title'])


def _has_credentials(instance: Any) -> bool:
    return bool(getattr(instance, 'api_key', None) or any(
        value for key, value in _headers(instance).items()
        if key.casefold() in {'authorization', 'x-api-key', 'x-goog-api-key', 'crossref-api-key'}
    ))


def _http_failure(response: requests.Response, *, has_credentials: bool = True,
                  provider: Optional[str] = None) -> Dict[str, Any]:
    status = response.status_code
    if provider == 'openreview':
        from refchecker.checkers.openreview_checker import OpenReviewReferenceChecker
        if OpenReviewReferenceChecker.requires_browser_verification(response):
            return _base_result('failed', 'The provider requires browser verification for this connection.',
                                http_status=status, reason='access_restricted')
    if provider == 'google_books' and status in {400, 403, 429}:
        # Only interpret allowlisted reason codes. Provider messages, URLs and
        # metadata can echo secrets and must never enter the health snapshot.
        content = getattr(response, '_content', None)
        try:
            payload = json.loads(content) if isinstance(content, bytes) and len(content) <= 65536 else {}
            error = payload.get('error', {}) if isinstance(payload, dict) else {}
            reasons = {
                row.get('reason') for field in ('errors', 'details')
                for row in (error.get(field, []) if isinstance(error, dict) else [])
                if isinstance(row, dict) and isinstance(row.get('reason'), str)
            }
        except (ValueError, TypeError):
            reasons = set()
        if reasons & {'API_KEY_INVALID', 'keyInvalid', 'API_KEY_EXPIRED'}:
            return _base_result('credentials', 'Google Books rejected the API key. Replace the configured key.',
                                http_status=status, reason='invalid_api_key')
        if reasons & {'SERVICE_DISABLED', 'accessNotConfigured'}:
            return _base_result('credentials', 'Enable the Books API in the Google Cloud project associated with this key.',
                                http_status=status, reason='api_disabled')
        if reasons & {'API_KEY_SERVICE_BLOCKED', 'API_KEY_HTTP_REFERRER_BLOCKED', 'API_KEY_IP_ADDRESS_BLOCKED'}:
            return _base_result('credentials', 'The API key restrictions prevent this server from using Google Books. Check the key permissions.',
                                http_status=status, reason='key_restrictions')
    if provider == 'dblp' and status == 202 and 'text/html' in response.headers.get('Content-Type', '').casefold():
        return _base_result('failed', 'The provider requires browser verification for this connection.',
                            http_status=status, reason='access_restricted')
    if status == 429:
        delay = max(1, math.ceil(retry_after_seconds(response, DEFAULT_CACHE_TTL_SECONDS)))
        return _base_result('rate_limited', f'Provider rate limited requests (HTTP 429). Retry after {delay}s.',
                            http_status=status, retry_after_seconds=delay,
                            retry_at=(datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat())
    if status == 401:
        return _base_result('credentials', 'The provider rejected the configured credentials (HTTP 401).', http_status=status)
    if status == 403:
        if has_credentials:
            return _base_result('credentials', 'The provider restricted access to this lookup (HTTP 403). Check credentials and access permissions.', http_status=status)
        return _base_result('failed', 'The provider restricted access from this connection (HTTP 403).', http_status=status, reason='access_restricted')
    if status == 404:
        if provider in {'springer_nature', 'dblp', 'openreview', 'google_books', 'open_library',
                        'econbiz', 'dnb', 'tib', 'zdb'}:
            return _base_result('failed', 'The provider lookup endpoint returned HTTP 404. Check the configured API endpoint and service availability.',
                                http_status=status, reason='endpoint_unavailable')
        return _base_result('no_match', 'The database answered; the test reference was missing (HTTP 404).', http_status=status)
    if status == 400:
        return _base_result('failed', 'The provider rejected the test lookup (HTTP 400). Check the API configuration and request parameters.',
                            http_status=status, reason='request_error')
    result = _base_result('failed', f'The provider returned HTTP {status}.', http_status=status,
                          reason='unexpected_status' if status < 400 else 'service_error' if status >= 500 else 'request_error')
    if status >= 500 and response.headers.get('Retry-After'):
        delay = max(1, math.ceil(retry_after_seconds(response, DEFAULT_CACHE_TTL_SECONDS)))
        result.update(retry_after_seconds=delay, retry_at=(datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat())
    return result


def _paperclip_record_found(payload: Any, arxiv_id: str) -> bool:
    raw = getattr(payload, 'raw', None)
    tool_result = raw.get('result') if isinstance(raw, Mapping) else None
    if getattr(payload, 'exit_code', 0) or (isinstance(tool_result, Mapping) and tool_result.get('isError')):
        raise ValueError('Paperclip lookup reported an error')

    rows = payload if isinstance(payload, list) else getattr(payload, 'papers', getattr(payload, 'results', None))
    if rows:
        for row in rows:
            record = row if isinstance(row, Mapping) else row.model_dump()
            for key in ('id', 'paper_id', 'arxiv_id'):
                value = str(record.get(key) or '').removeprefix('arx_')
                if re.fullmatch(re.escape(arxiv_id) + r'(?:v\d+)?', value):
                    return True
        return False

    # API-key lookups can return the provider's formatted output without
    # structured rows. Require a positive result count and an exact corpus ID.
    output = re.sub(r'\x1b\[[0-9;]*m', '', str(getattr(payload, 'output', '') or ''))
    count = re.search(r'(?im)^\s*Found\s+(\d+)\s+papers?\b', output)
    if count:
        if int(count.group(1)) == 0:
            return False
        ids = re.findall(r'(?<![\w.])arx_(\d{4}\.\d{4,5})(?:v\d+)?(?![\w.])', output[count.end():])
        if ids:
            return arxiv_id in ids
    if re.search(r'(?im)^\s*No (?:matching )?papers found[.!]?\s*$', output):
        return False
    structured = getattr(payload, 'result_data', None)
    if isinstance(payload, list) or (isinstance(structured, Mapping) and any(
        isinstance(structured.get(key), list) for key in ('papers', 'results')
    )):
        return False
    raise ValueError('Paperclip lookup did not expose a result')


def _probe(name: str, instance: Any, reference: dict, deadline: float) -> Dict[str, Any]:
    _remaining(deadline)
    # Injected adapters retain the original simple test/custom integration
    # contract. Built-in probes use the small transport-level requests below.
    if not type(instance).__module__.startswith('refchecker.checkers.'):
        clone = copy.copy(instance)
        clone.cache_dir = None
        data, findings, _url = clone.verify_reference(dict(reference))
        failure = next((f for f in findings or [] if isinstance(f, dict) and f.get('error_type') == 'api_failure'), None)
        if failure:
            status = failure.get('http_status')
            return _base_result('failed', f"{failure.get('error_details') or 'Provider request failed'}" + (f' (HTTP {status})' if status else ''))
        found = bool(data and _normalized_text(data.get('title')) == _normalized_text(reference['title']))
        return _base_result('ok' if found else 'no_match', 'Test reference found.' if found else 'The database answered; the test reference was missing.')
    if name == 'paperclip':
        if not getattr(instance, 'enabled', False) or getattr(instance, 'client', None) is None:
            return _base_result('failed', 'The Paperclip client could not be initialized.')
        # The adapter's ordinary helper turns SDK exceptions into empty lists;
        # direct access retains the error for availability classification.
        signature = inspect.signature(instance.client.lookup)
        if 'timeout' not in signature.parameters and not any(
            value.kind == inspect.Parameter.VAR_KEYWORD for value in signature.parameters.values()
        ):
            return _base_result('failed', 'The installed Paperclip client requires an update for bounded availability checks.', reason='unsupported_client')
        payload = instance.client.lookup('arxiv', reference['arxiv_id'], limit=1,
                                         timeout=min(REQUEST_TIMEOUT_SECONDS, _remaining(deadline)))
        found = _paperclip_record_found(payload, reference['arxiv_id'])
        return _base_result('ok' if found else 'no_match',
                            'Test reference found.' if found else 'The database answered; the test reference was missing.',
                            probe_found=found)
    if name == 'acl_anthology':
        from refchecker.utils.acl_anthology_index import AnthologyUnavailable

        # Verification uses the shared title index, not the Anthology website.
        try:
            records = instance._search(reference['title'])
        except AnthologyUnavailable:
            return _base_result('failed', 'The ACL Anthology index could not be loaded.', reason='index_unavailable')
        # Callers bound their own wait; a completed lookup is still cacheable.
        found = any(_matches(name, row, reference) for row in records)
        return _base_result('ok' if found else 'no_match',
                            'Test reference found.' if found else 'The index answered; the expected test reference was missing.',
                            probe_found=found)
    url, params = _request_plan(name, instance, reference)
    responses: List[requests.Response] = []

    def fetch(_attempt: int = 1):
        if name == 'springer_nature':
            allowed, reason, detail = instance._reserve_request()
            if not allowed:
                result = _base_result('rate_limited', 'Provider request quota or cooldown is active.', reason=reason)
                if detail:
                    result.update(retry_after_seconds=detail, retry_at=(datetime.now(timezone.utc) + timedelta(seconds=detail)).isoformat())
                raise _LocalLimit(result)
        response = _request(instance, name, url, params, deadline)
        responses.append(response)
        if name == 'springer_nature' and response.status_code == 429:
            instance._set_cooldown(retry_after_seconds(response, instance._rate_limit_fallback))
        return response

    policy = getattr(instance, '_retry_policy', None)
    if name in {'dblp', 'springer_nature'} and policy is not None:
        scope = instance.BASE_URL if name == 'dblp' else (instance.base_url, instance._key_id)
        def bounded_wait(seconds):
            if seconds > _remaining(deadline):
                raise TimeoutError('Availability check timed out')
            if seconds:
                time.sleep(seconds)
        try:
            records = policy.run(scope, fetch, lambda response: _records(name, instance, response),
                                 attempts=1, wait=bounded_wait)
        except ProviderUnavailable:
            if responses and responses[-1].status_code != 200:
                return _http_failure(responses[-1], has_credentials=_has_credentials(instance), provider=name)
            raise
    else:
        gate = None
        if name == 'crossref':
            if 'mailto:' in _headers(instance).get('User-Agent', ''):
                gate = getattr(instance, '_polite_gate', _CROSSREF_POLITE_GATE)
            else:
                gate = getattr(instance, '_public_gate', _CROSSREF_PUBLIC_GATE)
        if gate is not None and not gate.acquire(timeout=_remaining(deadline)):
            raise TimeoutError('Availability check timed out waiting for a request slot')
        try:
            response = fetch()
        finally:
            if gate is not None:
                gate.release()
        if response.status_code != 200:
            return _http_failure(response, has_credentials=_has_credentials(instance), provider=name)
        records = _records(name, instance, response)
    found = any(_matches(name, row, reference) for row in records)
    return _base_result('ok' if found else 'no_match',
                        'Test reference found.' if found else 'The database answered; the expected test reference was missing.',
                        probe_found=found)


class _LocalLimit(Exception):
    def __init__(self, result: Dict[str, Any]):
        self.result = result


def _run_probe(name: str, instance: Any, reference: dict, deadline: float) -> Dict[str, Any]:
    started = time.monotonic()
    try:
        result = _probe(name, instance, reference, deadline)
    except (TimeoutError, requests.exceptions.Timeout):
        result = _base_result('timeout', 'The availability lookup timed out.')
    except _LocalLimit as error:
        result = error.result
    except ProviderUnavailable as error:
        status = 'credentials' if error.http_status in (401, 403) else 'rate_limited' if error.http_status == 429 or error.skipped else 'failed'
        result = _base_result(status, str(error), http_status=error.http_status)
    except requests.exceptions.ConnectionError:
        result = _base_result('failed', 'The database could not be reached from this connection.', reason='connection')
    except (ValueError, TypeError, KeyError, ElementTree.ParseError):
        result = _base_result('failed', 'The database returned an invalid response.', reason='invalid_response')
    except Exception as error:
        response = getattr(error, 'response', None)
        if response is not None and isinstance(getattr(response, 'status_code', None), int):
            result = _http_failure(response, has_credentials=_has_credentials(instance), provider=name)
        elif name == 'paperclip' and type(error).__name__ == 'AuthError':
            result = _base_result('credentials', 'Paperclip rejected the configured credentials.')
        elif name == 'paperclip' and type(error).__name__ == 'RateLimitError':
            delay = DEFAULT_CACHE_TTL_SECONDS
            result = _base_result('rate_limited', 'Paperclip rate limited requests.', retry_after_seconds=delay,
                                  retry_at=(datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat())
        elif name == 'paperclip' and type(error).__name__ == 'RequestTimeoutError':
            result = _base_result('timeout', 'The Paperclip availability lookup timed out.')
        elif name == 'paperclip' and type(error).__name__ == 'NotFoundError':
            result = _base_result('no_match', 'Paperclip answered; the test reference was missing.')
        else:
            # Third-party errors may include full URLs, headers or keys.
            detail = f'Availability lookup failed ({type(error).__name__}).'
            if not type(instance).__module__.startswith('refchecker.checkers.'):
                detail = f'{type(error).__name__}: {error}'[:150]
            result = _base_result('failed', detail)
    result['duration_ms'] = round((time.monotonic() - started) * 1000)
    return result


def _cached_or_submit(name: str, instance: Any, reference: dict, deadline: float, force: bool,
                      max_age: float = DEFAULT_CACHE_TTL_SECONDS) -> tuple[Optional[dict], Optional[Future]]:
    scope = _scope_key(name, instance)
    with _LOCK:
        entry = _CACHE.get(scope)
        if entry:
            observed, result = entry
            age = time.time() - observed
            retry_at = result.get('retry_at')
            try:
                cooldown = max(0, (datetime.fromisoformat(retry_at) - datetime.now(timezone.utc)).total_seconds()) if retry_at else 0
            except (TypeError, ValueError):
                cooldown = 0
            if (not force and 0 <= age < min(max_age, STORED_OBSERVATION_TTL_SECONDS)) or cooldown > 0:
                cached = dict(result, cached=True)
                return cached, None
        pending = _IN_FLIGHT.get(scope)
        if pending is None:
            pending = _POOL.submit(_probe_and_store, scope, name, instance, reference, deadline)
            _IN_FLIGHT[scope] = pending
    return None, pending


def _probe_and_store(scope: str, name: str, instance: Any, reference: dict, deadline: float) -> Dict[str, Any]:
    """Probe, then store the observation before anyone waiting sees it."""
    try:
        result = _run_probe(name, instance, reference, deadline)
    except Exception:
        result = _base_result('failed', 'Availability check could not complete.')
    with _LOCK:
        _CACHE.pop(scope, None)  # re-insert so the newest observation is evicted last
        _CACHE[scope] = (time.time(), result)
        _IN_FLIGHT.pop(scope, None)
        if len(_CACHE) > _MAX_STORED:
            for old in list(_CACHE)[:128]:
                _CACHE.pop(old, None)
        _save_locked()
    return result


def _local_health(key: str, path_value: Optional[str], deadline: float) -> Dict[str, Any]:
    label = DATABASE_LABELS[key]
    base = {'provider': f'local_{key}', 'label': f'{label} (local)', 'kind': 'local', 'enabled': bool(path_value)}
    if not path_value:
        return {**base, **_base_result('unconfigured', 'A local snapshot has not been configured.')}
    started = time.monotonic()
    try:
        path_string = resolve_db_file(path_value, db_name=key)
        path = Path(path_string).expanduser().resolve() if path_string else None
        if path is None or not path.is_file():
            return {**base, **_base_result('failed', 'The configured local snapshot file is missing.', reason='missing_file')}
        connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=min(1.0, _remaining(deadline)))
        try:
            connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            table = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='papers'").fetchone()
            columns = {row[1] for row in connection.execute('PRAGMA table_info(papers)')}
            from refchecker.database.local_database_updater import LOCAL_DB_REQUIRED_COLUMNS
            if table is None or not LOCAL_DB_REQUIRED_COLUMNS <= columns:
                return {**base, **_base_result('failed', 'The local snapshot is missing the required papers schema.', reason='schema')}
            connection.execute('SELECT title FROM papers LIMIT 1').fetchone()
            snapshot, updated_at = None, None
            try:
                metadata = dict(connection.execute("SELECT key, value FROM metadata WHERE key IN ('last_release_id', 'last_updated', 'last_update_time')"))
                snapshot = metadata.get('last_release_id')
                timestamp = metadata.get('last_updated') or metadata.get('last_update_time') or snapshot
                if timestamp:
                    try:
                        updated_at = datetime.fromtimestamp(float(timestamp), timezone.utc)
                    except (ValueError, TypeError, OverflowError, OSError):
                        try:
                            updated_at = datetime.fromisoformat(str(timestamp).replace('Z', '+00:00'))
                            if updated_at.tzinfo is None:
                                updated_at = updated_at.replace(tzinfo=timezone.utc)
                        except ValueError:
                            pass
            except sqlite3.Error:
                pass
            age_days = max(0, (datetime.now(timezone.utc) - updated_at).days) if updated_at else None
            result = _base_result('ok', 'Local snapshot is readable.',
                                  snapshot_release=snapshot, modified_at=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                                  snapshot_updated_at=updated_at.isoformat() if updated_at else None,
                                  snapshot_age_days=age_days,
                                  freshness='unknown' if age_days is None else 'stale' if age_days > LOCAL_SNAPSHOT_STALE_AFTER_DAYS else 'current',
                                  duration_ms=round((time.monotonic() - started) * 1000))
            return {**base, **result}
        finally:
            connection.close()
    except (OSError, sqlite3.Error, TimeoutError, ValueError):
        return {**base, **_base_result('failed', 'The local snapshot could not be read.', reason='local_read')}


def check_providers(hybrid: Any, timeout: float = DEFAULT_TIMEOUT_SECONDS, *, force: bool = False,
                    max_age: float = DEFAULT_CACHE_TTL_SECONDS) -> List[Dict[str, Any]]:
    """Return a stable availability snapshot without changing scan verdicts.

    A stored observation younger than ``max_age`` seconds is reused (scans use
    the default minute; the availability view passes the 24-hour TTL).
    ``force`` probes again unless a provider's rate-limit cooldown is running.
    """
    deadline = time.monotonic() + max(0.01, float(timeout))
    results: List[Dict[str, Any]] = []
    pending = []
    configured = getattr(hybrid, '_provider_enabled', {})
    key_present = getattr(hybrid, '_provider_key_present', {})
    # Local readability remains observable while a remote request is waiting.
    db_paths = getattr(hybrid, 'health_db_paths', getattr(hybrid, 'db_paths', None))
    if isinstance(db_paths, dict):
        for key in DATABASE_LOOKUP_ORDER:
            results.append(_local_health(key, db_paths.get(key), deadline))
    for name, label, reference in PROVIDERS:
        if not hasattr(hybrid, name) and not configured:
            continue
        instance = getattr(hybrid, name, None)
        enabled = configured.get(name, instance is not None)
        meta = {'provider': name, 'label': label, 'kind': 'remote', 'enabled': enabled, 'probe': _probe_info(reference, name)}
        if name in key_present and not key_present[name]:
            results.append({**meta, **_base_result('unconfigured', 'Configure an API key to enable this optional database.')})
            continue
        if instance is None:
            if not enabled:
                result = _base_result('disabled', 'This database is disabled in the current configuration.')
            else:
                result = _base_result('failed', 'The configured database adapter could not be initialized.', reason='initialization')
            if configured:
                results.append({**meta, **result})
            continue
        cached, future = _cached_or_submit(name, instance, reference, deadline, force, max_age)
        if cached is not None:
            results.append({**meta, **cached})
        else:
            pending.append((meta, future))
    done, _ = wait([future for _, future in pending], timeout=max(0, deadline - time.monotonic())) if pending else (set(), set())
    for meta, future in pending:
        result = future.result() if future in done else _base_result('timeout', f'No answer within {timeout:g}s.', duration_ms=round(float(timeout) * 1000))
        results.append({**meta, **result})
    order = {name: index for index, (name, _, _) in enumerate(PROVIDERS)}
    order.update({f'local_{name}': len(PROVIDERS) + index for index, name in enumerate(DATABASE_LOOKUP_ORDER)})
    results.sort(key=lambda result: order.get(result['provider'], len(order)))
    for result in results:
        log = logger.info if result['status'] in {'ok', 'disabled', 'unconfigured'} else logger.warning
        log('[PROVIDER_HEALTH] provider=%s status=%s duration_ms=%d detail=%r', result['provider'], result['status'], result['duration_ms'], result['detail'])
    return results


def check_configured_providers(configuration: Optional[Mapping[str, Any]] = None, *, force: bool = False,
                               timeout: float = DEFAULT_TIMEOUT_SECONDS,
                               max_age: float = DEFAULT_CACHE_TTL_SECONDS) -> List[Dict[str, Any]]:
    """Initialize shared remote adapters and diagnose local paths read-only.

    Configuration accepts the hybrid constructor's keywords. Local paths are
    attached after remote initialization, which also allows diagnosing missing
    or corrupt files without the ordinary local checker's schema repair writes.
    """
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
    options = dict(configuration or {})
    db_paths = dict(options.pop('db_paths', None) or {})
    db_path = options.pop('db_path', None)
    if db_path:
        db_paths.setdefault('s2', db_path)
    options.pop('llm_provider', None)
    checker = EnhancedHybridReferenceChecker(db_paths={}, db_path=None, llm_provider=None, **options)
    checker.db_paths = db_paths
    checker.health_db_paths = db_paths
    try:
        return check_providers(checker, timeout=timeout, force=force, max_age=max_age)
    finally:
        for name, _, _ in PROVIDERS:
            instance = getattr(checker, name, None)
            for attribute in ('session', '_session'):
                session = getattr(instance, attribute, None)
                if session is not None:
                    session.close()


def health_message(results: List[Dict[str, Any]]) -> Optional[str]:
    """Summarize limited coverage, keeping optional unconfigured sources neutral."""
    problems = [row for row in results if row.get('enabled', True) and row['status'] not in {'ok', 'disabled', 'unconfigured'}]
    if not problems:
        return None
    parts = [f"{row['label']} ({'no answer' if row['status'] == 'timeout' else row['detail'] or row['status']})" for row in problems]
    return 'Database check: ' + '; '.join(parts) + '. References these databases hold may stay unverified.'
