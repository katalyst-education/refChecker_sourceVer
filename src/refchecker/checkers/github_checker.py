#!/usr/bin/env python3

import base64
import requests
import re
import logging
from urllib.parse import quote, unquote, urlparse, urlsplit
from typing import Dict, Optional, Tuple, List, Any
from refchecker.utils.text_utils import strip_latex_commands

logger = logging.getLogger(__name__)
_GITHUB_REPOS_API = 'https://api.github.com/repos'
# "_" occurs in enterprise-managed accounts (name_company).
_OWNER_NAME = re.compile(r'[A-Za-z0-9_-]{1,39}')
_REPO_NAME = re.compile(r'(?!\.{1,2}\Z)[A-Za-z0-9._-]{1,100}')
_COMMIT_SHA = re.compile(r'[0-9a-fA-F]{40}')
_MAX_REF_PREFIXES = 8  # At most 16 exact-ref requests per named blob URL.
_MAX_TAG_HOPS = 3

class GitHubChecker:
    """
    Checker for verifying GitHub repository references
    """
    
    def __init__(self, github_token: Optional[str] = None):
        """
        Initialize GitHub checker
        
        Args:
            github_token: Optional GitHub API token for higher rate limits
        """
        self.github_token = github_token
        self.base_headers = {
            'Accept': 'application/vnd.github.v3+json',
            'User-Agent': 'refchecker-academic-tool'
        }
        if github_token:
            self.base_headers['Authorization'] = f'token {github_token}'
    
    @staticmethod
    def _owner_name(segment: str) -> Optional[str]:
        """Decode a cited URL segment; None unless GitHub allows it as an account name."""
        name = unquote(segment)
        return name if _OWNER_NAME.fullmatch(name) else None

    def _repo_names(self, owner_segment: str, repo_segment: str) -> Optional[Tuple[str, str]]:
        """Decode the cited owner and repository, so that only possible names reach an API address."""
        owner = self._owner_name(owner_segment)
        repo = re.sub(r'\.git\Z', '', unquote(repo_segment), flags=re.IGNORECASE)
        return (owner, repo) if owner and _REPO_NAME.fullmatch(repo) else None

    def extract_github_repo_info(self, url: str) -> Optional[Tuple[str, str]]:
        """
        Extract owner and repository name from GitHub URL
        
        Args:
            url: GitHub URL
            
        Returns:
            Tuple of (owner, repo) or None if not a valid GitHub URL
        """
        if not url:
            return None
            
        url = url.strip().rstrip('/')
        
        # Handle various GitHub URL formats
        patterns = [
            r'https?://github\.com/([^/?#]+)/([^/?#]+)(?:[/?#].*)?$',
            r'git@github\.com:([^/]+)/([^/]+)$'
        ]
        
        for pattern in patterns:
            match = re.match(pattern, url, re.IGNORECASE)
            if match:
                return self._repo_names(*match.groups())
        
        return None

    def _github_blob_parts(self, url: str) -> Optional[List[str]]:
        if not url:
            return None
        try:
            parsed = urlsplit(url.strip())
        except ValueError:
            return None
        if parsed.scheme not in {'http', 'https'} or parsed.netloc.lower() not in {'github.com', 'www.github.com'}:
            return None
        parts = parsed.path[1:].split('/')
        return parts if len(parts) >= 3 and parts[2].lower() == 'blob' else None

    def _parse_github_blob(self, url: str) -> Optional[Tuple[str, str, List[str]]]:
        """Parse the repository and decoded segments, without guessing the ref boundary."""
        parts = self._github_blob_parts(url)
        if not parts or len(parts) < 5:
            return None
        # urlsplit drops tabs and line breaks, so take the names from the URL as cited.
        repo_info = self._repo_names(*url.strip().split('/')[3:5])
        suffix = [unquote(part) for part in parts[3:]]
        if not repo_info or not suffix[0] or any(
            part in {'', '.', '..'} or '/' in part for part in suffix[1:]
        ):
            return None
        return *repo_info, suffix

    @staticmethod
    def _valid_ref_name(name: str) -> bool:
        # Git check-ref-format rules for a name under refs/heads/ or refs/tags/.
        return not (
            name == '@' or name.endswith('.') or '..' in name or '@{' in name
            or re.search(r'[\x00-\x20\x7f~^:?*\[\\]', name)
            or any(not part or part.startswith('.') or part.endswith('.lock') for part in name.split('/'))
        )

    def _resolve_blob_ref(self, api_url: str, suffix: List[str]) -> Optional[Tuple[str, str, str]]:
        """Return the cited ref, file path, and commit SHA only for a unique interpretation."""
        first = suffix[0]
        if _COMMIT_SHA.fullmatch(first):
            return first, '/'.join(suffix[1:]), first
        # Exact heads/tags cannot rule out a short commit ID or the HEAD alias.
        if first == 'HEAD' or re.fullmatch(r'[0-9a-fA-F]{4,39}', first):
            return None

        match = None
        try:
            for boundary in range(1, len(suffix)):
                name = '/'.join(suffix[:boundary])
                if not self._valid_ref_name(name):
                    continue
                # /git/ref is exact, unlike /git/matching-refs. A Contents 200 cannot
                # tell which ref the citation denotes, so never use it for this decision.
                for namespace in ('heads', 'tags'):
                    response = requests.get(
                        f'{api_url}/git/ref/{namespace}/{quote(name, safe="/")}',
                        headers=self.base_headers, timeout=10, allow_redirects=False,
                    )
                    if response.status_code == 404:
                        continue
                    if response.status_code != 200 or match is not None:
                        return None
                    payload = response.json()
                    if not isinstance(payload, dict) or payload.get('ref') != f'refs/{namespace}/{name}':
                        return None
                    match = name, '/'.join(suffix[boundary:]), payload.get('object')

            if match is not None:
                name, path, git_object = match
                sha = self._ref_commit_sha(api_url, git_object)
                if sha is not None:
                    return name, path, sha
        except (requests.RequestException, ValueError) as exc:
            logger.debug('GitHub blob ref lookup failed: %s', exc)
        return None

    def _ref_commit_sha(self, api_url: str, git_object: Any) -> Optional[str]:
        # An annotated tag points to a tag object; pin Contents to its commit instead.
        for hop in range(_MAX_TAG_HOPS + 1):
            if not isinstance(git_object, dict):
                return None
            sha = git_object.get('sha')
            if not isinstance(sha, str) or not _COMMIT_SHA.fullmatch(sha):
                return None
            if git_object.get('type') == 'commit':
                return sha
            if git_object.get('type') != 'tag' or hop == _MAX_TAG_HOPS:
                return None
            response = requests.get(
                f'{api_url}/git/tags/{sha}', headers=self.base_headers, timeout=10, allow_redirects=False,
            )
            if response.status_code != 200:
                return None
            payload = response.json()
            if not isinstance(payload, dict) or payload.get('sha') != sha:
                return None
            git_object = payload.get('object')
        return None

    def extract_github_owner_info(self, url: str) -> Optional[str]:
        """
        Extract an owner/organization name from a GitHub profile URL.

        This intentionally only matches root owner URLs (github.com/owner),
        not repository URLs, which are handled by extract_github_repo_info().
        """
        # urlparse drops tabs and line breaks, which would join two parts into another name.
        if not url or re.search(r'[\t\r\n]', url.strip()):
            return None

        parsed = urlparse(url.strip())
        if parsed.netloc.lower() not in {'github.com', 'www.github.com'}:
            return None

        parts = parsed.path[1:].rstrip('/').split('/')
        if len(parts) != 1:
            return None

        owner = self._owner_name(parts[0])
        if owner is None or owner.lower() in {'features', 'topics', 'collections', 'trending', 'marketplace', 'explore'}:
            return None
        return owner

    def is_github_reference_url(self, url: str) -> bool:
        """Return True for GitHub repo or blob URLs and root owner/org URLs."""
        return (
            self.is_github_url(url)
            or self.extract_github_owner_info(url) is not None
        )
    
    def is_github_url(self, url: str) -> bool:
        """
        Check if URL is a GitHub repository or blob URL
        
        Args:
            url: URL to check
            
        Returns:
            True if it's a GitHub repository or blob URL
        """
        return self._github_blob_parts(url) is not None or self.extract_github_repo_info(url) is not None
    
    def verify_reference(self, reference: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """
        Verify a GitHub file, repository, or owner/organization reference
        
        Args:
            reference: Reference dictionary with title, authors, year, url, etc.
            
        Returns:
            Tuple of (verified_data, errors, paper_url) where:
            - verified_data: Dict with verified GitHub information or None
            - errors: List of error/warning dictionaries
            - paper_url: The GitHub URL
        """
        logger.debug(f"Verifying GitHub reference: {reference.get('title', 'Untitled')}")
        
        # Extract GitHub URL from reference
        github_url = None
        if reference.get('url') and self.is_github_url(reference['url']):
            github_url = reference['url']
        elif reference.get('url') and self.extract_github_owner_info(reference['url']):
            github_url = reference['url']
        elif reference.get('venue') and 'github.com' in reference.get('venue', ''):
            # Sometimes GitHub URLs are in the venue field
            venue_parts = reference['venue'].split()
            for part in venue_parts:
                if self.is_github_reference_url(part):
                    github_url = part
                    break
        
        if not github_url:
            logger.debug("No GitHub URL found in reference")
            return None, [], None
        
        # Recognized blob URLs must not fall back to verifying the repository itself.
        blob = self._parse_github_blob(github_url)
        if blob:
            repo_info = blob[:2]
        elif self._github_blob_parts(github_url) is not None:
            return None, [{"error_type": "unverified", "error_details": "Invalid GitHub file URL"}], github_url
        else:
            repo_info = self.extract_github_repo_info(github_url)
        if not repo_info:
            owner = self.extract_github_owner_info(github_url)
            if owner:
                return self._verify_owner_reference(reference, github_url, owner)
            logger.debug(f"Could not parse GitHub URL: {github_url}")
            return None, [{"error_type": "unverified", "error_details": "Invalid GitHub URL format"}], github_url
        
        owner, repo = repo_info
        api_url = f'{_GITHUB_REPOS_API}/{owner}/{repo}'
        
        try:
            # Make API request
            response = requests.get(api_url, headers=self.base_headers, timeout=10)
            
            if response.status_code == 404:
                logger.debug(f"GitHub repository not found: {owner}/{repo}")
                return None, [{"error_type": "unverified", "error_details": "Repository not found or is private"}], github_url
            elif response.status_code == 403:
                logger.warning("GitHub API rate limit exceeded")
                return None, [{"error_type": "unverified", "error_details": "GitHub API rate limit exceeded"}], github_url
            elif response.status_code != 200:
                logger.warning(f"GitHub API error {response.status_code} for {owner}/{repo}")
                return None, [{"error_type": "unverified", "error_details": f"GitHub API error: {response.status_code}"}], github_url
            
            repo_data = response.json()
            
            # Extract repository metadata
            actual_name = repo_data.get('name', '')
            actual_description = repo_data.get('description', '') or ''
            actual_owner = repo_data.get('owner', {}).get('login', '')
            actual_owner_name = repo_data.get('owner', {}).get('name', actual_owner) or actual_owner
            created_at = repo_data.get('created_at', '')
            archived = repo_data.get('archived', False)
            
            # Parse creation year
            creation_year = None
            if created_at:
                try:
                    creation_year = int(created_at.split('-')[0])
                except (ValueError, IndexError):
                    pass
            
            if blob:
                suffix = blob[2]
                if len(suffix) - 1 > _MAX_REF_PREFIXES and not _COMMIT_SHA.fullmatch(suffix[0]):
                    return None, [{
                        'error_type': 'unverified',
                        'error_details': 'GitHub file URL has too many possible ref boundaries; use a full commit SHA permalink.',
                    }], github_url
                resolved = self._resolve_blob_ref(api_url, suffix)
                if resolved is None:
                    return None, [{
                        'error_type': 'unverified',
                        'error_details': 'Could not resolve a unique GitHub file ref; use a full commit SHA permalink.',
                    }], github_url
                return self._verify_file_reference(reference, github_url, repo_data, repo_info, resolved, creation_year)

            # Create verified data structure
            verified_data = {
                'title': actual_description if actual_description else actual_name,
                'authors': [actual_owner_name] if actual_owner_name else [actual_owner],
                'year': creation_year,
                'venue': 'GitHub Repository',
                'url': github_url,
                '_matched_database': 'GitHub',
                'github_metadata': {
                    'name': actual_name,
                    'description': actual_description,
                    'owner': actual_owner,
                    'owner_name': actual_owner_name,
                    'created_year': creation_year,
                    'stars': repo_data.get('stargazers_count', 0),
                    'language': repo_data.get('language', ''),
                    'license': repo_data.get('license', {}).get('name', '') if repo_data.get('license') else '',
                    'archived': archived
                }
            }
            
            # Verify title
            errors = []
            cited_title = reference.get('title', '').strip()
            if cited_title:
                title_match = self._check_title_match(cited_title, actual_name, actual_description)
                if not title_match:
                    from refchecker.utils.error_utils import format_title_mismatch
                    # Clean the cited title for display (remove LaTeX commands like {LLM}s -> LLMs)
                    clean_cited_title = strip_latex_commands(cited_title)
                    details = format_title_mismatch(clean_cited_title, actual_name)
                    if actual_description:
                        snippet = actual_description[:100] + ('...' if len(actual_description) > 100 else '')
                        details += f" ({snippet})"
                    errors.append({
                        "warning_type": "title",
                        "warning_details": details
                    })
            
            # Verify authors
            cited_authors = reference.get('authors', [])
            if cited_authors:
                author_str = ', '.join(cited_authors) if isinstance(cited_authors, list) else str(cited_authors)
                author_match = self._check_author_match(author_str, actual_owner, actual_owner_name)
                if not author_match:
                    from refchecker.utils.error_utils import format_three_line_mismatch
                    left = author_str
                    right = f"{actual_owner} ({actual_owner_name})" if actual_owner_name else actual_owner
                    details = format_three_line_mismatch("Author mismatch", left, right)
                    errors.append({
                        "warning_type": "author",
                        "warning_details": details
                    })
            
            # Verify year
            cited_year = reference.get('year')
            if cited_year and creation_year:
                try:
                    cited_year_int = int(cited_year)
                    if cited_year_int < creation_year:
                        from refchecker.utils.error_utils import format_year_mismatch
                        errors.append({
                            "warning_type": "year",
                            "warning_details": format_year_mismatch(cited_year, creation_year),
                            "ref_year_correct": str(creation_year)
                        })
                except (ValueError, TypeError):
                    pass
            
            # Add notes for archived repositories
            if archived:
                errors.append({
                    "warning_type": "status",
                    "warning_details": "Repository is archived (no longer actively maintained)"
                })
            
            logger.debug(f"GitHub verification successful for {owner}/{repo}")
            return verified_data, errors, github_url
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Network error accessing GitHub API for {owner}/{repo}: {e}")
            return None, [{"error_type": "unverified", "error_details": f"Network error: {str(e)}"}], github_url
        except Exception as e:
            logger.error(f"Unexpected error verifying GitHub repository {owner}/{repo}: {e}")
            return None, [{"error_type": "unverified", "error_details": f"Unexpected error: {str(e)}"}], github_url

    def _verify_file_reference(
            self,
            reference: Dict[str, Any],
            github_url: str,
            repo_data: Dict[str, Any],
            repo_info: Tuple[str, str],
            resolved: Tuple[str, str, str],
            creation_year: Optional[int],
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        owner, repo = repo_info
        git_ref, path, commit = resolved
        try:
            response = requests.get(
                f"{_GITHUB_REPOS_API}/{owner}/{repo}/contents/{quote(path, safe='/')}",
                headers=self.base_headers,
                params={'ref': commit},
                timeout=10,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            return None, [{
                'error_type': 'unverified',
                'error_details': f'Could not fetch cited GitHub file: {exc}',
            }], github_url

        if response.status_code == 404:
            return None, [{
                'error_type': 'unverified',
                'error_details': 'Cited GitHub file was not found',
            }], github_url
        if response.status_code != 200:
            return None, [{
                'error_type': 'unverified',
                'error_details': f'GitHub file API error: {response.status_code}',
            }], github_url

        payload = response.json()
        if isinstance(payload, dict) and ('submodule_git_url' in payload or payload.get('type') == 'submodule'):
            return None, [{
                'error_type': 'unverified',
                'error_details': 'Cited GitHub path is a submodule, not a file',
            }], github_url
        if not isinstance(payload, dict) or payload.get('type') != 'file':
            return None, [{
                'error_type': 'unverified',
                'error_details': 'Cited GitHub path is not a file',
            }], github_url
        if payload.get('path') != path:
            return None, [{
                'error_type': 'unverified',
                'error_details': 'GitHub did not return the exact cited file path',
            }], github_url

        content = ''
        if payload.get('encoding') == 'base64' and payload.get('content'):
            try:
                content = base64.b64decode(payload['content']).decode('utf-8', errors='replace')
            except (ValueError, TypeError):
                content = ''

        actual_owner = repo_data.get('owner', {}).get('login', owner)
        actual_owner_name = repo_data.get('owner', {}).get('name', actual_owner) or actual_owner
        errors = []

        cited_title = str(reference.get('title') or '').strip()
        file_stem = path.rsplit('/', 1)[-1].rsplit('.', 1)[0]
        identity = self._split_identifier_words(f'{repo} {file_stem}')
        cited_identity = self._split_identifier_words(cited_title)
        if cited_title and (not cited_identity or not cited_identity.issubset(identity)):
            errors.append({
                'warning_type': 'title',
                'warning_details': f'Cited title does not match GitHub file identity: {repo}/{path}',
            })

        cited_authors = reference.get('authors') or []
        if cited_authors:
            author_str = ', '.join(cited_authors) if isinstance(cited_authors, list) else str(cited_authors)
            if not self._check_file_author_match(author_str, actual_owner, actual_owner_name):
                errors.append({
                    'warning_type': 'author',
                    'warning_details': (
                        f'Author mismatch:\n       cited:  {author_str}\n'
                        f'       actual: {actual_owner} ({actual_owner_name})'
                    ),
                })

        cited_year = reference.get('year')
        if cited_year and creation_year:
            try:
                if int(cited_year) < creation_year:
                    errors.append({
                        'warning_type': 'year',
                        'warning_details': (
                            f'Year mismatch:\n       cited:  {cited_year}\n'
                            f'       actual: {creation_year}'
                        ),
                        'ref_year_correct': str(creation_year),
                    })
            except (TypeError, ValueError):
                pass

        verified_data = {
            'title': cited_title or payload.get('name') or path,
            'authors': [actual_owner_name],
            'year': creation_year,
            'venue': 'GitHub File',
            'url': github_url,
            '_matched_database': 'GitHub File',
            'github_metadata': {
                'owner': actual_owner,
                'owner_name': actual_owner_name,
                'repository': repo,
                'ref': git_ref,
                'path': path,
                'sha': payload.get('sha'),
                'content_preview': content[:500],
                'archived_repository': bool(repo_data.get('archived')),
            },
        }
        return verified_data, errors, github_url

    def _split_identifier_words(self, value: str) -> set[str]:
        value = re.sub(r'(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])', ' ', value)
        return {
            token for token in re.split(r'[^a-z0-9]+', value.lower())
            if len(token) >= 3 or token.isdigit()
        }

    def _check_file_author_match(
            self,
            cited_authors: str,
            repo_owner: str,
            repo_owner_name: str,
    ) -> bool:
        if self._check_author_match(cited_authors, repo_owner, repo_owner_name):
            return True
        cited_tokens = self._split_identifier_words(cited_authors)
        owner_tokens = self._split_identifier_words(f'{repo_owner} {repo_owner_name}')
        return bool(cited_tokens.intersection(owner_tokens))

    def _verify_owner_reference(
            self,
            reference: Dict[str, Any],
            github_url: str,
            owner: str,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        api_url = f'https://api.github.com/users/{owner}'

        try:
            response = requests.get(api_url, headers=self.base_headers, timeout=10)

            if response.status_code == 404:
                logger.debug(f"GitHub owner not found: {owner}")
                return None, [{
                    "error_type": "unverified",
                    "error_details": "GitHub owner or organization not found",
                }], github_url
            if response.status_code == 403:
                logger.warning("GitHub API rate limit exceeded")
                return None, [{"error_type": "unverified", "error_details": "GitHub API rate limit exceeded"}], github_url
            if response.status_code != 200:
                logger.warning(f"GitHub API error {response.status_code} for owner {owner}")
                return None, [{"error_type": "unverified", "error_details": f"GitHub API error: {response.status_code}"}], github_url

            owner_data = response.json()
            login = owner_data.get('login') or owner
            display_name = owner_data.get('name') or login
            company = owner_data.get('company') or ''
            bio = owner_data.get('bio') or ''
            created_at = owner_data.get('created_at') or ''
            created_year = None
            if created_at:
                try:
                    created_year = int(created_at.split('-', 1)[0])
                except (ValueError, IndexError):
                    pass

            verified_data = {
                'title': bio or display_name,
                'authors': [company or display_name],
                'year': created_year,
                'venue': 'GitHub Organization' if owner_data.get('type') == 'Organization' else 'GitHub User',
                'url': github_url.rstrip('/') + '/',
                '_matched_database': 'GitHub',
                'github_metadata': {
                    'owner': login,
                    'owner_name': display_name,
                    'company': company,
                    'bio': bio,
                    'created_year': created_year,
                    'type': owner_data.get('type', ''),
                    'public_repos': owner_data.get('public_repos', 0),
                },
            }

            logger.debug(f"GitHub owner verification successful for {owner}")
            return verified_data, [], github_url.rstrip('/') + '/'

        except requests.exceptions.RequestException as e:
            logger.error(f"Network error accessing GitHub API for owner {owner}: {e}")
            return None, [{"error_type": "unverified", "error_details": f"Network error: {str(e)}"}], github_url
        except Exception as e:
            logger.error(f"Unexpected error verifying GitHub owner {owner}: {e}")
            return None, [{"error_type": "unverified", "error_details": f"Unexpected error: {str(e)}"}], github_url
    
    def _check_title_match(self, cited_title: str, repo_name: str, repo_description: str) -> bool:
        """
        Check if cited title matches repository name or description
        
        Args:
            cited_title: Title as cited in reference
            repo_name: Repository name
            repo_description: Repository description
            
        Returns:
            True if title matches reasonably well
        """
        cited_lower = cited_title.lower().strip()
        repo_name_lower = repo_name.lower().strip()
        repo_desc_lower = repo_description.lower().strip() if repo_description else ''
        
        # Direct name match
        if cited_lower in repo_name_lower or repo_name_lower in cited_lower:
            return True
        
        # Check against description if available
        if repo_desc_lower:
            # Extract significant words (more than 3 characters)
            cited_words = set(word.strip('.,;:()[]') for word in cited_lower.split() if len(word.strip('.,;:()[]')) > 3)
            desc_words = set(word.strip('.,;:()[]') for word in repo_desc_lower.split() if len(word.strip('.,;:()[]')) > 3)
            
            # Check for significant word overlap (at least 2 words or key technical terms)
            common_words = cited_words.intersection(desc_words)
            if len(common_words) >= 2:
                return True
            
            # Check for key technical terms that indicate the same project
            key_terms = {'tensorflow', 'pytorch', 'transformers', 'autogen', 'machine learning', 'deep learning', 'neural', 'ai', 'llm'}
            if any(term in cited_lower and term in repo_desc_lower for term in key_terms):
                return True
        
        return False
    
    def _check_author_match(self, cited_authors: str, repo_owner: str, repo_owner_name: str) -> bool:
        """
        Check if cited authors match repository owner
        
        Args:
            cited_authors: Authors as cited in reference
            repo_owner: Repository owner username
            repo_owner_name: Repository owner display name
            
        Returns:
            True if authors match reasonably well
        """
        cited_lower = cited_authors.lower().strip()
        owner_lower = repo_owner.lower().strip()
        owner_name_lower = repo_owner_name.lower().strip() if repo_owner_name else ''
        
        # Direct matches
        if cited_lower in owner_lower or owner_lower in cited_lower:
            return True
        if owner_name_lower and (cited_lower in owner_name_lower or owner_name_lower in cited_lower):
            return True
        
        # Handle common abbreviation patterns
        abbrev_patterns = {
            'huggingface': ['h.f.', 'hf', 'hugging', 'h. f.', 'hugging face'],
            'microsoft': ['m.', 'ms', 'msft', 'm. a. team', 'microsoft'],
            'google': ['g.', 'g. b. team', 'google', 'brain team', 'alphabet'],
            'tensorflow': ['t.', 't. contributors', 'tensorflow', 'g. b. team'],
            'pytorch': ['pytorch team', 'facebook', 'meta'],
            'openai': ['openai', 'o.a.', 'open ai']
        }
        
        for org, abbrevs in abbrev_patterns.items():
            if org in owner_lower:
                if any(abbrev in cited_lower for abbrev in abbrevs):
                    return True
        
        # Check for team patterns
        if 'team' in cited_lower and owner_lower in cited_lower:
            return True
        
        # Check initials against organization name
        if len(repo_owner) >= 2:
            # Extract words from organization name
            org_words = re.sub(r'[_-]', ' ', repo_owner).split()
            if len(org_words) >= 2:
                # Generate initials
                initials = ''.join(word[0].upper() for word in org_words if word)
                initials_variants = [
                    initials.lower(),
                    '. '.join(initials.lower()) + '.',
                    ' '.join(initials.lower()),
                ]
                if any(variant in cited_lower for variant in initials_variants):
                    return True
        
        return False