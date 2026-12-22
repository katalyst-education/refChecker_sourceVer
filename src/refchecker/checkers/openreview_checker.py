#!/usr/bin/env python3
"""
OpenReview API Client for Reference Verification

This module provides functionality to verify references from OpenReview papers.
OpenReview is a platform for open peer review in machine learning conferences
like ICLR, ICML, AISTATS, UAI, and CoRL.

Usage:
    from openreview_checker import OpenReviewReferenceChecker
    
    # Initialize the checker
    checker = OpenReviewReferenceChecker()
    
    # Verify a reference
    reference = {
        'title': 'Title of the paper',
        'authors': ['Author 1', 'Author 2'],
        'year': 2024,
        'url': 'https://openreview.net/forum?id=ZG3RaNIsO8',
        'raw_text': 'Full citation text'
    }
    
    verified_data, errors, url = checker.verify_reference(reference)
"""

import math
import requests
import time
import logging
import re
import json
from typing import Dict, List, Tuple, Optional, Any, Union
from urllib.parse import urlparse, parse_qs
from bs4 import BeautifulSoup
from refchecker.checkers.provider_retry import ProviderRetryPolicy, ProviderUnavailable, retry_after_seconds
from refchecker.checkers.webpage_checker import WebPageChecker
from refchecker.utils import provider_http
from refchecker.utils.text_utils import (
    normalize_text, clean_title_basic, is_name_match, 
    calculate_title_similarity, compare_authors, 
    clean_title_for_search, are_venues_substantially_different,
    is_year_substantially_different, strip_latex_commands,
    compare_titles_with_latex_cleaning
)

# Set up logging
logger = logging.getLogger(__name__)

OPENREVIEW_VENUE_ALIASES = {
    'iclr': 'ICLR',
    'icml': 'ICML',
    'aistats': 'AISTATS',
}

OPENREVIEW_SPECIAL_VENUES = {
    'aistats': {
        'series': 'AISTATS',
        'group_id_template': 'aistats.org/AISTATS/{year}/Conference',
        'submission_invitation_template': 'aistats.org/AISTATS/{year}/Conference/-/Submission',
        'accepted_venue_template': 'AISTATS {year} Conference',
        'alternate_venue_templates': [
            'AISTATS {year} Conference',
            'AISTATS {year}',
        ],
    },
    'uai': {
        'series': 'UAI',
        'group_id_template': 'auai.org/UAI/{year}/Conference',
        'submission_invitation_template': 'auai.org/UAI/{year}/Conference/-/Submission',
        'accepted_venue_template': 'UAI {year} Conference',
        'alternate_venue_templates': [
            'UAI {year} Conference',
            'UAI {year}',
        ],
    },
    'corl': {
        'series': 'CoRL',
        'group_id_template': 'robot-learning.org/CoRL/{year}/Conference',
        'submission_invitation_template': 'robot-learning.org/CoRL/{year}/Conference/-/Submission',
        'accepted_venue_template': 'CoRL {year} Conference',
        'alternate_venue_templates': [
            'CoRL {year} Conference',
            'CoRL {year}',
        ],
    },
}

OPENREVIEW_SUPPORTED_VENUE_PREFIXES = tuple(
    sorted(set(OPENREVIEW_VENUE_ALIASES) | set(OPENREVIEW_SPECIAL_VENUES))
)

class OpenReviewReferenceChecker:
    """
    A class to verify references using OpenReview
    """
    
    # A longer Retry-After is not waited for; the lookup ends as rate limited.
    MAX_RETRY_DELAY = ProviderRetryPolicy.MAX_RETRY_DELAY

    def __init__(self, request_delay: float = 1.0, *, wait=None, check_cancelled=None):
        """
        Initialize the OpenReview client
        
        Args:
            request_delay: Delay between requests to be respectful to OpenReview servers
            wait: Called with the seconds to wait before a request or a retry.
                A caller passes a cancellable wait; the default sleeps.
            check_cancelled: Raise if the lookup has been cancelled, even when no wait is needed.
        """
        self._wait = wait
        self._check_cancelled = check_cancelled
        self.base_url = "https://openreview.net"
        self.api_url = "https://api.openreview.net"
        self.api_v2_url = "https://api2.openreview.net"
        self.request_delay = request_delay
        self.last_request_time = 0
        
        # Session for connection pooling
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'SourceVerifier/0.1.0 (https://github.com/markrussinovich/refchecker)',
            'Accept': 'application/json',
        })

    @staticmethod
    def parse_venue_spec(venue_spec: str) -> Dict[str, Any]:
        """Parse a shorthand venue spec like 'iclr2024' or 'aistats-2025'."""
        spec = (venue_spec or '').strip()
        if not spec:
            raise ValueError('OpenReview venue spec cannot be empty')

        match = re.fullmatch(r'([A-Za-z]+)[\s_-]*(20\d{2})', spec)
        if not match:
            raise ValueError(
                f"Unsupported OpenReview venue spec '{venue_spec}'. Use values like 'iclr2024' or 'neurips-2023'."
            )

        venue_key = match.group(1).lower()
        year = int(match.group(2))
        special_config = OPENREVIEW_SPECIAL_VENUES.get(venue_key)
        if special_config:
            series = special_config['series']
            return {
                'series': series,
                'year': year,
                'accepted_venue': special_config['accepted_venue_template'].format(year=year),
                'alternate_venues': [
                    template.format(year=year) for template in special_config['alternate_venue_templates']
                ],
                'group_id': special_config['group_id_template'].format(year=year),
                'submission_invitation': special_config['submission_invitation_template'].format(year=year),
                'slug': f"{series.lower().replace(' ', '')}{year}",
                'display_name': f'{series} {year}',
            }

        venue_name = OPENREVIEW_VENUE_ALIASES.get(venue_key)
        if not venue_name:
            supported = ', '.join(OPENREVIEW_SUPPORTED_VENUE_PREFIXES)
            raise ValueError(
                f"Unsupported OpenReview venue '{match.group(1)}'. Supported prefixes: {supported}."
            )

        cc_name = 'NeurIPS' if venue_name == 'NeurIPS' else venue_name
        return {
            'series': venue_name,
            'year': year,
            'accepted_venue': f'{venue_name} {year} Conference',
            'alternate_venues': [
                f'{venue_name} {year} Conference',
                f'{venue_name} {year}',
            ],
            'group_id': f'{cc_name}.cc/{year}/Conference',
            'submission_invitation': f'{cc_name}.cc/{year}/Conference/-/Submission',
            'slug': f"{venue_name.lower().replace(' ', '')}{year}",
            'display_name': f'{venue_name} {year}',
        }

    def get_conference_metadata(self, venue_spec: str) -> Dict[str, Any]:
        """Load conference metadata from the OpenReview group definition."""
        venue_info = self.parse_venue_spec(venue_spec)
        response = self._respectful_request(
            f"{self.api_url}/groups",
            params={'id': venue_info['group_id']},
        )
        if not response or response.status_code != 200:
            raise ValueError(f"Could not load OpenReview conference metadata for {venue_info['display_name']}")

        try:
            groups = response.json().get('groups', [])
        except json.JSONDecodeError as exc:
            raise ValueError(f"Failed to parse OpenReview conference metadata for {venue_info['display_name']}: {exc}") from exc

        if not groups:
            raise ValueError(f"OpenReview conference group not found for {venue_info['display_name']}")

        content = groups[0].get('content', {})
        venue_info.update({
            'submission_id': self._extract_content_value(content.get('submission_id')) or venue_info['submission_invitation'],
            'submission_venue_id': self._extract_content_value(content.get('submission_venue_id')),
            'withdrawn_venue_id': self._extract_content_value(content.get('withdrawn_venue_id')),
            'desk_rejected_venue_id': self._extract_content_value(content.get('desk_rejected_venue_id')),
            'rejected_venue_id': self._extract_content_value(content.get('rejected_venue_id')),
            'decision_heading_map': self._extract_content_value(content.get('decision_heading_map'), {}) or {},
            'public_submissions': bool(self._extract_content_value(content.get('public_submissions'), False)),
        })
        return venue_info
    
    @staticmethod
    def is_openreview_url(url: str) -> bool:
        """
        Check if URL is from OpenReview
        
        Args:
            url: URL to check, with or without its scheme
            
        Returns:
            True if its host is OpenReview's; a lookalike or unparsable URL is not
        """
        url = (url or '').strip()
        try:
            host = (urlparse(url if '://' in url else f'//{url}').hostname or '').rstrip('.')
        except ValueError:
            return False
        return host == 'openreview.net' or host.endswith('.openreview.net')

    def _cited_openreview_url(self, reference: Dict[str, Any]) -> Optional[str]:
        """The OpenReview link of a reference; its web URL is the one the page fallback requests."""
        for url in (WebPageChecker.reference_url(reference), reference.get('openreview_url'), reference.get('link')):
            if url and self.is_openreview_url(url):
                return url.strip()
        return None

    def is_openreview_reference(self, reference: Dict[str, Any]) -> bool:
        """
        Determine if this reference is from OpenReview based on URL patterns
        
        Args:
            reference: Reference dictionary to check
            
        Returns:
            True if reference appears to be from OpenReview
        """
        if self._cited_openreview_url(reference) or self.is_openreview_url(reference.get('venue_url', '')):
            return True
        
        # Check raw text for OpenReview URLs  
        raw_text = reference.get('raw_text', '')
        if raw_text and 'openreview.net' in raw_text.lower():
            return True
            
        return False
    
    def extract_paper_id(self, url: str) -> Optional[str]:
        """
        Extract paper ID from OpenReview URL
        
        Args:
            url: OpenReview URL
            
        Returns:
            Paper ID if found, None otherwise
        """
        if not self.is_openreview_url(url):
            return None
        
        # Handle different OpenReview URL formats:
        # https://openreview.net/forum?id=ZG3RaNIsO8
        # https://openreview.net/pdf?id=ZG3RaNIsO8
        # https://openreview.net/forum?id=ZG3RaNIsO8&noteId=...
        
        parsed = urlparse(url)
        query_params = parse_qs(parsed.query)
        
        if 'id' in query_params:
            return query_params['id'][0]
        
        # Also check path-based URLs (if they exist)
        path_match = re.search(r'/(?:forum|pdf|notes)/([A-Za-z0-9_-]+)', parsed.path)
        if path_match:
            return path_match.group(1)
        
        return None
    
    def _pause(self, seconds: float) -> None:
        # time.sleep is looked up here so that the default stays replaceable.
        provider_http.wait_within_scope(seconds, wait=self._wait or time.sleep)

    @staticmethod
    def _retry_after(response: requests.Response) -> float:
        return retry_after_seconds(response, 0.0)

    def _raise_if_long_pause_requested(self, response: Optional[requests.Response]) -> None:
        if response is None or response.status_code != 429:
            return
        pause = self._retry_after(response)
        if pause > self.MAX_RETRY_DELAY:
            raise ProviderUnavailable(
                f'OpenReview rate limited requests. Retry after {math.ceil(pause)}s', http_status=429)

    def _respectful_request(self, url: str, **kwargs) -> Optional[requests.Response]:
        """Make a respectful HTTP request with rate limiting"""
        max_attempts = kwargs.pop('max_attempts', 4)
        timeout = kwargs.pop('timeout', 15)
        method = kwargs.pop('method', 'get')

        for attempt in range(max_attempts):
            current_time = time.time()
            time_since_last = current_time - self.last_request_time

            if time_since_last < self.request_delay:
                provider_http.adapter_request_timeout('openreview', timeout)
                if self._check_cancelled is not None:
                    self._check_cancelled()
                self._pause(self.request_delay - time_since_last)

            logger.debug(f"Making request to: {url}")
            if self._check_cancelled is not None:
                self._check_cancelled()
            request_timeout = provider_http.adapter_request_timeout('openreview', timeout)
            try:
                response = getattr(self.session, method)(url, timeout=request_timeout, **kwargs)
            except requests.exceptions.RequestException as e:
                logger.debug(f"Request failed for {url}: {type(e).__name__}: {e}")
                if attempt == max_attempts - 1:
                    return None
                self._pause(max(1.0, self.request_delay) * (attempt + 1))
                continue

            self.last_request_time = time.time()
            logger.debug(f"Request successful: {response.status_code}")
            provider_http.note_scan_retry_after('openreview', response)
            if self.requires_browser_verification(response) or response.status_code not in (429, 403):
                return response
            if attempt == max_attempts - 1:
                return response

            retry_after = self._retry_after(response)
            if retry_after > self.MAX_RETRY_DELAY:
                # Not waited for: the caller gets the 429 at once.
                logger.debug(f"OpenReview asked to retry after {retry_after:.0f}s; giving up on {url}")
                return response
            backoff = max(retry_after, max(1.0, self.request_delay) * (2 ** attempt))
            logger.debug(f"OpenReview rate limited request to {url}; retrying in {backoff:.1f}s")
            self._pause(backoff)

        return None

    def _extract_content_value(self, value: Any, default: Any = None) -> Any:
        """Normalize OpenReview content fields across legacy and value-wrapped payloads."""
        if value is None:
            return default
        if isinstance(value, dict):
            if 'value' in value:
                return value['value']
            if 'values' in value:
                return value['values']
            return default
        return value

    def _fetch_notes_page(self, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Fetch a single page of notes from the OpenReview API."""
        response = self._respectful_request(f'{self.api_v2_url}/notes/search', method='post', json=params,
                                            allow_redirects=False)
        if response is not None and response.status_code == 200:
            return self.parse_notes_response(response)
        for api_base in (self.api_v2_url, self.api_url):
            response = self._respectful_request(f"{api_base}/notes", params=params)
            if not response or response.status_code != 200:
                logger.debug(
                    "OpenReview notes request failed for %s params %s: %s",
                    api_base,
                    params,
                    response.status_code if response else 'No response',
                )
                continue

            try:
                data = response.json()
            except json.JSONDecodeError as exc:
                logger.debug(f'Failed to decode OpenReview notes response from {api_base}: {exc}')
                continue

            return data.get('notes', []) or []

        return []

    def _fetch_all_notes(self, params: Dict[str, Any], page_size: int = 1000) -> List[Dict[str, Any]]:
        """Fetch paginated OpenReview notes until exhaustion."""
        notes = []
        offset = 0

        while True:
            page_params = dict(params)
            page_params['limit'] = page_size
            page_params['offset'] = offset
            batch = self._fetch_notes_page(page_params)
            if not batch:
                break

            notes.extend(batch)
            if len(batch) < page_size:
                break

            offset += len(batch)

        return notes

    def _scrape_submission_listing(self, venue_id: str, max_results: Optional[int] = None) -> List[Dict[str, Any]]:
        """Scrape the public OpenReview submissions listing when note APIs are unavailable."""
        papers = []
        seen_ids = set()
        page = 1

        while True:
            response = self._respectful_request(
                f"{self.base_url}/submissions",
                params={'venue': venue_id, 'page': page},
            )
            if not response or response.status_code != 200:
                break

            soup = BeautifulSoup(response.text, 'html.parser')
            page_ids = []
            for link in soup.select('a[href*="/forum?id="]'):
                href = (link.get('href') or '').strip()
                forum_url = href if href.startswith('http') else f'{self.base_url}{href}'
                paper_id = self.extract_paper_id(forum_url)
                if not paper_id or paper_id in seen_ids:
                    continue

                seen_ids.add(paper_id)
                page_ids.append(paper_id)
                papers.append({
                    'id': paper_id,
                    'title': link.get_text(strip=True),
                    'forum_url': forum_url,
                    'source': 'openreview_submissions_page',
                })
                if max_results is not None and len(papers) >= max_results:
                    return papers

            if not page_ids:
                break

            page += 1

        return papers

    def _accepted_venue_names(self, conference_info: Dict[str, Any]) -> set[str]:
        """Return accepted venue labels from conference decision metadata."""
        decision_heading_map = conference_info.get('decision_heading_map') or {}
        accepted = set()
        for venue_name, label in decision_heading_map.items():
            label_text = str(label or '').strip().lower()
            venue_text = str(venue_name or '').strip().lower()
            if not venue_text:
                continue
            if 'reject' in label_text or 'submitted to' in venue_text:
                continue
            accepted.add(venue_text)
        if conference_info.get('accepted_venue'):
            accepted.add(str(conference_info['accepted_venue']).strip().lower())
        return accepted

    def _is_accepted_submission(self, metadata: Dict[str, Any], conference_info: Dict[str, Any]) -> bool:
        """Classify a submission note as accepted using conference metadata."""
        venue = str(metadata.get('venue') or '').strip().lower()
        venue_id = str(metadata.get('venueid') or '').strip()

        if venue and venue in self._accepted_venue_names(conference_info):
            return True

        rejected_ids = {
            str(conference_info.get('submission_venue_id') or '').strip(),
            str(conference_info.get('withdrawn_venue_id') or '').strip(),
            str(conference_info.get('desk_rejected_venue_id') or '').strip(),
            str(conference_info.get('rejected_venue_id') or '').strip(),
        }
        rejected_ids.discard('')

        if venue_id and venue_id in rejected_ids:
            return False

        if venue and venue.startswith('submitted to '):
            return False
        if 'withdrawn' in venue or 'rejected' in venue:
            return False

        return bool(venue)

    def list_conference_papers(
        self,
        venue_spec: str,
        status: str = 'accepted',
        max_results: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """List public conference papers for an OpenReview venue shorthand."""
        normalized_status = (status or 'accepted').strip().lower()
        if normalized_status not in {'accepted', 'submitted'}:
            raise ValueError("OpenReview status must be 'accepted' or 'submitted'")

        conference_info = self.get_conference_metadata(venue_spec)
        notes = self._fetch_all_notes({'invitation': conference_info['submission_id']})

        papers = []
        seen_ids = set()
        for note in notes:
            metadata = self._parse_api_response(note)
            paper_id = metadata.get('id')
            if not paper_id or paper_id in seen_ids:
                continue

            if normalized_status == 'accepted' and not self._is_accepted_submission(metadata, conference_info):
                continue

            seen_ids.add(paper_id)
            papers.append(metadata)
            if max_results is not None and len(papers) >= max_results:
                break

        logger.debug(
            "OpenReview conference lookup for %s status=%s returned %d papers",
            conference_info['display_name'],
            normalized_status,
            len(papers),
        )

        if papers or normalized_status != 'submitted':
            return papers

        scraped_papers = self._scrape_submission_listing(
            conference_info['group_id'],
            max_results=max_results,
        )
        logger.debug(
            "OpenReview submissions page scrape for %s returned %d papers",
            conference_info['display_name'],
            len(scraped_papers),
        )
        return scraped_papers

        return papers

    def list_accepted_papers(self, venue_spec: str, max_results: Optional[int] = None) -> List[Dict[str, Any]]:
        """Backward-compatible wrapper for accepted conference papers."""
        return self.list_conference_papers(venue_spec, status='accepted', max_results=max_results)
    
    def get_paper_metadata(self, paper_id: str) -> Optional[Dict[str, Any]]:
        from refchecker.utils.cache_utils import cached_api_response, cache_api_response
        hit = cached_api_response(getattr(self, 'cache_dir', None), 'openreview', 'get_metadata', paper_id)
        if hit is not None:
            return hit
        result = self._get_paper_metadata_uncached(paper_id)
        cache_api_response(getattr(self, 'cache_dir', None), 'openreview', 'get_metadata', paper_id, result)
        return result

    def _get_paper_metadata_uncached(self, paper_id: str) -> Optional[Dict[str, Any]]:
        # The documented v2 search API supports exact IDs as a read-only POST.
        # It also reads records whose /notes GET route requires a challenge.
        url, payload = self.metadata_request(paper_id)
        response = self._respectful_request(url, method='post', json=payload, allow_redirects=False)
        self._raise_if_long_pause_requested(response)
        responses = [response] if response is not None else []
        answered, metadata = self._read_id_response(response, paper_id)
        if metadata is not None:
            return metadata

        # Try API endpoints (v2 first, then v1)
        for api_base in (self.api_v2_url, self.api_url):
            api_url = f"{api_base}/notes?id={paper_id}"
            response = self._respectful_request(api_url, allow_redirects=False)
            self._raise_if_long_pause_requested(response)
            if response is not None:
                responses.append(response)

            endpoint_answered, metadata = self._read_id_response(response, paper_id)
            if metadata is not None:
                return metadata
            answered = answered or endpoint_answered

        # Fall back to web scraping
        forum_url = f"{self.base_url}/forum?id={paper_id}"
        response = self._respectful_request(forum_url, allow_redirects=False)
        self._raise_if_long_pause_requested(response)
        if response is not None:
            responses.append(response)

        if response is not None and response.status_code == 200:
            metadata = self._parse_web_page(response.text, forum_url)
            if metadata.get('title'):
                return metadata

        if any(self.requires_browser_verification(item) for item in responses):
            raise self._lookup_failure(responses)
        # A 200 only answers the ID lookup if we could read the notes.
        if answered or any(item.status_code == 404 for item in responses):
            return None
        raise self._lookup_failure(responses)

    def _read_id_response(
        self, response: Optional[requests.Response], paper_id: str,
    ) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """Return whether the notes answered the query, and any matching metadata."""
        if response is None or response.status_code != 200:
            return False, None
        try:
            notes = self.parse_notes_response(response)
        except ValueError:
            return False, None

        answered = True
        for note in notes:
            note_id = note.get('id')
            if not isinstance(note_id, str) or not note_id.strip():
                answered = False
            elif note_id == paper_id:
                try:
                    metadata = self._parse_api_response(note)
                except (ValueError, AttributeError, TypeError):
                    answered = False
                    continue
                if metadata['title']:
                    return True, metadata
                answered = False
        return answered, None

    def _lookup_failure(self, responses: List[requests.Response]) -> ProviderUnavailable:
        if any(self.requires_browser_verification(item) for item in responses):
            return ProviderUnavailable('OpenReview requires browser verification for this connection.', http_status=403)
        statuses = [item.status_code for item in responses]
        if 429 in statuses:
            return ProviderUnavailable('OpenReview rate limited requests (HTTP 429).', http_status=429)
        failed_statuses = [status for status in statuses if status != 200]
        if failed_statuses:
            status = failed_statuses[-1]
            return ProviderUnavailable(f'OpenReview request failed (HTTP {status}).', http_status=status)
        if statuses:
            return ProviderUnavailable('OpenReview returned an unreadable response (HTTP 200).', http_status=200)
        return ProviderUnavailable('OpenReview did not answer (timeout or connection failure).')

    def metadata_request(self, paper_id: str) -> Tuple[str, Dict[str, Any]]:
        """Shared exact-ID request used by the regular and health lookups."""
        return f'{self.api_v2_url}/notes/search', {'ids': [paper_id], 'limit': 1}

    @staticmethod
    def requires_browser_verification(response: requests.Response) -> bool:
        if 300 <= response.status_code < 400:
            return urlparse(response.headers.get('Location', '')).path.startswith('/challenge')
        if response.status_code == 403:
            if not isinstance(getattr(response, '_content', None), bytes):
                return False
            try:
                payload = response.json()
                return isinstance(payload, dict) and payload.get('name') == 'ChallengeRequiredError'
            except ValueError:
                pass
        return False

    @staticmethod
    def parse_notes_response(response: requests.Response) -> List[Dict[str, Any]]:
        payload = response.json()
        notes = payload.get('notes') if isinstance(payload, dict) else None
        if not isinstance(notes, list) or any(not isinstance(note, dict) for note in notes):
            raise ValueError('Invalid OpenReview notes response')
        return notes
    
    def _parse_api_response(self, note: Dict[str, Any]) -> Dict[str, Any]:
        """
        Parse OpenReview API response to extract metadata
        
        Args:
            note: Note data from API response
            
        Returns:
            Parsed metadata dictionary
        """
        content = note.get('content', {})
        
        # Extract basic metadata
        title = self._extract_content_value(content.get('title'), '') or ''
        abstract = self._extract_content_value(content.get('abstract'), '') or ''
        keywords = self._extract_content_value(content.get('keywords'), []) or []
        pdf_url = self._extract_content_value(content.get('pdf'))

        metadata = {
            'id': note.get('id'),
            'title': title.strip() if isinstance(title, str) else '',
            'authors': [],
            'year': None,
            'venue': None,
            'venueid': self._extract_content_value(content.get('venueid')),
            'abstract': abstract.strip() if isinstance(abstract, str) else '',
            'keywords': keywords if isinstance(keywords, list) else [],
            'pdf_url': pdf_url,
            'forum_url': f"{self.base_url}/forum?id={note.get('id')}",
            'source': 'openreview_api'
        }
        
        # Parse authors
        authors_raw = self._extract_content_value(content.get('authors'), []) or []
        if isinstance(authors_raw, list):
            metadata['authors'] = [author.strip() for author in authors_raw if author.strip()]
        elif isinstance(authors_raw, str):
            # Sometimes authors are in a single string
            metadata['authors'] = [author.strip() for author in authors_raw.split(',') if author.strip()]
        
        # Extract year from various sources
        # Check creation time
        if 'cdate' in note:
            try:
                import datetime
                timestamp = note['cdate'] / 1000.0  # Convert from milliseconds
                year = datetime.datetime.fromtimestamp(timestamp).year
                metadata['year'] = year
            except (ValueError, TypeError):
                pass
        
        # Check if venue/conference info is available
        venue_info = self._extract_content_value(content.get('venue'), '') or ''
        if venue_info:
            metadata['venue'] = venue_info.strip()
        
        # Try to extract venue from forum context or submission info
        if not metadata['venue']:
            # Common venues for OpenReview
            forum_path = note.get('forum', '')
            if 'ICLR' in str(content) or 'iclr' in forum_path.lower():
                metadata['venue'] = 'ICLR'
            elif 'NeurIPS' in str(content) or 'neurips' in forum_path.lower():
                metadata['venue'] = 'NeurIPS'
            elif 'ICML' in str(content) or 'icml' in forum_path.lower():
                metadata['venue'] = 'ICML'
        
        return metadata
    
    def _parse_web_page(self, html: str, url: str) -> Dict[str, Any]:
        """
        Parse OpenReview web page to extract metadata
        
        Args:
            html: HTML content of the page
            url: Original URL
            
        Returns:
            Parsed metadata dictionary
        """
        soup = BeautifulSoup(html, 'html.parser')
        
        # Extract paper ID from URL
        paper_id = self.extract_paper_id(url)
        
        metadata = {
            'id': paper_id,
            'title': '',
            'authors': [],
            'year': None,
            'venue': None,
            'abstract': '',
            'keywords': [],
            'forum_url': url,
            'source': 'openreview_web'
        }
        
        # A generic page heading can be an error page served with HTTP 200.
        citation_title = soup.find('meta', {'name': 'citation_title'})
        if citation_title:
            metadata['title'] = citation_title.get('content', '').strip()
        if not metadata['title']:
            title_elem = soup.find('h2', class_='citation_title')
            if title_elem:
                metadata['title'] = title_elem.get_text().strip()
        if not metadata['title']:
            return metadata
        
        # Extract authors from meta tags (most reliable for OpenReview)
        author_metas = soup.find_all('meta', {'name': 'citation_author'})
        if author_metas:
            metadata['authors'] = [meta.get('content', '').strip() for meta in author_metas if meta.get('content', '').strip()]
        
        # Fallback: try to find authors in HTML structure
        if not metadata['authors']:
            authors_section = soup.find('div', {'class': 'authors'}) or soup.find('span', {'class': 'authors'})
            if authors_section:
                # Extract author names from links or text
                author_links = authors_section.find_all('a')
                if author_links:
                    metadata['authors'] = [link.get_text().strip() for link in author_links]
                else:
                    # Parse comma-separated authors
                    authors_text = authors_section.get_text().strip()
                    metadata['authors'] = [author.strip() for author in authors_text.split(',') if author.strip()]
        
        # Extract year from various sources
        year_pattern = r'\b(20\d{2})\b'
        
        # Check date/year elements
        date_elem = soup.find('span', {'class': 'date'}) or soup.find('time')
        if date_elem:
            year_match = re.search(year_pattern, date_elem.get_text())
            if year_match:
                metadata['year'] = int(year_match.group(1))
        
        # Check meta tags for date
        if not metadata['year']:
            meta_date = soup.find('meta', {'name': 'citation_date'}) or soup.find('meta', {'name': 'date'})
            if meta_date and meta_date.get('content'):
                year_match = re.search(year_pattern, meta_date['content'])
                if year_match:
                    metadata['year'] = int(year_match.group(1))
        
        # Extract abstract
        abstract_elem = soup.find('div', {'class': 'abstract'}) or soup.find('section', {'class': 'abstract'})
        if abstract_elem:
            metadata['abstract'] = abstract_elem.get_text().strip()
        
        # Extract venue information from meta tags (most reliable for OpenReview)
        venue_meta = soup.find('meta', {'name': 'citation_conference_title'})
        if venue_meta and venue_meta.get('content'):
            venue_full = venue_meta['content'].strip()
            # Convert long conference names to common abbreviations
            if 'International Conference on Learning Representations' in venue_full:
                # Extract year if present
                year_match = re.search(r'\b(20\d{2})\b', venue_full)
                if year_match:
                    metadata['venue'] = f'ICLR {year_match.group(1)}'
                else:
                    metadata['venue'] = 'ICLR'
            elif 'Neural Information Processing Systems' in venue_full or 'NeurIPS' in venue_full:
                year_match = re.search(r'\b(20\d{2})\b', venue_full)
                if year_match:
                    metadata['venue'] = f'NeurIPS {year_match.group(1)}'
                else:
                    metadata['venue'] = 'NeurIPS'
            else:
                metadata['venue'] = venue_full
        
        # Fallback: try HTML structure  
        if not metadata['venue']:
            venue_elem = soup.find('div', {'class': 'venue'}) or soup.find('span', {'class': 'venue'})
            if venue_elem:
                metadata['venue'] = venue_elem.get_text().strip()
        
        # Final fallback: try to determine venue from page context or URL
        if not metadata['venue']:
            page_text = soup.get_text().lower()
            if 'iclr' in page_text or 'iclr' in url.lower():
                if '2024' in page_text:
                    metadata['venue'] = 'ICLR 2024'
                else:
                    metadata['venue'] = 'ICLR'
            elif 'neurips' in page_text or 'neurips' in url.lower():
                metadata['venue'] = 'NeurIPS'
            elif 'icml' in page_text or 'icml' in url.lower():
                metadata['venue'] = 'ICML'
        
        # Extract keywords if available
        keywords_elem = soup.find('div', {'class': 'keywords'})
        if keywords_elem:
            keywords_text = keywords_elem.get_text()
            metadata['keywords'] = [kw.strip() for kw in keywords_text.split(',') if kw.strip()]
        
        return metadata
    
    def verify_reference(self, reference: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """
        Verify a reference against OpenReview
        
        Args:
            reference: Reference dictionary with title, authors, year, url, etc.
            
        Returns:
            Tuple of (verified_data, errors, paper_url) where:
            - verified_data: Dict with verified OpenReview paper data or None
            - errors: List of error/warning dictionaries
            - paper_url: The OpenReview URL
        """
        logger.debug(f"Verifying OpenReview reference: {reference.get('title', 'Untitled')}")
        
        openreview_url = self._cited_openreview_url(reference)
        if not openreview_url:
            logger.debug("No OpenReview URL found in reference")
            return None, [], None

        try:
            return self._verify_paper_by_url(reference, openreview_url)
        except ProviderUnavailable as error:
            return None, [error.finding()], openreview_url

    def _verify_paper_by_url(
        self, reference: Dict[str, Any], openreview_url: str,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        # Extract paper ID
        paper_id = self.extract_paper_id(openreview_url)
        if not paper_id:
            return None, [{"error_type": "unverified", "error_details": "Could not extract paper ID from OpenReview URL"}], openreview_url
        
        # Get paper metadata
        paper_data = self.get_paper_metadata(paper_id)
        if not paper_data:
            return None, [{"error_type": "unverified", "error_details": "Paper not found on OpenReview"}], openreview_url
        
        logger.debug(f"Found OpenReview paper: {paper_data.get('title', 'Untitled')}")
        
        # Verify the reference against the paper data
        errors = []
        
        # Check title match
        cited_title = reference.get('title', '').strip()
        paper_title = paper_data.get('title', '').strip()
        
        if cited_title and paper_title:
            similarity = compare_titles_with_latex_cleaning(cited_title, paper_title)
            if similarity < 0.7:  # Using a reasonable threshold
                from refchecker.utils.error_utils import format_title_mismatch
                # Clean the cited title for display (remove LaTeX commands like {LLM}s -> LLMs)
                clean_cited_title = strip_latex_commands(cited_title)
                details = format_title_mismatch(clean_cited_title, paper_title) + f" (similarity: {similarity:.2f})"
                errors.append({
                    "warning_type": "title",
                    "warning_details": details
                })
        
        # Check authors
        cited_authors = reference.get('authors', [])
        paper_authors = paper_data.get('authors', [])
        
        if cited_authors and paper_authors:
            # Convert to list format if needed
            if isinstance(cited_authors, str):
                cited_authors = [author.strip() for author in cited_authors.split(',')]
            if isinstance(paper_authors, str):
                paper_authors = [author.strip() for author in paper_authors.split(',')]
            
            # Use the existing author comparison function
            match, error_msg = compare_authors(cited_authors, paper_authors)
            if not match and error_msg:
                correct_names = [a if isinstance(a, str) else a.get('name', str(a)) for a in paper_authors]
                errors.append({
                    "warning_type": "author",
                    "warning_details": error_msg,
                    "ref_authors_correct": ', '.join(correct_names)
                })
        
        # Check year
        cited_year = reference.get('year')
        paper_year = paper_data.get('year')
        
        if cited_year and paper_year:
            try:
                cited_year_int = int(cited_year)
                paper_year_int = int(paper_year)
                
                is_different, year_message = is_year_substantially_different(cited_year_int, paper_year_int)
                if is_different and year_message:
                    from refchecker.utils.error_utils import format_year_mismatch
                    errors.append({
                        "warning_type": "year",
                        "warning_details": format_year_mismatch(cited_year_int, paper_year_int)
                    })
            except (ValueError, TypeError):
                pass  # Skip year validation if conversion fails
        
        # Check venue if provided in reference
        cited_venue = reference.get('venue', '').strip()
        paper_venue = (paper_data.get('venue') or '').strip()
        
        if cited_venue and paper_venue:
            if are_venues_substantially_different(cited_venue, paper_venue):
                from refchecker.utils.error_utils import format_venue_mismatch
                errors.append({
                    "warning_type": "venue",
                    "warning_details": format_venue_mismatch(cited_venue, paper_venue)
                })
        
        # Create verified data structure
        verified_data = {
            'title': paper_data.get('title', cited_title),
            'authors': paper_data.get('authors', cited_authors),
            'year': paper_data.get('year', cited_year),
            'venue': paper_data.get('venue', cited_venue),
            'url': openreview_url,
            '_matched_database': 'OpenReview',
            'abstract': paper_data.get('abstract', ''),
            'keywords': paper_data.get('keywords', []),
            'openreview_metadata': paper_data,
            'verification_source': 'OpenReview'
        }
        
        logger.debug(f"OpenReview verification completed for: {openreview_url}")
        return verified_data, errors, openreview_url
    
    def verify_by_search(self, reference: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """
        Verify a reference by searching OpenReview (when no URL is provided)
        
        Args:
            reference: Reference dictionary with title, authors, year, etc.
            
        Returns:
            Tuple of (verified_data, errors, paper_url) where:
            - verified_data: Dict with verified OpenReview paper data or None
            - errors: List of error/warning dictionaries  
            - paper_url: The OpenReview URL if found
        """
        logger.debug(f"Searching OpenReview for reference: {reference.get('title', 'Untitled')}")
        
        title = reference.get('title', '').strip()
        authors = reference.get('authors', [])
        year = reference.get('year')
        venue = reference.get('venue', '').strip()
        
        if not title:
            return None, [], None
        
        # Check if venue suggests this might be on OpenReview
        if not self._is_likely_openreview_venue(venue):
            logger.debug(f"Venue '{venue}' doesn't suggest OpenReview, skipping search")
            return None, [], None
        
        # Search for matching papers
        search_results = self.search_paper(title, authors, year)
        
        if not search_results:
            logger.debug("No matching papers found on OpenReview")
            return None, [], None
        
        # Use the best match (first result, as they're sorted by relevance)
        best_match = search_results[0]
        paper_url = best_match.get('forum_url')
        
        logger.debug(f"Found OpenReview match: {best_match.get('title', 'Untitled')}")
        
        # Verify the reference against the found paper
        errors = []
        
        # Check title match
        cited_title = reference.get('title', '').strip()
        paper_title = best_match.get('title', '').strip()
        
        if cited_title and paper_title:
            similarity = compare_titles_with_latex_cleaning(cited_title, paper_title)
            if similarity < 0.8:  # Slightly higher threshold for search results
                from refchecker.utils.error_utils import format_title_mismatch
                # Clean the cited title for display (remove LaTeX commands like {LLM}s -> LLMs)
                clean_cited_title = strip_latex_commands(cited_title)
                details = format_title_mismatch(clean_cited_title, paper_title) + f" (similarity: {similarity:.2f})"
                errors.append({
                    "warning_type": "title",
                    "warning_details": details
                })
        
        # Check authors
        cited_authors = reference.get('authors', [])
        paper_authors = best_match.get('authors', [])
        
        if cited_authors and paper_authors:
            # Convert to list format if needed
            if isinstance(cited_authors, str):
                cited_authors = [author.strip() for author in cited_authors.split(',')]
            if isinstance(paper_authors, str):
                paper_authors = [author.strip() for author in paper_authors.split(',')]
            
            # Use the existing author comparison function
            match, error_msg = compare_authors(cited_authors, paper_authors)
            if not match and error_msg:
                correct_names = [a if isinstance(a, str) else a.get('name', str(a)) for a in paper_authors]
                errors.append({
                    "warning_type": "author", 
                    "warning_details": error_msg,
                    "ref_authors_correct": ', '.join(correct_names)
                })
        
        # Check year
        cited_year = reference.get('year')
        paper_year = best_match.get('year')
        
        if cited_year and paper_year:
            try:
                cited_year_int = int(cited_year)
                paper_year_int = int(paper_year)
                
                is_different, year_message = is_year_substantially_different(cited_year_int, paper_year_int)
                if is_different and year_message:
                    from refchecker.utils.error_utils import format_year_mismatch
                    errors.append({
                        "warning_type": "year",
                        "warning_details": format_year_mismatch(cited_year_int, paper_year_int)
                    })
            except (ValueError, TypeError):
                pass  # Skip year validation if conversion fails
        
        # Check venue if provided in reference
        cited_venue = reference.get('venue', '').strip()
        paper_venue = best_match.get('venue', '').strip()
        
        if cited_venue and paper_venue:
            if are_venues_substantially_different(cited_venue, paper_venue):
                from refchecker.utils.error_utils import format_venue_mismatch
                errors.append({
                    "warning_type": "venue",
                    "warning_details": format_venue_mismatch(cited_venue, paper_venue)
                })
        
        # Create verified data structure
        verified_data = {
            'title': best_match.get('title', cited_title),
            'authors': best_match.get('authors', cited_authors),
            'year': best_match.get('year', cited_year),
            'venue': best_match.get('venue', cited_venue),
            'url': paper_url,
            '_matched_database': 'OpenReview',
            'abstract': best_match.get('abstract', ''),
            'keywords': best_match.get('keywords', []),
            'openreview_metadata': best_match,
            'verification_source': 'OpenReview (search)'
        }
        
        logger.debug(f"OpenReview search verification completed for: {paper_url}")
        return verified_data, errors, paper_url
    
    def _is_likely_openreview_venue(self, venue: str) -> bool:
        """
        Check if a venue suggests the paper might be on OpenReview
        
        Args:
            venue: Venue string from reference
            
        Returns:
            True if venue suggests OpenReview
        """
        if not venue:
            return False
        
        venue_lower = venue.lower()
        
        # Common venues that use OpenReview
        openreview_venues = [
            'iclr', 'international conference on learning representations',
            'neurips', 'neural information processing systems', 'nips',
            'icml', 'international conference on machine learning',
            'iclr workshop', 'neurips workshop', 'icml workshop',
            'aaai', 'ijcai', 'aistats'
        ]
        
        for or_venue in openreview_venues:
            if or_venue in venue_lower:
                return True
        
        return False
    
    def search_paper(self, title: str, authors: List[str] = None, year: int = None) -> List[Dict[str, Any]]:
        """
        Search for papers on OpenReview by title, authors, and/or year
        
        Args:
            title: Paper title to search for
            authors: List of author names (optional)
            year: Publication year (optional)
            
        Returns:
            List of matching paper metadata dictionaries
        """
        if not title or not title.strip():
            return []
            
        logger.debug(f"Searching OpenReview for: {title}")
        
        # Clean title for search
        search_title = clean_title_for_search(title)
        
        # Try API search first
        try:
            results = self._search_via_api(search_title, authors, year)
        except ProviderUnavailable as error:
            if error.http_status == 429:
                raise
            results = self._search_via_web(search_title, authors, year)
            if not results:
                raise
            return results
        if results:
            return results
        
        # If API search fails, try web search as fallback
        return self._search_via_web(search_title, authors, year)
    
    def _search_via_api(self, title: str, authors: List[str] = None, year: int = None) -> List[Dict[str, Any]]:
        return [paper for paper in self.search_by_title(title, max_results=20)
                if self._is_good_match(paper, title, authors, year)][:5]

    def _search_via_web(self, title: str, authors: List[str] = None, year: int = None) -> List[Dict[str, Any]]:
        """
        Search using OpenReview web interface (fallback)
        
        Args:
            title: Clean title to search for
            authors: List of author names (optional)
            year: Publication year (optional)
            
        Returns:
            List of matching paper dictionaries
        """
        try:
            # Build search URL
            search_query = title.replace(' ', '+')
            search_url = f"{self.base_url}/search?term={search_query}"
            
            response = self._respectful_request(search_url)
            if not response or response.status_code != 200:
                return []
            
            # Parse search results page
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Look for paper links in search results
            # OpenReview search results typically contain links to forum pages
            results = []
            
            # Find links that look like OpenReview paper URLs
            for link in soup.find_all('a', href=True):
                href = link.get('href', '')
                if '/forum?id=' in href:
                    paper_id = self.extract_paper_id(href)
                    if paper_id:
                        # Get full metadata for this paper
                        metadata = self.get_paper_metadata(paper_id)
                        if metadata and self._is_good_match(metadata, title, authors, year):
                            results.append(metadata)
                            if len(results) >= 5:  # Limit results
                                break
            
            logger.debug(f"OpenReview web search found {len(results)} matches")
            return results

        except Exception as e:
            logger.debug(f"OpenReview web search error: {e}")
            return []
    
    def _is_good_match(self, metadata: Dict[str, Any], search_title: str, authors: List[str] = None, year: int = None) -> bool:
        """
        Check if the found paper is a good match for the search criteria
        
        Args:
            metadata: Paper metadata from OpenReview
            search_title: Title we're searching for
            authors: Authors we're looking for (optional)
            year: Year we're looking for (optional)
            
        Returns:
            True if it's a good match
        """
        paper_title = metadata.get('title', '')
        if not paper_title:
            return False
        
        # Check title similarity
        title_similarity = calculate_title_similarity(search_title, paper_title)
        if title_similarity < 0.7:  # Require at least 70% similarity
            return False
        
        # Check year if provided
        if year:
            paper_year = metadata.get('year')
            if paper_year and abs(int(paper_year) - year) > 1:  # Allow 1 year difference
                return False
        
        # Check authors if provided
        if authors and len(authors) > 0:
            paper_authors = metadata.get('authors', [])
            if paper_authors:
                # Check if at least one author matches
                author_match = False
                for search_author in authors[:2]:  # Check first 2 authors
                    for paper_author in paper_authors[:3]:  # Check first 3 paper authors
                        if is_name_match(search_author, paper_author):
                            author_match = True
                            break
                    if author_match:
                        break
                
                if not author_match:
                    return False
        
        return True

    def search_by_title(self, title: str, max_results: int = 5) -> List[Dict[str, Any]]:
        """
        Search OpenReview for papers by title using the working search API.
        
        Args:
            title: Paper title to search for
            max_results: Maximum number of results to return
            
        Returns:
            List of paper data dictionaries

        Raises:
            ProviderUnavailable: The title lookup could not be answered.
        """
        params = {'term': title, 'limit': max_results, 'content': 'title'}
        response = self._respectful_request(f"{self.api_v2_url}/notes/search", params=params, allow_redirects=False)
        if response is None:
            raise self._lookup_failure([])
        if response.status_code == 404:
            return []
        if response.status_code != 200:
            raise self._lookup_failure([response])

        try:
            notes = self.parse_notes_response(response)
        except ValueError:
            raise self._lookup_failure([response]) from None

        papers = []
        unreadable_note = False
        for note in notes:
            note_id = note.get('id')
            if not isinstance(note_id, str) or not note_id.strip():
                unreadable_note = True
                continue
            try:
                paper_data = self._parse_api_response(note)
            except (ValueError, AttributeError, TypeError):
                unreadable_note = True
                continue
            if not paper_data['title']:
                unreadable_note = True
            elif self._is_title_match(title, paper_data['title']):
                papers.append(paper_data)
        if unreadable_note and not papers:
            raise self._lookup_failure([response])

        logger.debug(f"OpenReview search found {len(papers)} matching papers for '{title}'")
        return papers

    def _is_title_match(self, search_title: str, found_title: str, threshold: float = 0.8) -> bool:
        """
        Check if two titles match closely enough.
        
        Args:
            search_title: Title we're searching for
            found_title: Title found in search results
            threshold: Similarity threshold (0.0 to 1.0)
            
        Returns:
            True if titles match closely enough
        """
        if not search_title or not found_title:
            return False
        
        # Exact match
        if search_title.lower().strip() == found_title.lower().strip():
            return True
        
        # Check if one contains the other (for cases where one is longer)
        search_clean = search_title.lower().strip()
        found_clean = found_title.lower().strip()
        
        if search_clean in found_clean or found_clean in search_clean:
            return True
        
        # Use similarity calculation from text_utils
        try:
            from refchecker.utils.text_utils import calculate_title_similarity
            similarity = calculate_title_similarity(search_title, found_title)
            return similarity >= threshold
        except ImportError:
            # Fallback to simple word matching
            search_words = set(search_clean.split())
            found_words = set(found_clean.split())
            
            if not search_words or not found_words:
                return False
            
            intersection = search_words.intersection(found_words)
            union = search_words.union(found_words)
            
            jaccard_similarity = len(intersection) / len(union) if union else 0
            return jaccard_similarity >= threshold

    def verify_reference_by_search(self, reference: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """
        Verify a reference by searching OpenReview (for papers without URLs).
        
        Args:
            reference: Reference data dictionary
            
        Returns:
            Tuple of (verified_data, errors_and_warnings, debug_info)

        Raises:
            ProviderUnavailable: The title search or the selected record lookup failed.
        """
        title = reference.get('title', '').strip()
        if not title:
            return None, [], "No title provided for search"
        
        # Search for the paper
        search_results = self.search_by_title(title)
        
        if not search_results:
            return None, [], f"No papers found on OpenReview for title: {title}"
        
        for candidate in search_results:
            # The hybrid treats findings as evidence of a match. Let outages
            # propagate and skip stale candidates with a valid negative reply.
            data, findings, url = self._verify_paper_by_url(reference, candidate['forum_url'])
            if data is not None:
                return data, findings, url
        return None, [], None
