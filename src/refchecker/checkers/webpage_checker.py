#!/usr/bin/env python3

import requests
import re
import json
import logging
from urllib.parse import urlparse, urljoin
from typing import Dict, Optional, Tuple, List, Any
from bs4 import BeautifulSoup
import time
from refchecker.utils import provider_http
from refchecker.utils.text_utils import strip_latex_commands
from refchecker.utils.url_utils import get_public_url, is_pdf_payload
from refchecker.utils.web_access_errors import (
    http_access_failure, request_access_failure, url_access_failure,
)

logger = logging.getLogger(__name__)

_MAX_PAGE_READ_SECONDS = 60.0

_AUTH_TITLE_MARKERS = (
    'sign in', 'signin', 'log in', 'login', 'authentication required',
    'institutional login', 'institutional sign in', 'access through your institution',
)
_AUTH_HEADING = re.compile(
    r'(?:(?:log\s?in|sign\s?in)(?: required| to (?:continue|access|view|read)(?: .+)?)?|'
    r'please (?:log in|sign in)(?: to .+)?|(?:institutional |single )sign[- ](?:in|on)|'
    r'access through your institution|authentication(?: (?:required|request))?|'
    r'shibboleth authentication request)[.!]?'
)
_BLOCKED_HEADING = re.compile(
    r'(?:access|permission) denied[.!]?|verify (?:that )?you(?: are|.re) human[.!]?|'
    r'you (?:do not|don.t) have (?:access|permission)(?: to .+)?[.!]?'
)


def _page_headings(soup):
    """Normalize the tab title and main heading of a potential access screen."""
    headings = set()
    for element in (soup.title, soup.find('h1')):
        if element:
            text = element.get_text(' ', strip=True).casefold()
            headings.add(re.split(r'\s+(?:[|–—-])\s+', text, maxsplit=1)[0])
    return headings


def detect_authentication_interstitial(soup: BeautifulSoup, final_url: str = '') -> Optional[str]:
    """Return a human-readable reason when HTML is an authentication screen.

    URLs and hostnames are deliberately not treated as evidence: some services
    keep login-shaped permalinks after authentication. Detection instead needs
    explicit sign-in titles or corroborating signals from the returned page.
    """
    headings = _page_headings(soup)
    visible = soup.get_text(' ', strip=True).casefold()[:12000]
    has_password = soup.find('input', attrs={'type': re.compile(r'^password$', re.I)}) is not None
    has_auth_title = any(marker in heading for heading in headings for marker in _AUTH_TITLE_MARKERS)
    has_auth_content = any(
        marker in visible[:2500]
        for marker in (
            'sign in to access', 'sign in with your institution', 'institutional sign in',
            'choose your institution', 'log in to continue', 'authentication required',
            'find your institution', 'enter username or email', 'forgot your password',
            'sign in with google', 'continue with google', 'single sign-on',
        )
    )

    # A publication can itself be about authentication or include a sign-in
    # element. A main heading or multiple indicators identify the gate.
    for heading in headings:
        if heading == 'authentication' and soup.find('meta', attrs={'name': 'citation_author'}):
            continue
        if _AUTH_HEADING.fullmatch(heading):
            return 'The source requires an authenticated browser session.'
    if has_auth_title and has_auth_content:
        return 'The source requires an authenticated browser session.'
    if has_password and has_auth_title:
        return 'The source returned a sign-in page instead of the cited content.'
    return None


def is_access_restriction_page(soup: BeautifulSoup) -> bool:
    """Identify a block or challenge presented as the page itself."""
    return any(_BLOCKED_HEADING.fullmatch(heading) for heading in _page_headings(soup))


def _is_pdf_response(response):
    payload = response.content
    return is_pdf_payload(response.headers.get('content-type'), payload if isinstance(payload, bytes) else b'')

class WebPageChecker:
    """
    Checker for verifying web page references (documentation, tutorials, etc.)
    """
    
    def __init__(self, request_delay: float = 1.0, *, within_scope: bool = False, any_site: bool = False):
        """
        Initialize web page checker
        
        Args:
            request_delay: Delay between requests to be respectful to servers
            within_scope: Obey the deadline and cancellation of the enclosing request scope, and
                obey and open the scan's cooldown of the page
        """
        self.request_delay = request_delay
        self.within_scope = within_scope
        self.any_site = any_site
        self.request_headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
            'Accept-Encoding': 'gzip, deflate',
            'Connection': 'keep-alive',
            'Referer': 'https://www.google.com/',
        }
        self.last_request_time = 0
    
    @staticmethod
    def reference_url(reference: Dict[str, Any]) -> str:
        """Return the reference's web URL, accepting either field name.

        Extracted references carry the link as ``cited_url``; some callers
        normalise it to ``url``. Reading only one of the two made a reference
        with a perfectly good link look like it had none, which surfaced to
        users as "Cited URL does not reference this paper".
        """
        for key in ('url', 'cited_url'):
            value = reference.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ''

    def is_web_page_url(self, url: str) -> bool:
        """
        Check if URL is a web page that should be verified
        
        Args:
            url: URL to check
            
        Returns:
            True if it's a verifiable web page URL
        """
        if not url or not url.startswith(('http://', 'https://')):
            return False
        
        # Skip GitHub URLs (handled by GitHubChecker)
        if 'github.com' in url:
            return False
        
        # Skip Semantic Scholar CorpusID URLs (handled by Semantic Scholar API)
        if 'api.semanticscholar.org/CorpusID:' in url:
            return False
        
        # Skip direct file downloads, but allow PDFs that are likely web-viewable
        file_extensions = ['.doc', '.docx', '.zip', '.tar.gz', '.exe', '.dmg']
        if any(url.lower().endswith(ext) for ext in file_extensions):
            return False
        
        # For PDFs, only skip if they're clearly downloadable files, not web-viewable documents
        if url.lower().endswith('.pdf'):
            # Allow PDFs from known documentation/content sites
            pdf_allowed_domains = ['intel.com', 'nvidia.com', 'microsoft.com', 'google.com', 'openai.com']
            if not any(domain in url.lower() for domain in pdf_allowed_domains):
                return False
        
        # Include documentation and web content
        doc_indicators = [
            'docs', 'documentation', 'readthedocs.io', 'help', 'guide', 'tutorial',
            'reference', 'manual', 'wiki', 'blog', 'api', 'developer', 'platform',
            'index', 'research', 'news', 'insights', 'whitepaper', 'brief', 'develop',
            'posts'  # For blog posts and forum posts like LessWrong
        ]
        
        return any(indicator in url.lower() for indicator in doc_indicators) or self._is_likely_webpage(url)

    def is_explicit_web_reference(self, reference: Dict[str, Any]) -> bool:
        """Whether a citation URL should use generic web-page verification.

        Any URL printed in a reference is evidence supplied by the author.
        Scholarly source URLs are excluded here because the shared hybrid
        checker has provider-specific metadata readers for them. Treating an
        arXiv paper (or a publisher landing page) as a generic web page loses
        its author metadata and incorrectly compares the cited authors with
        the hosting organization.
        """
        url = self.reference_url(reference)
        if not url:
            return False
        try:
            parsed = urlparse(url)
        except ValueError:
            return False
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname:
            return False

        url_lower = url.lower()
        if 'github.com' in parsed.hostname.lower() and not self.any_site:
            return False
        if 'api.semanticscholar.org/corpusid:' in url_lower:
            return False
        non_web_extensions = ('.doc', '.docx', '.zip', '.tar.gz', '.exe', '.dmg')
        if any(url_lower.endswith(extension) for extension in non_web_extensions):
            return False
        return self.any_site or not self.is_scholarly_source_url(url)

    def is_scholarly_source_url(self, url: str) -> bool:
        """Return whether ``url`` belongs to a scholarly metadata provider.

        These hosts must reach the academic checker pipeline first. The list
        intentionally covers identifier services, scholarly indexes,
        repositories, and publisher landing pages that expose publication
        metadata rather than ordinary organizational authorship.
        """
        try:
            hostname = (urlparse(url).hostname or '').lower().rstrip('.')
        except (TypeError, ValueError):
            return False
        if not hostname:
            return False

        scholarly_domains = (
            'arxiv.org',
            'doi.org',
            'openreview.net',
            'semanticscholar.org',
            'aclanthology.org',
            'openalex.org',
            'dblp.org',
            'crossref.org',
            'pubmed.ncbi.nlm.nih.gov',
            'ncbi.nlm.nih.gov',
            'researchgate.net',
            'academia.edu',
            'ssrn.com',
            'jstor.org',
            'ieee.org',
            'acm.org',
            'springer.com',
            'springerlink.com',
            'sciencedirect.com',
            'elsevier.com',
            'wiley.com',
            'nature.com',
            'science.org',
            'cell.com',
            'thelancet.com',
            'plos.org',
            'sagepub.com',
            'tandfonline.com',
            'oup.com',
            'cambridge.org',
        )
        return any(
            hostname == domain or hostname.endswith(f'.{domain}')
            for domain in scholarly_domains
        )
    
    def _is_likely_webpage(self, url: str) -> bool:
        """Check if URL pattern suggests it's a webpage"""
        parsed = urlparse(url)
        
        # Known documentation domains
        doc_domains = [
            'pytorch.org', 'tensorflow.org', 'readthedocs.io', 'onnxruntime.ai',
            'deepspeed.ai', 'huggingface.co', 'openai.com', 'microsoft.com',
            'google.com', 'nvidia.com', 'intel.com', 'langchain.com',
            'lesswrong.com',  # LessWrong rationality and AI safety blog platform
            'github.io', 'gitcode.com', 'atomgit.com',
            'llama.com', 'ai.meta.com', 'anthropic.com', 'claude.com',
            'platform.openai.com', 'developers.openai.com', 'ai.google.dev',
            'deepmind.google', 'mistral.ai', 'cohere.com', 'x.ai',
            'docs.anthropic.com', 'docs.mistral.ai', 'docs.cohere.com',
        ]
        
        return any(domain in parsed.netloc for domain in doc_domains)
    
    def _respectful_request(self, url: str, timeout: float = 15) -> Optional[requests.Response]:
        """Make a rate-limited request; preserve transport exceptions for callers."""
        self._scoped_timeout(url, timeout)  # refused before either route is tried
        current_time = time.time()
        time_since_last = current_time - self.last_request_time
        
        if time_since_last < self.request_delay:
            time.sleep(self.request_delay - time_since_last)
        
        try:
            logger.debug(f"Making request to: {url}")
            response = None
            try:
                from refchecker.authenticated_browser import (
                    current_authenticated_browser_profile,
                    get_authenticated_browser_manager,
                )
                profile_key = current_authenticated_browser_profile()
                if profile_key:
                    response = get_authenticated_browser_manager().fetch(profile_key, url)
                    logger.debug("Fetched page through authenticated browser profile")
            except requests.exceptions.RequestException:
                raise  # The browser refused the address or page; the ordinary request must not retry it.
            except Exception as exc:
                # The ordinary request still provides a useful access-required
                # result when the optional browser runtime/session is absent.
                logger.debug("Authenticated browser fetch unavailable: %s", exc)
            if response is None:
                try:
                    read_seconds = self._scoped_timeout(url, _MAX_PAGE_READ_SECONDS)
                    response = get_public_url(
                        url, headers=self.request_headers, timeout=min(timeout, read_seconds),
                        max_read_seconds=read_seconds, pdf_probe_only=True,
                    )
                except ValueError as exc:
                    # Keep policy refusals and resolver errors in the same access-result contract.
                    raise requests.exceptions.InvalidURL(str(exc)) from exc
            if self.within_scope:
                # HTTP 429 closes the site that answered, which may be another one after a
                # redirect. The cited URL is noted too, as it leads there.
                for key in (url, provider_http.page_provider(response.url or url)):
                    provider_http.note_scan_retry_after(key, response)
            logger.debug(f"Request successful: {response.status_code}, content-type: {response.headers.get('content-type', 'unknown')}")
            return response
        except requests.exceptions.RequestException as e:
            logger.debug(f"Request failed for {url}: {type(e).__name__}: {e}")
            raise
        finally:
            self.last_request_time = time.time()
    
    def _scoped_timeout(self, url: str, timeout: float) -> float:
        """Seconds the request may take now; raises while the scope or a cooldown of the scan refuses it."""
        if not self.within_scope:
            return timeout
        timeout = provider_http.adapter_request_timeout(provider_http.page_provider(url), timeout)
        provider_http.check_scan_cooldown(url)
        return timeout

    _url_access_failure = staticmethod(url_access_failure)

    def _request_page(self, url):
        """Return request-local diagnostics for every webpage verification route."""
        try:
            response = self._respectful_request(url)
        except (provider_http.DeadlineReached, provider_http.RateLimited):
            raise  # refused before sending; that says nothing about the cited URL
        except requests.exceptions.RequestException as exc:
            if self.within_scope:
                provider_http.wait_within_scope(0)  # raises if the deadline, not the site, ended the request
            return None, request_access_failure(exc)
        if response is None:
            return None, url_access_failure('Could not fetch the web page: no response was received.',
                                            failure_type='request_error')
        return response, None

    @staticmethod
    def _authentication_finding(reason, web_url):
        return {
            'warning_type': 'authentication',
            'warning_details': f'Authentication required: {reason}',
            'verification_reason': 'authentication_required',
            'requires_authentication': True,
            'authentication_domain': (urlparse(web_url).hostname or '').lower(),
            'authentication_url': web_url,
        }

    def _inspect_access_response(self, response, web_url):
        """Read the HTML gate before status or filename-based verification."""
        status = response.status_code
        if status not in (200, 401, 403):
            return None, None
        if status == 401:
            finding = self._authentication_finding('The website requires authentication (HTTP 401).', web_url)
            finding.update(http_status=401, access_failure_type='authentication_required')
            return None, finding
        payload = getattr(response, 'content', None)
        if not isinstance(payload, (str, bytes)) or _is_pdf_response(response):
            return None, None
        soup = BeautifulSoup(payload, 'html.parser')
        reason = detect_authentication_interstitial(soup, response.url)
        if reason:
            return soup, self._authentication_finding(reason, web_url)
        if is_access_restriction_page(soup):
            return soup, self._url_access_failure(
                'The source returned an access restriction page.',
                status if status != 200 else None,
                'access_blocked',
            )
        return soup, None

    def verify_reference(self, reference: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """
        Verify a web page reference
        
        Args:
            reference: Reference dictionary with title, authors, year, url, etc.
            
        Returns:
            Tuple of (verified_data, errors, paper_url) where:
            - verified_data: Dict with verified web page information or None
            - errors: List of error/warning dictionaries
            - paper_url: The web page URL
        """
        logger.debug(f"Verifying web page reference: {reference.get('title', 'Untitled')}")
        
        # Extract web URL from reference
        web_url = self.reference_url(reference)
        if not web_url or not self.is_explicit_web_reference(reference):
            logger.debug("No verifiable web URL found in reference")
            return None, [], None
        
        # Fetch the web page
        response, request_failure = self._request_page(web_url)
        if request_failure:
            return None, [request_failure], web_url
        soup, access_finding = self._inspect_access_response(response, web_url)
        if access_finding:
            return None, [access_finding], web_url
        
        if response.status_code == 404:
            return None, [http_access_failure(404)], web_url
        elif response.status_code == 403:
            if self.is_scholarly_source_url(web_url):
                return None, [http_access_failure(403)], web_url
            # For 403, assume the resource exists but blocks automated access
            # This is common for PDFs and some corporate sites
            return self._handle_blocked_resource(reference, web_url)
        elif response.status_code != 200:
            return None, [http_access_failure(response.status_code)], web_url
        
        try:
            # Handle PDF content differently
            if _is_pdf_response(response):
                return self._handle_pdf_reference(reference, response, web_url)
            soup = soup if soup is not None else BeautifulSoup(response.content, 'html.parser')
            
            # Extract page metadata
            page_title = self._extract_page_title(soup)
            page_description = self._extract_description(soup)
            site_info = self._extract_site_info(soup, web_url)
            
            logger.debug(f"Extracted page title: {page_title}")
            logger.debug(f"Extracted description: {page_description[:100] if page_description else 'None'}...")
            
            # Create verified data structure
            verified_data = {
                'title': page_title or reference.get('title', ''),
                'authors': self._determine_authors(reference.get('authors', []), site_info, web_url),
                'year': reference.get('year'),
                'venue': 'Web Page',
                'url': web_url,
                '_matched_database': 'Web Page',
                'web_metadata': {
                    'page_title': page_title,
                    'description': page_description,
                    'site_info': site_info,
                    'final_url': response.url,  # In case of redirects
                    'status_code': response.status_code
                }
            }
            
            # Verify content
            errors = []
            cited_title = reference.get('title', '').strip()
            
            # Check title match
            if cited_title and page_title:
                if not self._check_title_match(cited_title, page_title, page_description):
                    from refchecker.utils.error_utils import format_title_mismatch
                    # Clean the cited title for display (remove LaTeX commands like {LLM}s -> LLMs)
                    clean_cited_title = strip_latex_commands(cited_title)
                    errors.append({
                        "warning_type": "title",
                        "warning_details": format_title_mismatch(clean_cited_title, page_title)
                    })
            
            # Check if this is a documentation page for the cited topic
            if cited_title:
                topic_match = self._check_topic_relevance(cited_title, page_title, page_description, soup)
                if not topic_match:
                    errors.append({
                        "warning_type": "content",
                        "warning_details": f"Page content may not match cited topic '{cited_title}'"
                    })
            
            # Check authors/organization
            cited_authors = reference.get('authors', [])
            if cited_authors:
                author_str = ', '.join(cited_authors) if isinstance(cited_authors, list) else str(cited_authors)
                if not self._check_author_match(author_str, site_info, web_url):
                    from refchecker.utils.error_utils import format_three_line_mismatch
                    left = author_str
                    right = ', '.join(site_info.get('authors') or [site_info.get('organization', 'unknown')])
                    details = format_three_line_mismatch("Author mismatch", left, right)
                    errors.append({
                        "warning_type": "author",
                        "warning_details": details
                    })
            
            logger.debug(f"Web page verification completed for: {web_url}")
            return verified_data, errors, web_url
            
        except Exception as e:
            logger.error(f"Error parsing web page {web_url}: {e}")
            return None, [{"error_type": "unverified", "error_details": f"Error parsing page: {str(e)}"}], web_url
    
    def _extract_page_title(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract the page title"""
        # Structured record metadata is more specific than the browser-tab
        # title used by catalogue hosts (often just "EBSCOhost" or the
        # publisher name). Prefer citation/DC/OpenGraph metadata when present.
        for attribute, value in (
            ('name', 'citation_title'),
            ('name', 'dc.title'),
            ('name', 'eprints.title'),
            ('property', 'og:title'),
        ):
            meta_title = soup.find('meta', {attribute: re.compile(
                rf'^{re.escape(value)}$', re.IGNORECASE)})
            if meta_title and meta_title.get('content'):
                return meta_title['content'].strip()

        # A record heading is more specific than a browser-tab title, which a
        # JavaScript catalogue may leave as a generic or temporary label.
        h1_tag = soup.find('h1')
        if h1_tag and h1_tag.text.strip():
            return h1_tag.text.strip()

        title_tag = soup.find('title')
        if title_tag and title_tag.text.strip():
            return title_tag.text.strip()
        
        return None
    
    def _extract_description(self, soup: BeautifulSoup) -> Optional[str]:
        """Extract page description"""
        # Try meta description
        meta_desc = soup.find('meta', {'name': 'description'})
        if meta_desc and meta_desc.get('content'):
            return meta_desc['content'].strip()
        
        # Try OpenGraph description
        og_desc = soup.find('meta', {'property': 'og:description'})
        if og_desc and og_desc.get('content'):
            return og_desc['content'].strip()
        
        # Try first paragraph
        first_p = soup.find('p')
        if first_p and first_p.text.strip():
            return first_p.text.strip()[:500]  # Limit length
        
        return None
    
    def _extract_site_info(self, soup: BeautifulSoup, url: str) -> Dict[str, Any]:
        """Extract information about the website/organization"""
        parsed_url = urlparse(url)
        domain = parsed_url.netloc.lower()
        
        site_info = {
            'domain': domain,
            'organization': self._determine_organization(domain),
            'site_type': self._determine_site_type(domain, url),
            'authors': self._extract_page_authors(soup),
        }
        
        # Try to extract more specific site info
        generator = soup.find('meta', {'name': 'generator'})
        if generator and generator.get('content'):
            site_info['generator'] = generator['content']
        
        return site_info

    def _extract_page_authors(self, soup: BeautifulSoup) -> List[str]:
        """Extract article authors from structured metadata or explicit markup."""
        def clean_name(value: Any) -> Optional[str]:
            if not isinstance(value, str):
                return None
            name = re.sub(r'^\s*by\s+', '', value, flags=re.IGNORECASE)
            name = re.sub(r'\s+', ' ', name).strip(' ,;|')
            return name or None

        def entity_names(value: Any) -> List[str]:
            if isinstance(value, list):
                names = []
                for item in value:
                    names.extend(entity_names(item))
                return names
            if isinstance(value, dict):
                name = value.get('name')
                if not name:
                    name = ' '.join(
                        part for part in [value.get('givenName'), value.get('familyName')]
                        if isinstance(part, str) and part.strip()
                    )
                return [name] if clean_name(name) else []
            return [value] if clean_name(value) else []

        def unique_clean_names(values: List[Any]) -> List[str]:
            names = []
            seen = set()
            for value in values:
                cleaned = clean_name(value)
                if cleaned and cleaned.casefold() not in seen:
                    seen.add(cleaned.casefold())
                    names.append(cleaned)
            return names

        article_types = {
            'article', 'newsarticle', 'blogposting', 'report', 'techarticle',
            'scholarlyarticle', 'webpage',
        }
        json_ld_names = []
        for script in soup.find_all('script', {'type': 'application/ld+json'}):
            try:
                data = json.loads(script.string or script.get_text() or '')
            except (TypeError, ValueError):
                continue

            nodes = data if isinstance(data, list) else [data]
            expanded_nodes = []
            for node in nodes:
                if isinstance(node, dict) and isinstance(node.get('@graph'), list):
                    expanded_nodes.extend(node['@graph'])
                else:
                    expanded_nodes.append(node)

            for node in expanded_nodes:
                if not isinstance(node, dict):
                    continue
                node_types = node.get('@type', [])
                if isinstance(node_types, str):
                    node_types = [node_types]
                normalized_types = {str(node_type).lower() for node_type in node_types}
                if normalized_types and not normalized_types.intersection(article_types):
                    continue
                json_ld_names.extend(entity_names(node.get('author')))
                if not node.get('author'):
                    json_ld_names.extend(entity_names(node.get('creator')))

        authors = unique_clean_names(json_ld_names)
        if authors:
            return authors

        meta_names = []
        meta_selectors = [
            ('name', 'citation_author'),
            ('name', 'dc.creator'),
            ('name', 'author'),
            ('property', 'article:author'),
            ('name', 'parsely-author'),
            ('name', 'sailthru.author'),
            ('name', 'byl'),
            ('itemprop', 'author'),
        ]
        for attribute, value in meta_selectors:
            for tag in soup.find_all('meta', {attribute: re.compile(
                    rf'^{re.escape(value)}$', re.IGNORECASE)}):
                if tag.get('content'):
                    meta_names.append(tag['content'])

        authors = unique_clean_names(meta_names)
        if authors:
            return authors

        markup_names = []
        selectors = [
            'a[rel="author"]',
            '[itemprop="author"] [itemprop="name"]',
            '[itemprop="author"]',
            'article [class*="byline"]',
        ]
        for selector in selectors:
            for element in soup.select(selector):
                markup_names.append(element.get('content') or element.get_text(' ', strip=True))
            if markup_names:
                break

        authors = unique_clean_names(markup_names)
        if authors:
            return authors

        # Some JavaScript catalogues render bibliographic metadata as visible
        # labelled text without schema.org or citation meta tags. Keep this
        # fallback domain-neutral and conservative: require a leading author
        # label, a colon, and a short container rather than scanning arbitrary
        # prose for names.
        author_label = re.compile(
            r'^\s*(?:by|von|authors?|autoren|auteurs?|autores?)\s*:\s*(.+)$',
            re.IGNORECASE,
        )
        for element in soup.find_all(['p', 'div', 'span', 'li', 'dd']):
            text = element.get_text(' ', strip=True)
            if not text or len(text) > 500:
                continue
            match = author_label.match(text)
            if not match:
                continue
            values = re.split(
                r'\s*(?:;|\||\band\b|\bund\b|&)\s*',
                match.group(1),
                flags=re.IGNORECASE,
            )
            authors = unique_clean_names(values)
            if authors:
                return authors

        # Static reference sites often identify their creator only in the
        # footer (for example, "Ein Projekt von Andy Hoppe").  This is still
        # an explicit authorship credit, unlike a copyright notice or the
        # site's domain name.  Restrict the fallback to conventional creator
        # phrases so ordinary footer prose is not mistaken for an author.
        credit_pattern = re.compile(
            r'\b(?i:(?:'
            r'(?:a|the)\s+project\s+(?:by|from)|'
            r'(?:website|site)\s+(?:by|created\s+by)|'
            r'(?:created|developed|maintained)\s+by|'
            r'ein\s+projekt\s+von|projekt\s+von|'
            r'(?:un\s+)?proyecto\s+de|'
            r'(?:un\s+)?projet\s+(?:de|par)'
            r'))\s+([A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ’\'’-]*(?:\s+[A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ’\'’-]*){1,4})',
        )
        footer_elements = soup.find_all('footer')
        # Older pages commonly use a footer-like div rather than a semantic
        # footer element. Searching the visible text remains safe because the
        # credit phrase itself is required above.
        credit_text = ' '.join(
            element.get_text(' ', strip=True)
            for element in footer_elements
        ) or soup.get_text(' ', strip=True)
        credited_names = [match.group(1) for match in credit_pattern.finditer(credit_text)]
        authors = unique_clean_names(credited_names)
        if authors:
            return authors

        return []
    
    def _determine_organization(self, domain: str) -> str:
        """Determine the organization from domain"""
        org_map = {
            'onnxruntime.ai': 'ONNX Runtime',
            'readthedocs.io': 'ReadTheDocs',
            'pytorch.org': 'PyTorch',
            'tensorflow.org': 'TensorFlow',
            'huggingface.co': 'Hugging Face',
            'openai.com': 'OpenAI',
            'platform.openai.com': 'OpenAI',
            'developers.openai.com': 'OpenAI',
            'microsoft.com': 'Microsoft',
            'google.com': 'Google',
            'ai.google.dev': 'Google',
            'nvidia.com': 'NVIDIA',
            'intel.com': 'Intel',
            'deepspeed.ai': 'DeepSpeed',
            'langchain.com': 'LangChain',
            'llama.com': 'Meta',
            'ai.meta.com': 'Meta AI',
            'anthropic.com': 'Anthropic',
            'claude.com': 'Anthropic',
            'mistral.ai': 'Mistral AI',
            'cohere.com': 'Cohere',
            'x.ai': 'xAI',
            'gitcode.com': 'GitCode',
            'atomgit.com': 'AtomGit',
            'dmgmori.com': 'DMG Mori',
        }
        
        for domain_key, org in org_map.items():
            if domain == domain_key or domain.endswith(f'.{domain_key}'):
                return org
        
        # Extract organization from domain
        if 'readthedocs.io' in domain:
            # Extract project name from readthedocs URL
            parts = domain.split('.')
            if len(parts) >= 3 and parts[-2] == 'readthedocs':
                return parts[0].title()
        
        # Generic extraction: use the registrable-domain label instead of a
        # country, language, or service prefix such as ``de`` or ``news``.
        hostname = domain.split(':', 1)[0].strip('.').lower()
        domain_parts = [part for part in hostname.split('.') if part]
        compound_suffixes = {
            'ac.uk', 'co.uk', 'gov.uk', 'org.uk',
            'com.au', 'net.au', 'org.au',
            'co.jp', 'co.nz', 'com.br', 'com.cn', 'com.sg',
        }
        if len(domain_parts) >= 3 and '.'.join(domain_parts[-2:]) in compound_suffixes:
            return domain_parts[-3].title()
        if len(domain_parts) >= 2:
            return domain_parts[-2].title()
        if domain_parts:
            return domain_parts[0].title()
        
        return domain
    
    def _determine_site_type(self, domain: str, url: str) -> str:
        """Determine the type of website"""
        if 'readthedocs.io' in domain:
            return 'documentation'
        elif any(indicator in url.lower() for indicator in ['docs', 'documentation']):
            return 'documentation'
        elif any(indicator in url.lower() for indicator in ['api', 'reference']):
            return 'api_documentation'
        elif any(indicator in url.lower() for indicator in ['tutorial', 'guide', 'help']):
            return 'tutorial'
        elif any(indicator in url.lower() for indicator in ['blog', 'post']):
            return 'blog'
        else:
            return 'website'
    
    def _check_title_match(self, cited_title: str, page_title: str, page_description: str = None) -> bool:
        """Check if cited title matches page content"""
        cited_lower = cited_title.lower().strip()
        page_title_lower = page_title.lower().strip() if page_title else ''
        
        # Direct substring match
        if cited_lower in page_title_lower or page_title_lower in cited_lower:
            return True
        
        # Check key terms
        cited_words = set(word.strip('.,;:()[]') for word in cited_lower.split() if len(word.strip('.,;:()[]')) > 3)
        page_words = set(word.strip('.,;:()[]') for word in page_title_lower.split() if len(word.strip('.,;:()[]')) > 3)
        
        # If description is available, include it
        if page_description:
            desc_words = set(word.strip('.,;:()[]') for word in page_description.lower().split() if len(word.strip('.,;:()[]')) > 3)
            page_words.update(desc_words)
        
        # Check for significant overlap
        common_words = cited_words.intersection(page_words)
        if len(common_words) >= min(2, len(cited_words) // 2):
            return True
        
        # Check for technical terms that indicate same topic
        tech_terms = {'api', 'documentation', 'guide', 'tutorial', 'reference', 'docs'}
        if cited_words.intersection(tech_terms) and page_words.intersection(tech_terms):
            # If both mention technical terms, be more lenient
            return len(common_words) >= 1
        
        return False
    
    def _check_topic_relevance(self, cited_title: str, page_title: str, page_description: str, soup: BeautifulSoup) -> bool:
        """Check if the page content is relevant to the cited topic"""
        cited_lower = cited_title.lower()
        
        # Extract main content text for analysis
        content_text = ""
        if page_title:
            content_text += page_title.lower() + " "
        if page_description:
            content_text += page_description.lower() + " "
        
        # Get some body text
        main_content = soup.find('main') or soup.find('div', {'class': re.compile(r'content|main|body')}) or soup.find('body')
        if main_content:
            # Get first few paragraphs
            paragraphs = main_content.find_all('p')[:5]
            for p in paragraphs:
                content_text += p.text.lower() + " "
        
        # Extract key terms from cited title
        cited_terms = [word.strip('.,;:()[]') for word in cited_lower.split() if len(word.strip('.,;:()[]')) > 3]
        
        # Check if most key terms appear in content
        matches = sum(1 for term in cited_terms if term in content_text)
        return matches >= len(cited_terms) // 2  # At least half the terms should match
    
    def _determine_authors(self, cited_authors: List[str], site_info: Dict[str, Any], url: str) -> List[str]:
        """Use page authors when available, otherwise the website organization."""
        page_authors = site_info.get('authors') or []
        if page_authors:
            return page_authors
        return [site_info.get('organization', 'Unknown')]
    
    def _check_author_match(self, cited_authors: str, site_info: Dict[str, Any], url: str) -> bool:
        """Check cited authors against page authors, or the website fallback."""
        cited_lower = cited_authors.lower().strip()
        organization = site_info.get('organization', '').lower()
        domain = site_info.get('domain', '').lower()
        page_authors = [author.lower() for author in site_info.get('authors', [])]
        
        # Accept generic web resource terms - these are valid for any web URL
        generic_web_terms = [
            'web resource', 'web site', 'website', 'online resource', 
            'online', 'web', 'internet resource', 'web page', 'webpage'
        ]
        if cited_lower in generic_web_terms:
            return True
        
        if page_authors:
            cited_names = [
                name.strip()
                for name in re.split(r'\s*(?:,|;|\band\b|&)\s*', cited_lower)
                if name.strip()
            ]
            if not cited_names:
                cited_names = [cited_lower]
            matched = sum(
                1 for cited_name in cited_names
                if any(cited_name in author or author in cited_name for author in page_authors)
            )
            return matched >= max(1, int(len(cited_names) * 0.6 + 0.999))

        # Direct organization matches when the page has no named author
        if cited_lower in organization or organization in cited_lower:
            return True
        
        # Handle common abbreviations and variations
        author_patterns = {
            'o. runtime': ['onnx', 'runtime', 'onnxruntime'],
            'deepspeed': ['deepspeed', 'microsoft'],
            'openai': ['openai', 'open ai'],
            'hugging face': ['huggingface', 'hf', 'h.f.'],
            'google': ['google', 'alphabet'],
            'microsoft': ['microsoft', 'ms', 'msft'],
        }
        
        for pattern, variants in author_patterns.items():
            if any(variant in cited_lower for variant in variants):
                if any(variant in organization or variant in domain for variant in variants):
                    return True
        
        # Check if domain contains author info
        if any(word in domain for word in cited_lower.split() if len(word) > 3):
            return True
        
        # For documentation sites, be more lenient
        if site_info.get('site_type') in ['documentation', 'api_documentation']:
            return True  # Documentation authorship is often ambiguous
        
        return False
    
    def _handle_pdf_reference(self, reference, response, web_url):
        """Handle PDF document references"""
        logger.debug(f"Handling PDF reference: {web_url}")
        
        # For PDFs, we can't extract much content, so we do basic verification
        verified_data = {
            'title': reference.get('title', ''),
            'authors': reference.get('authors', []),
            'year': reference.get('year'),
            'venue': 'PDF Document',
            'url': web_url,
            '_matched_database': 'PDF Document',
            'web_metadata': {
                'content_type': response.headers.get('content-type', ''),
                'content_length': response.headers.get('content-length', ''),
                'final_url': response.url,
                'status_code': response.status_code
            }
        }
        
        # Accessibility is sufficient here; domain reputation is not evidence
        # that the PDF itself is invalid.
        return verified_data, [], web_url
    
    def _handle_blocked_resource(self, reference, web_url):
        """Handle resources that return 403 (blocked by bot detection)"""
        logger.debug(f"Handling blocked resource: {web_url}")
        
        # For blocked resources, we can still do basic verification based on URL patterns
        domain = urlparse(web_url).netloc.lower()
        
        # Determine if this is a trusted domain
        trusted_domains = [
            'intel.com', 'nvidia.com', 'microsoft.com', 'google.com', 'openai.com',
            'adobe.com', 'apple.com', 'arxiv.org', 'ieee.org', 'acm.org',
            'arxiv.org', 'semanticscholar.org'
        ]
        
        is_trusted = any(trusted in domain for trusted in trusted_domains)
        
        verified_data = {
            'title': reference.get('title', ''),
            'authors': reference.get('authors', []),
            'year': reference.get('year'),
            'venue': 'PDF Document' if web_url.lower().endswith('.pdf') else 'Web Page',
            'url': web_url,
            '_matched_database': 'PDF Document' if web_url.lower().endswith('.pdf') else 'Web Page',
            'web_metadata': {
                'status_code': 403,
                'domain': domain,
                'trusted_domain': is_trusted,
                'access_blocked': True
            }
        }
        
        errors = []
        if not is_trusted:
            errors.append({
                "warning_type": "access",
                "warning_details": f"Access blocked by site (403) and domain not in trusted list: {domain}",
                "http_status": 403,
                "access_failure_type": "access_blocked",
            })
        else:
            # For trusted domains that block access, we assume the resource exists
            errors.append({
                "warning_type": "access",
                "warning_details": "Access blocked by site but domain is trusted (likely bot protection)",
                "http_status": 403,
                "access_failure_type": "access_blocked",
            })
        
        return verified_data, errors, web_url

    def check_unverified_url_reference(self, reference: Dict[str, Any]) -> str:
        """
        Check a URL from an unverified reference to determine the specific unverified reason
        
        Args:
            reference: Reference dictionary with title, authors, year, url, etc.
            
        Returns:
            String with the specific unverified reason:
            - "non-existent web page" if the page doesn't exist
            - "paper not found and URL doesn't reference it" if page exists but doesn't contain title
            - "paper not verified but URL references paper" if page exists and contains title
        """
        logger.debug(f"Checking unverified URL reference: {reference.get('title', 'Untitled')}")
        
        # Extract URL from reference
        web_url = self.reference_url(reference)
        if not web_url:
            return "paper not found and URL doesn't reference it"  # No URL to check
        
        # Make request to check if page exists
        response, request_failure = self._request_page(web_url)
        if request_failure:
            return request_failure['error_details']
        soup, access_finding = self._inspect_access_response(response, web_url)
        if access_finding:
            if access_finding.get('requires_authentication'):
                return "authentication required"
            return "paper not verified; cited URL could not be accessed"
        
        if response.status_code == 404:
            return http_access_failure(404)['error_details']
        elif response.status_code == 403:
            return http_access_failure(403)['error_details']
        elif response.status_code != 200:
            return http_access_failure(response.status_code)['error_details']
        
        try:
            # Parse HTML content to search for title
            if _is_pdf_response(response):
                # For PDFs, we can't search content, so assume it's referenced if accessible
                return "paper not verified but URL references paper"
            
            # Parse HTML content
            soup = soup if soup is not None else BeautifulSoup(response.content, 'html.parser')
            
            # Extract page content for searching
            page_title = self._extract_page_title(soup)
            page_description = self._extract_description(soup)
            
            # Get the full page text for comprehensive searching
            page_text = soup.get_text().lower()
            
            # Get the reference title to search for
            cited_title = reference.get('title', '').strip()
            if not cited_title:
                return "paper not found and URL doesn't reference it"
            
            # Search for the title in various ways
            cited_title_lower = cited_title.lower()
            
            # Direct search in page text
            if cited_title_lower in page_text:
                return "paper not verified but URL references paper"
            
            # Search for key words from the title
            cited_words = set(word.strip('.,;:()[]{}') for word in cited_title_lower.split() 
                             if len(word.strip('.,;:()[]{}')) > 3)
            
            # Check if significant portion of title words appear in page
            page_words = set(word.strip('.,;:()[]{}') for word in page_text.split() 
                           if len(word.strip('.,;:()[]{}')) > 3)
            
            common_words = cited_words.intersection(page_words)
            
            # If most of the title words are found, consider it referenced
            if len(common_words) >= max(1, len(cited_words) * 0.6):  # At least 60% of words match
                return "paper not verified but URL references paper"
            
            # Also check the extracted title and description specifically
            if page_title:
                if self._check_title_match(cited_title, page_title, page_description):
                    return "paper not verified but URL references paper"
            
            # Title not found in page content
            return "paper not found and URL doesn't reference it"
            
        except Exception as e:
            logger.error(f"Error checking unverified URL {web_url}: {e}")
            return "paper not found and URL doesn't reference it"

    def verify_raw_url_for_unverified_reference(self, reference: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """
        Verify a raw URL from an unverified reference - can return verified data if appropriate
        
        Args:
            reference: Reference dictionary with title, authors, year, url, etc.
            
        Returns:
            Tuple of (verified_data, errors, url) where:
            - verified_data: Dict with verified data if URL should be considered verified, None otherwise
            - errors: List of error dictionaries with specific unverified reasons
            - url: The URL that was checked
        """
        logger.debug(f"Verifying raw URL for unverified reference: {reference.get('title', 'Untitled')}")
        
        # Extract URL from reference
        web_url = self.reference_url(reference)
        if not web_url:
            return None, [{"error_type": "unverified", "error_details": "paper not found and URL doesn't reference it"}], None
        
        # Make request to check if page exists
        response, request_failure = self._request_page(web_url)
        if request_failure:
            return None, [request_failure], web_url
        final_url = getattr(response, 'url', None) or web_url
        soup, access_finding = self._inspect_access_response(response, web_url)
        if access_finding:
            return None, [access_finding], web_url
        
        if response.status_code == 404:
            return None, [http_access_failure(404)], web_url
        elif response.status_code == 403:
            # A blocked scholarly landing page cannot confirm the cited work.
            if self.is_scholarly_source_url(web_url):
                return None, [http_access_failure(403)], web_url
            # For blocked resources, we can't check content but assume page exists
            venue_field = reference.get('journal') or reference.get('venue') or reference.get('booktitle')
            if not venue_field or self._is_web_content_venue(venue_field, web_url):
                # No venue, or venue is a web content source (news, blog, etc.) — treat as verified
                verified_data = {
                    'title': reference.get('title', ''),
                    'authors': reference.get('authors', []),
                    'year': reference.get('year'),
                    'venue': venue_field or 'Web Page',
                    'url': web_url,
                    '_matched_database': 'Web Page',
                    'web_metadata': {
                        'status_code': 403,
                        'access_blocked': True,
                        'final_url': final_url,
                    }
                }
                return verified_data, [], web_url
            else:
                return None, [http_access_failure(403)], web_url
        elif response.status_code != 200:
            return None, [http_access_failure(response.status_code)], web_url
        
        try:
            # Parse HTML content to search for title
            if _is_pdf_response(response):
                # For PDFs, treat as verified if no venue or venue is web content
                venue_field = reference.get('journal') or reference.get('venue') or reference.get('booktitle')
                if not venue_field or self._is_web_content_venue(venue_field, web_url):
                    verified_data = {
                        'title': reference.get('title', ''),
                        'authors': reference.get('authors', []),
                        'year': reference.get('year'),
                        'venue': venue_field or 'PDF Document',
                        'url': web_url,
                        '_matched_database': 'PDF Document',
                        'web_metadata': {
                            'content_type': response.headers.get('content-type', ''),
                            'final_url': final_url,
                            'status_code': response.status_code
                        }
                    }
                    return verified_data, [], web_url
                else:
                    return None, [{"error_type": "unverified", "error_details": "paper not verified but URL references paper"}], web_url
            
            # Parse HTML content
            soup = soup if soup is not None else BeautifulSoup(response.content, 'html.parser')
            
            # Extract page content for searching
            page_title = self._extract_page_title(soup)
            page_description = self._extract_description(soup)
            
            # Get the full page text for comprehensive searching
            page_text = soup.get_text().lower()
            
            # Get the reference title to search for
            cited_title = reference.get('title', '').strip()
            if not cited_title:
                return None, [{"error_type": "unverified", "error_details": "paper not found and URL doesn't reference it"}], web_url
            
            # Search for the title in various ways
            cited_title_lower = cited_title.lower()
            title_found = False
            
            # Direct search in page text
            if cited_title_lower in page_text:
                title_found = True
            
            # Search for key words from the title
            if not title_found:
                cited_words = set(word.strip('.,;:()[]{}') for word in cited_title_lower.split() 
                                 if len(word.strip('.,;:()[]{}')) > 3)
                
                # Check if significant portion of title words appear in page
                page_words = set(word.strip('.,;:()[]{}') for word in page_text.split() 
                               if len(word.strip('.,;:()[]{}')) > 3)
                
                common_words = cited_words.intersection(page_words)
                
                # If most of the title words are found, consider it referenced
                if len(common_words) >= max(1, len(cited_words) * 0.6):  # At least 60% of words match
                    title_found = True
            
            # Also check the extracted title and description specifically
            if not title_found and page_title:
                if self._check_title_match(cited_title, page_title, page_description):
                    title_found = True
            
            # Determine if this should be verified or unverified
            if title_found:
                # Check if reference should be verified based on venue type
                venue_field = reference.get('journal') or reference.get('venue') or reference.get('booktitle')
                
                if not venue_field:
                    # No venue specified - verify with URL as venue
                    site_info = self._extract_site_info(soup, web_url)
                    venue = site_info.get('organization', 'Web Page') if site_info.get('organization') != site_info.get('domain') else 'Web Page'
                    
                    verified_data = {
                        'title': reference.get('title', ''),
                        'authors': self._determine_authors(reference.get('authors', []), site_info, web_url),
                        'year': reference.get('year'),
                        'venue': venue,
                        'url': web_url,
                        '_matched_database': 'Web Page',
                        'web_metadata': {
                            'page_title': page_title,
                            'description': page_description,
                            'site_info': site_info,
                            'final_url': final_url,
                            'status_code': response.status_code
                        }
                    }
                    logger.debug(f"URL verified as valid source for reference without venue: {web_url}")
                    return verified_data, [], web_url
                elif self._is_web_content_venue(venue_field, web_url) or self._is_trusted_web_content_url(web_url):
                    # Has venue but it's a web content venue (news, blog, etc.) - verify it
                    site_info = self._extract_site_info(soup, web_url)
                    verified_data = {
                        'title': reference.get('title', ''),
                        'authors': self._determine_authors(reference.get('authors', []), site_info, web_url),
                        'year': reference.get('year'),
                        'venue': venue_field,  # Keep the original venue
                        'url': web_url,
                        '_matched_database': 'Web Page',
                        'web_metadata': {
                            'page_title': page_title,
                            'description': page_description,
                            'site_info': site_info,
                            'final_url': final_url,
                            'status_code': response.status_code
                        }
                    }
                    logger.debug(f"URL verified as valid web content source: {web_url}")
                    return verified_data, [], web_url
                else:
                    # Has academic venue but URL references paper - still unverified (needs proper paper verification)
                    return None, [{"error_type": "unverified", "error_details": "paper not verified but URL references paper"}], web_url
            else:
                # Title not found in page content
                return None, [{"error_type": "unverified", "error_details": "paper not found and URL doesn't reference it"}], web_url
            
        except Exception as e:
            logger.error(f"Error checking raw URL {web_url}: {e}")
            return None, [self._url_access_failure('Could not process the cited web page')], web_url

    def _is_web_content_venue(self, venue: str, url: str) -> bool:
        """
        Determine if a venue represents web content rather than academic publication
        
        Args:
            venue: The venue string (journal, venue, or booktitle)
            url: The URL being checked (for additional context)
            
        Returns:
            True if this represents web content that can be verified via URL
        """
        if not venue:
            return False
            
        venue_lower = venue.lower().strip()
        
        # News organizations and media outlets  
        news_indicators = [
            'news', 'cbc', 'bbc', 'cnn', 'reuters', 'associated press', 'ap news',
            'npr', 'pbs', 'abc news', 'nbc news', 'fox news', 'guardian', 'times',
            'post', 'herald', 'tribune', 'gazette', 'chronicle', 'observer',
            'magazine', 'weekly', 'daily', 'today', 'report', 'wire', 'press'
        ]
        
        # Special case for Wall Street Journal
        if any(word in venue_lower for word in ['wall street', 'wsj']):
            news_indicators.append('journal')
        
        # Technology and industry publications
        tech_publications = [
            'techcrunch', 'wired', 'ars technica', 'the verge', 'engadget',
            'zdnet', 'cnet', 'computerworld', 'infoworld', 'pcmag', 'pcworld',
            'ieee spectrum', 'mit technology review', 'scientific american'
        ]
        
        # Blogs and web platforms
        blog_platforms = [
            'blog', 'medium', 'substack', 'wordpress', 'blogspot', 'tumblr',
            'linkedin', 'facebook', 'twitter', 'reddit', 'stack overflow',
            'github pages', 'personal website', 'company blog'
        ]
        
        # Government and organizational websites
        org_indicators = [
            'government', 'gov', '.org', 'agency', 'department', 'ministry',
            'commission', 'bureau', 'office', 'administration', 'institute',
            'foundation', 'association', 'society', 'center', 'centre',
            'council', 'committee', 'board', 'union', 'federation', 'alliance',
            'coalition', 'consortium', 'network', 'group', 'organization',
            'organisation', 'corp', 'corporation', 'company', 'ltd', 'inc',
            'update', 'bulletin', 'newsletter',
            'ezine', 'e-zine', 'briefing', 'advisory', 'alert', 'insight',
            'insights', 'memo', 'memorandum', 'circular', 'notice',
        ]
        
        # Documentation and technical resources
        tech_resources = [
            'documentation', 'docs', 'api', 'reference', 'guide', 'tutorial',
            'manual', 'readme', 'wiki', 'help', 'support', 'developer',
            'technical', 'white paper', 'whitepaper', 'brief', 'overview',
            'policy', 'strategy', 'report', 'study', 'analysis', 'research',
            'model card', 'model cards', 'prompt format', 'prompt formats',
            'release announcement', 'release notes', 'tech introduction',
            'product documentation', 'model documentation',
        ]
        
        # Check URL domain for additional context
        url_lower = url.lower() if url else ''
        
        # Known web content domains in URL
        web_domains = [
            'cbc.ca', 'bbc.com', 'cnn.com', 'reuters.com', 'npr.org', 'pbs.org',
            'nytimes.com', 'washingtonpost.com', 'theguardian.com', 'wsj.com',
            'techcrunch.com', 'wired.com', 'theverge.com', 'arstechnica.com',
            'medium.com', 'substack.com', 'linkedin.com', 'github.io',
            'gitcode.com', 'atomgit.com', 'readthedocs.io', 'stackoverflow.com', 'reddit.com',
            'llama.com', 'ai.meta.com', 'anthropic.com', 'claude.com',
            'platform.openai.com', 'developers.openai.com', 'ai.google.dev',
            'deepmind.google', 'mistral.ai', 'cohere.com', 'x.ai',
        ]
        
        # Combine all indicators
        all_indicators = news_indicators + tech_publications + blog_platforms + org_indicators + tech_resources
        
        # Academic venue indicators that should NOT be considered web content
        academic_indicators = [
            'proceedings', 'conference', 'symposium', 'workshop', 'transactions',
            'journal of', 'international journal', 'acm', 'ieee', 'springer',
            'nature', 'science', 'cell', 'lancet', 'plos', 'arxiv', 'pubmed',
            'artificial intelligence', 'machine learning', 'computer vision',
            'neural', 'computing', 'robotics', 'bioinformatics'
        ]
        
        # Check if venue is clearly academic (should not be treated as web content)
        is_academic = any(indicator in venue_lower for indicator in academic_indicators)
        if is_academic:
            return False
        
        # Known academic domains in URL - if URL is from an academic domain, not web content
        academic_domains = [
            'ieee.org', 'acm.org', 'springer.com', 'sciencedirect.com',
            'wiley.com', 'nature.com', 'science.org', 'cell.com',
            'thelancet.com', 'plos.org', 'arxiv.org', 'pubmed.ncbi.nlm.nih.gov',
            'scholar.google.com', 'researchgate.net', 'academia.edu',
            'ssrn.com', 'jstor.org', 'elsevier.com', 'sagepub.com',
            'tandfonline.com', 'oup.com', 'cambridge.org',
        ]
        url_is_academic = any(domain in url_lower for domain in academic_domains)
        if url_is_academic:
            return False

        # Hosts we already trust as web-content sources elsewhere in this class
        # count here too. Without this the two helpers disagree: a Hugging Face
        # model card was "trusted" for one decision and unknown for the other,
        # so a venue like "Open-weight release" fell through to an error.
        if self._is_trusted_web_content_url(url):
            return True
        
        # Check if venue matches any web content indicators
        venue_matches = any(indicator and indicator in venue_lower for indicator in all_indicators)
        
        # Check if URL domain suggests web content
        url_matches = any(domain in url_lower for domain in web_domains)
        
        # Special case: if URL contains news/blog/docs indicators, lean towards web content
        url_content_indicators = ['news', 'blog', 'post', 'article', 'docs', 'help', 'guide', 'resources', 'policy', 'strategy', 'insights', 'publications', 'updates', 'ezine', 'model', 'models', 'release', 'releases']
        url_has_content_indicators = any(indicator in url_lower for indicator in url_content_indicators)
        
        # Special case: Check if venue is an organizational acronym/name that matches the URL domain
        # This handles cases like "AECEA" on aecea.ca domain
        organizational_match = self._check_organizational_venue_match(venue, url_lower)
        
        return venue_matches or url_matches or url_has_content_indicators or organizational_match

    def _is_trusted_web_content_url(self, url: str) -> bool:
        """Return True for non-academic URLs that are appropriate web sources.

        This is intentionally narrower than ``is_web_page_url``: it is used only
        after a page was fetched and the cited title was found on that page.
        It lets official blogs, docs, model cards, project pages, and GitHub
        Pages sources verify even when the venue field was incorrectly labeled
        as an academic venue such as ``arXiv preprint``.
        """
        if not url:
            return False

        url_lower = url.lower()
        academic_domains = [
            'ieee.org', 'acm.org', 'springer.com', 'sciencedirect.com',
            'wiley.com', 'nature.com', 'science.org', 'cell.com',
            'thelancet.com', 'plos.org', 'arxiv.org', 'pubmed.ncbi.nlm.nih.gov',
            'scholar.google.com', 'researchgate.net', 'academia.edu',
            'ssrn.com', 'jstor.org', 'elsevier.com', 'sagepub.com',
            'tandfonline.com', 'oup.com', 'cambridge.org', 'openreview.net',
        ]
        if any(domain in url_lower for domain in academic_domains):
            return False

        trusted_domains = [
            'anthropic.com', 'claude.com', 'openai.com', 'platform.openai.com',
            'developers.openai.com', 'llama.com', 'ai.meta.com', 'huggingface.co',
            'github.io', 'gitcode.com', 'atomgit.com', 'readthedocs.io',
            'ai.google.dev', 'deepmind.google', 'mistral.ai', 'cohere.com', 'x.ai',
        ]
        if any(domain in url_lower for domain in trusted_domains):
            return True

        content_indicators = [
            'blog', 'news', 'docs', 'documentation', 'model', 'models',
            'model-card', 'release', 'releases', 'project', 'projects',
            'repository', 'leaderboard', 'dataset', 'datasets', 'demo',
        ]
        return any(indicator in url_lower for indicator in content_indicators)
    
    def _check_organizational_venue_match(self, venue: str, url_lower: str) -> bool:
        """
        Check if the venue represents an organization that matches the URL domain
        
        Args:
            venue: The venue string
            url_lower: The lowercased URL
            
        Returns:
            True if venue appears to be the organization publishing on their own domain
        """
        if not venue or not url_lower:
            return False
        
        venue_lower = venue.lower().strip()
        
        # Extract domain from URL
        from urllib.parse import urlparse
        try:
            parsed_url = urlparse(url_lower)
            domain = parsed_url.netloc.lower()
            
            # Remove common prefixes
            domain = domain.replace('www.', '')
            
            # Check if venue is likely an acronym (short, all caps or mixed case)
            is_likely_acronym = (len(venue) <= 10 and 
                               (venue.isupper() or 
                                any(c.isupper() for c in venue) and len(venue.split()) == 1))
            
            # Check if venue appears in domain
            venue_clean = ''.join(c for c in venue_lower if c.isalnum())
            
            if venue_clean and venue_clean in domain:
                return True
            
            # For acronyms, check if the acronym could match the domain
            if is_likely_acronym:
                # Split venue into words and check if initials match domain
                venue_words = venue_lower.replace('.', ' ').split()
                if len(venue_words) == 1 and len(venue_words[0]) <= 6:
                    # Single word acronym - check if it's in the domain
                    if venue_words[0] in domain:
                        return True
            
            # Check for educational/professional associations with .ca, .org, .edu domains
            if any(domain.endswith(tld) for tld in ['.ca', '.org', '.edu', '.gov']):
                # These domains often host organizational content
                if any(org_word in venue_lower for org_word in [
                    'association', 'society', 'institute', 'foundation', 'center',
                    'centre', 'council', 'committee', 'board', 'agency', 'department'
                ]):
                    return True
                
                # Check if venue is a short organizational name/acronym
                if is_likely_acronym:
                    return True
            
            return False
            
        except Exception:
            return False
