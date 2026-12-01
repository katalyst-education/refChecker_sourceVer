"""Ask every database one known question before a scan starts.

A database that is down, rejects the request or is rate limited used to show
up only as hundreds of quiet "not found" answers. The probe asks each one for a
work it certainly holds, without the response cache, and reports whether the
answer came back: ``ok``, ``no_match`` (answered, but did not find the known
work), ``failed`` (error or HTTP failure) or ``timeout``.
"""

import copy
import logging
import time
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

ARTICLE_PROBE = {
    'title': 'Deep learning',
    'authors': ['Yann LeCun', 'Yoshua Bengio', 'Geoffrey Hinton'],
    'year': 2015,
    'journal': 'Nature',
    'venue': 'Nature',
    'volume': '521',
    'pages': '436-444',
}
BOOK_PROBE = {
    'title': 'Halbleiter-Schaltungstechnik',
    'authors': ['Ulrich Tietze', 'Christoph Schenk'],
    'year': 2002,
    'publisher': 'Springer',
    'bibtex_type': 'book',
}
# attribute on the hybrid checker -> (label, probe)
PROVIDERS = (
    ('crossref', 'CrossRef', ARTICLE_PROBE),
    ('openalex', 'OpenAlex', ARTICLE_PROBE),
    ('semantic_scholar', 'Semantic Scholar', ARTICLE_PROBE),
    ('dblp', 'DBLP', ARTICLE_PROBE),
    ('springer_nature', 'Springer Nature', ARTICLE_PROBE),
    ('dnb', 'DNB Catalogue', BOOK_PROBE),
    ('tib', 'TIB Catalogue', BOOK_PROBE),
    ('open_library', 'Open Library', BOOK_PROBE),
)
DEFAULT_TIMEOUT_SECONDS = 25.0


def _probe(instance: Any, reference: Dict[str, Any]) -> Dict[str, Any]:
    started = time.time()
    try:
        probe = copy.copy(instance)
        if hasattr(probe, 'cache_dir'):
            probe.cache_dir = None  # a cached answer says nothing about today
        if hasattr(probe, '_api_failed'):
            probe._api_failed = False
        data, findings, _url = probe.verify_reference(dict(reference))
        failures = [f for f in findings or [] if isinstance(f, dict) and f.get('error_type') == 'api_failure']
        if failures:
            status = failures[0].get('http_status')
            detail = str(failures[0].get('error_details') or 'request failed')
            if status is not None:
                detail = f'{detail} (HTTP {status})'
            outcome = ('failed', detail)
        elif getattr(probe, '_api_failed', False):
            outcome = ('failed', str(getattr(probe, '_failure_reason', None) or 'request failed'))
        elif data:
            outcome = ('ok', '')
        else:
            outcome = ('no_match', 'answered, but did not find a work it should hold')
    except Exception as error:  # a probe must never stop the scan
        outcome = ('failed', f'{type(error).__name__}: {error}'[:300])
    return {'status': outcome[0], 'detail': outcome[1], 'duration_ms': round((time.time() - started) * 1000)}


def check_providers(hybrid: Any, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> List[Dict[str, Any]]:
    """Probe every configured database in parallel and log one line for each."""
    targets = [
        (name, label, probe, getattr(hybrid, name, None)) for name, label, probe in PROVIDERS
    ]
    targets = [target for target in targets if target[3] is not None]
    if not targets:
        return []
    pool = ThreadPoolExecutor(max_workers=len(targets), thread_name_prefix='ProviderHealth')
    try:
        futures = {pool.submit(_probe, instance, probe): (name, label) for name, label, probe, instance in targets}
        done, _pending = wait(futures, timeout=timeout)
        results = []
        for future, (name, label) in futures.items():
            result = future.result() if future in done else {
                'status': 'timeout', 'detail': f'no answer within {timeout:.0f} s', 'duration_ms': round(timeout * 1000),
            }
            results.append({'provider': name, 'label': label, **result})
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    for result in results:
        log = logger.info if result['status'] == 'ok' else logger.warning
        log(
            "[PROVIDER_HEALTH] provider=%s status=%s duration_ms=%d detail=%r",
            result['provider'], result['status'], result['duration_ms'], result['detail'],
        )
    return results


def health_message(results: List[Dict[str, Any]]) -> Optional[str]:
    """A one-line notice for the UI, or None when every database answered."""
    problems = [result for result in results if result['status'] != 'ok']
    if not problems:
        return None
    parts = [
        f"{result['label']} ({'no answer' if result['status'] == 'timeout' else result['detail'] or result['status']})"
        for result in problems
    ]
    return 'Database check: ' + '; '.join(parts) + '. References these databases hold may stay unverified.'
