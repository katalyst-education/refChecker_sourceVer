"""Deterministic cached full-paper regressions without live LLM usage.

This suite verifies that given the same cached bibliography and local DB,
CLI single, CLI bulk, and WebUI all produce identical per-reference
verification assessments.  Each mode runs its own full code path; the
outputs are normalised into a common format and compared.

External network is blocked so the suite remains deterministic.
No LLM provider is configured; all data comes from the fixture cache.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from contextlib import ExitStack, contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'src'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from refchecker.utils.cache_utils import cache_bibliography, llm_cache_identity_from_extractor
from refchecker.utils.extraction_policy import DEFAULT_EXTRACTION_MODE

_FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
CACHE_ROOT = _FIXTURES / 'test_cache'
# Explicit path to the test DB file so all modes resolve identically.
DB_FILE = str(CACHE_ROOT / 'test_papers.db')


def _blocked_request(self, *args, **kw):
    response = MagicMock()
    response.status_code = 404
    response.text = ''
    response.content = b''
    response.json.return_value = {}
    response.headers = {}
    response.ok = False
    return response


PAPER_CASES = [
    '0FhrtdKLtD',
    '5vdw8Qmrre',
    'H8tismBT3Q',
    'JFY9MZtWTu',
    'ioYdy7aghG',
    'izbBqTL8vb',
]

_RESULTS_CACHE: dict[str, dict] = {}


def _skip_if_missing() -> None:
    if not CACHE_ROOT.is_dir():
        pytest.skip(f'Fixture cache not found at {CACHE_ROOT}')
    if not Path(DB_FILE).is_file():
        pytest.skip(f'Test DB not found at {DB_FILE}')
    missing = [
        pid for pid in PAPER_CASES
        if not (CACHE_ROOT / f'openreview_{pid}' / 'bibliography.json').is_file()
    ]
    if missing:
        pytest.skip(f'Cached bibliographies missing for: {", ".join(sorted(missing))}')


@pytest.fixture(scope='module')
def cache_root(tmp_path_factory):
    _skip_if_missing()
    cache = tmp_path_factory.mktemp('cached-paper-regression')
    shutil.copyfile(DB_FILE, cache / 'test_papers.db')
    identity = llm_cache_identity_from_extractor(None, DEFAULT_EXTRACTION_MODE)
    for mode in ('single', 'bulk', 'webui'):
        for paper_id in PAPER_CASES:
            url = f'https://openreview.net/forum?id={paper_id}'
            cache_bibliography(str(cache / mode), url, _load_cached_bibliography(paper_id), identity)
    return cache


def _load_cached_bibliography(paper_id: str) -> List[Dict[str, Any]]:
    path = CACHE_ROOT / f'openreview_{paper_id}' / 'bibliography.json'
    return json.loads(path.read_text(encoding='utf-8'))


# ---------------------------------------------------------------------------
# Normalisation helpers – convert each mode's output into a common format:
#   { title_lower → sorted list of (severity, issue_type) tuples }
# where severity ∈ {'error', 'warning', 'info'} and issue_type is a string
# like 'year', 'author', 'venue', 'url', 'unverified', etc.
# ---------------------------------------------------------------------------

def _normalise_findings(records, title_key, findings_key) -> Dict[str, List[Tuple[str, str]]]:
    """Compare shared verifier findings before output-specific presentation."""
    result: Dict[str, List[Tuple[str, str]]] = {}
    for record in records:
        title = record[title_key].lower().strip()
        issues = sorted(
            (severity, finding[f'{severity}_type'])
            for finding in record.get(findings_key, [])
            for severity in ('error', 'warning', 'info')
            if f'{severity}_type' in finding
        )
        if issues:
            result[title] = issues
    return result


def _compare_assessments(
    left: Dict[str, List],
    right: Dict[str, List],
    left_label: str,
    right_label: str,
    paper_id: str,
) -> None:
    assert left.keys() == right.keys(), (
        f'[{paper_id}] Reference titles differ between {left_label} and {right_label}. '
        f'{left_label} only: {sorted(left.keys() - right.keys())}. '
        f'{right_label} only: {sorted(right.keys() - left.keys())}.'
    )
    diffs = []
    for title in sorted(left):
        l = left[title]
        r = right[title]
        if l != r:
            diffs.append(
                f'  {title[:60]}:\n'
                f'    {left_label}: {l}\n'
                f'    {right_label}: {r}'
            )
    assert not diffs, (
        f'[{paper_id}] {left_label} vs {right_label}: '
        f'{len(diffs)} ref(s) differ:\n' + '\n'.join(diffs)
    )


# ---------------------------------------------------------------------------
# Network-blocking context manager
# ---------------------------------------------------------------------------

@contextmanager
def _local_evidence():
    """Use the fixture database with identical evidence in all three modes."""
    import arxiv
    import httpx

    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
    from refchecker.utils import text_utils
    from refchecker.utils.arxiv_rate_limiter import ArXivRateLimiter

    initialize_checker = EnhancedHybridReferenceChecker._initialize_checker
    arxiv_init = arxiv.Client.__init__

    def initialize_local_checker(checker, module_name, *args, **kwargs):
        if module_name == 'local_semantic_scholar':
            return initialize_checker(checker, module_name, *args, **kwargs)
        return None

    def fast_arxiv_client(client, *args, **kwargs):
        kwargs.update(delay_seconds=0, num_retries=0)
        return arxiv_init(client, *args, **kwargs)

    def blocked_httpx(*args, **kwargs):
        raise ConnectionError('blocked')

    async def blocked_async_httpx(*args, **kwargs):
        raise ConnectionError('blocked')

    with ExitStack() as stack:
        # Long consortium lists compare the same author-name pairs repeatedly.
        # Memoize the pure matcher for this replay without caching any verdicts.
        stack.enter_context(patch.object(
            text_utils, 'enhanced_name_match', lru_cache(maxsize=131_072)(text_utils.enhanced_name_match),
        ))
        stack.enter_context(patch.multiple(
            requests.Session, request=_blocked_request, get=_blocked_request, post=_blocked_request,
        ))
        stack.enter_context(patch.object(httpx.Client, 'send', blocked_httpx))
        stack.enter_context(patch.object(httpx.AsyncClient, 'send', blocked_async_httpx))
        stack.enter_context(patch.object(arxiv.Client, '__init__', fast_arxiv_client))
        stack.enter_context(patch.object(ArXivRateLimiter, 'wait', lambda limiter: 0.0))
        stack.enter_context(patch.object(
            EnhancedHybridReferenceChecker, '_initialize_checker', initialize_local_checker,
        ))
        yield


# ---------------------------------------------------------------------------
# Result collection – runs all 3 modes (cached per paper_id)
# ---------------------------------------------------------------------------

def _get_paper_results(cache_root: Path, paper_id: str) -> dict:
    if paper_id in _RESULTS_CACHE:
        return _RESULTS_CACHE[paper_id]

    url = f'https://openreview.net/forum?id={paper_id}'
    bib = _load_cached_bibliography(paper_id)
    db_file = str(cache_root / 'test_papers.db')
    with _local_evidence():
        from refchecker.core.refchecker import ArxivReferenceChecker
        from backend.refchecker_wrapper import ProgressRefChecker

        # ---- CLI single ----
        checker = ArxivReferenceChecker(
            db_path=db_file, llm_config=None,
            cache_dir=str(cache_root / 'single'), enable_parallel=True, extraction_mode=DEFAULT_EXTRACTION_MODE,
        )
        checker.run(debug_mode=False, input_specs=[url])
        single_payload = checker._build_structured_report_payload()

        # ---- CLI bulk (duplicate URL → dedup to 1) ----
        checker = ArxivReferenceChecker(
            db_path=db_file, llm_config=None,
            cache_dir=str(cache_root / 'bulk'), enable_parallel=True, extraction_mode=DEFAULT_EXTRACTION_MODE,
        )
        checker.run(debug_mode=False, input_specs=[url, url])
        bulk_payload = checker._build_structured_report_payload()

        # ---- WebUI ----
        web_checker = ProgressRefChecker(
            llm_provider=None, use_llm=False,
            db_path=db_file, cache_dir=str(cache_root / 'webui'), extraction_mode=DEFAULT_EXTRACTION_MODE,
        )
        webui_result = asyncio.run(web_checker.check_paper(url, 'url'))

    result = {
        'single_payload': single_payload,
        'bulk_payload': bulk_payload,
        'webui_result': webui_result,
        'bib_count': len(bib),
        'norm_single': _normalise_findings(single_payload['records'], 'ref_title', '_original_errors'),
        'norm_bulk': _normalise_findings(bulk_payload['records'], 'ref_title', '_original_errors'),
        'norm_webui': _normalise_findings(webui_result['references'], 'title', '_raw_errors'),
    }
    _RESULTS_CACHE[paper_id] = result
    return result


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.slow
class TestCachedFullPaperRegression:
    """Given identical cached inputs, all modes must produce the same
    per-reference verification assessment."""

    @pytest.mark.parametrize('paper_id', PAPER_CASES, ids=PAPER_CASES)
    def test_bibliography_count_matches(self, cache_root, paper_id: str) -> None:
        """All modes process the same number of references."""
        r = _get_paper_results(cache_root, paper_id)
        n = r['bib_count']
        assert r['single_payload']['summary']['total_references_processed'] == n
        assert r['bulk_payload']['summary']['total_references_processed'] == n
        assert r['webui_result']['summary']['total_refs'] == n

    @pytest.mark.parametrize('paper_id', PAPER_CASES, ids=PAPER_CASES)
    def test_single_vs_bulk(self, cache_root, paper_id: str) -> None:
        """CLI single and CLI bulk produce identical assessments."""
        r = _get_paper_results(cache_root, paper_id)
        _compare_assessments(
            r['norm_single'], r['norm_bulk'], 'Single', 'Bulk', paper_id)

    @pytest.mark.parametrize('paper_id', PAPER_CASES, ids=PAPER_CASES)
    def test_single_vs_webui(self, cache_root, paper_id: str) -> None:
        """CLI single and WebUI produce identical assessments."""
        r = _get_paper_results(cache_root, paper_id)
        _compare_assessments(
            r['norm_single'], r['norm_webui'], 'Single', 'WebUI', paper_id)

    @pytest.mark.parametrize('paper_id', PAPER_CASES, ids=PAPER_CASES)
    def test_webui_uses_cache(self, cache_root, paper_id: str) -> None:
        """WebUI loads bibliography from the fixture cache."""
        r = _get_paper_results(cache_root, paper_id)
        assert r['webui_result']['summary']['extraction_method'] == 'cache'
        assert r['webui_result']['bibliography_source_kind'] == 'pdf'
