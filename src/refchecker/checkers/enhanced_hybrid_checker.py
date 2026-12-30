#!/usr/bin/env python3
"""
Enhanced Hybrid Reference Checker with Multiple API Sources

This module provides an improved hybrid reference checker that intelligently combines
multiple API sources for optimal reliability and performance. It replaces Google Scholar
with more reliable alternatives while maintaining backward compatibility.

New API Integration Priority:
1. Local Semantic Scholar Database (fastest, offline)
2. Semantic Scholar API (reliable, good coverage)  
3. CrossRef API (best for DOI-based verification)
4. OpenAlex API (excellent reliability, replaces Google Scholar)
5. DNB, TIB, ZDB, Open Library, and specialist indexes
6. Springer Nature Meta API (keyed, final publisher fallback)
7. Google Books (keyed, book-only final fallback)

Usage:
    from enhanced_hybrid_checker import EnhancedHybridReferenceChecker
    
    checker = EnhancedHybridReferenceChecker(
        semantic_scholar_api_key="your_key",
        db_path="path/to/db.sqlite",
        contact_email="your@email.com"
    )
    
    verified_data, errors, url = checker.verify_reference(reference)
"""

import json
import hashlib
import logging
import os
import random
import re
import requests
import sqlite3
import threading
import time
from concurrent.futures import as_completed
from copy import copy
from refchecker.utils.run_context import ContextThreadPoolExecutor as ThreadPoolExecutor
from refchecker.utils import provider_http
from importlib import import_module
from typing import Callable, Dict, List, Tuple, Optional, Any

from refchecker.utils.book_editions import assess_book_edition, is_book_citation, isbn_key
from refchecker.utils.candidate_identity import (
    assess_document_type_compatibility, assess_identifier_consistency, candidate_identity_findings,
)
from refchecker.utils.chapter_components import cited_part, containing_book, record_in_book
from refchecker.utils.contributors import assess_contributors, author_names, normalize_contributor_record
from refchecker.utils.database_config import DATABASE_LABELS, DATABASE_LOOKUP_ORDER
from refchecker.utils.doi_utils import doi_request_path, extract_cited_doi, normalize_doi
from refchecker.utils.error_utils import format_doi_mismatch
from refchecker.utils.reference_fixups import fixup_reference_fields
from refchecker.utils.reference_metadata import recover_cited_book_fields
from refchecker.utils.publication_fields import compare_publication_fields, journal_citation_locator
from refchecker.utils.url_utils import extract_arxiv_id_from_url
from refchecker.utils.web_access_errors import PAGE_NOT_REQUESTED
from refchecker.utils.web_citations import is_unread_citation, linked_arxiv_id

logger = logging.getLogger(__name__)


class VerificationCancelled(Exception):
    """Raised when a caller cancels a long-running verification."""


def _venue_text(venue: Any) -> str:
    """Flatten a venue value to plain text.

    Venue fields don't always arrive as strings. Semantic Scholar returns
    ``journal`` as an object (``{'name': ..., 'volume': ...}``) and Crossref
    returns ``container-title`` as a list, so code that fell back from an empty
    ``venue`` to ``journal`` could hand a dict to string comparisons. That
    raised ``AttributeError: 'dict' object has no attribute 'strip'`` inside the
    wrong-paper check, which the caller recorded as a checker failure — the
    reference was reported unverified even though the database had matched it.
    """
    if venue is None:
        return ''
    if isinstance(venue, str):
        return venue.strip()
    if isinstance(venue, dict):
        for key in ('name', 'title', 'container-title', 'fullName', 'display_name'):
            value = venue.get(key)
            if value:
                return _venue_text(value)
        return ''
    if isinstance(venue, (list, tuple)):
        for item in venue:
            text = _venue_text(item)
            if text:
                return text
        return ''
    return str(venue).strip()


class _UnreadableLocalDatabase:
    """Stands in for a local database that could not be opened: a source that never answers."""

    def __init__(self, error: Exception):
        self._error = str(error)

    def verify_reference(self, _reference):
        raise sqlite3.OperationalError(self._error)

    def has_complete_coverage(self):
        return False

    def close(self):
        """Nothing was opened."""


class EnhancedHybridReferenceChecker:
    """
    Enhanced hybrid reference checker with multiple API sources for improved reliability
    """

    def _initialize_checker(self, module_name: str, class_name: str, log_name: str,
                            *args: Any, error_level: str = 'warning',
                            unreadable: Optional[Callable[[Exception], Any]] = None, **kwargs: Any) -> Any:
        """Initialize an optional checker and keep logging behavior consistent.

        ``unreadable`` makes the stand-in for a database that exists but cannot be read.
        """
        try:
            module = import_module(f'.{module_name}', package=__package__)
            checker_class = getattr(module, class_name)
            checker = checker_class(*args, **kwargs)
            logger.debug(f"Enhanced Hybrid: {log_name} initialized")
            return checker
        except Exception as exc:
            log_message = f"Enhanced Hybrid: Failed to initialize {log_name}: {exc}"
            if error_level == 'error':
                logger.error(log_message)
            else:
                logger.warning(log_message)
            return unreadable(exc) if unreadable and isinstance(exc, sqlite3.Error) else None
    
    def __init__(self, semantic_scholar_api_key: Optional[str] = None,
                 db_path: Optional[str] = None,
                 db_paths: Optional[Dict[str, str]] = None,
                 contact_email: Optional[str] = None,
                 paperclip_api_key: Optional[str] = None,
                 google_books_api_key: Optional[str] = None,
                 enable_openalex: bool = True,
                 enable_crossref: bool = True,
                 enable_open_library: bool = True,
                 enable_econbiz: bool = True,
                 enable_dnb: bool = True,
                 enable_zdb: bool = True,
                 enable_google_books: Optional[bool] = None,
                 google_books_include_magazines: Optional[bool] = None,
                 enable_arxiv_citation: bool = True,
                 enable_acl_anthology: bool = True,
                 enable_paperclip: Optional[bool] = None,
                 debug_mode: bool = False,
                 cache_dir: Optional[str] = None,
                 enable_tib: bool = True,
                 progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
                 cancel_event: Optional[threading.Event] = None,
                 springer_nature_api_key: Optional[str] = None,
                 enable_springer_nature: Optional[bool] = None,
                 llm_provider: Optional[Any] = None):
        """
        Initialize the enhanced hybrid reference checker
        
        Args:
            semantic_scholar_api_key: Optional API key for Semantic Scholar
            paperclip_api_key: Optional API key for Paperclip secondary verification
            google_books_api_key: Optional API key for the final Google Books fallback
            springer_nature_api_key: Optional API key for Springer Nature Meta API v2
            db_path: Optional path to local Semantic Scholar database
            contact_email: Email for polite pool access to APIs
            enable_openalex: Whether to use OpenAlex API
            enable_crossref: Whether to use CrossRef API
            enable_open_library: Whether to use Open Library as a book-reference fallback
            enable_econbiz: Whether to use EconBiz for economics and business literature
            enable_dnb: Whether to use the DNB catalogue SRU API
            enable_tib: Whether to use the TIB catalogue SRU API
            enable_zdb: Whether to use the ZDB catalogue SRU API
            enable_google_books: Whether to use Google Books as the final book/magazine fallback
            enable_springer_nature: Whether to use Springer Nature as a final publisher fallback
            google_books_include_magazines: Whether explicit magazine citations may use that fallback
            enable_arxiv_citation: Whether to use ArXiv Citation checker as authoritative source
            enable_acl_anthology: Whether to use ACL Anthology API
            debug_mode: Whether to enable debug logging
        """
        # Every caller gets the configured address, not only those that pass it:
        # Crossref and OpenAlex give identified clients a higher allowance.
        contact_email = contact_email or os.environ.get("REFCHECKER_CONTACT_EMAIL") or None
        self.contact_email = contact_email
        self.debug_mode = debug_mode
        self.progress_callback = progress_callback
        self.cancel_event = cancel_event
        self.llm_provider = llm_provider
        
        # Initialize ArXiv Citation checker (authoritative source for ArXiv papers)
        self.arxiv_citation = None
        if enable_arxiv_citation:
            self.arxiv_citation = self._initialize_checker(
                'arxiv_citation', 'ArXivCitationChecker', 'ArXiv Citation checker'
            )
        
        # Initialize local database checkers (S2 first, then optional additional DBs)
        resolved_db_paths = dict(db_paths or {})
        if db_path and 's2' not in resolved_db_paths:
            resolved_db_paths['s2'] = db_path
        self.db_paths = resolved_db_paths

        self.local_db = None  # Backward-compat alias for S2 local DB
        self.local_db_checkers: List[Tuple[str, str, Any]] = []
        for db_name in DATABASE_LOOKUP_ORDER:
            db_file = resolved_db_paths.get(db_name)
            if not db_file:
                continue
            checker_key = f'local_{db_name}'
            checker_label = DATABASE_LABELS.get(db_name, db_name.upper())
            checker = self._initialize_checker(
                'local_semantic_scholar',
                'LocalNonArxivReferenceChecker',
                f'local {checker_label} database',
                db_path=db_file,
                database_label=checker_label,
                database_key=checker_key,
                error_level='error',
                unreadable=_UnreadableLocalDatabase,
            )
            if checker is None:
                # Not there or not filled yet. Retain the configured path for
                # availability diagnostics and keep verification running
                # through the online sources.
                continue
            self.local_db_checkers.append((checker_key, checker_label, checker))
            if db_name == 's2':
                self.local_db = checker
            logger.debug(f"Enhanced Hybrid: Local {checker_label} database enabled at {db_file}")
        
        # Initialize Semantic Scholar API
        self.semantic_scholar = self._initialize_checker(
            'semantic_scholar', 'NonArxivReferenceChecker', 'Semantic Scholar API',
            api_key=semantic_scholar_api_key, error_level='error'
        )
        
        # Initialize OpenAlex API
        self.openalex = None
        if enable_openalex:
            self.openalex = self._initialize_checker(
                'openalex', 'OpenAlexReferenceChecker', 'OpenAlex API', email=contact_email
            )
        
        # Initialize CrossRef API
        self.crossref = None
        if enable_crossref:
            self.crossref = self._initialize_checker(
                'crossref', 'CrossRefReferenceChecker', 'CrossRef API', email=contact_email
            )

        if enable_springer_nature is None:
            enable_springer_nature = bool(
                springer_nature_api_key
                or os.environ.get('SPRINGER_NATURE_API_KEY')
                or os.environ.get('SPRINGER_API_KEY')
            )
        self.springer_nature = None
        if enable_springer_nature:
            self.springer_nature = self._initialize_checker(
                'springer_nature',
                'SpringerNatureReferenceChecker',
                'Springer Nature Meta API',
                api_key=springer_nature_api_key,
                wait=self._wait_or_cancel,
            )

        self.open_library = None
        if enable_open_library:
            self.open_library = self._initialize_checker(
                'open_library', 'OpenLibraryReferenceChecker', 'Open Library API', email=contact_email
            )

        self.econbiz = None
        if enable_econbiz:
            self.econbiz = self._initialize_checker(
                'econbiz', 'EconBizReferenceChecker', 'EconBiz API', email=contact_email
            )

        self.dnb = None
        if enable_dnb:
            self.dnb = self._initialize_checker(
                'dnb_sru', 'DnbSruReferenceChecker', 'DNB catalogue SRU API', email=contact_email
            )

        self.tib = None
        if enable_tib:
            self.tib = self._initialize_checker(
                'dnb_sru', 'TibSruReferenceChecker', 'TIB catalogue SRU API', email=contact_email
            )

        self.zdb = None
        if enable_zdb:
            self.zdb = self._initialize_checker(
                'dnb_sru', 'ZdbSruReferenceChecker', 'ZDB catalogue SRU API', email=contact_email
            )

        if enable_google_books is None:
            enable_google_books = bool(
                google_books_api_key or os.environ.get('GOOGLE_BOOKS_API_KEY')
            )
        if google_books_include_magazines is None:
            google_books_include_magazines = str(
                os.environ.get('REFCHECKER_GOOGLE_BOOKS_INCLUDE_MAGAZINES', 'true')
            ).strip().lower() in {'1', 'true', 'yes', 'on'}
        self.google_books_include_magazines = bool(google_books_include_magazines)
        self.google_books = None
        if enable_google_books:
            self.google_books = self._initialize_checker(
                'google_books', 'GoogleBooksReferenceChecker', 'Google Books API',
                api_key=google_books_api_key,
                include_magazines=self.google_books_include_magazines,
            )

        
        # Initialize OpenReview checker
        self.openreview = self._initialize_checker(
            'openreview_checker', 'OpenReviewReferenceChecker', 'OpenReview checker',
            wait=self._wait_or_cancel, check_cancelled=self._raise_if_cancelled,
        )
        
        # Initialize DBLP checker (curated CS bibliography, strong for conferences)
        self.dblp = self._initialize_checker(
            'dblp', 'DBLPReferenceChecker', 'DBLP checker', email=contact_email,
            wait=self._wait_or_cancel,
        )
        
        # Initialize ACL Anthology checker (NLP/CL bibliography)
        self.acl_anthology = None
        if enable_acl_anthology:
            self.acl_anthology = self._initialize_checker(
                'acl_anthology', 'ACLAnthologyReferenceChecker', 'ACL Anthology checker',
                email=contact_email
            )

        # Paperclip is an OPTIONAL secondary tier — biomedical full-text
        # corpus (PMC, bioRxiv, medRxiv) plus arXiv. Auth-gated.
        #
        # Activation: enable_paperclip defaults to "auto" — when None,
        # the tier turns itself on if PAPERCLIP_API_KEY is present in
        # the environment. Callers that explicitly want it off (e.g.
        # offline tests) pass False; callers that always want it on
        # despite a missing key (e.g. testing the dry-run path) pass
        # True. End users only need to set the API key — no constructor
        # flag, no pip install — and the tier activates on the next
        # run.
        if enable_paperclip is None:
            enable_paperclip = bool(paperclip_api_key or os.environ.get('PAPERCLIP_API_KEY'))
        self.paperclip = None
        if enable_paperclip:
            self.paperclip = self._initialize_checker(
                'paperclip', 'PaperclipReferenceChecker', 'Paperclip secondary checker',
                api_key=paperclip_api_key
            )
            if self.paperclip is not None and not getattr(self.paperclip, 'enabled', False):
                # _initialize_checker succeeded but PAPERCLIP_API_KEY was
                # missing or the SDK isn't installed — drop the instance
                # so the fallback list doesn't try a permanently-disabled
                # checker.
                logger.debug("Paperclip instance created but not enabled; dropping")
                self.paperclip = None
        
        # Google Scholar removed - using more reliable APIs only

        self.datacite = self._initialize_checker('datacite', 'DataCiteChecker', 'DataCite API')

        # Preserve configured intent when an optional adapter cannot initialize.
        self._provider_enabled = {
            'arxiv_citation': bool(enable_arxiv_citation), 'semantic_scholar': True,
            'openalex': bool(enable_openalex), 'crossref': bool(enable_crossref),
            'springer_nature': bool(enable_springer_nature),
            'open_library': bool(enable_open_library), 'econbiz': bool(enable_econbiz),
            'dnb': bool(enable_dnb), 'tib': bool(enable_tib), 'zdb': bool(enable_zdb),
            'google_books': bool(enable_google_books), 'openreview': True, 'dblp': True,
            'acl_anthology': bool(enable_acl_anthology), 'paperclip': bool(enable_paperclip),
            'datacite': True,
        }
        self._provider_key_present = {
            'springer_nature': bool(springer_nature_api_key or os.environ.get('SPRINGER_NATURE_API_KEY') or os.environ.get('SPRINGER_API_KEY')),
            'google_books': bool(google_books_api_key or os.environ.get('GOOGLE_BOOKS_API_KEY')),
            'paperclip': bool(paperclip_api_key or os.environ.get('PAPERCLIP_API_KEY')),
        }
        if self.paperclip is not None:
            self.paperclip._health_credential_fingerprint = hashlib.sha256(
                (paperclip_api_key or os.environ.get('PAPERCLIP_API_KEY') or '').encode('utf-8')
            ).hexdigest()

        # Propagate cache_dir to all sub-checkers for API response caching
        self.cache_dir = cache_dir
        all_local_checkers = [checker for _, _, checker in self.local_db_checkers]
        for checker in (self.arxiv_citation, *all_local_checkers, self.semantic_scholar,
                        self.openalex, self.crossref, self.open_library, self.econbiz,
                        self.springer_nature,
                        self.dnb, self.tib, self.zdb,
                        self.google_books,
                        self.openreview, self.dblp,
                        self.acl_anthology, self.paperclip):
            if checker is not None:
                checker.cache_dir = cache_dir

        # Track API performance for adaptive selection
        self.api_stats = {
            'arxiv_citation': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'semantic_scholar': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'openalex': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'datacite': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'crossref': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'springer_nature': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'open_library': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'econbiz': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'dnb': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'tib': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'zdb': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'google_books': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'openreview': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'dblp': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'acl_anthology': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            'paperclip': {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
        }
        for checker_key, _, _ in self.local_db_checkers:
            self.api_stats.setdefault(
                checker_key,
                {'success': 0, 'failure': 0, 'avg_time': 0, 'throttled': 0},
            )
        
        # Track failed API calls for retry logic - OPTIMIZED CONFIGURATION
        self.retry_base_delay = 1  # Base delay for retrying throttled APIs (seconds)
        self.retry_backoff_factor = 1.5  # Exponential backoff multiplier
        self.max_retry_delay = 20  # Maximum delay cap in seconds
        
        # Per-API concurrency semaphores for bulk mode.
        # Each API independently limits its own concurrent calls, so a 429
        # backoff on one API doesn't block calls to other APIs.
        # local_db has no limit (instant), ArXiv is rate-limited to 1 (3s gap),
        # others allow moderate parallelism.
        self._api_semaphores: Dict[str, threading.Semaphore] = {
            'arxiv_citation': threading.Semaphore(2),   # ArXiv has 3s rate gap
            'semantic_scholar': threading.Semaphore(3),  # moderate parallelism
            'crossref': threading.Semaphore(3),
            'datacite': threading.Semaphore(2),
            'springer_nature': threading.Semaphore(1),
            'openalex': threading.Semaphore(3),
            'open_library': threading.Semaphore(1),
            'econbiz': threading.Semaphore(1),
            'dnb': threading.Semaphore(1),
            'tib': threading.Semaphore(1),
            'zdb': threading.Semaphore(1),
            'google_books': threading.Semaphore(1),
            'dblp': threading.Semaphore(2),
            'openreview': threading.Semaphore(2),
            'acl_anthology': threading.Semaphore(2),
            # Conservative concurrency cap for Paperclip — pricing /
            # rate limits aren't publicly documented, so hold at 2 to
            # avoid burst-hammering the service in bulk mode.
            'paperclip': threading.Semaphore(2),
        }
        for checker_key, _, _ in self.local_db_checkers:
            self._api_semaphores.setdefault(checker_key, threading.Semaphore(100))

        # Cumulative timing accumulators (wall-clock seconds per API, thread-safe)
        self._api_total_time: Dict[str, float] = {k: 0.0 for k in self.api_stats}
        self._api_sem_wait_time: Dict[str, float] = {k: 0.0 for k in self.api_stats}
        self._api_retry_sleep_time: float = 0.0
        self._api_time_lock = threading.Lock()
    
    def _emit_database_event(self, **event: Any) -> None:
        """Publish a display-safe database transition to an optional caller."""
        # Some lightweight callers and tests intentionally construct this
        # checker with ``__new__`` and inject only the providers they need.
        # Keep these optional orchestration hooks compatible with that usage.
        callback = getattr(self, 'progress_callback', None)
        if callback is None:
            return
        try:
            callback(dict(event))
        except Exception as exc:
            logger.debug("Database progress callback failed: %s", exc)

    def _raise_if_cancelled(self) -> None:
        cancel_event = getattr(self, 'cancel_event', None)
        if cancel_event is not None and cancel_event.is_set():
            raise VerificationCancelled("Reference verification cancelled")

    def _wait_or_cancel(self, delay: float) -> None:
        cancel_event = getattr(self, 'cancel_event', None)
        if cancel_event is not None:
            if cancel_event.wait(max(0.0, delay)):
                raise VerificationCancelled("Reference verification cancelled")
        else:
            time.sleep(delay)

    def _update_api_stats(self, api_name: str, success: bool, duration: float):
        """Update API performance statistics"""
        if api_name in self.api_stats:
            stats = self.api_stats[api_name]
            if success:
                stats['success'] += 1
            else:
                stats['failure'] += 1
            
            # Update average time (simple moving average)
            total_calls = stats['success'] + stats['failure']
            stats['avg_time'] = ((stats['avg_time'] * (total_calls - 1)) + duration) / total_calls

    @staticmethod
    def _append_attempted_api(attempted_apis: List[str], api_name: str) -> None:
        """Track unique checker attempts in first-seen order."""
        if api_name and api_name not in attempted_apis:
            attempted_apis.append(api_name)

    @staticmethod
    def _coerce_text(value: Any) -> str:
        """Normalize mixed payload shapes into plain text."""
        if value is None:
            return ''
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            for key in ('title', 'name', 'text', 'value', 'venue', 'journal', 'url', 'doi'):
                candidate = value.get(key)
                if isinstance(candidate, str):
                    return candidate
            return ''
        return str(value)

    def _format_api_name(self, api_name: str) -> str:
        """Convert internal checker names into user-facing labels."""
        if api_name.startswith('local_'):
            local_key = api_name.replace('local_', '')
            label = DATABASE_LABELS.get(local_key)
            if label:
                return f'local {label} DB'
        return {
            'arxiv_citation': 'ArXiv',
            'semantic_scholar': 'Semantic Scholar',
            'openalex': 'OpenAlex',
            'crossref': 'CrossRef',
            'datacite': 'DataCite',
            'springer_nature': 'Springer Nature',
            'open_library': 'Open Library',
            'econbiz': 'EconBiz',
            'dnb': 'DNB Catalogue',
            'tib': 'TIB Catalogue',
            'zdb': 'ZDB Catalogue',
            'google_books': 'Google Books',
            'dblp': 'DBLP',
            'openreview': 'OpenReview',
            'acl_anthology': 'ACL Anthology',
        }.get(api_name, api_name.replace('_', ' '))

    def _annotate_match_source(
        self,
        verified_data: Optional[Dict[str, Any]],
        api_name: str,
        api_instance: Any,
    ) -> Optional[Dict[str, Any]]:
        """Attach the matched checker/database to the verified payload."""
        if not isinstance(verified_data, dict):
            return verified_data
        verified_data = normalize_contributor_record(verified_data)
        local_label = getattr(api_instance, 'database_label', None)
        if not isinstance(local_label, str) or not local_label.strip():
            local_label = None
        matched_label = local_label or self._format_api_name(api_name)
        verified_data.setdefault('_matched_checker', api_name)
        verified_data.setdefault('_matched_database', matched_label)
        return verified_data

    @staticmethod
    def _database_trace_summary(
        data: Optional[Dict[str, Any]],
        url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return compact, display-safe metadata for one database candidate."""
        if not isinstance(data, dict):
            return {}
        external_ids = data.get('externalIds') or data.get('ids') or {}
        if not isinstance(external_ids, dict):
            external_ids = {}
        doi = data.get('doi') or data.get('DOI') or external_ids.get('DOI') or external_ids.get('doi')

        links: List[Dict[str, str]] = []
        seen_links = set()

        def add_link(link_type: str, value: Any) -> None:
            if not isinstance(value, str):
                return
            candidate = value.strip()
            if not candidate.lower().startswith(('http://', 'https://')) or candidate in seen_links:
                return
            seen_links.add(candidate)
            links.append({'type': link_type or 'other', 'url': candidate})

        def add_link_value(link_type: str, value: Any) -> None:
            if isinstance(value, (list, tuple)):
                for item in value:
                    add_link_value(link_type, item)
            elif isinstance(value, dict):
                direct = value.get('url') or value.get('URL') or value.get('href')
                if direct:
                    add_link(str(value.get('type') or link_type), direct)
                else:
                    for nested_type, nested_value in value.items():
                        add_link_value(str(nested_type), nested_value)
            else:
                add_link(link_type, value)

        add_link('result', url)
        for field, link_type in (
            ('url', 'result'), ('URL', 'result'), ('landing_page_url', 'result'),
            ('landingPageUrl', 'result'), ('source_url', 'source'),
            ('_source_url', 'source'), ('pdf_url', 'pdf'), ('oa_pdf_url', 'oa_pdf'),
            ('link', 'other'), ('links', 'other'), ('urls', 'other'),
        ):
            add_link_value(link_type, data.get(field))
        add_link_value('oa_pdf', data.get('openAccessPdf'))
        for field, value in data.items():
            if 'url' in str(field).lower() or 'link' in str(field).lower():
                add_link_value(str(field), value)

        raw_authors = author_names(data)
        if isinstance(raw_authors, (str, dict)):
            raw_authors = [raw_authors]
        authors: List[str] = []
        for author in raw_authors if isinstance(raw_authors, (list, tuple)) else []:
            if isinstance(author, str):
                name = author
            elif isinstance(author, dict):
                nested = author.get('author') if isinstance(author.get('author'), dict) else {}
                name = (
                    author.get('name') or author.get('display_name')
                    or nested.get('name') or nested.get('display_name')
                    or ' '.join(filter(None, (
                        author.get('given') or author.get('givenName'),
                        author.get('family') or author.get('familyName'),
                    )))
                )
            else:
                name = str(author)
            if isinstance(name, str) and name.strip():
                authors.append(name.strip())

        corporate_contributors: List[str] = []
        raw_corporate = data.get('corporate_contributors') or []
        if isinstance(raw_corporate, (str, dict)):
            raw_corporate = [raw_corporate]
        for contributor in raw_corporate if isinstance(raw_corporate, (list, tuple)) else []:
            if isinstance(contributor, str):
                name = contributor
            elif isinstance(contributor, dict):
                name = contributor.get('name') or contributor.get('display_name') or ''
            else:
                name = str(contributor)
            if str(name).strip():
                corporate_contributors.append(str(name).strip())

        if doi:
            normalized_doi = str(doi).strip()
            for prefix in ('https://doi.org/', 'http://doi.org/', 'doi:'):
                if normalized_doi.lower().startswith(prefix):
                    normalized_doi = normalized_doi[len(prefix):]
                    break
            if normalized_doi:
                add_link('doi', f'https://doi.org/{normalized_doi}')

        arxiv_id = external_ids.get('ArXiv') or external_ids.get('arxiv') or data.get('arxiv_id')
        if arxiv_id:
            add_link('arxiv', f'https://arxiv.org/abs/{arxiv_id}')

        s2_id = external_ids.get('S2PaperId') or data.get('paperId')
        if s2_id:
            add_link('semantic_scholar', f'https://www.semanticscholar.org/paper/{s2_id}')

        result_url = links[0]['url'] if links else None
        return {
            'title': data.get('title') or data.get('display_name'),
            'authors': authors,
            'corporate_contributors': corporate_contributors,
            'year': data.get('publication_year') or data.get('year'),
            'url': result_url,
            'links': links,
            'doi': doi,
            'id': (
                data.get('paperId') or data.get('id') or data.get('ppn')
                or data.get('idn') or data.get('zdb_id') or data.get('key')
            ),
        }

    def _configured_database_names(self) -> List[str]:
        """List every configured primary database in execution-order terms."""
        names = [key for key, _, _ in self._iter_local_db_checkers()]
        for name in (
            'semantic_scholar', 'crossref', 'openalex', 'open_library', 'econbiz',
            'dnb', 'tib', 'zdb', 'dblp', 'acl_anthology', 'openreview',
            'paperclip', 'springer_nature', 'google_books', 'datacite',
        ):
            if getattr(self, name, None) is not None:
                names.append(name)
        return names

    def _iter_local_db_checkers(self) -> List[Tuple[str, str, Any]]:
        """Return configured local DB checkers, honoring legacy test setup."""
        # TODO: remove legacy `self.local_db` fallback after dependent tests are
        # fully migrated to assert against `local_db_checkers`.
        if self.local_db_checkers:
            return self.local_db_checkers
        if self.local_db is not None:
            return [('local_s2', 'Semantic Scholar', self.local_db)]
        return []

    def _local_db_miss_is_authoritative(self, local_checker: Any) -> bool:
        """Whether a local S2 miss may suppress the Semantic Scholar API call.

        Skipping the API on a miss is only sound against a fully ingested
        snapshot. A database that is still being built answers "not found" for
        everything it hasn't reached yet, which would silently turn coverage
        gaps into unverified references.
        """
        checker_reports_coverage = getattr(local_checker, 'has_complete_coverage', None)
        if not callable(checker_reports_coverage):
            return True
        try:
            if checker_reports_coverage():
                return True
        except Exception as e:
            logger.debug("Could not read local DB coverage state: %s", e)
            return True
        logger.debug(
            "Enhanced Hybrid: local S2 database is still being built; "
            "querying the Semantic Scholar API instead of trusting the miss"
        )
        return False

    def _pick_preferred_result(
        self,
        current: Optional[Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]],
        candidate: Optional[Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]],
        reference: Dict[str, Any],
    ) -> Optional[Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]]:
        """Return the better verification result for a single reference.

        Ranking prefers:
        1) complete metadata over incomplete
        2) no DOI mismatch over DOI mismatch
        3) no major author discrepancy over major discrepancy
        4) fewer non-unverified errors
        """
        if candidate is None:
            return current
        if current is None:
            return candidate

        def _score(result):
            data, errors, _url = result
            issues = errors or []
            non_unverified_issues = sum(
                1
                for issue in issues
                if (
                    issue.get('error_type') or issue.get('warning_type')
                ) and self._finding_kind(issue) != 'unverified'
            )
            author_issues = sum(
                1 for issue in issues if self._finding_kind(issue).startswith('author')
            )
            return (
                0 if self._is_data_complete(data or {}, reference) else 1,
                1 if (self._assess_candidate_identity(reference, data).get('status')
                      in {'same_work_identifier_conflict', 'same_work_type_conflict'}) else 0,
                1 if self._has_doi_mismatch(issues) else 0,
                1 if self._has_major_author_discrepancy(issues) else 0,
                self._book_edition_rank(data),
                author_issues,
                non_unverified_issues,
            )

        return candidate if _score(candidate) < _score(current) else current

    @staticmethod
    def _book_edition_rank(data: Optional[Dict[str, Any]]) -> int:
        status = ((data or {}).get('_book_edition_assessment') or {}).get('status')
        return {'matched': 0, 'unverified': 2}.get(status, 1)

    @staticmethod
    def _finding_kind(finding: Dict[str, Any]) -> str:
        return str(
            finding.get('error_type') or finding.get('warning_type')
            or finding.get('info_type') or ''
        ).lower()

    @staticmethod
    def _candidate_author_names(data: Optional[Dict[str, Any]]) -> List[str]:
        return author_names(data)

    @staticmethod
    def _normalize_identifier(kind: str, value: Any) -> str:
        text = str(value or '').strip().lower()
        if not text:
            return ''
        if kind == 'doi':
            return normalize_doi(text)
        if kind == 'isbn':
            return isbn_key(text)
        if kind == 'arxiv':
            from refchecker.utils.url_utils import extract_arxiv_id_from_url
            extracted = extract_arxiv_id_from_url(text)
            if extracted:
                return extracted
            text = text.removeprefix('arxiv:').strip()
            import re
            return re.sub(r'v\d+$', '', text.removesuffix('.pdf').split('?')[0].split('#')[0])
        if kind == 'pmid':
            import re
            match = re.fullmatch(r'(?:https?://(?:www\.)?(?:pubmed\.ncbi\.nlm\.nih\.gov/|ncbi\.nlm\.nih\.gov/pubmed/)|pmid\s*:\s*)?(\d+)/?(?:[?#].*)?', text)
            if match:
                return match[1]
        return ''.join(char for char in text if char.isalnum())

    @classmethod
    def _candidate_identifier_values(cls, data: Optional[Dict[str, Any]]) -> Dict[str, List[str]]:
        """Keep all explicit aliases available to the shared identity assessment."""
        if not isinstance(data, dict):
            return {}
        values = {}

        def add(kind, value):
            if isinstance(value, (list, tuple, set)):
                for item in (sorted(value, key=str) if isinstance(value, set) else value):
                    add(kind, item)
                return
            if not isinstance(value, (str, int)) or isinstance(value, bool):
                return
            normalized = cls._normalize_identifier(kind, value)
            if normalized and normalized not in values.setdefault(kind, []):
                values[kind].append(normalized)

        aliases = {'doi': ('doi', 'DOI'), 'isbn': ('isbn', 'ISBN'),
                   'arxiv': ('arxiv_id', 'arxiv', 'ArXiv'), 'pmid': ('pmid', 'PubMed', 'PMID', 'pubmed')}
        for kind, keys in aliases.items():
            for key in keys:
                add(kind, data.get(key))
        for field in ('externalIds', 'external_ids', 'ids'):
            external = data.get(field)
            if isinstance(external, dict):
                for kind, keys in aliases.items():
                    for key in keys:
                        add(kind, external.get(key))
        from refchecker.utils.doi_utils import extract_doi_from_url
        for field in ('url', 'cited_url'):
            url = data.get(field)
            if isinstance(url, str):
                add('doi', extract_doi_from_url(url.lower()))
        if not values.get('doi'):
            add('doi', extract_cited_doi(data))
        from refchecker.utils.chapter_components import normalize_citation_components

        if normalize_citation_components(data)['is_chapter']:
            # Chapter records carry the containing book's ISBN. Chapter work
            # identity is established by chapter identifiers and metadata.
            values.pop('isbn', None)
        from refchecker.utils.url_utils import extract_arxiv_id_from_url
        for field in ('url', 'cited_url', 'raw_text', 'venue', 'journal', 'doi', 'DOI'):
            add('arxiv', extract_arxiv_id_from_url(data.get(field)))
        import re
        eprint = data.get('eprint')
        if isinstance(eprint, str) and re.fullmatch(r'(?:\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v\d+)?', eprint, re.I):
            add('arxiv', eprint)
        return {kind: value for kind, value in values.items() if value}

    @classmethod
    def _candidate_identifiers(cls, data: Optional[Dict[str, Any]]) -> Dict[str, str]:
        """Expose the preferred identifier for provider routing and URLs."""
        return {kind: values[0] for kind, values in cls._candidate_identifier_values(data).items()}

    @staticmethod
    def _independent_source_group(source: str) -> str:
        source = str(source or '').lower()
        if source in {'semantic_scholar', 'local_s2'}:
            return 'semantic_scholar'
        if source in {'crossref', 'local_crossref'}:
            return 'crossref'
        if source in {'openalex', 'local_openalex'}:
            return 'openalex'
        if source in {'dblp', 'local_dblp'}:
            return 'dblp'
        return source

    @staticmethod
    def _names_another_venue(reference, data) -> bool:
        from refchecker.utils.candidate_identity import _candidate_journal_name
        from refchecker.utils.text_utils import are_venues_substantially_different

        cited = _candidate_journal_name(reference) or str(reference.get('booktitle') or '')
        actual = _candidate_journal_name(data)
        return bool(cited and actual) and are_venues_substantially_different(cited, actual)

    def _assess_candidate_identity(
        self,
        reference: Dict[str, Any],
        data: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Classify whether one database candidate describes the cited work."""
        if not isinstance(data, dict):
            return {'status': 'uncertain', 'reason': 'candidate has no structured metadata'}

        reference = self._as_cited_part(reference, data)
        in_cited_book = self._in_cited_book(reference, data)
        cited_ids = self._candidate_identifier_values(reference)
        candidate_ids = self._candidate_identifier_values(data)
        identifier_assessment = assess_identifier_consistency(cited_ids, candidate_ids)
        matching_ids = identifier_assessment['matching']
        conflicting_ids = identifier_assessment['conflicting']
        type_assessment = assess_document_type_compatibility(reference, data)

        cited_title = self._coerce_text(reference.get('title')).strip()
        actual_title = self._coerce_text(data.get('title') or data.get('display_name')).strip()
        title_similarity = None
        title_aligned = False
        if cited_title and actual_title:
            try:
                from refchecker.utils.text_utils import (
                    compare_titles_with_latex_cleaning,
                    titles_align_with_subtitle_tolerance,
                    titles_match_with_typo_tolerance,
                )
                from refchecker.utils.publication_fields import STRUCTURED_CITATION_BASIS

                title_similarity = float(compare_titles_with_latex_cleaning(cited_title, actual_title))
                # The locator search already checked the journal, volume,
                # locator, and first author before assigning this basis.
                title_aligned = titles_align_with_subtitle_tolerance(cited_title, actual_title) or (
                    data.get('_verification_basis') == STRUCTURED_CITATION_BASIS
                    and titles_match_with_typo_tolerance(cited_title, actual_title)
                )
            except Exception:
                title_similarity = 1.0 if cited_title.casefold() == actual_title.casefold() else 0.0

        cited_authors = self._candidate_author_names(reference)
        actual_authors = self._candidate_author_names(data)
        has_author_overlap = None
        if cited_authors and actual_authors:
            try:
                from refchecker.utils.text_utils import enhanced_name_match
                has_author_overlap = any(
                    enhanced_name_match(cited, actual)
                    for cited in cited_authors
                    for actual in actual_authors
                )
            except Exception:
                has_author_overlap = None

        cited_year = reference.get('year')
        actual_year = data.get('publication_year') or data.get('year')
        try:
            year_gap = abs(int(cited_year) - int(actual_year)) if cited_year and actual_year else None
        except (TypeError, ValueError):
            year_gap = None

        short_title = 0 < len(cited_title.split()) <= 3
        strong_identifier_match = bool(matching_ids)
        hard_identifier_conflict = any(kind in {'doi', 'arxiv', 'pmid'} for kind in conflicting_ids)
        weak_title = title_similarity is not None and title_similarity < 0.55 and not title_aligned

        status = 'same_work'
        reason = 'title and metadata are compatible'
        if strong_identifier_match and hard_identifier_conflict:
            status = 'same_work_identifier_conflict'
            reason = (f"matching {', '.join(matching_ids)} with conflicting "
                      f"{', '.join(identifier_assessment['authoritative_conflicts'])}")
        elif strong_identifier_match:
            reason = f"matching {', '.join(matching_ids)}"
        elif any(kind in {'doi', 'arxiv', 'pmid'}
                 for kind in identifier_assessment['cross_record_conflicts']):
            status = 'wrong_match'
            reason = f"conflicting authoritative {', '.join(conflicting_ids)} identifier"
        elif conflicting_ids and weak_title:
            status = 'wrong_match'
            reason = f"conflicting {', '.join(conflicting_ids)} and weak title agreement"
        elif self._supported_locator_recovery(reference, data):
            reason = 'confirmed journal coordinates and a strongly matching title'
        elif weak_title:
            status = 'wrong_match'
            reason = f"title similarity is only {title_similarity:.2f}"
        elif reference.get('_containing_books') and not in_cited_book and (
            short_title or has_author_overlap is not True
            # A record filed under the DOI of the book tells nothing about the DOI of the part.
            or any(book['doi'] in candidate_ids.get('doi', ()) for book in reference['_containing_books'])
        ):
            status = 'wrong_match'
            reason = 'not shown to be a part of the cited book'
        elif short_title and has_author_overlap is False and not in_cited_book:
            status = 'wrong_match'
            reason = 'generic title with no personal-author overlap'
        elif short_title and cited_authors and not actual_authors and not in_cited_book and self._names_another_venue(reference, data):
            status = 'wrong_match'
            reason = 'generic title without authors in another publication'
        elif year_gap is not None and year_gap >= 5 and has_author_overlap is False:
            status = 'wrong_match'
            reason = f'{year_gap}-year gap with no personal-author overlap'
        elif conflicting_ids:
            status = 'same_work_different_version'
            reason = f"compatible metadata but different {', '.join(conflicting_ids)}"
        elif not strong_identifier_match and title_similarity is None:
            status = 'uncertain'
            reason = 'insufficient title or identifier evidence'

        if hard_identifier_conflict and not strong_identifier_match and status != 'wrong_match':
            if (title_aligned and has_author_overlap is True) or self._supported_locator_recovery(reference, data):
                status = 'same_work_identifier_conflict'
                reason = 'matching work metadata with unresolved identifier aliases'
            else:
                status = 'uncertain'
                reason = 'identifier aliases require independent work-identity evidence'

        if type_assessment['status'] == 'incompatible':
            if (strong_identifier_match or in_cited_book) and status != 'wrong_match':
                status = 'same_work_type_conflict'
                reason += '; explicit publication types conflict'
            else:
                status = 'wrong_match'
                reason = (f"incompatible publication types: {type_assessment['cited']} "
                          f"and {type_assessment['actual']}")

        from refchecker.utils.candidate_identity import cites_web_page_of_organization
        # An article about a cited page can have its title. The status and the findings stay; nothing is offered to apply.
        other_work = (status == 'same_work' and has_author_overlap is False and not matching_ids
                      and not data.get('web_metadata') and cites_web_page_of_organization(reference))

        return {
            **({'possible_other_work': True} if other_work else {}),
            'status': status,
            'reason': reason,
            'title_similarity': round(title_similarity, 3) if title_similarity is not None else None,
            'matching_identifiers': matching_ids,
            'conflicting_identifiers': conflicting_ids,
            'author_overlap': has_author_overlap,
            'year_gap': year_gap,
            'identifier_assessment': identifier_assessment,
            'type_assessment': type_assessment,
        }

    @staticmethod
    def _as_cited_part(reference, data):
        """Leave out the cited DOI when verification found that it names the containing book."""
        if isinstance(data, dict) and '_containing_books' not in reference:
            for book in data.get('_containing_books') or ():
                reference = cited_part(reference, book)
        return reference

    @staticmethod
    def _in_cited_book(reference, data):
        """Whether identifiers prove that the candidate is a part of a book whose DOI was cited."""
        return isinstance(data, dict) and any(
            record_in_book(data, book) for book in reference.get('_containing_books') or ())

    def _admit_candidate(self, reference, data, findings, api_name=None):
        """Apply the shared identity gate to every provider and fallback result."""
        if isinstance(data, dict) and '_arxiv_verification_attempts' in data:
            data = {key: value for key, value in data.items() if key != '_arxiv_verification_attempts'}
        reference = self._as_cited_part(reference, data)
        data, findings = assess_contributors(reference, data, findings or [])
        identity = self._assess_candidate_identity(reference, data)
        direct_source = isinstance(data, dict) and bool(data.get('web_metadata') or data.get('github_metadata'))
        if direct_source and not (identity.get('identifier_assessment') or {}).get('authoritative_conflicts') and (
            identity.get('type_assessment') or {}
        ).get('status') != 'incompatible':
            identity = dict(identity, bibliographic_status=identity['status'], status='direct_source',
                            reason='the cited URL was assessed by its dedicated source checker')
        incompatible_metadata = (isinstance(data, dict) and not direct_source and not self._in_cited_book(reference, data)
                                 and self._is_wrong_paper_match(reference, data, findings, api_name or 'candidate'))
        if incompatible_metadata and identity['status'] != 'wrong_match':
            identity = dict(identity, status='wrong_match',
                            reason='the author, year and venue evidence identifies a different work')
        if isinstance(data, dict) and (identity['status'] == 'wrong_match' or incompatible_metadata):
            if api_name:
                self._emit_database_event(
                    database=api_name, label=self._format_api_name(api_name),
                    status='rejected_wrong_paper', reason=identity['reason'], identity=identity,
                    candidate=self._database_trace_summary(data),
                )
            return None, [], identity
        if isinstance(data, dict):
            data = dict(data, _candidate_identity_assessment=identity)
            findings = [finding for finding in findings if finding.get('metadata_classification')
                        not in {'identifier_conflict', 'publication_type_conflict'}]
            findings.extend(candidate_identity_findings(identity))
        return data, findings, identity

    def _database_evidence(
        self,
        source: str,
        result: Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]],
    ) -> Dict[str, Any]:
        data, findings, url = result
        return {
            'source': source,
            'label': (
                data.get('_matched_database') if isinstance(data, dict) else None
            ) or self._format_api_name(source),
            'data': data,
            'findings': list(findings or []),
            'url': url,
        }

    @staticmethod
    def _authors_support_citation(cited_authors: List[str], actual_authors: List[str]) -> bool:
        """Require every explicitly cited person to occur in the candidate.

        ``compare_authors`` intentionally accepts some shortened catalogue
        lists. That is useful for ordinary mismatch reporting, but too lenient
        for treating a source as affirmative consensus evidence.
        """
        if not cited_authors or not actual_authors:
            return False
        import re
        from refchecker.utils.text_utils import enhanced_name_match

        explicit = [
            name for name in cited_authors
            if not re.fullmatch(r'\s*(?:et\.?\s*al\.?|and others?)\s*', str(name), re.I)
        ]
        return bool(explicit) and all(
            any(enhanced_name_match(cited, actual) for actual in actual_authors)
            for cited in explicit
        )

    def _llm_adjudicate_evidence(
        self,
        reference: Dict[str, Any],
        evidence: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """Ask the configured LLM only about unresolved, same-work evidence."""
        provider = getattr(self, 'llm_provider', None)
        if provider is None:
            return None
        try:
            if hasattr(provider, 'is_available') and not provider.is_available():
                return None
            payload = {
                'citation': {
                    'title': reference.get('title'),
                    'authors': reference.get('authors'),
                    'year': reference.get('year'),
                    'doi': reference.get('doi'),
                    'isbn': reference.get('isbn'),
                },
                'same_work_candidates': [
                    {
                        'source': item['source'],
                        'title': (item['data'] or {}).get('title'),
                        'authors': self._candidate_author_names(item['data']),
                        'corporate_contributors': (item['data'] or {}).get('corporate_contributors') or [],
                        'year': (item['data'] or {}).get('publication_year') or (item['data'] or {}).get('year'),
                        'findings': item['findings'],
                        'identity': item['identity'],
                    }
                    for item in evidence
                ],
            }
            prompt = (
                'Resolve an academic catalogue metadata conflict. All candidates below have already '
                'passed deterministic same-work identity checks. Do not merge different works and do '
                'not override identifier conflicts. Decide whether the cited personal authors are '
                'supported, whether database authors should be used, or whether the evidence is unresolved. '
                'Corporate contributors must not replace personal authors unless explicitly identified as '
                'the primary corporate author. Return JSON only with keys decision, confidence, '
                'supporting_sources, explanation. decision must be accept_cited_authors, '
                'use_database_authors, metadata_conflict, or unresolved. '
                'confidence is a number from 0 to 1, not a word.\n\n'
                + json.dumps(payload, ensure_ascii=False, default=str)
            )
            response = provider._call_llm(prompt)
            text = str(response or '').strip()
            if text.startswith('```'):
                text = text.strip('`').removeprefix('json').strip()
            decision = json.loads(text)
            if decision.get('decision') not in {
                'accept_cited_authors', 'use_database_authors',
                'metadata_conflict', 'unresolved',
            }:
                raise ValueError('unknown decision')
            confidence = decision.get('confidence')
            if isinstance(confidence, str) and not re.fullmatch(r'\s*\d?\.?\d+\s*', confidence):
                raise ValueError('unusable confidence')
            if isinstance(confidence, bool) or not 0.0 <= float(confidence) <= 1.0:  # Also not NaN.
                raise ValueError('unusable confidence')
            decision['confidence'] = float(confidence)
            return decision
        except Exception as exc:
            # The text of the error can contain the answer, and so the content of a private document.
            logger.warning('LLM metadata adjudication failed: %s', type(exc).__name__)
            return None

    def _reconcile_year_evidence(
        self,
        reference: Dict[str, Any],
        accepted: List[Dict[str, Any]],
        selected_data: Dict[str, Any],
        findings: List[Dict[str, Any]],
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        """Rebuild the year verdict from every accepted same-work record."""
        if selected_data.get('_book_edition_assessment'):
            return selected_data, findings
        import re

        def year_value(value: Any) -> Optional[int]:
            if isinstance(value, bool) or value is None:
                return None
            match = re.search(r'\b(1\d{3}|2\d{3})\b', str(value))
            return int(match.group(1)) if match else None

        cited_year = year_value(reference.get('year'))
        if not cited_year:
            return selected_data, findings

        evidence: List[Dict[str, Any]] = []
        independent_groups = set()
        for item in accepted:
            candidate = item.get('data') or {}
            actual_year = year_value(
                candidate.get('publication_year') or candidate.get('year')
                or candidate.get('publicationDate') or candidate.get('publication_date')
            )
            if actual_year:
                evidence.append({'source': item['label'], 'year': actual_year})
                independent_groups.add(self._independent_source_group(item['source']))
        evidence = list({(item['source'], item['year']): item for item in evidence}.values())
        if not evidence:
            return selected_data, findings

        def is_year_finding(item: Dict[str, Any]) -> bool:
            return self._finding_kind(item) in {'year', 'publication_year', 'publication_year_discrepancy'}

        previous_year_findings = [item for item in findings if is_year_finding(item)]
        reconciled = [item for item in findings if not is_year_finding(item)]
        years = {item['year'] for item in evidence}
        classification = None

        if cited_year in years:
            if len(years) > 1:
                classification = 'metadata_discrepancy'
                reconciled.append({
                    'info_type': 'publication_year_discrepancy',
                    'info_details': 'Publication dates differ across databases',
                    'cited_value': str(cited_year),
                    'source_years': evidence,
                    'metadata_classification': classification,
                })
            else:
                classification = 'verified'
        elif len(independent_groups) >= 2 and len(years) == 1:
            classification = 'likely_citation_error'
            actual_year = next(iter(years))
            reconciled.append({
                'warning_type': 'year',
                'warning_details': 'Likely citation error',
                'cited_value': str(cited_year),
                'actual_value': str(actual_year),
                'ref_year_correct': str(actual_year),
                'source_years': evidence,
                'metadata_classification': classification,
            })
        else:
            # One disagreeing source, or mutually inconsistent actual years,
            # cannot establish a replacement year. Preserve the selected
            # checker's conservative finding if it supplied one.
            return selected_data, reconciled + previous_year_findings

        selected_data['_publication_year_sources'] = evidence
        selected_data['_publication_year_assessment'] = {
            'classification': classification,
            'cited_year': cited_year,
            'sources': evidence,
        }
        return selected_data, reconciled

    # The registries that can settle an early exit, in the order they are
    # preferred. Catalogues and subject indexes never decide one: whether their
    # answer has arrived yet depends on timing.
    PRIMARY_SOURCES = ('crossref', 'openalex', 'semantic_scholar')
    _ARTICLE_SOURCE_ORDER = (
        'crossref', 'openalex', 'semantic_scholar', 'dnb', 'tib', 'open_library',
        'econbiz', 'dblp', 'acl_anthology', 'openreview',
    )
    _BOOK_SOURCE_ORDER = (
        'dnb', 'tib', 'open_library', 'crossref', 'openalex', 'semantic_scholar',
        'econbiz', 'dblp', 'acl_anthology', 'openreview',
    )

    @classmethod
    def _source_priority(cls, reference: Dict[str, Any]) -> Dict[str, int]:
        """Fixed tie-break order between equally good records.

        Registries of record come first for articles and library catalogues for
        books, so the selected record never depends on which provider happened
        to answer first.
        """
        try:
            from refchecker.utils.book_editions import is_book_citation
            from refchecker.utils.candidate_identity import cited_as_whole_book
            # A reference read from a PDF carries no type; its publisher then
            # stands where a journal would ("Prentice Hall, 2001").
            book = bool(is_book_citation(reference) or cited_as_whole_book(reference))
        except Exception:
            book = False
        order = cls._BOOK_SOURCE_ORDER if book else cls._ARTICLE_SOURCE_ORDER
        return {name: position for position, name in enumerate(order)}

    # Catalogues that are awaited too when a book is cited: a book's record of
    # reference is its catalogue entry, while the registries often only hold a
    # review or a chapter under the same title.
    _BOOK_SETTLE_SOURCES = ('dnb', 'tib', 'open_library')

    _NICHE_PROVIDERS = ('acl_anthology', 'econbiz', 'dblp')
    _NICHE_RELEVANCE = {
        'dblp': re.compile(
            r'\b(?:ieee|acm|arxiv|lncs|comput\w*|neural|machine\s+learning|deep\s+learning|software|'
            r'algorithm\w*|informat\w*|proceedings|proc\.|conference|symposium|workshop)\b', re.I),
        'acl_anthology': re.compile(
            r'\b(?:acl|emnlp|naacl|eacl|coling|linguist\w*|natural\s+language|nlp|translation|corpus|corpora)\b', re.I),
        'econbiz': re.compile(
            r'\b(?:econom\w*|financ\w*|business|market\w*|management|bank\w*|trade|monetar\w*|accounting)\b', re.I),
    }
    DOI_HINT_WAIT_SECONDS = 8.0

    @classmethod
    def _niche_provider_relevant(cls, name: str, reference: Dict[str, Any]) -> bool:
        """Whether a subject database is worth asking in the first round."""
        pattern = cls._NICHE_RELEVANCE.get(name)
        if pattern is None:
            return True
        text = ' '.join(str(reference.get(field) or '') for field in (
            'title', 'journal', 'venue', 'booktitle', 'publisher', 'url', 'cited_url'))
        return bool(pattern.search(text))

    def _try_crossref_with_doi_hint(self, api_instance, reference, hint):
        """Ask Crossref by DOI when another registry has identified the work.

        Waits briefly for Semantic Scholar or OpenAlex. A DOI from a decisive
        title-and-author match replaces Crossref's two searches with one direct
        lookup; when there is no such DOI, or the lookup does not confirm the
        work, Crossref searches as before.
        """
        hint['event'].wait(timeout=self.DOI_HINT_WAIT_SECONDS)
        doi = hint.get('doi')
        if doi:
            result = self._try_api('crossref', api_instance, dict(reference, doi=doi))
            if result[3]:
                logger.info(
                    "[DATABASE_TRACE] stage=crossref_doi_followup title=%r doi=%r status=confirmed",
                    reference.get('title'), doi,
                )
                data = dict(result[0], _doi_followup=True) if isinstance(result[0], dict) else result[0]
                return (data, *result[1:])
            logger.info(
                "[DATABASE_TRACE] stage=crossref_doi_followup title=%r doi=%r status=not_confirmed",
                reference.get('title'), doi,
            )
        return self._try_api('crossref', api_instance, reference)

    # OpenAlex usually answers within a second; Semantic Scholar's own request
    # waits in its queue for about that long anyway.
    S2_DOI_HINT_WAIT_SECONDS = 4.0

    def _try_semantic_scholar_guided(self, api_instance, reference, hint, settled):
        """Ask Semantic Scholar with what the other registries already know.

        Its limit is one request at a time, a second apart, so requests that
        cannot change the result are not sent:

        * when OpenAlex has identified the work, one lookup by DOI replaces the
          search cascade (title match, relevance, author and raw-text search);
        * once two other databases agree on the work (``settled``), the
          follow-up searches after the title match are skipped.
        """
        state = getattr(api_instance, '_thread_state', None)
        if state is not None:
            state.settled_elsewhere = settled.is_set
        try:
            if hint is not None:
                hint['event'].wait(timeout=self.S2_DOI_HINT_WAIT_SECONDS)
                doi = hint.get('doi')
                if doi:
                    result = self._try_api('semantic_scholar', api_instance, dict(reference, doi=doi))
                    logger.info(
                        "[DATABASE_TRACE] stage=semantic_scholar_doi_followup title=%r doi=%r status=%s",
                        reference.get('title'), doi, 'confirmed' if result[3] else 'not_confirmed',
                    )
                    if result[3]:
                        data = dict(result[0], _doi_followup=True) if isinstance(result[0], dict) else result[0]
                        return (data, *result[1:])
            return self._try_api('semantic_scholar', api_instance, reference)
        finally:
            if state is not None:
                state.settled_elsewhere = None

    def _settle_primary_evidence(self, reference, futures):
        """Choose the record for an early exit independently of arrival order.

        An early exit used to return whichever answers had arrived, so two runs
        over the same paper could select different databases and report
        different findings. The deciding sources are fast, so their running
        requests are awaited; their successful answers are then reconciled in a
        fixed order. Returns None when none of them matched, which leaves the
        caller to wait for the remaining providers as usual.
        """
        priority = self._source_priority(reference)
        deciding = set(self.PRIMARY_SOURCES)
        if priority.get('dnb', 99) < priority.get('crossref', 99):
            deciding.update(self._BOOK_SETTLE_SOURCES)
        evidence = {}
        for future, name in list(futures.items()):
            if name not in deciding:
                continue
            verified_data, errors, url, success, _failure_type, _failure_detail = future.result()
            if success:
                evidence[name] = self._database_evidence(name, (verified_data, errors, url))
        ordered = [evidence[name] for name in sorted(evidence, key=lambda name: priority.get(name, 50))]
        if not ordered:
            return None
        reconciled = self._reconcile_database_evidence(reference, ordered)
        if reconciled is None or reconciled[0] is None:
            return None
        data, findings, url = reconciled
        # One registry confirming the cited authors against one that lists them
        # differently is noted, not warned about: the selected record supports
        # the citation, and a warning here would depend on which registries
        # happened to answer.
        selected_has_author_issue = any(
            self._finding_kind(finding).startswith('author') for finding in findings
        )
        if not selected_has_author_issue:
            findings = [
                {
                    'info_type': 'metadata_conflict',
                    'info_details': finding.get('warning_details'),
                    'metadata_classification': 'catalogue_author_conflict_noted',
                }
                if finding.get('metadata_classification') == 'catalogue_author_conflict_unresolved'
                else finding
                for finding in findings
            ]
        return data, findings, url

    def _reconcile_database_evidence(
        self,
        reference: Dict[str, Any],
        evidence: List[Dict[str, Any]],
    ) -> Optional[Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]]:
        """Identity-gate database matches, then reconcile their author evidence."""
        if not evidence:
            return None

        accepted: List[Dict[str, Any]] = []
        excluded: List[Dict[str, Any]] = []
        for item in evidence:
            item = dict(item)
            item['data'], item['findings'], item['identity'] = self._admit_candidate(
                reference, item.get('data'), item.get('findings'),
            )
            if item['identity']['status'] == 'wrong_match':
                excluded.append(item)
                self._emit_database_event(
                    database=item['source'], label=item['label'],
                    status='excluded_wrong_match',
                    reason=item['identity']['reason'], identity=item['identity'],
                    candidate=self._database_trace_summary(item.get('data'), item.get('url')),
                )
            else:
                accepted.append(item)

        if not accepted:
            reasons = '; '.join(
                f"{item['label']}: {item['identity']['reason']}" for item in excluded
            )
            return None, [{
                'error_type': 'unverified',
                'error_details': f'All database candidates were excluded as likely wrong matches: {reasons}',
                'metadata_classification': 'all_candidates_wrong_match',
            }], None

        cited_authors = self._candidate_author_names(reference)
        confirming: List[Dict[str, Any]] = []
        conflicting: List[Dict[str, Any]] = []
        if cited_authors:
            for item in accepted:
                actual_authors = self._candidate_author_names(item.get('data'))
                if not actual_authors:
                    continue
                matches = self._authors_support_citation(cited_authors, actual_authors)
                (confirming if matches else conflicting).append(item)

        source_priority = self._source_priority(reference)

        def rank(item: Dict[str, Any]) -> Tuple[Any, ...]:
            findings = item.get('findings') or []
            author_issues = sum(1 for finding in findings if self._finding_kind(finding).startswith('author'))
            hard_issues = sum(1 for finding in findings if finding.get('error_type'))
            warning_issues = sum(1 for finding in findings if finding.get('warning_type'))
            data = item.get('data') or {}
            missing = sum(not data.get(field) for field in ('title', 'authors', 'year'))
            identity_rank = {
                'same_work': 0, 'same_work_different_version': 1, 'uncertain': 2,
                'same_work_identifier_conflict': 3, 'same_work_type_conflict': 3,
            }.get(item['identity']['status'], 3)
            return (
                identity_rank, author_issues, self._book_edition_rank(data), hard_issues, warning_issues, missing,
                source_priority.get(item['source'], 50),
            )

        confirming_groups = {
            self._independent_source_group(item['source']) for item in confirming
        }
        decisive_consensus = len(confirming_groups) >= 2
        llm_decision = None
        if confirming and conflicting and not decisive_consensus:
            llm_decision = self._llm_adjudicate_evidence(reference, accepted)
            decisive_consensus = bool(
                llm_decision
                and llm_decision.get('decision') == 'accept_cited_authors'
                and llm_decision.get('confidence', 0.0) >= 0.8
            )

        # Aggregate indexes may attach a preprint year to the publication DOI.
        # Search-all still collects their evidence, but a complete Crossref
        # publication record controls the selected version and its year verdict.
        publication = next((
            item for item in accepted
            if self._is_exact_crossref_publication(reference, item)
        ), None)
        selection_pool = confirming if (confirming and decisive_consensus) else accepted
        selected = publication or min(selection_pool, key=rank)
        data = dict(selected.get('data') or {})
        findings = list(selected.get('findings') or [])

        if decisive_consensus:
            findings = [
                finding for finding in findings
                if not self._finding_kind(finding).startswith('author')
            ]
            for item in confirming:
                self._emit_database_event(
                    database=item['source'], label=item['label'],
                    status='confirmed_same_work', identity=item['identity'],
                    candidate=self._database_trace_summary(item.get('data'), item.get('url')),
                )

        if publication is None:
            data, findings = self._reconcile_year_evidence(
                reference, accepted, data, findings,
            )

        conflict_labels = list(dict.fromkeys(item['label'] for item in conflicting))
        support_labels = list(dict.fromkeys(item['label'] for item in confirming))
        if conflicting and confirming:
            conflict_descriptions = []
            for item in conflicting:
                candidate_summary = self._database_trace_summary(
                    item.get('data'), item.get('url')
                )
                corporations = candidate_summary.get('corporate_contributors') or []
                suffix = (
                    f" (corporate contributor: {', '.join(corporations)})"
                    if corporations else ''
                )
                conflict_descriptions.append(f"{item['label']}{suffix}")
                reason = 'The database author list does not contain every cited personal author.'
                if corporations:
                    reason += ' Its corporate contributor is kept separate from personal authors.'
                self._emit_database_event(
                    database=item['source'], label=item['label'],
                    status='metadata_conflict', reason=reason,
                    identity=item['identity'], candidate=candidate_summary,
                )
            details = (
                f"Author metadata conflict: {', '.join(support_labels)} confirm the cited personal "
                f"authors; {', '.join(dict.fromkeys(conflict_descriptions))} provide different or "
                "incomplete contributor metadata."
            )
            if decisive_consensus:
                findings.append({
                    'info_type': 'metadata_conflict',
                    'info_details': details,
                    'metadata_classification': 'catalogue_author_conflict_resolved',
                })
            else:
                findings.append({
                    'warning_type': 'metadata_conflict',
                    'warning_details': details,
                    'metadata_classification': 'catalogue_author_conflict_unresolved',
                })

        trace = {
            'decision': (
                'accept_cited_authors' if decisive_consensus
                else llm_decision.get('decision') if llm_decision
                else 'best_supported_candidate'
            ),
            'confidence': (
                llm_decision.get('confidence') if llm_decision
                else 0.95 if decisive_consensus else 0.6
            ),
            'selected_source': selected['label'],
            'supporting_sources': support_labels,
            'conflicting_sources': conflict_labels,
            'excluded_sources': [
                {'source': item['label'], 'reason': item['identity']['reason']}
                for item in excluded
            ],
            'llm_used': bool(llm_decision),
            'llm_explanation': llm_decision.get('explanation') if llm_decision else None,
        }
        data['_evidence_reconciliation'] = trace
        if support_labels:
            data['_verified_by'] = support_labels
        logger.info('[DATABASE_TRACE] stage=evidence_reconciled decision=%r', trace)
        return data, findings, selected.get('url')

    def _format_failure_detail(self, api_name: str, failure_type: str,
                               detail: Optional[str] = None) -> str:
        """Create a short, specific checker failure description."""
        api_label = self._format_api_name(api_name)
        cleaned_detail = ' '.join(str(detail).split()) if detail else ''
        if cleaned_detail:
            if cleaned_detail.lower().startswith(api_label.lower()):
                return cleaned_detail
            return f'{api_label}: {cleaned_detail}'

        fallback_details = {
            'timeout': f'{api_label}: request timed out',
            'throttled': f'{api_label}: rate limited or temporarily unavailable',
            'server_error': f'{api_label}: server error',
            'other': f'{api_label}: unexpected checker error',
        }
        return fallback_details.get(failure_type, f'{api_label}: verification failed')

    @staticmethod
    def _locator_title_conflict_finding(reference, search_finding):
        """Name the work that actually sits at the cited journal coordinates.

        When the cited journal, volume and first page are confirmed by exactly
        one deposited record whose title is a different one, the citation does
        not exist as printed. That is reported as a title error carrying the
        deposited title, instead of leaving only "could not verify".
        """
        if search_finding.get('verification_reason') != 'locator_collision':
            return None
        recovery = search_finding.get('locator_recovery') or {}
        confirmed = [
            candidate for candidate in recovery.get('candidates') or []
            if candidate.get('coordinate_status') == 'match' and candidate.get('title')
        ]
        if len(confirmed) != 1:
            return None
        candidate = confirmed[0]
        cited_title = str(reference.get('title') or '').strip()
        if not cited_title or candidate.get('strong_title'):
            return None
        finding = {
            'error_type': 'title',
            'error_details': (
                'The cited journal, volume and page belong to a different title.\n'
                f"cited:  {cited_title}\n"
                f"actual: {candidate['title']}"
            ),
            'cited_value': cited_title,
            'actual_value': candidate['title'],
            'ref_title_correct': candidate['title'],
            'verification_reason': 'locator_title_conflict',
            'metadata_classification': 'locator_title_conflict',
            'correction_supported': False,
        }
        if candidate.get('doi'):
            finding['ref_doi_correct'] = candidate['doi']
        return finding

    @staticmethod
    def _supported_locator_recovery(reference, data):
        """Recheck the independent evidence behind a relaxed coordinate match."""
        if not isinstance(data, dict) or (data.get('_locator_recovery') or {}).get('status') != 'supported_recovery':
            return False
        from refchecker.checkers.crossref import CrossRefReferenceChecker
        from refchecker.utils.text_utils import compare_titles_with_latex_cleaning

        title = reference.get('title') or ''
        locator = journal_citation_locator(reference)
        return bool(
            locator and len(title.split()) >= 3 and sum(character.isalnum() for character in title) >= 15
            and CrossRefReferenceChecker._compare_journal_locator(locator, data) is True
            and compare_titles_with_latex_cleaning(title, data.get('title') or '') >= 0.9
        )

    @staticmethod
    def _url_failure_message(subreason: str, web_url: str, access_failure_type=None) -> str:
        """Describe why a cited URL did not confirm the reference.

        The distinction matters: a page we were blocked from reading tells us
        nothing about its contents, so reporting it as a mismatch states a
        conclusion that was never actually checked.
        """
        subreason = subreason or ''
        if access_failure_type:
            return f'{subreason} Cited URL: {web_url}'
        if 'non-existent' in subreason:
            return f'Non-existent web page: {web_url}'
        if 'could not be accessed' in subreason:
            return f'Cited URL could not be accessed to confirm the reference: {web_url}'
        if 'Could not process the cited web page' in subreason:
            return f'Could not process the cited web page: {web_url}'
        if 'URL references paper' in subreason:
            return f'Paper not verified but URL references paper: {web_url}'
        return f'Cited URL does not reference this paper: {web_url}'

    def _build_unverified_error_details(self, attempted_apis: List[str],
                                        failed_apis: List[Dict[str, Any]]) -> str:
        """Summarize which checkers returned no match versus which failed."""
        failed_api_names = {failed_api['name'] for failed_api in failed_apis}
        negative_attempts = [
            self._format_api_name(api_name)
            for api_name in attempted_apis
            if api_name not in failed_api_names
        ]
        failure_details = [
            failed_api.get('failure_detail') or self._format_failure_detail(
                failed_api['name'],
                failed_api.get('failure_type', 'other'),
            )
            for failed_api in failed_apis
        ]

        if negative_attempts and failure_details:
            return (
                f"Paper not found by any checker; no match in {', '.join(negative_attempts)}; "
                f"checker failures: {'; '.join(failure_details)}"
            )
        if negative_attempts:
            return f"Paper not found by any checker; no match in {', '.join(negative_attempts)}"
        if failure_details:
            if all(api.get('failure_type') == 'provider_paused' for api in failed_apis):
                return f"Database searches were skipped: {'; '.join(failure_details)}"
            return f"All available checkers failed: {'; '.join(failure_details)}"
        return 'Paper not found by any checker'
    
    def _try_api(self, api_name: str, api_instance: Any, reference: Dict[str, Any], is_retry: bool = False) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str], bool, str, str]:
        """Ask one database; within one verification an answer is asked for once."""
        if not api_instance:
            return None, [], None, False, 'none', ''
        answers = self._answers_of_call(reference)
        if answers is None:
            result = self._try_api_live(api_name, api_instance, reference, is_retry)
            self._record_attempt(api_name, reference, result, is_retry)
            return result
        # One verification can run twice (see verify_reference). The second run
        # reuses the first run's answers; a retry after a failure asks again.
        key = (api_name, self._request_key(reference))
        if not is_retry and key in answers:
            return self._own_copy(answers[key])
        public = {name: value for name, value in reference.items()
                  if name not in (self._CALL_KEY, self._WITHOUT_S2_KEY)}
        result = self._try_api_live(api_name, api_instance, public, is_retry)
        self._record_attempt(api_name, public, result, is_retry)
        answers[key] = self._own_copy(result)
        return result

    @staticmethod
    def _record_attempt(api_name: str, reference: Dict[str, Any], result: Tuple, is_retry: bool) -> None:
        """Debug evidence: one database attempt with its full outcome."""
        try:
            from refchecker.utils import run_context
            verified_data, errors, url, success, failure_type, failure_detail = result
            run_context.record(
                'databases', 'attempt', database=api_name, retry=is_retry,
                cited={field: reference.get(field) for field in
                       ('title', 'authors', 'year', 'doi', 'venue', 'journal', 'url')
                       if reference.get(field) not in (None, '', [])},
                success=success, failure_type=failure_type, failure_detail=failure_detail,
                url=url, candidate=verified_data, findings=errors,
            )
        except Exception:
            pass

    @staticmethod
    def _own_copy(answer):
        """A copy the caller may change; the answer itself when it cannot be copied."""
        import copy
        try:
            return copy.deepcopy(answer)
        except Exception:
            return answer

    _REQUEST_KEY_FIELDS = ('title', 'authors', 'year', 'journal', 'venue', 'booktitle', 'publisher', 'volume',
                           'issue', 'pages', 'doi', 'DOI', 'url', 'cited_url', 'arxiv_id', 'isbn', 'edition')

    @classmethod
    def _request_key(cls, reference: Dict[str, Any]) -> str:
        """Identity of what a database is asked for: the cited fields it can use."""
        asked = {field: reference.get(field) for field in cls._REQUEST_KEY_FIELDS
                 if reference.get(field) not in (None, '', [])}
        return json.dumps(asked, sort_keys=True, ensure_ascii=False, default=str)

    def _try_api_live(self, api_name: str, api_instance: Any, reference: Dict[str, Any], is_retry: bool = False) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str], bool, str, str]:
        """
        Try to verify reference with a specific API and track performance.
        
        Uses per-API semaphores so different APIs don't block each other.
        A 429 backoff on Semantic Scholar won't prevent ArXiv or DB lookups.
        
        Returns:
            Tuple of (verified_data, errors, url, success, failure_type, failure_detail)
            failure_type includes 'not_found', 'api_failure', 'throttled' and 'timeout'.
        """
        if not api_instance:
            return None, [], None, False, 'none', ''
        self._raise_if_cancelled()
        
        # Acquire per-API semaphore (limits concurrent calls to this specific API)
        sem = self._api_semaphores.get(api_name)
        sem_wait_start = time.time()
        if sem is not None:
            if getattr(self, 'cancel_event', None) is None:
                sem.acquire()
            else:
                while not sem.acquire(timeout=0.1):
                    self._raise_if_cancelled()
        sem_wait = time.time() - sem_wait_start
        
        start_time = time.time()
        failure_type = 'none'
        logger.info(
            "[DATABASE_TRACE] stage=request database=%s label=%r retry=%s "
            "semaphore_wait_ms=%d title=%r authors=%r year=%r doi=%r",
            api_name,
            getattr(api_instance, 'database_label', None) or self._format_api_name(api_name),
            is_retry,
            round(sem_wait * 1000),
            reference.get('title'),
            reference.get('authors'),
            reference.get('year'),
            reference.get('doi') or reference.get('DOI'),
        )
        self._emit_database_event(
            database=api_name,
            label=getattr(api_instance, 'database_label', None) or self._format_api_name(api_name),
            status='searching',
            attempt=2 if is_retry else 1,
        )
        
        try:
            self._raise_if_cancelled()
            if api_name == 'arxiv_citation':
                arxiv_id = self._candidate_identifiers(reference).get('arxiv')
                attempts = reference.get('_arxiv_verification_attempts')
                if arxiv_id and isinstance(attempts, list) and arxiv_id not in attempts:
                    attempts.append(arxiv_id)
            # A cancelled check also ends a wait for a provider's rate limit.
            cancellable = getattr(self, 'cancel_event', None) is not None
            with provider_http.request_scope(check_cancelled=self._raise_if_cancelled if cancellable else None):
                verified_data, errors, url = api_instance.verify_reference(reference)
            self._raise_if_cancelled()
            # A DOI that another database suggested (see _try_crossref_with_doi_hint) was not cited.
            cited_doi = reference.get('_cited_doi')
            book = cited_doi and cited_doi == extract_cited_doi(reference) and containing_book(reference, verified_data)
            if book:
                self._emit_database_event(
                    database=api_name, label=self._format_api_name(api_name),
                    status='rejected_wrong_paper', reason='the cited DOI names the containing book',
                    duration_ms=round((time.time() - start_time) * 1000),
                    candidate=self._database_trace_summary(verified_data, url),
                )
                raise self._ContainingBookCited(book)
            if api_name == 'arxiv_citation' and isinstance(verified_data, dict):
                from refchecker.utils.url_utils import extract_arxiv_id_from_url
                returned_id = extract_arxiv_id_from_url(url)
                if returned_id:
                    external = dict(verified_data.get('externalIds') or {})
                    external.setdefault('ArXiv', returned_id)
                    verified_data = dict(verified_data, externalIds=external)
            duration = time.time() - start_time

            locator_findings = [finding for finding in errors or [] if
                                str(finding.get('verification_reason') or '').startswith('locator_')]
            if verified_data is None and locator_findings:
                self._update_api_stats(api_name, False, duration)
                finding = locator_findings[0]
                reason = finding['verification_reason']
                detail = finding.get('error_details') or 'Journal coordinates need review.'
                self._emit_database_event(
                    database=api_name, label=self._format_api_name(api_name),
                    status=reason, reason=detail,
                    duration_ms=round(duration * 1000),
                )
                return None, locator_findings, None, False, reason, detail
            
            # Separate unavailable providers from bibliographic findings.
            api_failure_errors = [err for err in errors if err.get('error_type') == 'api_failure']
            if api_failure_errors:
                failure = api_failure_errors[0]
                status_code = failure.get('http_status')
                skipped = failure.get('provider_skipped', False)
                if not skipped:
                    self._update_api_stats(api_name, False, duration)
                failure_type = 'provider_paused' if skipped else 'throttled' if status_code == 429 else 'api_failure'
                if failure_type == 'throttled':
                    self.api_stats[api_name]['throttled'] += 1
                api_failure_detail = failure.get('error_details', 'temporary API failure')
                if status_code is not None:
                    api_failure_detail = f'{api_failure_detail} (HTTP {status_code})'
                logger.info(
                    "[DATABASE_TRACE] stage=result database=%s status=api_failure "
                    "duration_ms=%d detail=%r",
                    api_name, round(duration * 1000), api_failure_detail,
                )
                logger.debug(f"Enhanced Hybrid: {api_name} API failed in {duration:.2f}s: {api_failure_detail}")
                self._emit_database_event(
                    database=api_name, label=self._format_api_name(api_name),
                    status='not_searched' if skipped else 'rate_limited' if failure_type == 'throttled' else 'failed',
                    attempt=2 if is_retry else 1,
                    duration_ms=round(duration * 1000),
                    reason=api_failure_detail,
                )
                return None, [], None, False, failure_type, self._format_failure_detail(
                    api_name,
                    failure_type,
                    api_failure_detail,
                )
            
            # Consider it successful if we found data or verification errors (i.e., we could verify something)
            success = verified_data is not None or len(errors) > 0
            self._update_api_stats(api_name, success, duration)

            if success:
                # v0.7.63 (Allen 2021 vs Zhang 2010): wrong-paper rejection.
                # When a checker title-matched to a paper with a HUGE year gap
                # AND zero author-surname overlap, it's almost certainly the
                # WRONG paper (Semantic Scholar's /paper/search/match returns
                # the most-cited paper sharing the title, regardless of year
                # or author). Reject the candidate so the next API in the
                # priority list (or the local DB) gets a chance. Skip this
                # for DOI/ArXiv-anchored matches — those identifiers are
                # authoritative and any year/author mismatch is a real
                # error we want to surface, not a wrong-paper drift.
                # Apply the reconciliation identity gate before any early
                # return or incomplete-result fallback can accept this candidate.
                # Normal scans and search-all must reject the same wrong works.
                original_candidate = verified_data
                verified_data, errors, identity = self._admit_candidate(
                    reference, verified_data, errors,
                )
                if original_candidate is not None and verified_data is None:
                    from refchecker.utils import run_context
                    run_context.record(
                        'databases', 'rejected_candidate', database=api_name,
                        cited_title=reference.get('title'), reason=identity.get('reason'),
                        identity=identity, candidate=original_candidate, findings=errors, url=url,
                    )
                    logger.info(
                        "[DATABASE_TRACE] stage=result database=%s status=rejected_wrong_paper "
                        "duration_ms=%d candidate=%r errors=%r",
                        api_name,
                        round(duration * 1000),
                        self._database_trace_summary(original_candidate, url),
                        errors,
                    )
                    logger.debug(
                        f"Enhanced Hybrid: {api_name} returned wrong-paper match "
                        f"({identity.get('reason')}) — rejecting and falling through to next API"
                    )
                    self._emit_database_event(
                        database=api_name, label=self._format_api_name(api_name),
                        status='rejected_wrong_paper', attempt=2 if is_retry else 1,
                        duration_ms=round(duration * 1000),
                        reason=identity.get('reason') or 'year and author metadata identify a different work',
                        identity=identity,
                        candidate=self._database_trace_summary(original_candidate, url),
                    )
                    return None, [], None, False, 'not_found', ''
                if isinstance(verified_data, dict):
                    verified_data, errors = assess_book_edition(reference, verified_data, errors)
                verified_data = self._annotate_match_source(verified_data, api_name, api_instance)
                verification_basis = (
                    verified_data.get('_verification_basis')
                    if isinstance(verified_data, dict)
                    else None
                )
                result_status = (
                    'verified_fulltext_evidence'
                    if verification_basis == 'econbiz_fulltext_evidence'
                    else 'matched'
                )
                logger.info(
                    "[DATABASE_TRACE] stage=result database=%s status=%s duration_ms=%d "
                    "candidate=%r error_count=%d url=%r",
                    api_name,
                    result_status,
                    round(duration * 1000),
                    self._database_trace_summary(verified_data, url),
                    len(errors or []),
                    url,
                )
                retry_info = " (retry)" if is_retry else ""
                logger.debug(f"Enhanced Hybrid: {api_name} successful in {duration:.2f}s{retry_info}, URL: {url}")
                self._emit_database_event(
                    database=api_name, label=self._format_api_name(api_name),
                    status=result_status, attempt=2 if is_retry else 1,
                    duration_ms=round(duration * 1000),
                    candidate=self._database_trace_summary(verified_data, url),
                )
                return verified_data, errors, url, True, 'none', ''
            else:
                logger.info(
                    "[DATABASE_TRACE] stage=result database=%s status=not_found duration_ms=%d",
                    api_name, round(duration * 1000),
                )
                logger.debug(f"Enhanced Hybrid: {api_name} found no results in {duration:.2f}s")
                self._emit_database_event(
                    database=api_name, label=self._format_api_name(api_name),
                    status='no_match', attempt=2 if is_retry else 1,
                    duration_ms=round(duration * 1000),
                )
                return None, [], None, False, 'not_found', ''
        except VerificationCancelled:
            self._emit_database_event(
                database=api_name, label=self._format_api_name(api_name),
                status='cancelled', attempt=2 if is_retry else 1,
                duration_ms=round((time.time() - start_time) * 1000),
            )
            raise
        except requests.exceptions.Timeout as e:
            duration = time.time() - start_time
            self._update_api_stats(api_name, False, duration)
            failure_type = 'deadline' if isinstance(e, provider_http.DeadlineReached) else 'timeout'
            logger.info(
                "[DATABASE_TRACE] stage=result database=%s status=timeout duration_ms=%d detail=%r",
                api_name, round(duration * 1000), str(e),
            )
            logger.debug(f"Enhanced Hybrid: {api_name} timed out in {duration:.2f}s: {e}")
            self._emit_database_event(
                database=api_name, label=self._format_api_name(api_name),
                status='timed_out', attempt=2 if is_retry else 1,
                duration_ms=round(duration * 1000),
            )
            return None, [], None, False, failure_type, self._format_failure_detail(
                api_name,
                failure_type,
                str(e) or None,
            )
            
        except requests.exceptions.RequestException as e:
            duration = time.time() - start_time
            self._update_api_stats(api_name, False, duration)
            
            # Check if it's a rate limiting or server error that should be retried
            error_str = str(e).lower()
            status_code = e.response.status_code if e.response is not None else None
            
            if status_code == 429 or (status_code is None and ("429" in error_str or "rate limit" in error_str)):
                failure_type = 'throttled'
                self.api_stats[api_name]['throttled'] += 1
                logger.debug(f"Enhanced Hybrid: {api_name} rate limited in {duration:.2f}s: {e}")
            elif (status_code is not None and status_code >= 500) or (
                status_code is None and any(marker in error_str for marker in (
                    '500', '502', '503', 'server error', 'service unavailable',
                ))
            ):
                failure_type = 'server_error'
                logger.debug(f"Enhanced Hybrid: {api_name} server error in {duration:.2f}s: {e}")
            else:
                failure_type = 'other'
                logger.debug(f"Enhanced Hybrid: {api_name} failed in {duration:.2f}s: {e}")

            logger.info(
                "[DATABASE_TRACE] stage=result database=%s status=%s duration_ms=%d "
                "http_status=%r detail=%r",
                api_name, failure_type, round(duration * 1000), status_code, str(e),
            )
            event_status = 'rate_limited' if failure_type == 'throttled' else 'failed'
            self._emit_database_event(
                database=api_name, label=self._format_api_name(api_name),
                status=event_status, attempt=2 if is_retry else 1,
                duration_ms=round(duration * 1000),
            )

            failure_detail = str(e).strip()
            if status_code and str(status_code) not in failure_detail:
                failure_detail = f'HTTP {status_code}: {failure_detail}' if failure_detail else f'HTTP {status_code}'
            return None, [], None, False, failure_type, self._format_failure_detail(
                api_name,
                failure_type,
                failure_detail or None,
            )
            
        except Exception as e:
            duration = time.time() - start_time
            self._update_api_stats(api_name, False, duration)
            failure_type = 'other'
            logger.info(
                "[DATABASE_TRACE] stage=result database=%s status=exception duration_ms=%d "
                "exception=%s detail=%r",
                api_name, round(duration * 1000), type(e).__name__, str(e),
            )
            logger.debug(f"Enhanced Hybrid: {api_name} failed in {duration:.2f}s: {e}")
            if api_name == 'semantic_scholar':
                logger.exception("Enhanced Hybrid: Semantic Scholar raised an unexpected error")
            self._emit_database_event(
                database=api_name, label=self._format_api_name(api_name),
                status='failed', attempt=2 if is_retry else 1,
                duration_ms=round(duration * 1000),
            )
            return None, [], None, False, failure_type, self._format_failure_detail(
                api_name,
                failure_type,
                str(e) or None,
            )
        finally:
            # Accumulate timing stats
            call_duration = time.time() - start_time
            with self._api_time_lock:
                self._api_total_time[api_name] = self._api_total_time.get(api_name, 0) + call_duration
                self._api_sem_wait_time[api_name] = self._api_sem_wait_time.get(api_name, 0) + sem_wait
            # Release per-API semaphore so other refs can use this API
            if sem is not None:
                sem.release()
    
    @staticmethod
    def _is_publication_doi(doi: Optional[str]) -> bool:
        return bool(doi and not doi.startswith('10.48550/arxiv.'))

    def _is_exact_crossref_publication(self, reference: Dict[str, Any], item: Dict[str, Any]) -> bool:
        doi = extract_cited_doi(reference)
        data = item['data']
        if (
            item['source'] != 'crossref'
            or not self._is_publication_doi(doi)
            or doi != self._candidate_identifiers(data).get('doi')
            or self._has_doi_mismatch(item['findings'])
            or not self._is_data_complete(data, reference)
            or is_book_citation(reference)
            or self._book_edition_rank(data) == 2
            or self._assess_candidate_identity(reference, data).get('status') != 'same_work'
        ):
            return False

        from .crossref import _PUBLICATION_DATE_FIELDS

        # Crossref's DOI registration date ('created') is not a publication year.
        return any(
            isinstance(dates, dict) and (parts := dates.get('date-parts')) and parts[0] and parts[0][0]
            for dates in (data.get(field) for field in _PUBLICATION_DATE_FIELDS)
        )

    def _should_try_doi_apis_first(self, reference: Dict[str, Any]) -> bool:
        """
        Determine if we should prioritize DOI-based APIs (CrossRef) for this reference
        """
        url_text = self._coerce_text(reference.get('url')).lower()
        raw_text = self._coerce_text(reference.get('raw_text')).lower()
        # Check if reference has DOI information
        has_doi = (reference.get('doi') or 
                  (url_text and ('doi.org' in url_text or 'doi:' in url_text)) or
                  (raw_text and ('doi' in raw_text)))
        return has_doi

    def _is_google_books_reference(
        self,
        reference: Dict[str, Any],
        best_result: Optional[Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]] = None,
    ) -> bool:
        """Return whether a citation is safely eligible for Google Books.

        Avoid querying it for ordinary papers merely because all
        scholarly sources missed them. Open Library identifying the best match
        is itself strong evidence that the citation is a book.
        """
        from .google_books import GoogleBooksReferenceChecker

        print_type = GoogleBooksReferenceChecker.infer_print_type(reference)
        if print_type == 'magazines':
            return bool(getattr(self, 'google_books_include_magazines', False))
        if print_type == 'books':
            return True
        if best_result and isinstance(best_result[0], dict):
            return best_result[0].get('_matched_checker') == 'open_library'
        return False

    @staticmethod
    def _has_doi_mismatch(errors: List[Dict[str, Any]]) -> bool:
        """Return whether a result disputes the explicitly cited DOI."""
        for issue in errors or []:
            issue_type = issue.get('error_type') or issue.get('warning_type') or ''
            details = issue.get('error_details') or issue.get('warning_details') or ''
            if str(issue_type).lower() == 'doi' and 'mismatch' in str(details).lower():
                return True
        return False
    
    def _is_data_complete(self, verified_data: Dict[str, Any], reference: Dict[str, Any]) -> bool:
        """
        Check if the verified data is sufficiently complete for the reference verification
        
        Args:
            verified_data: Paper data returned by API
            reference: Original reference data
            
        Returns:
            True if data is complete enough to use, False if incomplete
        """
        if not verified_data:
            return False

        # If the reference has authors, the verified data should also have authors
        cited_authors = reference.get('authors', [])
        found_authors = verified_data.get('authors', [])
        
        # If we cited authors but found none, the data is incomplete
        if cited_authors and not found_authors:
            logger.debug(f"Enhanced Hybrid: Data incomplete - cited authors {cited_authors} but found none")
            return False
        
        return True
    
    @staticmethod
    def _merge_arxiv_with_semantic_scholar(
        arxiv_data: Dict[str, Any],
        ss_data: Dict[str, Any],
        ss_url: Optional[str],
    ) -> Dict[str, Any]:
        """Add an index link without replacing the cited preprint's metadata."""
        merged_data = dict(arxiv_data)
        external_ids = dict(arxiv_data.get('externalIds') or {})
        if ss_data.get('paperId'):
            external_ids['S2PaperId'] = ss_data['paperId']
        merged_data['externalIds'] = external_ids
        if ss_url:
            merged_data['_semantic_scholar_url'] = ss_url
        return merged_data

    def _is_wrong_paper_match(self, reference, verified_data, errors, api_name):
        """Detect when a checker matched the WRONG paper.

        v0.7.63 fired on year-gap-≥5 + zero-author-overlap (Allen 2021 vs
        Zhang 2010). v0.7.67 broadens this with three additional signals
        for cases where the year is close enough to slip through:

          - SHORT cited title (≤3 tokens, e.g. "Osteoporosis", "Discoid
            meniscus") is a generic word/phrase that re-occurs across
            many papers. Treat zero-surname-overlap as wrong-paper even
            when the year gap is small.
          - Year-gap-≥2 + venue-mismatch + zero-overlap is also wrong-
            paper signature (Niu/Warindra discoid meniscus case: 2022
            Clin Sports Med vs 2024 Orthopaedic Proceedings).
          - Same-authors but the cited title is a SHORT generic phrase
            AND the actual title is far longer (length ratio ≥3) AND
            venue doesn't match → wrong paper. Catches the Ensrud 2017
            "Osteoporosis" review vs same-authors 2025 JAMA Netw Open
            "Identifying Younger Postmenopausal Women..." case.

        Always skipped when the match is DOI/ArXiv/PMID-anchored — those
        identifiers are authoritative and any drift is a real citation
        error worth surfacing.
        """
        if not verified_data:
            return False

        if self._supported_locator_recovery(reference, verified_data):
            return False

        # DOI/ArXiv/PMID-anchored matches are authoritative; never reject.
        try:
            cited_doi = self._coerce_text(reference.get('doi')).strip()
            if cited_doi:
                for prefix in ('https://doi.org/', 'http://doi.org/', 'doi:'):
                    if cited_doi.lower().startswith(prefix):
                        cited_doi = cited_doi[len(prefix):]
                        break
                vd_doi = self._coerce_text(verified_data.get('doi')).strip()
                vd_ext = verified_data.get('externalIds') or {}
                vd_doi = vd_doi or vd_ext.get('DOI') or vd_ext.get('doi') or ''
                if vd_doi and cited_doi.lower() == str(vd_doi).strip().lower():
                    return False
            # ArXiv ID anchored?
            ref_url = (
                f"{self._coerce_text(reference.get('url'))} "
                f"{self._coerce_text(reference.get('venue'))}"
            )
            if 'arxiv.org' in ref_url.lower() or (reference.get('externalIds', {}) or {}).get('ArXiv'):
                return False
            # PMID anchored?
            cited_pmid = (
                reference.get('pmid')
                or (reference.get('externalIds') or {}).get('PubMed')
                or (reference.get('externalIds') or {}).get('PMID')
                or ''
            )
            cited_pmid = str(cited_pmid or '').strip()
            if cited_pmid:
                vd_ext = verified_data.get('externalIds') or {}
                vd_pmid = (
                    str(verified_data.get('pmid') or '').strip()
                    or str(vd_ext.get('PubMed') or '').strip()
                    or str(vd_ext.get('PMID') or '').strip()
                )
                if vd_pmid and cited_pmid == vd_pmid:
                    return False
        except Exception:
            pass

        # ── Year-gap calculation ──
        try:
            cited_year = int(reference.get('year')) if reference.get('year') else None
        except (TypeError, ValueError):
            cited_year = None
        actual_year = verified_data.get('year')
        try:
            actual_year = int(actual_year) if actual_year else None
        except (TypeError, ValueError):
            actual_year = None

        year_gap = None
        if cited_year and actual_year:
            year_gap = abs(cited_year - actual_year)
        else:
            for err in errors or []:
                etype = err.get('error_type') or err.get('warning_type') or ''
                if etype != 'year':
                    continue
                try:
                    correct_year = int(err.get('ref_year_correct') or 0)
                    cy = cited_year or int((err.get('cited_value') or '0') or 0)
                    if correct_year and cy:
                        year_gap = abs(correct_year - cy)
                        break
                except (TypeError, ValueError):
                    continue

        # ── Surname-overlap calculation ──
        try:
            from refchecker.utils.text_utils import normalize_diacritics_simple
        except Exception:
            normalize_diacritics_simple = lambda s: s  # noqa: E731

        def _surnames(names):
            out = set()
            for n in (names or []):
                if isinstance(n, dict):
                    n = n.get('name') or n.get('full_name') or ''
                if not n:
                    continue
                s = normalize_diacritics_simple(str(n).strip().lower())
                toks = [t for t in s.replace(',', ' ').split() if t]
                if not toks:
                    continue
                while toks and len(toks[-1].rstrip('.')) <= 3 and toks[-1].rstrip('.').isalpha():
                    if len(toks) == 1:
                        break
                    toks.pop()
                if toks:
                    for t in toks[-2:]:
                        if len(t) >= 3:
                            out.add(t)
            return out

        cited_surnames = _surnames(reference.get('authors'))
        actual_surnames = _surnames(verified_data.get('authors') or [])
        if not cited_surnames or not actual_surnames:
            # Can't determine overlap; for the title+venue branch we may
            # still proceed below, but it requires title/venue mismatch.
            surname_overlap = None
        else:
            surname_overlap = len(cited_surnames & actual_surnames)

        # ── Title/venue helpers ──
        def _str(x):
            return self._coerce_text(x).strip()

        cited_title = _str(reference.get('title'))
        actual_title = _str(verified_data.get('title'))
        cited_title_tokens = len(cited_title.split())
        actual_title_tokens = len(actual_title.split())
        short_cited = 0 < cited_title_tokens <= 3
        if cited_title_tokens > 0 and actual_title_tokens > 0:
            length_ratio = max(cited_title_tokens, actual_title_tokens) / max(
                1, min(cited_title_tokens, actual_title_tokens)
            )
        else:
            length_ratio = 1.0
        title_length_mismatch = length_ratio >= 3.0

        venue_match = self._venues_compatible(
            reference.get('venue') or reference.get('journal') or '',
            verified_data.get('venue') or verified_data.get('journal') or '',
        )

        # ── Rules ──
        # Zero-author-overlap branch
        if surname_overlap == 0:
            if year_gap is not None and year_gap >= 5:
                logger.debug(
                    f"Enhanced Hybrid: wrong-paper on {api_name} — year_gap={year_gap}, "
                    f"zero author overlap"
                )
                return True
            if short_cited:
                logger.debug(
                    f"Enhanced Hybrid: wrong-paper on {api_name} — short cited title "
                    f"'{cited_title}' with zero author overlap"
                )
                return True
            if year_gap is not None and year_gap >= 2 and not venue_match:
                logger.debug(
                    f"Enhanced Hybrid: wrong-paper on {api_name} — year_gap={year_gap}, "
                    f"venue mismatch, zero author overlap"
                )
                return True

        # Same-authors-but-generic-title branch (Ensrud "Osteoporosis"):
        # short cited title + wide title-length mismatch + venue mismatch
        # → wrong paper regardless of author overlap.
        if short_cited and title_length_mismatch and not venue_match:
            logger.debug(
                f"Enhanced Hybrid: wrong-paper on {api_name} — short generic cited title "
                f"'{cited_title}' ({cited_title_tokens} tok) vs much longer actual "
                f"({actual_title_tokens} tok), venue mismatch"
            )
            return True

        return False

    def _venues_compatible(self, cited_venue, actual_venue):
        """Cheap venue-equivalence check used by `_is_wrong_paper_match`.

        Tries (in order):
          1. Exact match after lowercase + punctuation strip
          2. Substring containment either direction
          3. `is_acceptable_abbreviation` from `venue_abbreviations`
             (handles NLM abbreviation ↔ full title pairs)

        Returns True when either string is empty (don't penalise missing
        venue data) and True on any positive signal. Conservative — when
        in doubt, return True (don't trigger wrong-paper rejection on a
        venue we simply can't classify).
        """
        cv = _venue_text(cited_venue)
        av = _venue_text(actual_venue)
        if not cv or not av:
            return True  # missing data — don't reject on venue signal

        def _norm(s):
            import re as _re
            s = s.lower()
            s = _re.sub(r'[\.,;:\(\)\[\]\"\'`]', ' ', s)
            s = _re.sub(r'\s+', ' ', s).strip()
            return s

        cv_n = _norm(cv)
        av_n = _norm(av)
        if not cv_n or not av_n:
            return True
        if cv_n == av_n:
            return True
        if cv_n in av_n or av_n in cv_n:
            return True

        try:
            from refchecker.utils.venue_abbreviations import is_acceptable_abbreviation
            if is_acceptable_abbreviation(cv, av) or is_acceptable_abbreviation(av, cv):
                return True
        except Exception:
            pass
        return False

    def _has_major_author_discrepancy(self, errors):
        """Check if errors indicate a major author discrepancy.
        
        A major discrepancy means the DB entry's authors are completely
        different from the cited authors — suggesting a corrupt or wrong
        database entry (e.g., S2 duplicate with fabricated authors).
        
        Returns True only when there's zero overlap between cited and
        actual author last names, indicating the DB matched the wrong paper.
        """
        for error in errors:
            if error.get('error_type') != 'author':
                continue
            details = error.get('error_details', '')
            actual_str = error.get('ref_authors_correct', '')
            if not actual_str or not details:
                continue
            # Only flag if it says no authors matched at all.
            details_lower = details.lower()
            if 'no matching authors' in details_lower:
                logger.debug(
                    "Enhanced Hybrid: Major author discrepancy — no cited authors overlap with actual '%s'",
                    actual_str,
                )
                return True
            if 'not found in author list' not in details:
                continue
            # Extract cited author name from the error details
            # Format: "Author 1 mismatch\n       cited:  Name (not found...)\n       actual: ..."
            import re
            cited_match = re.search(r'cited:\s+(.+?)(?:\s+\(not found)', details)
            if not cited_match:
                continue
            cited_name = cited_match.group(1).strip().lower()
            actual_names = actual_str.lower()
            # Extract last names from cited author
            cited_parts = cited_name.split()
            # Check if ANY part of the cited name appears in actual authors
            has_overlap = False
            for part in cited_parts:
                if len(part) > 2 and part in actual_names:
                    has_overlap = True
                    break
            if not has_overlap:
                logger.debug(f"Enhanced Hybrid: Major author discrepancy — cited '{cited_name}' has no overlap with actual '{actual_str}'")
                return True
        return False

    def _verify_arxiv_parallel(self, reference, failed_apis, attempted_apis):
        """Run ArXiv citation + Semantic Scholar API in parallel for ArXiv refs.
        
        ArXiv BibTeX is authoritative for the cited preprint's metadata.
        Semantic Scholar can supply a related index link.
        
        Returns result tuple or None if both failed.
        """
        logger.debug("Enhanced Hybrid: ArXiv reference — running ArXiv citation + Semantic Scholar in parallel")
        
        futures = {}
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="HybridAPI") as pool:
            if self.arxiv_citation:
                self._append_attempted_api(attempted_apis, 'arxiv_citation')
                futures['arxiv_citation'] = pool.submit(
                    self._try_api, 'arxiv_citation', self.arxiv_citation, reference)
            call_answers = self._answers_of_call(reference)
            if self.semantic_scholar and call_answers is not None and reference.get(self._WITHOUT_S2_KEY):
                call_answers[self._S2_SUPPRESSED] = True
            elif self.semantic_scholar:
                self._append_attempted_api(attempted_apis, 'semantic_scholar')
                futures['semantic_scholar'] = pool.submit(
                    self._try_api, 'semantic_scholar', self.semantic_scholar, reference)
        
        arxiv_result = None
        ss_result = None
        
        for name, future in futures.items():
            verified_data, errors, url, success, failure_type, failure_detail = future.result()
            if name == 'arxiv_citation':
                if success:
                    arxiv_result = (verified_data, errors, url)
                elif failure_type not in ('none', 'not_found'):
                    failed_apis.append({
                        'name': 'arxiv_citation',
                        'instance': self.arxiv_citation,
                        'failure_type': failure_type,
                        'failure_detail': failure_detail,
                        'active': True,
                    })
            elif name == 'semantic_scholar':
                if success:
                    ss_result = (verified_data, errors, url)
                elif failure_type not in ('none', 'not_found'):
                    failed_apis.append({
                        'name': 'semantic_scholar',
                        'instance': self.semantic_scholar,
                        'failure_type': failure_type,
                        'failure_detail': failure_detail,
                        'active': True,
                    })
        
        if arxiv_result and ss_result and arxiv_result[0] and ss_result[0]:
            arxiv_data, arxiv_errors, arxiv_url = arxiv_result
            ss_data, _, ss_url = ss_result
            merged_data = self._merge_arxiv_with_semantic_scholar(arxiv_data, ss_data, ss_url)
            return merged_data, arxiv_errors, arxiv_url

        if arxiv_result:
            return arxiv_result
        if ss_result:
            return ss_result
        return None

    def _handle_arxiv_result(self, result, reference):
        """Return an ArXiv verification result, short-circuiting wrong IDs.

        The ArXiv citation checker is authoritative for an explicit cited
        ArXiv ID.  A title error with very low similarity means that ID points
        at a different paper, so do not let a later title search against a
        database mask the bad cited URL.
        """
        verified_data, errors, url = result

        has_title_error = any(
            e.get('error_type') == 'title' for e in (errors or [])
        )
        if has_title_error and reference.get('title', 'unknown'):
            cited_title = reference.get('title', 'unknown')
            actual_title = (verified_data or {}).get('title', 'unknown')
            # Compute similarity to distinguish "completely different paper"
            # from "same paper, revised title between versions". Truly
            # different papers score 0.0-0.1; revised titles score higher.
            from refchecker.utils.text_utils import compare_titles_with_latex_cleaning
            title_sim = compare_titles_with_latex_cleaning(cited_title, actual_title)
            if title_sim < 0.25:
                arxiv_url = reference.get('cited_url') or reference.get('url', '') or url
                logger.debug(
                    f"Enhanced Hybrid: ArXiv URL points to a different paper "
                    f"(cited: '{cited_title}', actual: '{actual_title}', "
                    f"sim={title_sim:.2f}) — returning as unverified"
                )
                return None, [
                    {
                        'error_type': 'unverified',
                        'error_details': f'Could not verify: {cited_title}',
                    },
                    {
                        'error_type': 'url',
                        'error_details': f'Cited URL does not reference this paper: {arxiv_url}',
                    },
                ], arxiv_url

            logger.debug(
                f"Enhanced Hybrid: ArXiv title mismatch but titles "
                f"are similar (sim={title_sim:.2f}), treating as "
                f"version update: '{cited_title}' vs '{actual_title}'"
            )

        return result

    def _verify_non_arxiv_parallel(
        self,
        reference,
        failed_apis,
        attempted_apis,
        skip_ss: bool = False,
        force_all_databases: bool = False,
        seed_evidence: Optional[List[Dict[str, Any]]] = None,
        local_fallback: Optional[Tuple[Dict[str, Any], List[Dict[str, Any]], Optional[str]]] = None,
    ):
        """Query the general-purpose remote metadata sources in parallel.
        
        Returns (result, incomplete_results) where result is a complete
        (verified_data, errors, url) tuple or None, and incomplete_results
        is a dict of {'crossref': ..., 'openalex': ...} for Phase 3 fallback.
        incomplete_results are kept as local variables to avoid thread-safety
        issues when multiple threads share the same checker instance.
        """
        last_crossref_result = None
        last_openalex_result = None
        last_doi_mismatch_result = None
        best_result = None
        successful_evidence = list(seed_evidence or [])
        doi_first = self._should_try_doi_apis_first(reference)

        def is_exact_doi_match(
            verified_data: Optional[Dict[str, Any]],
            errors: List[Dict[str, Any]],
        ) -> bool:
            """Return whether one provider independently confirmed the cited DOI."""
            cited_doi = self._candidate_identifiers(reference).get('doi')
            candidate_doi = self._candidate_identifiers(verified_data).get('doi')
            return bool(
                cited_doi
                and cited_doi == candidate_doi
                and not self._has_doi_mismatch(errors)
                and self._book_edition_rank(verified_data) < 2
                and self._assess_candidate_identity(reference, verified_data).get('status') == 'same_work'
            )

        def is_decisive_title_author_match(
            verified_data: Optional[Dict[str, Any]],
        ) -> bool:
            """Return whether title and author metadata meet the acceptance threshold."""
            identity = self._assess_candidate_identity(reference, verified_data)
            return bool(
                identity.get('status') == 'same_work'
                and identity.get('title_similarity') is not None
                and identity['title_similarity'] >= 0.8
                and identity.get('author_overlap') is True
                and not identity.get('conflicting_identifiers')
                and self._book_edition_rank(verified_data) < 2
                and (not is_book_citation(reference) or self._book_edition_rank(verified_data) == 0)
            )

        # An exact DOI is decisive on its own. For references without that
        # identifier, wait for two independent title-and-author matches.
        decisive_title_author_results: Dict[str, Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]] = {}

        # A cited DOI is more authoritative than a title match.  Ask CrossRef
        # for that DOI before Semantic Scholar can select the same work's
        # arXiv record and report the publisher DOI as a mismatch.
        if doi_first and self.crossref:
            self._append_attempted_api(attempted_apis, 'crossref')
            verified_data, errors, url, success, failure_type, failure_detail = self._try_api(
                'crossref', self.crossref, reference,
            )
            if success:
                result = (verified_data, errors, url)
                successful_evidence.append(self._database_evidence('crossref', result))
                best_result = self._pick_preferred_result(best_result, result, reference)
                if (
                    not force_all_databases
                    and is_exact_doi_match(verified_data, errors)
                    and self._is_data_complete(verified_data, reference)
                ):
                    logger.info(
                        "[DATABASE_TRACE] stage=early_doi_match title=%r source=crossref",
                        reference.get('title'),
                    )
                    return result, {}
                last_crossref_result = result
                if self._has_doi_mismatch(errors):
                    last_doi_mismatch_result = result
            elif failure_type not in ('none', 'not_found'):
                failed_apis.append({
                    'name': 'crossref',
                    'instance': self.crossref,
                    'failure_type': failure_type,
                    'failure_detail': failure_detail,
                    'findings': errors,
                    'active': True,
                })
        
        # A configured aggregate index can pair a preprint year with a
        # publication DOI. If CrossRef could not confirm the publication
        # version, keep the otherwise acceptable local match.
        if local_fallback is not None:
            return local_fallback, {}

        call_answers = self._answers_of_call(reference)
        s2_suppressed = bool(
            self.semantic_scholar and not skip_ss and not force_all_databases
            and call_answers is not None and reference.get(self._WITHOUT_S2_KEY)
        )
        if s2_suppressed:
            call_answers[self._S2_SUPPRESSED] = True
            skip_ss = True
        elif self.semantic_scholar and skip_ss:
            logger.info(
                "Skipping Semantic Scholar lookup due to local-S2 authoritative miss for title=%r doi=%r",
                reference.get('title', ''),
                reference.get('doi', ''),
            )

        # Launch the general remote catalogues together so DNB/TIB/ZDB cannot be
        # hidden behind an early successful result from another source.
        fallback_apis = []
        if self.semantic_scholar and not skip_ss:
            fallback_apis.append(('semantic_scholar', self.semantic_scholar))
        if self.crossref and not doi_first:
            fallback_apis.append(('crossref', self.crossref))
        if self.openalex:
            fallback_apis.append(('openalex', self.openalex))
        open_library = getattr(self, 'open_library', None)
        if open_library:
            fallback_apis.append(('open_library', open_library))
        econbiz = getattr(self, 'econbiz', None)
        if econbiz:
            fallback_apis.append(('econbiz', econbiz))
        dnb = getattr(self, 'dnb', None)
        if dnb:
            fallback_apis.append(('dnb', dnb))
        tib = getattr(self, 'tib', None)
        if tib:
            fallback_apis.append(('tib', tib))
        zdb = getattr(self, 'zdb', None)
        if zdb:
            fallback_apis.append(('zdb', zdb))
        if self.dblp:
            fallback_apis.append(('dblp', self.dblp))
        acl_anthology = getattr(self, 'acl_anthology', None)
        if acl_anthology:
            fallback_apis.append(('acl_anthology', acl_anthology))
        # Paperclip runs at the END of the priority list — it's a
        # secondary/biomedical-fallback signal, not a primary metadata
        # source. Only opted-in users (PAPERCLIP_API_KEY set + SDK
        # installed) ever hit this.
        paperclip = getattr(self, 'paperclip', None)
        if paperclip:
            fallback_apis.append(('paperclip', paperclip))

        logger.info(
            "[DATABASE_TRACE] stage=parallel_plan title=%r force_all=%s doi_first=%s "
            "skip_semantic_scholar=%s launched=%s",
            reference.get('title'),
            force_all_databases,
            bool(doi_first),
            skip_ss,
            [name for name, _ in fallback_apis],
        )

        # Niche databases are asked only when the general ones found nothing:
        # a materials-science paper gains nothing from the ACL Anthology, and
        # every reference used to cost three such requests.
        deferred_apis = [] if force_all_databases else [
            entry for entry in fallback_apis
            if entry[0] in self._NICHE_PROVIDERS and not self._niche_provider_relevant(entry[0], reference)
        ]
        first_apis = [entry for entry in fallback_apis if entry not in deferred_apis]
        if deferred_apis:
            logger.info(
                "[DATABASE_TRACE] stage=deferred_providers title=%r deferred=%s",
                reference.get('title'), [name for name, _ in deferred_apis],
            )
        for fallback_apis in (first_apis, deferred_apis):
            if fallback_apis is deferred_apis and successful_evidence:
                break
            if fallback_apis is deferred_apis and s2_suppressed:
                # The subject databases come after Semantic Scholar, as before.
                raise self._SemanticScholarNeeded()
            if fallback_apis:
                logger.debug(
                    "Enhanced Hybrid: launching %d remote metadata APIs in parallel",
                    len(fallback_apis),
                )
                futures = {}
                pool = ThreadPoolExecutor(max_workers=len(fallback_apis), thread_name_prefix="HybridAPI")
                try:
                    # Crossref is asked by DOI once Semantic Scholar or
                    # OpenAlex has identified the work: one cheap lookup
                    # instead of two searches against its tightest limit.
                    launched = {name for name, _ in fallback_apis}
                    hint_sources = launched & {'semantic_scholar', 'openalex'}
                    doi_hint = {'event': threading.Event(), 'doi': None, 'pending': len(hint_sources)}
                    use_doi_hint = (
                        'crossref' in launched and bool(hint_sources) and not force_all_databases
                        and not (reference.get('doi') or reference.get('DOI'))
                    )

                    def note_doi_hint(done_future, _hint=doi_hint):
                        try:
                            data, findings, _url, ok, _kind, _detail = done_future.result()
                            if ok and not _hint['doi'] and is_decisive_title_author_match(data) and not any(
                                finding.get('error_type') for finding in findings or []
                            ):
                                _hint['doi'] = self._candidate_identifiers(data).get('doi')
                        except Exception:
                            pass
                        finally:
                            _hint['pending'] -= 1
                            if _hint['doi'] or _hint['pending'] <= 0:
                                _hint['event'].set()

                    # Semantic Scholar is guided the same way by OpenAlex, and
                    # stops its follow-up searches once two others agree.
                    settled_elsewhere = threading.Event()
                    s2_hint = None
                    if (
                        'semantic_scholar' in launched and 'openalex' in launched and not force_all_databases
                        and not (reference.get('doi') or reference.get('DOI'))
                    ):
                        s2_hint = {'event': threading.Event(), 'doi': None, 'pending': 1}

                    for api_name, api_instance in fallback_apis:
                        self._append_attempted_api(attempted_apis, api_name)
                        if api_name == 'crossref' and use_doi_hint:
                            future = pool.submit(self._try_crossref_with_doi_hint, api_instance, reference, doi_hint)
                        elif api_name == 'semantic_scholar' and not force_all_databases:
                            future = pool.submit(
                                self._try_semantic_scholar_guided, api_instance, reference, s2_hint, settled_elsewhere)
                        else:
                            future = pool.submit(self._try_api, api_name, api_instance, reference)
                        futures[future] = api_name
                        if use_doi_hint and api_name in hint_sources:
                            future.add_done_callback(note_doi_hint)
                        if s2_hint is not None and api_name == 'openalex':
                            future.add_done_callback(lambda done, _h=s2_hint: note_doi_hint(done, _h))

                    for future in as_completed(futures):
                        api_name = futures[future]
                        verified_data, errors, url, success, failure_type, failure_detail = future.result()
                        if not success and failure_type not in ('none', 'not_found'):
                            api_inst = dict(fallback_apis)[api_name]
                            failed_apis.append({
                                'name': api_name,
                                'instance': api_inst,
                                'failure_type': failure_type,
                                'failure_detail': failure_detail,
                                'findings': errors,
                                'active': True,
                            })
                        if success:
                            result = (verified_data, errors, url)
                            successful_evidence.append(self._database_evidence(api_name, result))
                            best_result = self._pick_preferred_result(best_result, result, reference)
                            if not force_all_databases and is_exact_doi_match(verified_data, errors):
                                settled = self._settle_primary_evidence(reference, futures)
                                if settled is not None:
                                    logger.info(
                                        "[DATABASE_TRACE] stage=early_doi_match title=%r source=%s selected=%r",
                                        reference.get('title'), api_name,
                                        (settled[0] or {}).get('_matched_database'),
                                    )
                                    return settled, {}
                            if is_decisive_title_author_match(verified_data):
                                decisive_title_author_results.setdefault(
                                    self._independent_source_group(api_name), result,
                                )
                                s2_group = self._independent_source_group('semantic_scholar')
                                if len([g for g in decisive_title_author_results if g != s2_group]) >= 2:
                                    settled_elsewhere.set()
                                if not force_all_databases and len(decisive_title_author_results) >= 2:
                                    settled = self._settle_primary_evidence(reference, futures)
                                    if settled is not None:
                                        logger.info(
                                            "[DATABASE_TRACE] stage=early_identity_consensus title=%r sources=%s selected=%r",
                                            reference.get('title'), sorted(decisive_title_author_results),
                                            (settled[0] or {}).get('_matched_database'),
                                        )
                                        return settled, {}
                            if api_name == 'crossref':
                                last_crossref_result = result
                            elif api_name == 'openalex':
                                last_openalex_result = result
                            if doi_first and self._has_doi_mismatch(errors):
                                last_doi_mismatch_result = last_doi_mismatch_result or result
                finally:
                    # Do not turn a fast two-source DOI consensus into a wait for
                    # every optional provider. Running calls cannot be interrupted
                    # safely, but queued calls are cancelled and this verifier can
                    # return immediately.
                    pool.shutdown(wait=False, cancel_futures=True)

        # All catalogues above have already run concurrently. Reconcile their
        # responses before returning so a fast but incomplete authority record
        # cannot overrule two clean, independent records for the same work.
        if successful_evidence and not force_all_databases:
            reconciled = self._reconcile_database_evidence(reference, successful_evidence)
            if (
                reconciled is not None
                and reconciled[0] is not None
                and self._is_data_complete(reconciled[0], reference)
            ):
                if (
                    self._book_edition_rank(reconciled[0]) < 2
                    or not getattr(self, 'google_books', None)
                    or not self._is_google_books_reference(reference, reconciled)
                ):
                    return reconciled, {}
                best_result = reconciled

        if s2_suppressed:
            # No fallback (arXiv title search, Google Books, the cited web page)
            # runs before Semantic Scholar has been asked.
            raise self._SemanticScholarNeeded()

        arxiv_title_result = self._try_arxiv_title_search(reference, attempted_apis)
        if arxiv_title_result is not None:
            successful_evidence.append(self._database_evidence('arxiv_citation', arxiv_title_result))
            best_result = self._pick_preferred_result(best_result, arxiv_title_result, reference)
            if not force_all_databases:
                return arxiv_title_result, {}
        
        # Try OpenReview as a secondary step (not parallelized — rare path)
        if self.openreview:
            if hasattr(self.openreview, 'is_openreview_reference') and self.openreview.is_openreview_reference(reference):
                self._append_attempted_api(attempted_apis, 'openreview')
                verified_data, errors, url, success, failure_type, failure_detail = self._try_api('openreview', self.openreview, reference)
                if success:
                    result = (verified_data, errors, url)
                    successful_evidence.append(self._database_evidence('openreview', result))
                    best_result = self._pick_preferred_result(best_result, result, reference)
                    if not force_all_databases:
                        return result, {}
                if failure_type not in ('none', 'not_found'):
                    failed_apis.append({
                        'name': 'openreview',
                        'instance': self.openreview,
                        'failure_type': failure_type,
                        'failure_detail': failure_detail,
                        'active': True,
                    })
            elif hasattr(self.openreview, 'verify_reference_by_search'):
                venue = self._coerce_text(
                    reference.get('venue', reference.get('journal', ''))
                ).lower()
                openreview_venues = ['iclr', 'icml', 'neurips', 'nips', 'aaai', 'ijcai',
                    'international conference on learning representations',
                    'international conference on machine learning',
                    'neural information processing systems']
                if any(v in venue for v in openreview_venues):
                    self._append_attempted_api(attempted_apis, 'openreview')
                    verified_data, errors, url, success, failure_type, failure_detail = self._try_openreview_search(reference)
                    if success:
                        result = (verified_data, errors, url)
                        successful_evidence.append(self._database_evidence('openreview', result))
                        best_result = self._pick_preferred_result(best_result, result, reference)
                        if not force_all_databases:
                            return result, {}
                    if failure_type not in ('none', 'not_found'):
                        failed_apis.append({
                            'name': 'openreview',
                            'instance': self.openreview,
                            'failure_type': failure_type,
                            'failure_detail': failure_detail,
                            'active': True,
                        })

        # Springer Nature is intentionally sequential and near-last. It is
        # never launched with the normal fallback pool, so any complete result
        # from the general scholarly/catalogue sources consumes no Springer
        # quota. Search-all mode still queries it for an explicit comparison.
        springer_nature = getattr(self, 'springer_nature', None)
        if springer_nature:
            logger.info(
                "SPRINGER_NATURE_API_TRACE event=fallback_reached forced=%s title=%r",
                force_all_databases,
                reference.get('title', ''),
            )
            self._append_attempted_api(attempted_apis, 'springer_nature')
            verified_data, errors, url, success, failure_type, failure_detail = self._try_api(
                'springer_nature', springer_nature, reference,
            )
            if success:
                logger.info(
                    "SPRINGER_NATURE_API_TRACE event=fallback_result outcome=match title=%r",
                    reference.get('title', ''),
                )
                result = (verified_data, errors, url)
                successful_evidence.append(self._database_evidence('springer_nature', result))
                best_result = self._pick_preferred_result(best_result, result, reference)
                if (
                    not force_all_databases and self._is_data_complete(verified_data, reference)
                    and self._book_edition_rank(best_result[0]) < 2
                ):
                    return best_result, {}
            elif failure_type not in ('none', 'not_found'):
                logger.info(
                    "SPRINGER_NATURE_API_TRACE event=fallback_result outcome=%s title=%r",
                    failure_type,
                    reference.get('title', ''),
                )
                failed_apis.append({
                    'name': 'springer_nature',
                    'instance': springer_nature,
                    'failure_type': failure_type,
                    'failure_detail': failure_detail,
                    'active': True,
                })
            else:
                logger.info(
                    "SPRINGER_NATURE_API_TRACE event=fallback_result outcome=no_match title=%r",
                    reference.get('title', ''),
                )

        # Google Books is intentionally sequential and last. It is never
        # launched with the normal fallback pool, so a complete result from
        # Open Library or any scholarly source consumes no Google quota.
        google_books_eligible = force_all_databases or self._is_google_books_reference(
            reference, best_result
        )
        google_books = getattr(self, 'google_books', None)
        if not google_books and google_books_eligible:
            logger.info(
                "GOOGLE_BOOKS_API_TRACE event=skipped reason=not_configured title=%r",
                reference.get('title', ''),
            )
        elif google_books and not google_books_eligible:
            logger.info(
                "GOOGLE_BOOKS_API_TRACE event=skipped reason=not_eligible title=%r",
                reference.get('title', ''),
            )
        elif google_books:
            logger.info(
                "GOOGLE_BOOKS_API_TRACE event=fallback_reached forced=%s title=%r",
                force_all_databases,
                reference.get('title', ''),
            )
            self._append_attempted_api(attempted_apis, 'google_books')
            google_books_reference = reference
            if force_all_databases:
                google_books_reference = {
                    **reference,
                    '_google_books_force_all': True,
                }
            verified_data, errors, url, success, failure_type, failure_detail = self._try_api(
                'google_books', google_books, google_books_reference,
            )
            if success:
                logger.info(
                    "GOOGLE_BOOKS_API_TRACE event=fallback_result outcome=match title=%r",
                    reference.get('title', ''),
                )
                result = (verified_data, errors, url)
                successful_evidence.append(self._database_evidence('google_books', result))
                best_result = self._pick_preferred_result(best_result, result, reference)
                if not force_all_databases and self._is_data_complete(verified_data, reference):
                    return best_result, {}
            elif failure_type not in ('none', 'not_found'):
                logger.info(
                    "GOOGLE_BOOKS_API_TRACE event=fallback_result outcome=%s title=%r",
                    failure_type,
                    reference.get('title', ''),
                )
                failed_apis.append({
                    'name': 'google_books',
                    'instance': google_books,
                    # Retain the force-all override for retries.  Retrying the
                    # original reference can make Google Books classify it as
                    # unsupported media and skip the request, which incorrectly
                    # turns an API failure into a reported "no match".
                    'reference': google_books_reference,
                    'failure_type': failure_type,
                    'failure_detail': failure_detail,
                    'active': True,
                })
            else:
                logger.info(
                    "GOOGLE_BOOKS_API_TRACE event=fallback_result outcome=no_match title=%r",
                    reference.get('title', ''),
                )
        
        # Return None with any incomplete results for Phase 3 fallback
        incomplete = {}
        if last_crossref_result:
            incomplete['crossref'] = last_crossref_result
        if last_openalex_result:
            incomplete['openalex'] = last_openalex_result
        if last_doi_mismatch_result:
            incomplete['doi_mismatch'] = last_doi_mismatch_result
        if best_result is not None:
            # Preserve the strongest successful-but-incomplete response (for
            # example Semantic Scholar metadata without an author list) so the
            # final fallback can still verify the reference after every source
            # has had a chance to provide a more complete record.
            incomplete['best'] = best_result
        if force_all_databases and successful_evidence:
            reconciled = self._reconcile_database_evidence(reference, successful_evidence)
            if reconciled is not None:
                return reconciled, {}
        if best_result and self._book_edition_rank(best_result[0]) == 2:
            return best_result, {}
        return None, incomplete

    def _try_arxiv_title_search(self, reference, attempted_apis):
        """Try ArXiv title search for non-ArXiv citations before loose venue fallbacks."""
        if not self.arxiv_citation or not hasattr(self.arxiv_citation, 'find_arxiv_id_by_title'):
            return None

        title = self._coerce_text(reference.get('title', '')).strip()
        if not title:
            return None

        try:
            arxiv_id, _ = self.arxiv_citation.extract_arxiv_id(reference)
        except Exception:
            arxiv_id = None
        if arxiv_id:
            return None

        try:
            arxiv_id = self.arxiv_citation.find_arxiv_id_by_title(
                title,
                authors=reference.get('authors', []),
                year=reference.get('year'),
            )
        except Exception as exc:
            logger.debug("Enhanced Hybrid: ArXiv title search failed: %s", exc)
            return None

        if not arxiv_id:
            return None

        arxiv_reference = dict(reference)
        arxiv_reference['url'] = f'https://arxiv.org/abs/{arxiv_id}'
        self._append_attempted_api(attempted_apis, 'arxiv_citation')
        verified_data, errors, url, success, _failure_type, _failure_detail = self._try_api(
            'arxiv_citation',
            self.arxiv_citation,
            arxiv_reference,
        )
        if success and verified_data is not None:
            logger.debug("Enhanced Hybrid: ArXiv title search verification succeeded for %s", arxiv_id)
            return verified_data, errors, url
        return None

    # ------------------------------------------------------------------
    # Post-verification checks (shared by CLI, WebUI, and bulk paths)
    # ------------------------------------------------------------------

    def _extract_verified_arxiv_id(
        self,
        reference: Dict[str, Any],
        verified_data: Optional[Dict[str, Any]],
        url: Optional[str],
    ) -> Optional[str]:
        """Return the best ArXiv ID available from reference or verified data."""
        from refchecker.utils.url_utils import extract_arxiv_id_from_url

        for candidate in (
            reference.get('url'),
            reference.get('cited_url'),
            reference.get('venue'),
            url,
        ):
            arxiv_id = extract_arxiv_id_from_url(candidate or '')
            if arxiv_id:
                return arxiv_id

        if verified_data:
            ext = verified_data.get('externalIds') or {}
            arxiv_id = ext.get('ArXiv') or ext.get('arxiv')
            if arxiv_id:
                return str(arxiv_id)

        return None

    def _apply_arxiv_version_warnings(
        self,
        verified_data: Optional[Dict[str, Any]],
        errors: List[Dict[str, Any]],
        url: Optional[str],
        reference: Dict[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """Convert version-only ArXiv metadata mismatches to warnings.

        This normalizes the result at the shared checker layer so CLI, bulk,
        and WebUI all see the same warning-only record before presentation.
        """
        if not self.arxiv_citation or not errors:
            return verified_data, errors, url
        if any(e.get('warning_type') and 'update' in e.get('warning_type', '').lower() for e in errors):
            return verified_data, errors, url

        arxiv_id = self._extract_verified_arxiv_id(reference, verified_data, url)
        if not arxiv_id:
            return verified_data, errors, url
        if self._normalize_identifier('arxiv', arxiv_id) in reference.get('_arxiv_verification_attempts', []):
            return verified_data, errors, url

        try:
            arxiv_ref = dict(reference)
            arxiv_ref['url'] = f'https://arxiv.org/abs/{arxiv_id}'
            attempts = reference.get('_arxiv_verification_attempts')
            if isinstance(attempts, list):
                attempts.append(self._normalize_identifier('arxiv', arxiv_id))
            arxiv_data, arxiv_errors, arxiv_url = self.arxiv_citation.verify_reference(arxiv_ref)
        except Exception as exc:
            logger.debug("Enhanced Hybrid: shared ArXiv version check failed: %s", exc)
            return verified_data, errors, url

        if not arxiv_data or not arxiv_errors:
            return verified_data, errors, url

        has_version_warning = any(
            e.get('warning_type') and 'update' in e.get('warning_type', '').lower()
            for e in arxiv_errors
        )
        has_real_error = any(e.get('error_type') for e in arxiv_errors)
        if not has_version_warning or has_real_error:
            return verified_data, errors, url

        annotated_data = self._annotate_match_source(
            arxiv_data,
            'arxiv_citation',
            self.arxiv_citation,
        )
        logger.debug(
            "Enhanced Hybrid: ArXiv version update converted errors to warnings for %s",
            arxiv_id,
        )
        return annotated_data, arxiv_errors, arxiv_url or url

    def _check_arxiv_id_mismatch(self, reference: Dict[str, Any],
                                  verified_data: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Check if the cited ArXiv ID actually points to the cited paper.

        Returns a list of errors (arxiv_id or title type) if there's a
        mismatch, or an empty list if the ID is correct or absent.
        """
        from refchecker.utils.url_utils import extract_arxiv_id_from_url
        from refchecker.utils.text_utils import calculate_title_similarity, compare_authors

        ref_arxiv_id = self._candidate_identifiers(reference).get('arxiv')
        if not ref_arxiv_id:
            return []

        correct_id = self._candidate_identifiers(verified_data).get('arxiv')
        if correct_id and ref_arxiv_id != correct_id:
            return [{'error_type': 'arxiv_id',
                     'error_details': f"Incorrect ArXiv ID: ArXiv ID {ref_arxiv_id} should be {correct_id}"}]
        if ref_arxiv_id in reference.get('_arxiv_verification_attempts', []):
            return []

        # Look up what the ArXiv ID actually points to
        actual_paper = None
        if self.arxiv_citation:
            try:
                attempts = reference.get('_arxiv_verification_attempts')
                if isinstance(attempts, list):
                    attempts.append(ref_arxiv_id)
                actual_data, _, _ = self.arxiv_citation.verify_reference(
                    {'url': f'https://arxiv.org/abs/{ref_arxiv_id}',
                     'title': '', 'authors': [], 'raw_text': ''}
                )
                if actual_data:
                    actual_paper = actual_data
            except Exception:
                pass

        # Check verified_data for ArXiv ID mismatch
        if verified_data:
            ext = verified_data.get('externalIds', {})
            correct_id = ext.get('ArXiv') or ext.get('arxiv')
            if correct_id and ref_arxiv_id != correct_id:
                return [{'error_type': 'arxiv_id',
                         'error_details': f"Incorrect ArXiv ID: ArXiv ID {ref_arxiv_id} should be {correct_id}"}]

        if not actual_paper:
            return []

        expected_title = self._coerce_text(reference.get('title', '')).strip()
        if not expected_title:
            return []

        actual_title = actual_paper.get('title', '')
        title_sim = calculate_title_similarity(expected_title.lower(), actual_title.lower())

        if title_sim < 0.4:
            # Titles very different — check authors to distinguish wrong ID vs inaccurate title
            expected_authors = reference.get('authors', [])
            actual_authors_raw = actual_paper.get('authors', [])
            actual_author_names = [
                a.get('name', str(a)) if isinstance(a, dict) else str(a)
                for a in actual_authors_raw
            ]
            authors_match = False
            if expected_authors and actual_author_names:
                try:
                    authors_match, _ = compare_authors(expected_authors, actual_author_names)
                except Exception:
                    pass
            if authors_match:
                return [{'error_type': 'title',
                         'error_details': f"Inaccurate title: cited as '{expected_title}' but ArXiv paper is titled '{actual_title}'"}]
            else:
                return [{'error_type': 'arxiv_id',
                         'error_details': f"Incorrect ArXiv ID: ArXiv ID {ref_arxiv_id} points to '{actual_title}'"}]
        return []

    def _try_arxiv_re_verify(self, errors: List[Dict[str, Any]],
                              verified_data: Optional[Dict[str, Any]],
                              reference: Dict[str, Any]) -> Optional[Tuple]:
        """Re-verify against ArXiv when the DB likely matched the wrong paper.

        Triggers when there's an author error with ≤10% overlap (catastrophic
        mismatch). Returns (errors, url, verified_data) on success, or None.
        """
        cited_arxiv_id = self._candidate_identifiers(reference).get('arxiv')
        if cited_arxiv_id and cited_arxiv_id in reference.get('_arxiv_verification_attempts', []):
            return None
        author_err = next(
            (e for e in errors if (e.get('error_type') or '').lower() == 'author'),
            None,
        )
        if author_err is None:
            return None

        cited_authors = author_err.get('ref_authors_cited', '')
        correct_authors = author_err.get('ref_authors_correct', '')
        if not cited_authors:
            ref_authors = reference.get('authors', [])
            cited_authors = ', '.join(
                a.get('name', a) if isinstance(a, dict) else str(a)
                for a in ref_authors
            ) if isinstance(ref_authors, list) else str(ref_authors)
        if not cited_authors or not correct_authors:
            return None

        from refchecker.core.issue_policy import compute_author_overlap
        overlap = compute_author_overlap(cited_authors, correct_authors)

        # Trigger re-verification when:
        # 1. Catastrophic mismatch (≤10% overlap — wrong paper matched), OR
        # 2. Cited has slightly MORE authors than the DB entry (1-2 extra)
        #    AND high overlap — S2/DB may have incomplete author data while
        #    ArXiv has the complete list.  Don't trigger for large differences
        #    (≥3 extra) as those indicate fabricated author lists.
        # 3. DB/S2 has MORE authors than cited AND high overlap — likely an
        #    ArXiv version update where authors were added in a newer version.
        #    The ArXiv version checker can match the cited authors to a
        #    historical version and convert the error to a warning.
        # 4. High overlap but first author differs — likely an author
        #    reordering between ArXiv versions (e.g. preprint vs published).
        cited_count = len([a for a in cited_authors.split(',') if a.strip()])
        correct_count = len([a for a in correct_authors.split(',') if a.strip()])
        cited_more = 0 < (cited_count - correct_count) <= 2
        correct_more = 0 < (correct_count - cited_count)

        # Check for first-author order change with high overall overlap
        first_author_differs = False
        if overlap is not None and overlap >= 0.8 and cited_count == correct_count:
            cited_first = cited_authors.split(',')[0].strip().lower() if cited_authors else ''
            correct_first = correct_authors.split(',')[0].strip().lower() if correct_authors else ''
            if cited_first and correct_first and cited_first != correct_first:
                first_author_differs = True

        if overlap is not None and overlap <= 0.1:
            logger.debug(
                "DB match has catastrophic author mismatch (%.0f%% overlap) — "
                "attempting ArXiv re-verification for '%s'",
                overlap * 100, reference.get('title', '')[:60],
            )
        elif cited_more and overlap is not None and overlap >= 0.5:
            logger.debug(
                "DB has fewer authors (%d) than cited (%d), overlap %.0f%% — "
                "attempting ArXiv re-verification for '%s'",
                correct_count, cited_count, overlap * 100,
                reference.get('title', '')[:60],
            )
        elif correct_more and overlap is not None and overlap >= 0.5:
            logger.debug(
                "DB has more authors (%d) than cited (%d), overlap %.0f%% — "
                "likely ArXiv version update, attempting ArXiv re-verification for '%s'",
                correct_count, cited_count, overlap * 100,
                reference.get('title', '')[:60],
            )
        elif first_author_differs:
            logger.debug(
                "First-author order change with %.0f%% overlap — "
                "attempting ArXiv re-verification for '%s'",
                overlap * 100, reference.get('title', '')[:60],
            )
        else:
            return None

        if not self.arxiv_citation:
            return None

        arxiv_id = cited_arxiv_id
        if not arxiv_id:
            try:
                arxiv_id, _ = self.arxiv_citation.extract_arxiv_id(reference)
            except Exception:
                pass
        if not arxiv_id and verified_data:
            ext = verified_data.get('externalIds') or {}
            arxiv_id = ext.get('ArXiv') or ext.get('arxiv') or None

        if not arxiv_id:
            return None
        arxiv_id = self._normalize_identifier('arxiv', arxiv_id)
        if arxiv_id in reference.get('_arxiv_verification_attempts', []):
            return None

        try:
            # Ensure the reference has an ArXiv URL for the citation checker
            re_ref = dict(reference)
            if not re_ref.get('url') or 'arxiv.org' not in re_ref.get('url', ''):
                re_ref['url'] = f'https://arxiv.org/abs/{arxiv_id}'
            attempts = reference.get('_arxiv_verification_attempts')
            if isinstance(attempts, list):
                attempts.append(arxiv_id)
            arxiv_data, arxiv_errors, arxiv_url = self.arxiv_citation.verify_reference(re_ref)
            if arxiv_data is not None:
                arxiv_data = self._annotate_match_source(
                    arxiv_data,
                    'arxiv_citation',
                    self.arxiv_citation,
                )
                logger.debug("ArXiv re-verification succeeded for %s", arxiv_id)
                return arxiv_errors or [], arxiv_url, arxiv_data
        except Exception as exc:
            logger.debug("ArXiv re-verification failed: %s", exc)

        return None

    def _postprocess_verification(
        self,
        verified_data: Optional[Dict[str, Any]],
        errors: List[Dict[str, Any]],
        url: Optional[str],
        reference: Dict[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """Apply post-verification checks shared by all code paths.

        1. ArXiv re-verification for catastrophic author mismatches
        2. Independent ArXiv ID mismatch check
        3. Error formatting

        Called at the end of verify_reference() so CLI, WebUI, and bulk
        all get identical results.
        """
        verified_data, errors = assess_contributors(reference, verified_data, errors)
        if isinstance(verified_data, dict):
            from refchecker.utils.corporate_authorship import resolve_institutional_authorship
            institutional_record = resolve_institutional_authorship(reference, verified_data)
            if institutional_record is not verified_data:
                verified_data, errors = assess_contributors(reference, institutional_record, errors)
        if verified_data and verified_data.get('_verification_basis') == 'arxiv_preprint_fallback':
            return verified_data, errors, url

        # An ancillary ArXiv link can still be checked independently below,
        # but its metadata must not replace a cited publication version.
        allow_arxiv_replacement = not self._is_publication_doi(extract_cited_doi(reference))

        # 1. ArXiv re-verify when the DB matched the wrong paper
        if errors and verified_data is not None and allow_arxiv_replacement:
            re_result = self._try_arxiv_re_verify(errors, verified_data, reference)
            if re_result is not None:
                errors, url, verified_data = re_result

        # 2. Convert ArXiv version-only metadata differences to warnings.
        if errors and verified_data is not None and allow_arxiv_replacement:
            verified_data, errors, url = self._apply_arxiv_version_warnings(
                verified_data, errors, url, reference,
            )

        # 3. Independent ArXiv ID check — skip when the hybrid checker
        #    already verified the paper with no errors (avoids false
        #    positives from paraphrased titles in the S2 API).
        #    Also skip when version checking already converted title errors
        #    to warnings (e.g., "title (v9 vs v10 update)") — the version
        #    checker has already handled the title discrepancy.
        if errors:  # only when there are existing errors
            already_has_arxiv = any(e.get('error_type') == 'arxiv_id' for e in errors)
            has_version_title_warning = any(
                'title' in (e.get('warning_type') or '').lower()
                and 'update' in (e.get('warning_type') or '').lower()
                for e in errors
            )
            if not already_has_arxiv and not has_version_title_warning:
                arxiv_errors = self._check_arxiv_id_mismatch(reference, verified_data)
                if arxiv_errors:
                    errors = (errors or []) + arxiv_errors

        # 4. Reconcile publication years across authoritative metadata sources.
        # A database may use the online-first year while PubMed/Crossref uses
        # the issue/print year.  When the cited year is supported by any reliable
        # source, keep the reference verified and surface the disagreement as an
        # informational item instead of a warning/error.  This lives here (the
        # shared verifier entry point) so CLI, bulk, and WebUI remain identical.
        if isinstance(verified_data, dict):
            verified_data, errors = assess_book_edition(reference, verified_data, errors or [])
        if (
            errors and verified_data is not None
            and not verified_data.get('_book_edition_assessment')
            # Aggregate sources may index a different version under this DOI.
            and not any(issue.get('_exact_doi_publication_year') for issue in errors)
        ):
            try:
                from refchecker.utils.publication_years import reconcile_publication_year
                from refchecker.utils.semantic_scholar_rate_limiter import key_of_checker, use_semantic_scholar_key
                with use_semantic_scholar_key(key_of_checker(self)):
                    verified_data, errors = reconcile_publication_year(
                        reference, verified_data, errors,
                    )
            except Exception as exc:
                # Cross-source metadata is supplementary evidence. A provider
                # outage must never break or erase the primary verification.
                logger.debug("Publication-year reconciliation skipped: %s", exc)

        if self._book_edition_rank(verified_data) == 2:
            # The work-level record remains useful as evidence. Edition metadata
            # from that record cannot be offered as replacements for cited values.
            verified_data = dict(verified_data)
            for field in ('year', 'publication_year', 'doi', 'DOI', 'isbn', 'ISBN'):
                verified_data.pop(field, None)
            if isinstance(verified_data.get('externalIds'), dict):
                verified_data['externalIds'] = {
                    key: value for key, value in verified_data['externalIds'].items()
                    if key.casefold() not in {'doi', 'isbn'}
                }
        verified_data, errors = assess_contributors(reference, verified_data, errors)
        return verified_data, errors or [], url

    # Private entries of one call's working copy of the reference. The caller's
    # reference never gets them: a check that timed out still runs while the
    # scan checks the same reference again.
    _CALL_KEY = '_verification_call'            # names this call's reusable answers
    _WITHOUT_S2_KEY = '_without_semantic_scholar'
    _S2_SUPPRESSED = ('', 'semantic_scholar_suppressed')
    S2_SKIP_MIN_CONFIRMING_DATABASES = 2
    _call_answers: Dict[str, Dict[Any, Any]] = {}
    _call_counter = 0
    _call_lock = threading.Lock()

    class _SemanticScholarNeeded(BaseException):
        """The databases asked without Semantic Scholar did not settle the reference."""

    class _ContainingBookCited(BaseException):
        """The cited DOI names the book or proceedings volume that contains the cited work."""

        def __init__(self, book):
            super().__init__(book['title'])
            self.book = book

    def _answers_of_call(self, reference) -> Optional[Dict[Any, Any]]:
        token = reference.get(self._CALL_KEY) if isinstance(reference, dict) else None
        return self._call_answers.get(token) if token else None

    def verify_reference(
        self,
        reference: Dict[str, Any],
        force_all_databases: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """Verify a reference; a part cited with the DOI of its book is checked as that part."""
        while True:
            try:
                data, findings, url = self._verify_cited_work(reference, force_all_databases)
                break
            except self._ContainingBookCited as cited:
                # Ends: each round removes the cited DOI that named the book.
                reference = cited_part(reference, cited.book)
                logger.info("[DATABASE_TRACE] stage=containing_book_doi title=%r book=%r",
                            reference.get('title'), cited.book)
        books = reference.get('_containing_books')
        if not books:
            return data, findings, url
        if not isinstance(data, dict):
            return None, self._only_containing_book_found(books[0], findings), url
        # Crossref spells the key "DOI"; the retraction check reads "doi" and must not ask for the book.
        data = dict(data, _containing_books=books, doi=data.get('doi') or data.get('DOI'))
        return data, [*(findings or []), *(self._book_doi_finding(book, data) for book in books)], url

    def _book_doi_finding(self, book, data):
        """Judge a cited DOI that names a book: a note when the part found is proven to be in it, else a mismatch."""
        if record_in_book(data, book):
            return {
                'info_type': 'containing_book_doi',
                'info_details': f"The cited DOI {book['doi']} identifies the whole book \"{book['title']}\". "
                                'The cited part was checked against its own record.',
                'metadata_classification': 'containing_book_doi',
            }
        doi = self._candidate_identifiers(data).get('doi')
        return {
            'warning_type': 'doi',
            'warning_details': format_doi_mismatch(book['doi'], doi or 'not in the matched record'),
            'cited_value': book['doi'], 'actual_value': doi,
            **({'ref_doi_correct': doi} if doi else {'correction_supported': False}),
        }

    @staticmethod
    def _only_containing_book_found(book, findings):
        """Report a cited part as unverified because only its book was found.

        The editors of the book say nothing about the authors of the part. A
        source that did not answer keeps its own reason, so the reference is
        checked again.
        """
        finding = next((item for item in findings or [] if item.get('error_type') == 'unverified'),
                       {'error_type': 'unverified', 'error_details': ''})
        reason = finding.get('verification_reason')
        return [
            dict(finding, error_details=(
                f"Only the book \"{book['title']}\" was found under the cited DOI, not the cited part itself. "
                f"{finding.get('error_details') or ''}").strip(),
                verification_reason=reason if reason in ('provider_failure', 'timeout') else 'containing_book_only'),
            *(item for item in findings or [] if item is not finding),
        ]

    def _verify_cited_work(
        self,
        reference: Dict[str, Any],
        force_all_databases: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """Verify a reference, asking Semantic Scholar only when it is needed.

        Semantic Scholar answered HTTP 429 to most requests of a 262-reference
        check. The databases are therefore asked without it first. When the
        resulting verification has no error or warning and at least two of
        them matched, it stands and Semantic Scholar is not asked. In every
        other case the reference is verified with Semantic Scholar taking part
        exactly as before; the other databases' answers are reused, not
        requested again, and no fallback runs before Semantic Scholar was asked.
        """
        if (
            force_all_databases
            or not isinstance(reference, dict)
            or not getattr(self, 'semantic_scholar', None)
        ):
            return self._verify_reference_once(reference, force_all_databases)
        cls = type(self)
        with cls._call_lock:
            cls._call_counter += 1
            token = f'call-{cls._call_counter}'
            answers = cls._call_answers[token] = {}
        try:
            try:
                result = self._verify_reference_once(
                    reference, call_state={self._CALL_KEY: token, self._WITHOUT_S2_KEY: True})
                if self._S2_SUPPRESSED not in answers:
                    return result  # Semantic Scholar had no part in this reference
                reason = self._semantic_scholar_needed(result, answers)
            except self._SemanticScholarNeeded:
                reason = 'no_match'
            if reason is None:
                logger.info(
                    "[DATABASE_TRACE] stage=semantic_scholar_not_needed title=%r confirmed_by=%s",
                    reference.get('title'), self._confirming_databases(answers),
                )
                return result
            logger.info(
                "[DATABASE_TRACE] stage=semantic_scholar_needed title=%r reason=%s",
                reference.get('title'), reason,
            )
            return self._verify_reference_once(
                reference, call_state={self._CALL_KEY: token, self._WITHOUT_S2_KEY: False})
        finally:
            cls._call_answers.pop(token, None)

    @classmethod
    def _confirming_databases(cls, answers: Dict[Any, Any]) -> List[str]:
        """Databases other than Semantic Scholar that matched in this call."""
        return sorted({
            key[0] for key, answer in answers.items()
            if key != cls._S2_SUPPRESSED and key[0] != 'semantic_scholar' and answer[3]
        })

    def _semantic_scholar_needed(self, result, answers) -> Optional[str]:
        """Why the result without Semantic Scholar cannot stand, or None."""
        data, findings, _url = result
        if not isinstance(data, dict):
            return 'no_match'
        if any(not finding.get('info_type') or finding.get('error_type') or finding.get('warning_type')
               for finding in findings or []):
            return 'findings'
        if len(self._confirming_databases(answers)) < self.S2_SKIP_MIN_CONFIRMING_DATABASES:
            return 'fewer_than_two_databases'
        return None

    # These find a work by its title or repeat what the registries hold.
    _NOT_ASKED_BY_IDENTIFIER = (
        'open_library', 'econbiz', 'dnb', 'tib', 'zdb', 'dblp', 'acl_anthology',
        'openreview', 'paperclip', 'springer_nature', 'google_books',
    )

    @staticmethod
    def _identifier_lookup(reference: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Reduce a link the parser read no title for to its DOI or arXiv ID, or return None.

        What the parser left in the fields of an unread entry is not cited
        metadata: the title is the URL or the whole text, the year may be part
        of the arXiv ID. verify_reference_standard compares the printed text.
        """
        unread = is_unread_citation(reference)
        cited_url = reference.get('cited_url') or reference.get('url')
        if not unread and (str(reference.get('title') or '').strip() or not cited_url):
            return None
        doi = extract_cited_doi(reference)
        arxiv_id = linked_arxiv_id(reference)
        if not doi_request_path(doi) and not arxiv_id:
            return None
        if arxiv_id and 'arxiv.org/' in cited_url and not extract_arxiv_id_from_url(cited_url):
            cited_url = f'https://arxiv.org/abs/{arxiv_id}'  # no database reads math.GT/0309136
        return {
            'title': '', 'authors': [] if unread else reference.get('authors'),
            'year': None if unread else reference.get('year'),
            'doi': doi, 'url': cited_url, 'cited_url': cited_url,
            **({'arxiv_id': arxiv_id, 'eprint': f'arXiv:{arxiv_id}'} if arxiv_id else {}),
        }

    def _verify_reference_once(
        self,
        reference: Dict[str, Any],
        force_all_databases: bool = False,
        call_state: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """Verify a reference and apply post-processing checks.

        This is the single entry point used by CLI, WebUI, and bulk paths.
        All verification logic lives here so every mode gets identical results.
        ``call_state`` holds the private entries of verify_reference.
        """
        self._raise_if_cancelled()
        # Repair field swaps before comparisons. This shared entry point is
        # used by CLI, WebUI, and bulk paths, and the fixup is idempotent.
        fixup_reference_fields(reference)
        recover_cited_book_fields(reference)
        from refchecker.utils.reference_metadata import normalize_reference_components
        normalize_reference_components(reference)
        from refchecker.utils.citation_structure import assess_citation_structure, validate_citation_structure
        structure = validate_citation_structure(reference)
        checker = self
        lookup = None if force_all_databases else EnhancedHybridReferenceChecker._identifier_lookup(reference)
        if lookup:
            reference, checker = lookup, copy(self)
            for name in EnhancedHybridReferenceChecker._NOT_ASKED_BY_IDENTIFIER:
                setattr(checker, name, None)
        # Per-call attempts stay separate from the stored citation and from
        # concurrent checks using this checker instance.
        reference = dict(reference, _arxiv_verification_attempts=[], _cited_doi=extract_cited_doi(reference),
                         **(call_state or {}))

        # Configuration tracing is diagnostic only.  Keep it from preventing
        # the verification entry point from reaching its core logic when a
        # lightweight caller supplies just the verifier dependencies.
        try:
            configured_databases = self._configured_database_names()
        except AttributeError:
            configured_databases = []
        logger.info(
            "[DATABASE_TRACE] stage=verification_start title=%r authors=%r year=%r "
            "doi=%r force_all=%s configured=%s",
            reference.get('title'),
            reference.get('authors'),
            reference.get('year'),
            reference.get('doi') or reference.get('DOI'),
            force_all_databases,
            configured_databases,
        )

        if force_all_databases:
            verified_data, errors, url = self._verify_reference_core(
                reference,
                force_all_databases=True,
            )
        else:
            # Keep the default call compatible with lightweight wrappers and
            # tests that implement the original one-argument core contract.
            verified_data, errors, url = checker._verify_reference_core(reference)
        if lookup:
            # What the entry leaves out contradicts nothing.
            left_out = {kind for kind, field in (('title', 'title'), ('author', 'authors'), ('year', 'year'), ('venue', 'venue'))
                        if not reference.get(field)}
            errors = [finding for finding in errors or [] if self._finding_kind(finding) not in left_out]

        self._raise_if_cancelled()
        # Post-process: ArXiv re-verify, independent ArXiv ID check
        verified_data, errors, url = self._postprocess_verification(
            verified_data, errors, url, reference,
        )
        if isinstance(verified_data, dict) and verified_data.get('_verification_basis') != 'arxiv_preprint_fallback':
            verified_data, errors, final_identity = self._admit_candidate(reference, verified_data, errors)
            if verified_data is None:
                errors = [{
                    'error_type': 'unverified',
                    'error_details': f"The returned candidate requires a different source: {final_identity['reason']}.",
                    'metadata_classification': 'candidate_identity_unverified',
                    'correction_supported': False,
                }]
                url = None
        if isinstance(verified_data, dict) and not (
            verified_data.get('_book_edition_assessment') and verified_data.get('_publication_field_assessment')
        ):
            publication = compare_publication_fields(reference, verified_data)
            existing = {self._finding_kind(finding) for finding in errors or []}
            errors = list(errors or []) + [finding for finding in publication['findings']
                                          if finding.get('warning_type') and finding['warning_type'] not in existing]
            verified_data = dict(verified_data, _publication_field_assessment=publication['fields'])
            if publication.get('host_book_assessment') is not None:
                from refchecker.utils.chapter_components import normalize_citation_components
                verified_data['_host_book_assessment'] = publication['host_book_assessment']
                verified_data['_citation_components'] = normalize_citation_components(verified_data, chapter_context=True)
        self._raise_if_cancelled()

        # Cross-attribution: after a primary match lands, ask the
        # secondary signal sources (Paperclip + Wikidata) whether they
        # also have this paper. Stamp the union as `_verified_by` so
        # the FE renders "via Semantic Scholar + Paperclip + Wikidata"
        # instead of single-source attribution. Cheap: Paperclip is a
        # single DOI/title lookup, Wikidata is a single SPARQL — both
        # gated on Paperclip being enabled / Wikidata being reachable.
        if isinstance(verified_data, dict) and verified_data.get('_verification_basis') != 'arxiv_preprint_fallback':
            try:
                self._cross_verify_secondary(verified_data, reference)
            except Exception as e:
                logger.debug("Cross-attribution skipped: %s", e)

        errors = self._require_author_corroboration(reference, verified_data, errors)
        verified_data, errors = assess_citation_structure(reference, verified_data, errors, assessment=structure)
        logger.info(
            "[DATABASE_TRACE] stage=verification_final title=%r status=%s "
            "matched_database=%r matched_checker=%r candidate=%r error_count=%d url=%r",
            reference.get('title'),
            'matched' if isinstance(verified_data, dict) else ('errors_only' if errors else 'not_found'),
            verified_data.get('_matched_database') if isinstance(verified_data, dict) else None,
            verified_data.get('_matched_checker') if isinstance(verified_data, dict) else None,
            self._database_trace_summary(verified_data),
            len(errors or []),
            url,
        )

        return verified_data, errors, url

    @staticmethod
    def _author_surname(name: Any) -> str:
        """Family name of "Given Family" or "Family, Given", without accents."""
        import unicodedata
        text = ' '.join(str(name or '').split())
        text = text.split(',')[0] if ',' in text else (text.split(' ')[-1] if text else '')
        text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
        return re.sub(r'[^a-z]', '', text.casefold())

    def _require_author_corroboration(self, reference, data, findings):
        """A lone database's different spelling of a name is a note, not an error.

        One database writing an author's given name differently ("Thomas M.
        Baumann" for the cited "J. Baumann") or in another script, while every
        family name agrees, is usually that database's own record and not a
        mistake in the citation. Such a finding becomes a note unless Crossref,
        the registry of record, is the matched record or a second independent
        database disagrees with the citation too. A different set of people
        stays an error: in the reviewed 262-reference run those were nearly
        always real citation errors, even when only one database held the work.
        """
        findings = list(findings or [])
        if not isinstance(data, dict) or not any(
            str(finding.get('error_type') or '').startswith('author') for finding in findings
        ):
            return findings
        matched = str(data.get('_matched_database') or data.get('_matched_checker') or '')
        trace = data.get('_evidence_reconciliation') or {}
        disagreeing = {
            re.sub(r'[^a-z]', '', str(label).casefold())
            for label in [matched, *(trace.get('conflicting_sources') or [])]
        } - {''}
        if 'crossref' in re.sub(r'[^a-z]', '', matched.casefold()) or len(disagreeing) >= 2:
            return findings

        all_cited = self._candidate_author_names(reference)
        cited = [name for name in all_cited if not re.fullmatch(r'\s*et\.?\s*al\.?\s*', str(name), re.I)]
        cited_surnames = [self._author_surname(name) for name in cited]
        actual_surnames = [self._author_surname(name) for name in self._candidate_author_names(data)]
        if not cited_surnames or not all(cited_surnames) or not actual_surnames:
            return findings
        if len(cited) != len(all_cited):  # "et al.": compare the names that were printed
            actual_surnames = actual_surnames[:len(cited_surnames)]
        # A name the database holds in another script has no Latin family name
        # to compare; it may stand for exactly one otherwise unmatched cited name.
        other_script = sum(1 for surname in actual_surnames if not surname)
        unmatched = list(cited_surnames)
        for surname in actual_surnames:
            if surname and surname in unmatched:
                unmatched.remove(surname)
            elif surname:
                return findings  # a different person: keep the error
        if len(cited_surnames) != len(actual_surnames) or len(unmatched) != other_script:
            return findings

        source = matched or 'one database'
        reason = (
            f"{source} lists an author in another script; the remaining family names agree."
            if other_script else
            f"{source} writes an author's given name differently; the family names agree."
        )
        result = []
        for finding in findings:
            if not str(finding.get('error_type') or '').startswith('author'):
                result.append(finding)
                continue
            carried = {key: value for key, value in finding.items() if key not in ('error_type', 'error_details')}
            result.append({
                **carried,
                'info_type': 'author_name_variant',
                'info_details': f"{reason} {str(finding.get('error_details') or '').rstrip()}",
                'metadata_classification': 'author_name_variant_single_source',
                'correction_supported': False,
            })
        logger.info(
            "[DATABASE_TRACE] stage=author_corroboration title=%r source=%r decision=name_variant_note",
            reference.get('title'), source,
        )
        return result

    def _cross_verify_secondary(self, verified_data: Dict[str, Any], reference: Dict[str, Any]) -> None:
        """Ask Paperclip + Wikidata whether they also confirm the matched paper.

        The primary verifier already stamped `_matched_database`. This
        adds any secondary confirmations to `_verified_by` so users see
        all sources that independently confirmed the same paper.

        Mutates `verified_data` in place — appending to `_verified_by`.
        Doesn't raise; any source that errors out is silently skipped.
        """
        primary = verified_data.get('_matched_database') or verified_data.get('_matched_checker') or 'verified'
        confirmations = list(verified_data.get('_verified_by') or [])
        confirmations.insert(0, primary)
        assessments = []
        primary_identity = self._assess_candidate_identity(reference, verified_data)
        disputed_primary = primary_identity.get('status') in {
            'wrong_match', 'same_work_identifier_conflict', 'same_work_type_conflict',
        }

        # Canonical DOI for cross-source lookup: prefer the primary
        # verifier's DOI, fall back to the cited DOI.
        doi = (
            verified_data.get('doi')
            or verified_data.get('DOI')
            or (verified_data.get('ids') or {}).get('doi')
            or (verified_data.get('externalIds') or {}).get('DOI')
            or reference.get('doi')
        )
        if isinstance(doi, str):
            doi = doi.strip()
            for prefix in ('https://doi.org/', 'http://doi.org/', 'doi:'):
                if doi.lower().startswith(prefix):
                    doi = doi[len(prefix):]
                    break

        # --- Paperclip cross-check ---
        # Don't re-query when Paperclip WAS the primary source.
        if self.paperclip and 'paperclip' not in primary.lower() and 'Paperclip' != primary:
            try:
                pc_ref = dict(reference)
                if doi:
                    pc_ref['doi'] = doi
                pc_data, pc_errors, _pc_url = self.paperclip.verify_reference(pc_ref)
                assessment = self._assess_source_confirmation(verified_data, pc_data, pc_errors)
                assessment['source'] = 'Paperclip'
                if disputed_primary and assessment['status'] == 'confirmed_same_work':
                    assessment['status'] = 'primary_identity_disputed'
                assessments.append(assessment)
                if assessment['status'] == 'confirmed_same_work':
                    confirmations.append('Paperclip')
            except Exception as e:
                logger.debug("Paperclip cross-check failed: %s", e)

        # --- Wikidata cross-check ---
        # Single SPARQL query: ?work wdt:P356 "<DOI>" — returns a binding
        # iff Wikidata has this paper as an entity. No auth required;
        # short timeout so a slow Wikidata can't drag verification.
        if doi:
            try:
                import requests
                sparql = (
                    'SELECT ?work WHERE { '
                    f'?work wdt:P356 "{doi.upper()}" . '
                    '} LIMIT 1'
                )
                resp = requests.get(
                    'https://query.wikidata.org/sparql',
                    params={'query': sparql, 'format': 'json'},
                    headers={
                        'User-Agent': 'SourceVerifier/0.1.0 (https://github.com/ArioMoniri/refchecker)',
                        'Accept': 'application/sparql-results+json',
                    },
                    timeout=4.0,
                )
                if resp.status_code == 200:
                    bindings = (resp.json().get('results') or {}).get('bindings') or []
                    if bindings:
                        assessments.append({
                            'source': 'Wikidata', 'status': 'identifier_present',
                            'verification_scope': 'identifier_presence',
                            'identifiers': {'doi': doi},
                        })
            except Exception as e:
                logger.debug("Wikidata cross-check failed: %s", e)

        # Dedup-preserve-order. Stamp even on single-confirmation so the
        # FE always has the verified_by list (matches enrichment.py's
        # contract of falling back to [source_label]).
        seen = set()
        deduped = []
        for s in confirmations:
            key = (s or '').strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            deduped.append(s)
        verified_data['_verified_by'] = deduped
        verified_data['_source_confirmation_assessments'] = assessments

    def _assess_source_confirmation(self, primary, candidate, findings):
        """Separate same-work support from discovery and conflicting metadata."""
        identity = self._assess_candidate_identity(primary, candidate)
        blocking = [item for item in findings or [] if
                    (item.get('error_type') or item.get('warning_type'))
                    and not item.get('is_info') and not item.get('info_type')]
        if not isinstance(candidate, dict):
            status = 'not_found'
        elif candidate.get('web_metadata'):
            status = 'unconfirmed_metadata'
        elif identity['status'] != 'same_work':
            status = 'metadata_conflict' if identity['status'] != 'uncertain' else 'unconfirmed_metadata'
        elif blocking:
            status = 'metadata_conflict'
        elif identity.get('matching_identifiers') or (
            (identity.get('title_similarity') or 0) >= 0.9 and identity.get('author_overlap') is True
        ):
            status = 'confirmed_same_work'
        else:
            status = 'unconfirmed_metadata'
        return {
            'status': status, 'verification_scope': 'work_identity', 'identity': identity,
            'provided_fields': [field for field in ('title', 'authors', 'year', 'doi', 'isbn', 'venue')
                                if isinstance(candidate, dict) and candidate.get(field)],
            'conflicts': blocking,
        }

    def _verify_reference_core(
        self,
        reference: Dict[str, Any],
        force_all_databases: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """Core verification logic — parallel API calls + retries + fallbacks."""
        # Normal scans search no database for a URL without a DOI or arXiv ID; the
        # caller reads its page. An explicit "Search all DBs" request must still
        # enter the checker pipeline.
        by_identifier = not force_all_databases and self._identifier_lookup(reference) is not None
        authors = reference.get('authors', [])
        url_reference = "URL Reference" in authors if authors else reference.get('url_reference')
        if url_reference and not force_all_databases and not by_identifier:
            logger.debug("Enhanced Hybrid: Skipping verification for URL reference")
            return None, [], reference.get('cited_url') or reference.get('url')
        
        title = self._coerce_text(reference.get('title', '')).strip()
        cited_url = self._coerce_text(reference.get('cited_url') or reference.get('url'))
        if not title and cited_url and not force_all_databases and not by_identifier:
            logger.debug(f"Enhanced Hybrid: Skipping verification for URL-only reference: {cited_url}")
            return None, [], cited_url
        
        failed_apis = []
        attempted_apis = []
        db_not_found = False
        incomplete_data = None
        local_doi_mismatch_result = None
        forced_best_result = None
        forced_evidence: List[Dict[str, Any]] = []
        cited_doi = extract_cited_doi(reference)
        if cited_doi and cited_doi != reference.get('doi'):
            reference = dict(reference, doi=cited_doi)
        # An ancillary preprint URL does not turn a publication DOI into an
        # ArXiv citation. With an ArXiv DOI or no DOI, keep existing detection.
        is_arxiv = (
            not self._is_publication_doi(cited_doi)
            and self.arxiv_citation
            and self.arxiv_citation.is_arxiv_reference(reference)
        )
        
        arxiv_id = None
        if self._is_publication_doi(cited_doi) and self.arxiv_citation:
            arxiv_id, _ = self.arxiv_citation.extract_arxiv_id(reference)

        def confirms_publication_doi(result):
            data, findings, url = result or (None, [], None)
            if not data or self._candidate_identifiers(data).get('doi') != cited_doi or self._has_doi_mismatch(findings):
                return False
            if data.get('_matched_checker') in {'crossref', 'local_crossref', 'datacite'}:
                return True
            # An aggregate may associate the publisher DOI with the arXiv
            # record's URL or year. Let a DOI registry resolve that conflict.
            from refchecker.utils.url_utils import extract_arxiv_id_from_url
            if any(extract_arxiv_id_from_url(link) for link in (url, data.get('url'))):
                return False
            cited_year = self._coerce_text(reference.get('year')).strip()
            matched_year = self._coerce_text(data.get('year')).strip()
            return not (cited_year.isdigit() and matched_year.isdigit() and cited_year != matched_year)

        def with_registry_and_preprint_fallback(result):
            # Keep the fork's normal priority for existing matches. For a known
            # preprint, give DataCite a chance to confirm the publication DOI
            # before returning evidence for the other version.
            if result is not None and (not arxiv_id or confirms_publication_doi(result)):
                return result
            if doi_request_path(cited_doi) and getattr(self, 'datacite', None) is not None:
                self._append_attempted_api(attempted_apis, 'datacite')
                data, errors, url, success, failure_type, failure_detail = self._try_api(
                    'datacite', self.datacite, reference,
                )
                registry_result = (data, errors, url)
                if success and (not arxiv_id or confirms_publication_doi(registry_result)):
                    return registry_result
                if failure_type not in ('none', 'not_found'):
                    failed_apis.append({
                        'name': 'datacite', 'failure_type': failure_type,
                        'failure_detail': failure_detail,
                    })
            if not arxiv_id:
                return result
            # Compare the known copy, not the publication's DOI or year.
            preprint_url = f'https://arxiv.org/abs/{arxiv_id}'
            preprint_ref = dict(reference, arxiv_id=arxiv_id, doi=None, DOI=None, year=None,
                                url=preprint_url, cited_url=preprint_url)
            self._append_attempted_api(attempted_apis, 'arxiv_citation')
            data, issues, url, success, failure, detail = self._try_api('arxiv_citation', self.arxiv_citation, preprint_ref)
            if failure not in ('none', 'not_found'):
                failed_apis.append({'name': 'arxiv_citation', 'failure_type': failure, 'failure_detail': detail})
            if success and data:
                data, issues, url = self._handle_arxiv_result((data, issues, url), preprint_ref)
                if data:
                    issues = [issue for issue in issues if self._finding_kind(issue) != 'year']
                    return dict(data, _verification_basis='arxiv_preprint_fallback'), [*issues, {
                        'error_type': 'unverified',
                        'error_details': f'Publication DOI {cited_doi} could not be verified; only the arXiv preprint was checked.',
                    }], url
            return result

        pending_result = None
        # ── PHASE 1: Parallel API calls ──
        
        if is_arxiv:
            # For explicit ArXiv refs, the cited ArXiv ID/URL is the source of
            # truth. Verify it before local DB title search so a clean-looking
            # database match cannot hide a wrong cited ArXiv target.
            result = self._verify_arxiv_parallel(reference, failed_apis, attempted_apis)
            if result is not None:
                return self._handle_arxiv_result(result, reference)

            # ArXiv was unavailable or returned no result; fall back to local
            # DB lookups so offline/bulk runs can still verify by metadata.
            for local_key, _, local_checker in self._iter_local_db_checkers():
                self._append_attempted_api(attempted_apis, local_key)
                verified_data, errors, url, success, failure_type, failure_detail = self._try_api(
                    local_key,
                    local_checker,
                    reference,
                )
                if success:
                    if not self._has_major_author_discrepancy(errors):
                        return verified_data, errors, url
                    logger.debug(
                        "Enhanced Hybrid: %s has major author discrepancy for ArXiv ref, falling back to ArXiv citation",
                        local_key,
                    )
                elif failure_type == 'not_found' and local_key == 'local_s2':
                    # Only S2 local DB is treated as "global coverage" for skip-SS optimization.
                    # Other local DBs (OpenAlex/CrossRef/DBLP) are partial and should not suppress
                    # Semantic Scholar API attempts when they return not_found.
                    db_not_found = self._local_db_miss_is_authoritative(local_checker)
                elif failure_type not in ('none', 'not_found'):
                    failed_apis.append({
                        'name': local_key,
                        'instance': local_checker,
                        'failure_type': failure_type,
                        'failure_detail': failure_detail,
                        'active': True,
                    })
        else:
            local_fallback = None
            # Non-ArXiv: try local DB first (instant), then parallel remote APIs
            for local_key, _, local_checker in self._iter_local_db_checkers():
                self._append_attempted_api(attempted_apis, local_key)
                verified_data, errors, url, success, failure_type, failure_detail = self._try_api(
                    local_key,
                    local_checker,
                    reference,
                )
                if success:
                    local_result = (verified_data, errors, url)
                    if force_all_databases or self._book_edition_rank(verified_data) == 2:
                        forced_evidence.append(self._database_evidence(local_key, local_result))
                    # A title match may identify the right work but expose only
                    # its arXiv DOI.  Keep searching configured local databases
                    # and DOI-aware remote sources for the DOI that was actually
                    # cited before accepting that mismatch warning.
                    if (
                        self._should_try_doi_apis_first(reference)
                        and self._has_doi_mismatch(errors)
                    ):
                        local_doi_mismatch_result = local_doi_mismatch_result or (
                            verified_data, errors, url,
                        )
                        logger.debug(
                            "Enhanced Hybrid: %s returned a DOI mismatch; continuing authoritative DOI lookup",
                            local_key,
                        )
                        if force_all_databases:
                            forced_best_result = self._pick_preferred_result(
                                forced_best_result,
                                local_result,
                                reference,
                            )
                        continue
                    if force_all_databases:
                        forced_best_result = self._pick_preferred_result(
                            forced_best_result,
                            local_result,
                            reference,
                        )
                        continue
                    if self._book_edition_rank(verified_data) == 2:
                        continue
                    if (
                        (cited_doi and self.crossref and local_key != 'local_crossref'
                         and not is_book_citation(reference))
                        or (arxiv_id and not confirms_publication_doi(local_result))
                    ):
                        local_fallback = local_result
                        break
                    return verified_data, errors, url
                if failure_type not in ('none', 'not_found'):
                    failed_apis.append({
                        'name': local_key,
                        'instance': local_checker,
                        'failure_type': failure_type,
                        'failure_detail': failure_detail,
                        'active': True,
                    })
                elif failure_type == 'not_found' and local_key == 'local_s2':
                    # See note above: only local_s2 controls skip_ss behavior.
                    db_not_found = self._local_db_miss_is_authoritative(local_checker)
            
            # Skip SS API when the 233M-paper local DB returned not_found —
            # if it's not in the DB, it's almost certainly not on SS either.
            result, incomplete_data = self._verify_non_arxiv_parallel(
                reference,
                failed_apis,
                attempted_apis,
                # In explicit force-all mode we must not suppress Semantic Scholar
                # based on local-DB miss heuristics.
                skip_ss=(db_not_found and not force_all_databases),
                force_all_databases=force_all_databases,
                seed_evidence=forced_evidence,
                local_fallback=local_fallback,
            )
            pending_result = result or (forced_best_result if force_all_databases else None)
            if pending_result is not None and (not arxiv_id or confirms_publication_doi(pending_result)):
                return pending_result
            if local_doi_mismatch_result is not None:
                incomplete_data = incomplete_data or {}
                incomplete_data.setdefault('doi_mismatch', local_doi_mismatch_result)
        
        # Store incomplete results for Phase 3 fallback (thread-safe: returned
        # as local values from _verify_non_arxiv_parallel, not shared state)
        crossref_result = incomplete_data.get('crossref') if incomplete_data else None
        openalex_result = incomplete_data.get('openalex') if incomplete_data else None
        doi_mismatch_result = incomplete_data.get('doi_mismatch') if incomplete_data else None
        parallel_best_result = incomplete_data.get('best') if incomplete_data else None
        
        # PHASE 2: Retry failed APIs if there is no result, or just Crossref
        # if a known preprint would otherwise displace an unconfirmed candidate.
        # Skip retries when the local DB definitively returned not_found —
        # if a paper isn't in a 233M-paper database, retrying throttled
        # remote APIs is almost certainly wasted time and the main cause
        # of verification timeouts.
        if failed_apis and self.local_db and db_not_found:
            logger.debug(f"Enhanced Hybrid: Skipping Phase 2 retries — local DB (233M papers) returned not_found, retrying remote APIs is unlikely to help")
        elif failed_apis:
            logger.debug(f"Enhanced Hybrid: Phase 1 complete, no success. Retrying {len(failed_apis)} failed APIs")
            
            # Sort failed APIs to prioritize Semantic Scholar retries
            retryable_failures = [
                api for api in failed_apis
                if (pending_result is None or api['name'] == 'crossref')
                and api.get('failure_type') in ('api_failure', 'throttled', 'timeout', 'server_error')
                and api.get('active', True)
                and getattr(api['instance'], 'manages_retries', False) is not True
            ]
            semantic_scholar_retries = [api for api in retryable_failures if api['name'] == 'semantic_scholar']
            other_retries = [api for api in retryable_failures if api['name'] != 'semantic_scholar']
            
            # Try other APIs first, then Semantic Scholar with more aggressive retries
            retry_order = other_retries + semantic_scholar_retries
            
            for failed_api in retry_order:
                api_name = failed_api['name']
                api_instance = failed_api['instance']
                failure_type = failed_api['failure_type']

                # Use base delay for first retry of each API
                delay = min(self.retry_base_delay, self.max_retry_delay)
                
                # Add jitter to prevent thundering herd (±25% randomization)
                jitter = delay * 0.25 * (2 * random.random() - 1)
                final_delay = max(0.5, delay + jitter)
                if provider_http.adapter_retry_blocked(api_name, final_delay):
                    continue
                
                logger.debug(f"Enhanced Hybrid: Waiting {final_delay:.1f}s before retrying {api_name} after {failure_type} failure")
                self._emit_database_event(
                    database=api_name, label=self._format_api_name(api_name),
                    status='retry_wait', attempt=2, delay_seconds=round(final_delay, 2),
                )
                self._wait_or_cancel(final_delay)
                with self._api_time_lock:
                    self._api_retry_sleep_time += final_delay
                
                logger.debug(f"Enhanced Hybrid: Retrying {api_name}")
                self._append_attempted_api(attempted_apis, api_name)
                retry_reference = failed_api.get('reference', reference)
                verified_data, errors, url, success, retry_failure_type, retry_failure_detail = self._try_api(
                    api_name, api_instance, retry_reference, is_retry=True,
                )
                if success:
                    logger.debug(f"Enhanced Hybrid: {api_name} succeeded on retry after {failure_type} (delay: {final_delay:.1f}s)")
                    return with_registry_and_preprint_fallback((verified_data, errors, url))

                failed_api['failure_type'] = retry_failure_type
                failed_api['failure_detail'] = retry_failure_detail
                failed_api['active'] = retry_failure_type not in ('none', 'not_found')
                
                # For Semantic Scholar, try additional retries with increasing delays
                if api_name == 'semantic_scholar' and not success:
                    for retry_attempt in range(2):  # Additional 2 retries for Semantic Scholar
                        retry_delay = delay * (self.retry_backoff_factor ** (retry_attempt + 1))
                        retry_delay = min(retry_delay, self.max_retry_delay)
                        retry_jitter = retry_delay * 0.25 * (2 * random.random() - 1)
                        final_retry_delay = max(1.0, retry_delay + retry_jitter)
                        
                        logger.debug(f"Enhanced Hybrid: Additional Semantic Scholar retry {retry_attempt + 2} after {final_retry_delay:.1f}s")
                        self._emit_database_event(
                            database=api_name, label=self._format_api_name(api_name),
                            status='retry_wait', attempt=retry_attempt + 3,
                            delay_seconds=round(final_retry_delay, 2),
                        )
                        self._wait_or_cancel(final_retry_delay)
                        with self._api_time_lock:
                            self._api_retry_sleep_time += final_retry_delay
                        
                        self._append_attempted_api(attempted_apis, api_name)
                        verified_data, errors, url, success, retry_failure_type, retry_failure_detail = self._try_api(api_name, api_instance, reference, is_retry=True)
                        if success:
                            logger.debug(f"Enhanced Hybrid: {api_name} succeeded on retry {retry_attempt + 2} (delay: {final_retry_delay:.1f}s)")
                            return with_registry_and_preprint_fallback((verified_data, errors, url))

                        failed_api['failure_type'] = retry_failure_type
                        failed_api['failure_detail'] = retry_failure_detail
                        failed_api['active'] = retry_failure_type not in ('none', 'not_found')
        
        if pending_result is not None:
            return with_registry_and_preprint_fallback(pending_result)

        # PHASE 3: If all APIs failed or returned incomplete data, use best available incomplete data as fallback
        incomplete_results = [
            r for r in [parallel_best_result, crossref_result, openalex_result, doi_mismatch_result]
            if r is not None
        ]
        if incomplete_results:
            # Prefer CrossRef over OpenAlex for incomplete data (usually more reliable)
            best_incomplete = (
                parallel_best_result
                or crossref_result
                or openalex_result
                or doi_mismatch_result
            )
            logger.debug("Enhanced Hybrid: No complete data found, using incomplete data as fallback")
            return with_registry_and_preprint_fallback(best_incomplete)

        fallback_result = with_registry_and_preprint_fallback(None)
        if fallback_result is not None:
            return fallback_result

        # If all APIs failed, return unverified with source tracking metadata
        locator_outcomes = [api for api in failed_apis if api.get('active', True)
                            and str(api.get('failure_type', '')).startswith('locator_')]
        active_failures = [api for api in failed_apis if api.get('active', True)
                           and not str(api.get('failure_type', '')).startswith('locator_')]
        failed_count = len(active_failures)
        failed_api_names = {api['name'] for api in active_failures}
        unresolved_locator_sources = {item['name'] for item in locator_outcomes
                                      if item['failure_type'] != 'locator_no_match'}
        failure_reason = self._build_unverified_error_details(
            [name for name in attempted_apis if name not in unresolved_locator_sources], active_failures,
        )
        skipped_names = {api['name'] for api in active_failures if api.get('failure_type') == 'provider_paused'}
        sources_checked = sum(api_name not in skipped_names for api_name in attempted_apis)
        sources_negative = len([api_name for api_name in attempted_apis if api_name not in failed_api_names])
        search_finding = {
            'error_type': 'unverified',
            'error_details': failure_reason,
            'verification_reason': 'provider_failure' if active_failures else 'no_match',
            'sources_checked': sources_checked,
            'sources_negative': sources_negative,
        }
        if active_failures:
            search_finding['sources_failed'] = sorted(failed_api_names)
        if locator_outcomes:
            outcome = min(locator_outcomes, key=lambda item: {
                'locator_collision': 0, 'locator_ambiguous': 1, 'locator_no_match': 2,
            }.get(item['failure_type'], 3))
            diagnostics = outcome.get('findings') or []
            diagnostic = diagnostics[0] if diagnostics else {}
            search_finding['verification_reason'] = outcome['failure_type']
            if diagnostic.get('locator_recovery'):
                search_finding['locator_recovery'] = diagnostic['locator_recovery']
            if outcome.get('failure_detail'):
                search_finding['error_details'] = outcome['failure_detail'] + ' ' + failure_reason
            unresolved = {item['name'] for item in locator_outcomes
                          if item['failure_type'] != 'locator_no_match'}
            search_finding['sources_negative'] = sum(
                name not in failed_api_names and name not in unresolved for name in attempted_apis
            )
        
        if failed_count > 0:
            logger.debug("Enhanced Hybrid: %d unavailable sources after %d checker lookups", failed_count, sources_checked)
        else:
            logger.debug("Enhanced Hybrid: All available APIs failed to verify reference")
        
        # PHASE 4: If the reference has a URL, try web page verification as final fallback.
        # Only use cited URLs here; a bare DOI is not a web crawl target.
        # This handles non-academic references (websites, datasets, tools) whose
        # cited URL is valid and contains the reference title.
        web_url = reference.get('cited_url') or reference.get('url', '')
        if web_url and web_url.startswith('http') and not by_identifier:
            try:
                from refchecker.checkers.webpage_checker import WebPageChecker
                # In a scan the page obeys the deadline and cancellation of the check and the cooldown
                # of its site. A cited OpenReview page is also one more request to that provider.
                in_scan = provider_http.scan_retry_after_is_tracked()
                openreview_page = in_scan and provider_http.page_provider(
                    WebPageChecker.reference_url(reference)) == 'openreview'
                webpage_checker = WebPageChecker(within_scope=in_scan)
                with provider_http.request_scope(check_cancelled=self._raise_if_cancelled if in_scan else None):
                    wp_data, wp_errors, wp_url = webpage_checker.verify_raw_url_for_unverified_reference(reference)
                if wp_data:
                    from refchecker.utils.url_utils import extract_arxiv_id_from_url
                    final_url = (wp_data.get('web_metadata') or {}).get('final_url')
                    if self._is_publication_doi(cited_doi) and any(
                        extract_arxiv_id_from_url(link) for link in (web_url, wp_url, final_url)
                    ):
                        return None, [search_finding], wp_url
                    logger.debug(f"Enhanced Hybrid: Web page verification succeeded for {web_url}")
                    return wp_data, wp_errors, wp_url
                if not wp_errors:
                    return None, [search_finding], wp_url
                web_finding = wp_errors[0]
                subreason = web_finding.get('error_details', '')
                if (in_scan and search_finding['verification_reason'] == 'provider_failure'
                        and 'URL references paper' not in subreason):
                    # A source did not answer. The page may confirm the paper, but a page
                    # that is unreadable or does not match must not replace that failure:
                    # the row stays unavailable and the scan checks it again. That the page asks
                    # for a login or blocks access is kept as a hint for the user.
                    if web_finding.get('requires_authentication'):
                        return None, [search_finding, web_finding], wp_url
                    if web_finding.get('access_failure_type') == 'access_blocked':
                        hint = self._url_failure_message(subreason, web_url, 'access_blocked')
                        search_finding['error_details'] = f"{failure_reason.rstrip('.')}. {hint}"
                    return None, [search_finding], wp_url
                if web_finding.get('requires_authentication'):
                    return None, wp_errors, wp_url
                if web_finding.get('verification_reason') == 'url_access_failed':
                    details = self._url_failure_message(
                        web_finding['error_details'], web_url, web_finding.get('access_failure_type'),
                    )
                    if not web_finding.get('access_failure_type') and web_finding.get('http_status') is not None:
                        details += f" (HTTP {web_finding['http_status']})"
                    return None, [{
                        **search_finding,
                        **web_finding,
                        'error_details': f'{details}. {failure_reason}',
                    }], wp_url
                return None, [search_finding, {
                    'error_type': 'unverified' if 'URL references paper' in subreason else 'url',
                    'error_details': self._url_failure_message(subreason, web_url),
                }], wp_url
            except VerificationCancelled:
                raise
            except (provider_http.DeadlineReached, provider_http.RateLimited) as exc:
                # The page was not asked or had no time to answer; that is no finding about it.
                logger.debug("Enhanced Hybrid: Cited page not available to this check: %s", exc)
                answered = [name for name in attempted_apis if name not in unresolved_locator_sources]
                if openreview_page and 'openreview' in answered:
                    # Its page was still to be asked, so OpenReview is no source without a match.
                    answered.remove('openreview')
                searched = self._build_unverified_error_details(answered, active_failures)
                search_finding.update(
                    sources_negative=sum(name not in failed_api_names for name in answered),
                    error_details=search_finding['error_details'].removesuffix(failure_reason) + searched,
                )
                if search_finding['verification_reason'] in ('no_match', 'locator_no_match'):
                    # The page could still have confirmed the paper, so the search is not complete:
                    # the row stays unavailable and the scan checks it again.
                    if isinstance(exc, provider_http.DeadlineReached):
                        reason, cause = 'timeout', 'Verification timed out before the cited page answered.'
                    else:
                        reason, cause = 'provider_failure', (
                            'The cited page was not requested while OpenReview limits requests (HTTP 429).'
                            if openreview_page else PAGE_NOT_REQUESTED)
                    search_finding.update(
                        verification_reason=reason,
                        error_details=f"{cause} {search_finding['error_details']}",
                    )
                    if openreview_page:
                        # The recheck waits for the cooldowns of the sources named here.
                        search_finding.setdefault('sources_failed', ['openreview'])
            except Exception as exc:
                logger.debug(f"Enhanced Hybrid: Web page verification failed: {exc}")

        conflict = self._locator_title_conflict_finding(reference, search_finding)
        if conflict:
            return None, [search_finding, conflict], None
        return None, [search_finding], None
    
    def _try_openreview_search(self, reference: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str], bool, str, str]:
        """
        Try to verify reference using OpenReview search
        
        Returns:
            Tuple of (verified_data, errors, url, success, failure_type, failure_detail)
        """
        if not self.openreview:
            return None, [], None, False, 'none', ''
        
        start_time = time.time()
        failure_type = 'none'
        
        try:
            verified_data, errors, url = self.openreview.verify_reference_by_search(reference)
            duration = time.time() - start_time
            
            # Consider it successful if we found data or verification errors
            success = verified_data is not None or len(errors) > 0
            self._update_api_stats('openreview', success, duration)
            
            if success:
                original_candidate = verified_data
                verified_data, errors, identity = self._admit_candidate(
                    reference, verified_data, errors, 'openreview',
                )
                if original_candidate is not None and verified_data is None:
                    return None, [], None, False, 'not_found', ''
                verified_data = self._annotate_match_source(verified_data, 'openreview', self.openreview)
                logger.debug(f"Enhanced Hybrid: OpenReview search successful in {duration:.2f}s, URL: {url}")
                return verified_data, errors, url, True, 'none', ''
            else:
                logger.debug(f"Enhanced Hybrid: OpenReview search found no results in {duration:.2f}s")
                return None, [], None, False, 'not_found', ''
                
        except VerificationCancelled:
            raise
        except requests.exceptions.Timeout as e:
            duration = time.time() - start_time
            self._update_api_stats('openreview', False, duration)
            failure_type = 'deadline' if isinstance(e, provider_http.DeadlineReached) else 'timeout'
            logger.debug(f"Enhanced Hybrid: OpenReview search timed out in {duration:.2f}s: {e}")
            return None, [], None, False, failure_type, self._format_failure_detail(
                'openreview',
                failure_type,
                str(e) or None,
            )
            
        except requests.exceptions.RequestException as e:
            duration = time.time() - start_time
            self._update_api_stats('openreview', False, duration)
            
            # Check if it's a rate limiting error
            if hasattr(e, 'response') and e.response is not None:
                if e.response.status_code in [429, 503]:
                    failure_type = 'throttled'
                elif e.response.status_code >= 500:
                    failure_type = 'server_error'
                else:
                    failure_type = 'other'
            else:
                failure_type = 'other'
            
            logger.debug(f"Enhanced Hybrid: OpenReview search failed in {duration:.2f}s: {type(e).__name__}: {e}")
            return None, [], None, False, failure_type, self._format_failure_detail(
                'openreview',
                failure_type,
                str(e) or None,
            )
            
        except Exception as e:
            duration = time.time() - start_time
            self._update_api_stats('openreview', False, duration)
            failure_type = 'other'
            logger.debug(f"Enhanced Hybrid: OpenReview search error in {duration:.2f}s: {type(e).__name__}: {e}")
            return None, [], None, False, failure_type, self._format_failure_detail(
                'openreview',
                failure_type,
                str(e) or None,
            )
    
    def get_performance_stats(self) -> Dict[str, Any]:
        """
        Get performance statistics for all APIs
        
        Returns:
            Dictionary with performance statistics
        """
        stats = {}
        for api_name, api_stats in self.api_stats.items():
            total_calls = api_stats['success'] + api_stats['failure']
            if total_calls > 0:
                success_rate = api_stats['success'] / total_calls
                stats[api_name] = {
                    'success_rate': success_rate,
                    'total_calls': total_calls,
                    'avg_time': api_stats['avg_time'],
                    'success_count': api_stats['success'],
                    'failure_count': api_stats['failure']
                }
            else:
                stats[api_name] = {
                    'success_rate': 0,
                    'total_calls': 0,
                    'avg_time': 0,
                    'success_count': 0,
                    'failure_count': 0
                }
        return stats
    
    def log_performance_summary(self):
        """Log a summary of API performance statistics (only if debug mode is enabled)"""
        if not self.debug_mode:
            return
            
        stats = self.get_performance_stats()
        logger.info("Enhanced Hybrid API Performance Summary:")
        for api_name, api_stats in stats.items():
            if api_stats['total_calls'] > 0:
                logger.info(f"  {api_name}: {api_stats['success_rate']:.2%} success rate, "
                           f"{api_stats['total_calls']} calls, {api_stats['avg_time']:.2f}s avg")
            else:
                logger.info(f"  {api_name}: not used")
    
    def normalize_paper_title(self, title: str) -> str:
        """
        Normalize paper title for comparison (delegates to Semantic Scholar checker)
        """
        if self.semantic_scholar:
            return self.semantic_scholar.normalize_paper_title(title)
        else:
            # Use the centralized normalization function from text_utils
            from refchecker.utils.text_utils import normalize_paper_title as normalize_title
            return normalize_title(title)
    
    def compare_authors(self, cited_authors: List[str], correct_authors: List[Any]) -> Tuple[bool, str]:
        """
        Compare author lists (delegates to shared utility)
        """
        from refchecker.utils.text_utils import compare_authors
        return compare_authors(cited_authors, correct_authors)

# Backward compatibility alias
HybridReferenceChecker = EnhancedHybridReferenceChecker
