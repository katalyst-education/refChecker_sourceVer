#!/usr/bin/env python3
"""
CrossRef API Client for Reference Verification

This module provides functionality to verify references using the CrossRef API.
CrossRef maintains metadata for over 165 million research outputs from 20,000+ members
and is particularly strong for publisher-registered content with DOIs.

Usage:
    from crossref import CrossRefReferenceChecker
    
    # Initialize the checker
    checker = CrossRefReferenceChecker(email="your@email.com")  # Email for polite pool
    
    # Verify a reference
    reference = {
        'title': 'Title of the paper',
        'authors': ['Author 1', 'Author 2'],
        'year': 2020,
        'doi': '10.1000/xyz123',
        'raw_text': 'Full citation text'
    }
    
    verified_data, errors, url = checker.verify_reference(reference)
"""

import os
import requests
import time
import logging
import re
import threading
from typing import Dict, List, Tuple, Optional, Any, Union
from urllib.parse import quote_plus
from refchecker.utils.chapter_components import record_in_book
from refchecker.utils.doi_utils import (
    compare_dois, doi_request_path, extract_doi_from_url, normalize_doi, validate_doi_resolves,
)
from refchecker.utils.text_utils import (
    clean_title_basic, clean_title_for_search, compare_authors, compare_titles_with_latex_cleaning,
    find_best_match, is_name_match, normalize_author_name, normalize_text, titles_match_with_typo_tolerance,
)
from refchecker.utils.error_utils import format_year_mismatch, format_doi_mismatch, format_title_mismatch, format_venue_mismatch
from refchecker.utils.publication_fields import (
    STRUCTURED_CITATION_BASIS, compare_publication_fields, first_cited_page,
    journal_citation_locator, publication_value_key,
)
from refchecker.utils.locator_recovery import LocatorRecovery
from refchecker.utils.venue_abbreviations import container_title_candidate, matches_cited_venue, venues_core_match
from refchecker.utils.venue_utils import crossref_container_titles
from refchecker.utils.provider_diagnostics import note_exception, note_response
from refchecker.utils import provider_http
from refchecker.config.settings import get_config

# Set up logging
logger = logging.getLogger(__name__)


def _normalize_crossref_work(work: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Flatten CrossRef's list-valued metadata fields to plain strings.

    CrossRef returns `"title": ["Attention Is All You Need"]` — a list, even for
    a single title — and does the same for `container-title`, `short-container-title`
    and `subtitle`. The title-search paths already unwrap this before matching,
    but the DOI lookup returned the raw message, so a DOI-verified reference
    carried a *list* in `title`. That value is copied straight into the
    "corrected reference" the user sees, which rendered as
    `['Attention Is All You Need']`, and any consumer calling `.strip()` on it
    raises `AttributeError`.

    Normalizing here keeps the returned shape identical no matter which lookup
    path found the work.
    """
    if not work:
        return work
    normalized = dict(work)
    for key in ('title', 'container-title', 'short-container-title', 'subtitle'):
        value = normalized.get(key)
        if isinstance(value, list):
            if key in {'container-title', 'short-container-title'} and len(value) > 1:
                normalized['_' + key.replace('-', '_') + 's'] = value.copy()
            normalized[key] = str(value[0]) if value else ''
    return normalized

# Get configuration
config = get_config()
SIMILARITY_THRESHOLD = config["text_processing"]["similarity_threshold"]
_STRUCTURED_TITLE_THRESHOLD = 0.65
_PUBLICATION_DATE_FIELDS = ('published-print', 'published-online', 'published', 'issued')
# "edition-number" must not be listed here: it is not a selectable field of
# the /works route, and Crossref answered every search that asked for it with
# HTTP 400 (all 284 searches of one 262-reference run).
_LOCATOR_SELECT = ",short-container-title,volume,issue,page,article-number,ISBN,update-to"
# Cache keys keep the earlier field list, so answers already cached stay valid.
_LOCATOR_CACHE_TAG = ",short-container-title,volume,issue,page,article-number,edition-number,ISBN"

# Crossref keeps a correction as a record of its own, often with the very title of its article.
_NOTICE_TYPES = {
    'addendum', 'clarification', 'correction', 'corrigendum', 'erratum', 'expression_of_concern',
    'partial_retraction', 'removal', 'retraction', 'withdrawal',
}


def _corrected_dois(work: Dict[str, Any]) -> set:
    """The articles that a correction or retraction is about; empty for every other record."""
    updates = work.get('update-to')
    return {normalize_doi(str(update.get('DOI') or '')) for update in (updates if isinstance(updates, list) else [])
            if isinstance(update, dict) and str(update.get('type')) in _NOTICE_TYPES}


def _place_in_journal(volume: Any, issue: Any, pages: Any, article_number: Any) -> set:
    return {(field, value.casefold()) for field, value in (
        ('volume', publication_value_key('volume', volume)), ('issue', publication_value_key('issue', issue)),
        ('page', first_cited_page(pages)), ('page', publication_value_key('article_number', article_number))) if value}


def _without_notices(works: List[Dict[str, Any]], reference: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Keep one of an article and its correction or retraction with the same title.

    That is the article, unless the citation gives the issue or page of the notice.
    """
    cited = _place_in_journal(*(reference.get(key) for key in ('volume', 'issue', 'pages', 'article_number')))

    def title(work: Dict[str, Any]) -> str:
        return normalize_text(work['title']) or work['title'].casefold()

    def fits(work: Dict[str, Any]) -> int:
        place = _place_in_journal(*(work.get(key) for key in ('volume', 'issue', 'page', 'article-number')))
        agree = cited & place
        contradicted = {field for field, _ in cited} & {field for field, _ in place} - {field for field, _ in agree}
        return len(agree) - len(contradicted)

    dropped = [
        article if fits(notice) > fits(article) else notice
        for notice in works for article in works
        if not _corrected_dois(article) and normalize_doi(str(article.get('DOI') or '')) in _corrected_dois(notice)
        and title(article) == title(notice)
    ]
    return [work for work in works if not any(work is other for other in dropped)]


class CrossRefReferenceChecker:
    """
    A class to verify references using the CrossRef API
    """
    
    def __init__(self, email: Optional[str] = None):
        """
        Initialize the CrossRef API client
        
        Args:
            email: Optional email for polite pool access (better performance)
        """
        self.base_url = "https://api.crossref.org"
        self.headers = {
            "Accept": "application/json",
            "User-Agent": "SourceVerifier/0.1.0 (https://github.com/markrussinovich/refchecker)"
        }
        
        # Add email to headers for polite pool access. Checkers created without
        # one (enrichment, cross-checks) still identify themselves when a
        # contact address is configured, instead of using the anonymous pool.
        email = email or os.environ.get("REFCHECKER_CONTACT_EMAIL") or None
        if email:
            self.headers["User-Agent"] += f"; mailto:{email}"
        
        # Minimum spacing between request starts, kept across all Crossref
        # checkers and threads by provider_http.
        self.request_delay = provider_http.MIN_INTERVAL_SECONDS['crossref']
        self.max_retries = 3
        self.backoff_factor = 2
    
    def _get(self, endpoint: str, params: Dict[str, Any], stage: str) -> requests.Response:
        """GET through the pacing and HTTP 429 handling shared by all Crossref requests."""
        def send(timeout):
            response = requests.get(endpoint, headers=self.headers, params=params, timeout=timeout)
            note_response('crossref', stage, response)
            return response

        return provider_http.request('crossref', send, timeout=30, min_interval=self.request_delay)

    def search_works(self, query: str, year: Optional[int] = None, limit: int = 5) -> List[Dict[str, Any]]:
        from refchecker.utils.cache_utils import cached_api_response, cache_api_response, trace_provider_search
        cache_q = f"{query}|{year}|{limit}|{_LOCATOR_CACHE_TAG}"
        hit = cached_api_response(getattr(self, 'cache_dir', None), 'crossref', 'search_works', cache_q)
        if hit is not None:
            trace_provider_search(logger, 'CROSSREF_TRACE', 'title_search', cache_hit=True, query=query, year=year, results=hit)
            return hit
        result = self._search_works_uncached(query, year, limit)
        trace_provider_search(logger, 'CROSSREF_TRACE', 'title_search', cache_hit=False, query=query, year=year, results=result)
        cache_api_response(getattr(self, 'cache_dir', None), 'crossref', 'search_works', cache_q, result, confirmed_empty=True)
        return result

    def _search_works_uncached(self, query: str, year: Optional[int] = None, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Returns:
            List of work data dictionaries
        """
        endpoint = f"{self.base_url}/works"
        
        params = {
            "query": query,
            "rows": min(limit, 20),  # Limit for performance
            "select": "DOI,title,author,published,publisher,container-title,type,URL,link,abstract,subject,is-referenced-by-count,references-count,funder" + _LOCATOR_SELECT,
        }
        
        # Add year filter if provided
        if year:
            params["filter"] = f"from-pub-date:{year},until-pub-date:{year}"
        
        return self._request_works(
            endpoint, params,
            warning=f"Failed to search CrossRef after {self.max_retries} attempts",
            failure=f"CrossRef search failed after {self.max_retries} attempts",
        )

    # Set once Crossref answers HTTP 400 to a request carrying ``select``: one
    # field it does not offer makes it reject the whole search, so later
    # requests ask for the full record instead of failing every time.
    _select_rejected = False

    def _request_works(self, endpoint: str, params: Dict[str, Any], *, warning: str, failure: str) -> List[Dict[str, Any]]:
        """GET /works with retries; raise with the last error when all fail."""
        params = dict(params)
        if CrossRefReferenceChecker._select_rejected:
            params.pop('select', None)
        last_error = 'no response'
        # Crossref allows one search at a time without a contact e-mail (public
        # pool) and three with one (polite pool); more are answered HTTP 429.
        polite = 'mailto:' in str(self.headers.get('User-Agent', ''))
        gate = CrossRefReferenceChecker._polite_gate if polite else CrossRefReferenceChecker._public_gate
        with gate:
            return self._request_works_gated(endpoint, params, warning=warning, failure=failure)

    _public_gate = threading.BoundedSemaphore(1)
    _polite_gate = threading.BoundedSemaphore(3)

    def _request_works_gated(self, endpoint: str, params: Dict[str, Any], *, warning: str, failure: str) -> List[Dict[str, Any]]:
        last_error = 'no response'
        for attempt in range(self.max_retries):
            try:
                response = self._get(endpoint, params, 'search')
                if response.status_code == 400 and 'select' in params:
                    logger.warning(
                        "CrossRef rejected the requested field list (HTTP 400: %s); "
                        "searching without it from now on",
                        str(getattr(response, 'text', '') or '')[:200],
                    )
                    CrossRefReferenceChecker._select_rejected = True
                    params.pop('select')
                    response = self._get(endpoint, params, 'search')
                response.raise_for_status()
                results = response.json().get('message', {}).get('items', [])
                logger.debug(f"CrossRef search returned {len(results)} results")
                return results
            except (provider_http.RateLimited, provider_http.DeadlineReached):
                # HTTP 429 has its own bounded attempts, and past the deadline of the
                # check nothing is sent: this loop adds no attempt and no wait.
                raise
            except requests.exceptions.RequestException as e:
                note_exception('crossref', 'search', e)
                status = getattr(getattr(e, 'response', None), 'status_code', None)
                last_error = f'HTTP {status}' if isinstance(status, int) else type(e).__name__
                wait_time = self.request_delay * (self.backoff_factor ** attempt) + 1
                logger.debug(f"CrossRef request failed: {str(e)}. Retrying in {wait_time:.2f} seconds...")
                time.sleep(wait_time)

        # Every attempt failed: raise, so "could not ask" is never mistaken for
        # (or cached as) "no such work".
        logger.warning("%s (last error: %s)", warning, last_error)
        raise requests.exceptions.RequestException(
            f"{failure} (rate limit or connection error; last error: {last_error})"
        )
    
    def search_works_bibliographic(
        self,
        bib_string: str,
        year: Optional[int] = None,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        Fuzzy-match an unstructured citation string against CrossRef's
        `query.bibliographic` endpoint. This is Crossref's purpose-built
        search for raw bibliography lines — much better recall than the
        title-only `query` parameter when the citation has odd
        punctuation, abbreviated venue names, or page numbers mashed in.

        Used as a fallback after the title-only search fails so we
        recover papers the cleaner pipeline missed (typically when the
        cited title in the PDF was mangled by extraction).
        """
        from refchecker.utils.cache_utils import cached_api_response, cache_api_response
        cache_q = f"bib|{bib_string}|{year}|{limit}|{_LOCATOR_CACHE_TAG}"
        from refchecker.utils.cache_utils import trace_provider_search
        hit = cached_api_response(getattr(self, 'cache_dir', None), 'crossref', 'search_bib', cache_q)
        if hit is not None:
            trace_provider_search(logger, 'CROSSREF_TRACE', 'bibliographic_search', cache_hit=True, query=bib_string, year=year, results=hit)
            return hit
        result = self._search_works_bibliographic_uncached(bib_string, year, limit)
        trace_provider_search(logger, 'CROSSREF_TRACE', 'bibliographic_search', cache_hit=False, query=bib_string, year=year, results=result)
        cache_api_response(getattr(self, 'cache_dir', None), 'crossref', 'search_bib', cache_q, result, confirmed_empty=True)
        return result

    def _search_works_bibliographic_uncached(
        self,
        bib_string: str,
        year: Optional[int] = None,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        if not bib_string or not bib_string.strip():
            return []
        endpoint = f"{self.base_url}/works"
        params = {
            "query.bibliographic": bib_string,
            "rows": min(limit, 20),
            "select": "DOI,title,author,published,published-print,published-online,issued,created,publisher,container-title,type,URL,link,abstract,subject,is-referenced-by-count,references-count,funder" + _LOCATOR_SELECT,
        }
        if year:
            # Widen the window to year±1 for the bib fallback. This is
            # the path that catches refs the title search missed, so we
            # want preprint-vs-journal-year drift to land inside the
            # filter; the graded year penalty in find_best_match still
            # downranks the candidate appropriately.
            try:
                y = int(year)
                params["filter"] = f"from-pub-date:{y - 1},until-pub-date:{y + 1}"
            except (TypeError, ValueError):
                pass
        return self._request_works(
            endpoint, params,
            warning=f"CrossRef bibliographic search failed after {self.max_retries} attempts",
            failure=f"CrossRef bibliographic search failed after {self.max_retries} attempts",
        )

    def _build_bibliographic_query(self, reference: Dict[str, Any]) -> str:
        """
        Best-effort raw-citation string for query.bibliographic. Prefers
        the original raw_text (what the PDF extractor pulled), then
        falls back to a synthesised "Authors. Title. Venue. Year." line.
        """
        raw = (reference.get('raw_text') or '').strip()
        if len(raw) >= 30:
            return raw
        bits = []
        authors = reference.get('authors') or []
        if isinstance(authors, str):
            bits.append(authors)
        elif isinstance(authors, list) and authors:
            bits.append(', '.join(str(a) for a in authors[:5]))
        if reference.get('title'):
            bits.append(str(reference['title']))
        if reference.get('venue'):
            bits.append(str(reference['venue']))
        if reference.get('year'):
            bits.append(str(reference['year']))
        return '. '.join(bits)

    @staticmethod
    def _build_locator_query(locator):
        parts = [locator.venue, f"vol. {locator.volume}"]
        if locator.issue:
            parts.append(f"no. {locator.issue}")
        if locator.article_number:
            parts.append(f"article {locator.article_number}")
        else:
            parts.append(f"p. {locator.first_page}")
        return ', '.join(parts)

    @staticmethod
    def _compare_journal_locator(locator, work):
        """Return True for confirmed coordinates, False for conflicts, or None for gaps."""
        venues = crossref_container_titles(work, include_short=True)
        venue_match = any(venues_core_match(locator.venue, venue) for venue in venues)
        volume = publication_value_key('volume', work.get('volume')).casefold()
        issue = publication_value_key('issue', work.get('issue')).casefold()
        page_text = publication_value_key('pages', work.get('page')).casefold()
        first_page = first_cited_page(page_text)
        article = publication_value_key('article_number', work.get('article-number')).casefold()
        if work.get('type') not in (None, '', 'journal-article'):
            return None
        if venues and not venue_match:
            return False
        if (volume and volume != locator.volume) or (issue and locator.issue and issue != locator.issue):
            return False
        if locator.article_number:
            # Some records deposit an electronic locator as a single page.
            actual = article or (page_text if '–' not in page_text else '')
            expected = locator.article_number
            if (
                (article or '–' in page_text) and locator.first_page and first_page
                and locator.first_page != first_page
            ):
                return False
        else:
            actual = first_page or (article if article == locator.first_page else '')
            expected = locator.first_page
        if actual and actual != expected:
            return False
        return True if venue_match and volume and actual else None

    def _search_candidates(self, results, reference):
        """Normalize search results for the shared title and author comparators."""
        works = [work for work in map(_normalize_crossref_work, results) if work and work.get('title')]
        works = _without_notices(works, reference)
        for work in works:
            work['publication_year'] = self.extract_best_publication_year(work)
            work['authors'] = self._crossref_author_names(work.get('author', []))
        books = reference.get('_containing_books')
        if books:
            # "Introduction" exists in countless books. Prefer the part of the cited one;
            # elsewhere only a distinctive title with a shared author can be the cited work.
            title = reference.get('title') or ''
            parts = [work for work in works if any(record_in_book(work, book) for book in books)
                     and compare_titles_with_latex_cleaning(title, work['title']) >= SIMILARITY_THRESHOLD]
            works = parts or [work for work in works if len(title.split()) > 3
                              and self._has_any_author_match(reference.get('authors') or [], work['authors'])]
        yield from works

    def _pick_locator_match(self, results, locator, title, authors, year):
        """Identify a single work with corroborating publication, title, and author data."""
        cited_names = [authors] if isinstance(authors, str) else authors
        first_author = self._author_name(cited_names[0]) if cited_names else ''
        if not first_author or not title:
            return None
        matches = {}
        for work in results:
            if self._compare_journal_locator(locator, work) is not True:
                continue
            actual_authors = work['authors']
            if not actual_authors or not is_name_match(first_author, actual_authors[0]):
                continue
            try:
                if year and work['publication_year'] and abs(int(year) - int(work['publication_year'])) > 1:
                    continue
            except (TypeError, ValueError):
                pass
            score = compare_titles_with_latex_cleaning(title, work['title'])
            # Pagination can restart with each issue. Require issue agreement
            # as extra corroboration before accepting a weaker title match.
            confirmed_issue = locator.issue and work.get('issue')
            title_matches = score >= SIMILARITY_THRESHOLD or confirmed_issue and (
                score >= _STRUCTURED_TITLE_THRESHOLD or titles_match_with_typo_tolerance(title, work['title'])
            )
            doi = str(work.get('DOI') or '').strip().casefold()
            if title_matches and doi:
                matches.setdefault(doi, work)
        if len(matches) != 1:
            return None
        return {**next(iter(matches.values())), '_verification_basis': STRUCTURED_CITATION_BASIS}

    def recover_by_locator(self, reference: Dict[str, Any], *, title_candidates=()) -> LocatorRecovery:
        """Try one normal search and one bounded search across publication years.

        Relaxing author/year agreement requires confirmed journal coordinates
        and a meaningful, strongly matching title. Every accepted DOI is unique
        among candidates meeting those requirements.
        """
        locator = journal_citation_locator(reference)
        if locator is None:
            return LocatorRecovery('no_match', reason='Reliable journal coordinates are unavailable.')
        title, authors, year = (reference.get('title') or '').strip(), reference.get('authors') or [], reference.get('year')
        if title.casefold() in {'unknown title', 'untitled reference'}:
            title = ''
        query = self._build_locator_query(locator)
        works, attempts = {}, []
        meaningful = len(title.split()) >= 3 and sum(char.isalnum() for char in title) >= 15
        for work in self._search_candidates(list(title_candidates)[:5], reference):
            if work.get('type') in (None, '', 'journal-article'):
                key = normalize_doi(work.get('DOI') or '') or repr((work['title'], work.get('volume'), work.get('page')))
                works.setdefault(key, work)

        def inspect(relaxed):
            summaries, strict, strong = [], {}, {}
            for key, work in works.items():
                coordinates = self._compare_journal_locator(locator, work)
                score = compare_titles_with_latex_cleaning(title, work['title']) if title else 0.0
                strong_title = meaningful and score >= max(0.9, SIMILARITY_THRESHOLD)
                names = [authors] if isinstance(authors, str) else authors
                first = self._author_name(names[0]) if names else ''
                actual_names = work.get('authors') or []
                author_match = bool(first and actual_names and is_name_match(first, actual_names[0]))
                summary = {
                    'doi': work.get('DOI'), 'title': work['title'],
                    'year': work.get('publication_year'), 'venue': work.get('container-title'),
                    'volume': work.get('volume'), 'issue': work.get('issue'),
                    'pages': work.get('page'), 'article_number': work.get('article-number'),
                    'coordinate_status': 'match' if coordinates is True else 'conflict' if coordinates is False else 'unknown',
                    'title_similarity': score, 'strong_title': strong_title,
                    'first_author_agrees': author_match,
                }
                summaries.append(summary)
                if normalize_doi(work.get('DOI') or '') and coordinates is True:
                    if self._pick_locator_match([work], locator, title, authors, year):
                        strict[key] = work
                    if strong_title:
                        strong[key] = work
            supported = {**strict, **strong} if relaxed else strict
            potential = {**strict, **strong}
            if len(potential) > 1:
                status, work, reason = 'ambiguous', None, 'Multiple DOIs have matching journal coordinates and supporting titles.'
            elif len(supported) == 1:
                status, work = 'supported_recovery', next(iter(supported.values()))
                reason = 'Journal coordinates and title identify one work.'
            elif any(item['coordinate_status'] == 'match' and item['strong_title'] for item in summaries):
                status, work, reason = 'ambiguous', None, 'A matching record lacks a usable DOI.'
            elif any(item['coordinate_status'] == 'match' for item in summaries):
                status, work = ('locator_collision' if title else 'ambiguous'), None
                reason = 'Journal coordinates identify records whose titles do not establish the cited work.' if title else 'A title is needed to establish identity from the coordinate matches.'
            elif any(item['coordinate_status'] == 'conflict' and item['strong_title'] and item['first_author_agrees'] for item in summaries):
                status, work, reason = 'locator_collision', None, 'A title and author match has conflicting journal coordinates.'
            elif any(item['coordinate_status'] == 'unknown' for item in summaries):
                status, work, reason = 'ambiguous', None, 'Retrieved records have incomplete journal coordinates.'
            else:
                status, work, reason = 'no_match', None, 'The journal-coordinate searches found no supported match.'
            result = LocatorRecovery(status, work, tuple(summaries), tuple(attempts), reason, relaxed)
            if work is not None:
                result = LocatorRecovery(status, {
                    **work, '_verification_basis': STRUCTURED_CITATION_BASIS,
                    '_locator_recovery': result.as_dict(),
                }, result.candidates, result.attempts, reason, relaxed)
            return result

        for relaxed in (False, True):
            results = self.search_works_bibliographic(query, None, limit=20) if relaxed else self.search_works_bibliographic(query, year)
            results = list(results)[:20 if relaxed else 5]
            attempts.append({'year': None if relaxed else year, 'limit': 20 if relaxed else 5, 'result_count': len(results)})
            for work in self._search_candidates(results, reference):
                if work.get('type') not in (None, '', 'journal-article'):
                    continue
                key = normalize_doi(work.get('DOI') or '') or repr((work['title'], work.get('volume'), work.get('page')))
                works.setdefault(key, work)
            result = inspect(relaxed)
            if result.status == 'supported_recovery' or result.status == 'ambiguous' and sum(
                item['coordinate_status'] == 'match' and item['strong_title'] for item in result.candidates
            ) > 1:
                return result
        return result

    def get_work_by_doi(self, doi: str, *, raise_failure: bool = False) -> Optional[Dict[str, Any]]:
        """Return the work or None. No search follows a lookup without a title, so that one raises its failure."""
        from refchecker.utils.cache_utils import cached_api_response, cache_api_response
        hit = cached_api_response(getattr(self, 'cache_dir', None), 'crossref', 'get_by_doi', doi)
        if hit is not None:
            return _normalize_crossref_work(hit)
        result = self._get_work_by_doi_uncached(doi, **({'raise_failure': True} if raise_failure else {}))
        cache_api_response(getattr(self, 'cache_dir', None), 'crossref', 'get_by_doi', doi, result)
        return _normalize_crossref_work(result)

    def _get_work_by_doi_uncached(self, doi: str, *, raise_failure: bool = False) -> Optional[Dict[str, Any]]:
        # Clean DOI - remove any prefixes
        clean_doi = doi
        if doi.startswith('doi:'):
            clean_doi = doi[4:]
        if doi.startswith('https://doi.org/'):
            clean_doi = doi[16:]
        if doi.startswith('http://doi.org/'):
            clean_doi = doi[15:]
        
        path = doi_request_path(clean_doi)
        if not path:
            return None
        endpoint = f"{self.base_url}/works/{path}"
        
        # Note: The individual DOI endpoint does not support the 'select' parameter
        # It returns all fields by default, which is what we want
        params = {}
        failure = None
        
        # Make the request with retries and backoff
        for attempt in range(self.max_retries):
            try:
                response = self._get(endpoint, params, 'doi_lookup')
                
                # If not found, return None
                if response.status_code == 404:
                    logger.debug(f"Work with DOI {doi} not found in CrossRef")
                    return None
                
                # Check for other errors
                response.raise_for_status()
                
                # Parse the response
                data = response.json()
                work_data = data.get('message', {})
                logger.debug(f"Found work by DOI in CrossRef: {doi}")
                return work_data
                
            except (provider_http.RateLimited, provider_http.DeadlineReached) as e:
                # As before, a lookup the provider keeps refusing finds nothing.
                failure = e
                break
            except requests.exceptions.RequestException as e:
                failure = e
                note_exception('crossref', 'doi_lookup', e)
                wait_time = self.request_delay * (self.backoff_factor ** attempt) + 1
                logger.warning(f"CrossRef request failed: {str(e)}. Retrying in {wait_time:.2f} seconds...")
                time.sleep(wait_time)
        
        # If we get here, all retries failed
        logger.error(f"Failed to get work by DOI from CrossRef after {self.max_retries} attempts")
        if raise_failure and failure is not None:
            raise failure
        return None
    
    def compare_authors(self, cited_authors: List[str], crossref_authors: List[Dict[str, Any]]) -> Tuple[bool, str]:
        """
        Compare author lists to check if they match (delegates to shared utility)
        
        Args:
            cited_authors: List of author names as cited
            crossref_authors: List of author data from CrossRef
            
        Returns:
            Tuple of (match_result, error_message)
        """
        # Extract author names from CrossRef data for the shared utility
        author_dicts = []
        for author in crossref_authors:
            # CrossRef author format: {"given": "First", "family": "Last", "name": "Full Name"}
            name = None
            if 'name' in author:
                name = author['name']
            elif 'given' in author and 'family' in author:
                name = f"{author['given']} {author['family']}"
            elif 'family' in author:
                name = author['family']
            
            if name:
                author_dicts.append({'name': name})
        
        return compare_authors(cited_authors, author_dicts)

    @staticmethod
    def _crossref_author_names(crossref_authors: List[Dict[str, Any]]) -> List[str]:
        """Convert Crossref's ``author`` payload to names used by match scoring."""
        names = []
        for author in crossref_authors or []:
            if not isinstance(author, dict):
                name = str(author or '').strip()
            elif author.get('name'):
                name = str(author['name']).strip()
            elif author.get('given') and author.get('family'):
                name = f"{author['given']} {author['family']}".strip()
            else:
                name = str(author.get('family') or '').strip()
            if name:
                names.append(name)
        return names

    @staticmethod
    def _author_name(value: Any) -> str:
        if isinstance(value, dict):
            return str(
                value.get('name')
                or value.get('author')
                or value.get('full_name')
                or ''
            ).strip()
        return str(value or '').strip()

    def _has_any_author_match(self, cited_authors: List[Any], candidate_authors: List[str]) -> bool:
        """Return whether any cited author matches any candidate author."""
        cited_names = [self._author_name(author) for author in cited_authors or []]
        cited_names = [name for name in cited_names if name]
        return any(
            is_name_match(cited, candidate)
            for cited in cited_names
            for candidate in candidate_authors or []
        )
    
    def is_name_match(self, name1: str, name2: str) -> bool:
        """
        Check if two author names match, allowing for variations
        
        Args:
            name1: First author name (normalized)
            name2: Second author name (normalized)
            
        Returns:
            True if names match, False otherwise
        """
        # Exact match
        if name1 == name2:
            return True
        
        # If one is a substring of the other, consider it a match
        if name1 in name2 or name2 in name1:
            return True
        
        # Split into parts (first name, last name, etc.)
        parts1 = name1.split()
        parts2 = name2.split()
        
        if not parts1 or not parts2:
            return False
        
        # If either name has only one part, compare directly
        if len(parts1) == 1 or len(parts2) == 1:
            return parts1[-1] == parts2[-1]  # Compare last parts (last names)
        
        # Compare last names (last parts)
        if parts1[-1] != parts2[-1]:
            return False
        
        # Compare first initials
        if len(parts1[0]) > 0 and len(parts2[0]) > 0 and parts1[0][0] != parts2[0][0]:
            return False
        
        return True
    
    def extract_year_from_published(self, published: Dict[str, List[int]]) -> Optional[int]:
        """
        Extract year from CrossRef published date

        Args:
            published: Published date object from CrossRef

        Returns:
            Publication year or None
        """
        if not published:
            return None

        # CrossRef date format: {"date-parts": [[2017, 6, 12]]}
        date_parts = published.get('date-parts', [])
        if date_parts and len(date_parts) > 0 and len(date_parts[0]) > 0:
            return date_parts[0][0]  # First element is the year

        return None

    def extract_best_publication_year(self, work_data: Dict[str, Any]) -> Optional[int]:
        """
        Pick the most reliable publication year from a CrossRef work,
        preferring the official print publication date over later
        derived fields. CrossRef returns several date stamps and the
        verifier was sometimes picking up ``created`` (the date the
        DOI record was registered) instead of the actual publication
        year — producing bogus "Year mismatch" warnings.
        """
        if not work_data:
            return None
        for key in (*_PUBLICATION_DATE_FIELDS, 'created'):
            year = self.extract_year_from_published(work_data.get(key))
            if year:
                return year
        return None
    
    def extract_url_from_work(self, work_data: Dict[str, Any]) -> Optional[str]:
        """
        Extract the best URL from CrossRef work data
        
        Args:
            work_data: Work data from CrossRef
            
        Returns:
            Best available URL or None
        """
        # Priority order: Direct URL, DOI URL, Link URLs
        
        # Check for direct URL
        if work_data.get('URL'):
            logger.debug(f"Found direct URL: {work_data['URL']}")
            return work_data['URL']
        
        # Check for DOI
        doi = work_data.get('DOI')
        if doi:
            from refchecker.utils.doi_utils import construct_doi_url
            doi_url = construct_doi_url(doi)
            logger.debug(f"Generated DOI URL: {doi_url}")
            return doi_url
        
        # Check link arrays for URLs
        links = work_data.get('link', [])
        for link in links:
            if isinstance(link, dict) and link.get('URL'):
                logger.debug(f"Found link URL: {link['URL']}")
                return link['URL']
        
        logger.debug("No URL found in CrossRef work data")
        return None
    
    def verify_reference(self, reference: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """
        Verify a reference using CrossRef
        
        Args:
            reference: Reference data dictionary
            
        Returns:
            Tuple of (verified_data, errors, url)
            - verified_data: Work data from CrossRef or None if not found
            - errors: List of error dictionaries
            - url: URL of the work if found, None otherwise
        """
        errors = []
        
        # Extract reference data
        title = reference.get('title', '')
        authors = reference.get('authors', [])
        year = reference.get('year', 0)
        url = reference.get('url', '')
        locator = journal_citation_locator(reference)
        
        # If we have a DOI, try to get the work directly
        doi = None
        if 'doi' in reference and reference['doi']:
            doi = reference['doi']
        elif url:
            doi = extract_doi_from_url(url)

        if doi:
            logger.info(
                "[DOI_TRACE] stage=crossref_input title=%r cited_doi=%r cited_url=%r",
                title,
                doi,
                url,
            )
        
        work_data = None
        deferred_title_match = None
        title_candidates = []
        
        if doi:
            # Try to get the work by DOI
            only_identifier = not (title or reference.get('raw_text'))
            work_data = self.get_work_by_doi(doi, **({'raise_failure': True} if only_identifier else {}))
            
            if work_data:
                logger.info(
                    "[DOI_TRACE] stage=crossref_direct_lookup status=found "
                    "cited_doi=%r returned_doi=%r",
                    doi,
                    work_data.get('DOI'),
                )
                logger.debug(f"Found work by DOI in CrossRef: {doi}")
            else:
                logger.info(
                    "[DOI_TRACE] stage=crossref_direct_lookup status=not_found cited_doi=%r",
                    doi,
                )
                logger.debug(f"Could not find work with DOI in CrossRef: {doi}")
        
        # If we couldn't get the work by DOI, try searching by title
        if not work_data and title:
            # Clean up the title for search using centralized utility function
            cleaned_title = clean_title_for_search(title)
            
            # Search for the work
            search_results = self.search_works(cleaned_title, year)
            title_candidates = list(self._search_candidates(search_results, reference))
            processed_results = [
                work for work in title_candidates
                if not locator or self._compare_journal_locator(locator, work) is not False
            ]
            
            if processed_results:
                best_match, best_score = find_best_match(processed_results, cleaned_title, year, authors)

                # Use match if score is good enough
                if best_match and best_score >= SIMILARITY_THRESHOLD:
                    candidate_authors = best_match.get('authors', [])
                    if (
                        authors
                        and candidate_authors
                        and not self._has_any_author_match(authors, candidate_authors)
                    ):
                        # Do not let an exact but generic title (and matching
                        # year) suppress query.bibliographic. Keep it as a last
                        # resort so a genuine bad-author citation can still be
                        # reported if the richer search finds nothing.
                        deferred_title_match = best_match
                        logger.info(
                            "[DOI_TRACE] stage=crossref_title_fallback_deferred "
                            "cited_doi=%r matched_doi=%r score=%.4f reason=zero_author_overlap",
                            doi,
                            best_match.get('DOI'),
                            best_score,
                        )
                    else:
                        work_data = best_match
                        logger.info(
                            "[DOI_TRACE] stage=crossref_title_fallback cited_doi=%r "
                            "matched_doi=%r score=%.4f",
                            doi,
                            best_match.get('DOI'),
                            best_score,
                        )
                        logger.debug(f"Found work by title in CrossRef with score {best_score:.2f}: {cleaned_title}")
                else:
                    logger.debug(f"No good title match found in CrossRef (best score: {best_score:.2f})")
            else:
                logger.debug(f"No works found for title in CrossRef: {cleaned_title}")

        # Allocate the existing bibliographic lookup to the best available input.
        if not work_data:
            bib_query = self._build_locator_query(locator) if locator else self._build_bibliographic_query(reference)
            if locator or len(bib_query) >= 20:
                logger.debug(f"Trying CrossRef bibliographic search: {bib_query[:80]}...")
                if locator:
                    recovery = self.recover_by_locator(reference, title_candidates=title_candidates)
                    work_data = recovery.work
                    if work_data:
                        logger.debug("Found work by Crossref journal locator: %s", work_data.get('DOI'))
                    else:
                        reason = 'locator_' + recovery.status if recovery.status in {'ambiguous', 'no_match'} else recovery.status
                        details = [recovery.reason]
                        relevant = [candidate for candidate in recovery.candidates if
                                    candidate['coordinate_status'] != 'conflict' or candidate['strong_title']]
                        for candidate in relevant[:3]:
                            label = candidate.get('title') or 'Untitled record'
                            identifier = f"; DOI: {candidate['doi']}" if candidate.get('doi') else ''
                            details.append(f'Possible record: {label}{identifier}')
                        if len(relevant) > 3:
                            details.append(f'{len(relevant) - 3} additional records need review.')
                        return None, [{
                            'error_type': 'unverified', 'error_details': '\n'.join(details),
                            'verification_reason': reason,
                            'locator_recovery': recovery.as_dict(),
                        }], None
                else:
                    candidates = self._search_candidates(self.search_works_bibliographic(bib_query, year), reference)
                    # When the title field is present we score against the
                    # clean Crossref title and demand the normal threshold.
                    # When title is missing entirely (extractor mangled it)
                    # we fall back to scoring the raw bib line against the
                    # Crossref title — an asymmetric comparison that won't
                    # clear 0.8, so use the same 0.5 floor the S2 author-
                    # fallback path uses.
                    if title:
                        cmp_title = clean_title_for_search(title)
                        threshold = SIMILARITY_THRESHOLD
                    else:
                        cmp_title = reference.get('raw_text') or ''
                        threshold = 0.5
                    best_match, best_score = find_best_match(list(candidates), cmp_title, year, authors)
                    if best_match and best_score >= threshold:
                        candidate_authors = best_match.get('authors', [])
                        books = reference.get('_containing_books') or ()
                        if not (
                            authors
                            and candidate_authors
                            and not self._has_any_author_match(authors, candidate_authors)
                        ) or any(record_in_book(best_match, book) for book in books):
                            work_data = best_match
                            logger.info(
                                "[DOI_TRACE] stage=crossref_bibliographic_fallback "
                                "matched_doi=%r score=%.4f",
                                best_match.get('DOI'),
                                best_score,
                            )
                            logger.debug(f"Found work via CrossRef bibliographic fallback (score {best_score:.2f})")

        if not work_data and deferred_title_match and not locator:
            work_data = deferred_title_match
            logger.info(
                "[DOI_TRACE] stage=crossref_deferred_title_restored matched_doi=%r",
                deferred_title_match.get('DOI'),
            )

        # If we still couldn't find the work, return no verification
        if not work_data:
            logger.debug("Could not find matching work in CrossRef")
            return None, [], None

        work_data = _normalize_crossref_work(work_data)
        if (
            work_data.get('_verification_basis') == STRUCTURED_CITATION_BASIS
            and compare_titles_with_latex_cleaning(title, work_data['title']) < SIMILARITY_THRESHOLD
        ):
            errors.append({
                'warning_type': 'title',
                'warning_details': format_title_mismatch(title, work_data['title']),
                'ref_title_correct': work_data['title'],
            })
        
        # Verify authors
        crossref_authors = work_data.get('author') or []
        correct_author_names = self._crossref_author_names(crossref_authors)
        if authors:
            authors_match, author_error = self.compare_authors(authors, crossref_authors)
            
            if not authors_match:
                from refchecker.utils.error_utils import create_author_error
                errors.append(create_author_error(author_error, correct_author_names))
        
        work_doi = work_data.get('DOI')
        exact_doi_match = bool(doi and work_doi and compare_dois(doi, work_doi))
        work_year = self.extract_best_publication_year(work_data)
        if year and work_year and year != work_year:
            publication_years = {
                self.extract_year_from_published(work_data.get(key))
                for key in _PUBLICATION_DATE_FIELDS
            } - {None}
            exact_publication_years = exact_doi_match and bool(publication_years)
            try:
                cited_year = int(year)
                if exact_publication_years:
                    year_mismatch = cited_year not in publication_years
                else:
                    # Without authoritative dates for this DOI, retain the
                    # existing one-year tolerance.
                    year_mismatch = abs(cited_year - int(work_year)) > 1
            except (TypeError, ValueError):
                year_mismatch = True
            if year_mismatch:
                issue = {
                    'warning_type': 'year',
                    'warning_details': format_year_mismatch(year, work_year),
                    'ref_year_correct': work_year,
                }
                if exact_publication_years:
                    issue['_exact_doi_publication_year'] = True
                errors.append(issue)

        # Verify DOI
        if doi and work_doi:
            if not exact_doi_match:
                logger.warning(
                    "[DOI_TRACE] stage=crossref_compare result=mismatch cited_doi=%r actual_doi=%r",
                    doi,
                    work_doi,
                )
                # If cited DOI resolves, it's likely a valid alternate DOI (e.g., arXiv vs conference)
                # Treat as warning instead of error
                if validate_doi_resolves(doi):
                    errors.append({
                        'warning_type': 'doi',
                        'warning_details': format_doi_mismatch(doi, work_doi),
                        'ref_doi_correct': work_doi
                    })
                else:
                    errors.append({
                        'error_type': 'doi',
                        'error_details': format_doi_mismatch(doi, work_doi),
                        'ref_doi_correct': work_doi
                    })
            else:
                logger.info(
                    "[DOI_TRACE] stage=crossref_compare result=match cited_doi=%r actual_doi=%r",
                    doi,
                    work_doi,
                )
        
        publication = compare_publication_fields(reference, work_data)
        errors.extend(finding for finding in publication['findings'] if finding.get('warning_type'))
        work_data = dict(work_data, _publication_field_assessment=publication['fields'])
        cited_venue = reference.get('venue') or reference.get('journal')
        venues = crossref_container_titles(work_data, include_short=True)
        # A publisher-only cited venue ('Springer International Publishing,
        # Cham') names no container that the record could contradict.
        if (cited_venue and venues and container_title_candidate(cited_venue)
                and not matches_cited_venue(cited_venue, venues)):
            containers = crossref_container_titles(work_data) or venues
            actual_venue = ' / '.join(containers)
            finding = {
                'warning_type': 'venue', 'warning_details': format_venue_mismatch(cited_venue, actual_venue),
                'cited_value': cited_venue, 'actual_value': actual_venue,
            }
            if len(containers) == 1:
                finding['ref_venue_correct'] = containers[0]
            else:
                finding['correction_supported'] = False
            errors.append(finding)

        # Extract URL from work data
        work_url = self.extract_url_from_work(work_data)
        
        work_data = dict(work_data, year=work_year, authors=[{'name': name} for name in correct_author_names])
        return work_data, errors, work_url

if __name__ == "__main__":
    # Example usage
    checker = CrossRefReferenceChecker(email="test@example.com")
    
    # Example reference
    reference = {
        'title': 'Attention is All You Need',
        'authors': ['Ashish Vaswani', 'Noam Shazeer'],
        'year': 2017,
        'doi': '10.5555/3295222.3295349',
        'raw_text': 'Vaswani, A., Shazeer, N., Parmar, N., Uszkoreit, J., Jones, L., Gomez, A. N., ... & Polosukhin, I. (2017). Attention is all you need. Advances in neural information processing systems, 30.'
    }
    
    # Verify the reference
    verified_data, errors, url = checker.verify_reference(reference)
    
    if verified_data:
        print(f"Found work: {verified_data.get('title', ['Unknown'])[0]}")
        print(f"DOI: {verified_data.get('DOI', 'None')}")
        print(f"URL: {url}")
        
        if errors:
            print("Errors found:")
            for error in errors:
                error_type = error.get('error_type') or error.get('warning_type')
                print(f"  - {error_type}: {error.get('error_details') or error.get('warning_details')}")
        else:
            print("No errors found")
    else:
        print("Could not find matching work")
