"""Supported citation changes shared by checking paths and report exporters."""

from copy import deepcopy
import math
import re

from refchecker.utils.contributors import contributor_name, normalize_contributor_record
from refchecker.utils.doi_utils import normalize_doi
from refchecker.utils.error_utils import is_author_list_membership_mismatch


CORRECTION_FIELDS = (
    'title', 'authors', 'year', 'venue', 'doi', 'arxiv_id', 'url',
    'volume', 'issue', 'pages', 'article_number', 'edition', 'publisher', 'series', 'isbn', 'host_book',
)
PUBLICATION_CORRECTION_FIELDS = (
    'volume', 'issue', 'pages', 'article_number', 'edition', 'publisher', 'series',
)
CORRECTION_FIELD_ALIASES = {
    'venue': ('journal', 'booktitle'), 'url': ('cited_url', 'verified_url'),
    'doi': ('DOI',), 'arxiv_id': ('arxiv', 'ArXiv', 'eprint'), 'isbn': ('ISBN',),
    'issue': ('number',), 'pages': ('page', 'pagination'),
    'article_number': ('article-number', 'articleNumber', 'article_id'),
    'edition': ('edition-number', 'edition_number', 'edition_name'),
    'publisher': ('publisher_values', 'publishers'),
    'series': ('series_values', 'series_title', 'series-title'),
}
_ALIASES = {alias: field for field, aliases in CORRECTION_FIELD_ALIASES.items() for alias in aliases}
_IDENTIFIER_KEYS = {'doi': 'doi', 'arxiv': 'arxiv_id', 'arxivid': 'arxiv_id', 'isbn': 'isbn'}
_IDENTITY_CONFLICTS = {'identifier_conflict', 'publication_type_conflict'}
_AUTHOR_REVIEW = {'author_list_mismatch', 'author_list_unverified', 'contributor_role_unverified'}
_AUTHOR_POSITION = re.compile(r'\bauthor\s+(\d+)\s+mismatch\b', re.I)
_ACTUAL_LINE = re.compile(r'^\s*actual:\s*(.+?)\s*$', re.I | re.M)
_DOI_URL = re.compile(r'^https?://(?:dx\.)?doi\.org/', re.I)
_ARXIV_URL = re.compile(r'^https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/', re.I)
HOST_BOOK_CORRECTION_FIELDS = ('title', 'editors', 'edition', 'volume', 'publisher', 'series', 'isbn', 'year', 'doi')
_HOST_PUBLICATION_FIELDS = {'edition', 'volume', 'publisher', 'series', 'isbn'}


def _host_patch(value):
    if not isinstance(value, dict):
        return {}
    result = {}
    for field in HOST_BOOK_CORRECTION_FIELDS:
        actual = value.get(field)
        if field == 'editors':
            names = _author_names(actual)
            if names:
                result[field] = names
        elif isinstance(actual, (str, int, float)) and not isinstance(actual, bool) and _present(actual):
            if not isinstance(actual, float) or math.isfinite(actual):
                result[field] = deepcopy(actual)
    return result


def _issues(findings):
    if isinstance(findings, dict):
        findings = [findings]
    result = []
    for finding in findings or ():
        if not isinstance(finding, dict):
            continue
        originals = finding.get('_original_errors')
        if isinstance(originals, list):
            result.extend(_issues(originals))
        else:
            result.append(finding)
    return result


def _kind(issue):
    kind = str(issue.get('error_type') or issue.get('warning_type') or '').lower()
    return {'author': 'authors', 'publication_year': 'year', 'number': 'issue',
            'journal': 'venue', 'booktitle': 'venue', 'chapter_pages_unverified': 'pages'}.get(kind, kind)


def _details(issue):
    return str(issue.get('error_details') or issue.get('warning_details') or '')


def _present(value):
    return value not in (None, '', [])


def _canonical(record):
    result = {field: deepcopy(record[field]) for field in CORRECTION_FIELDS if _present(record.get(field))}
    for alias, field in _ALIASES.items():
        if field not in result and _present(record.get(alias)):
            result[field] = deepcopy(record[alias])
    for field, value in list(result.items()):
        if field != 'authors' and isinstance(value, (list, tuple)) and len(value) == 1:
            result[field] = value[0]
    if isinstance(result.get('venue'), dict):
        venue = result['venue']
        result['venue'] = venue.get('name') or venue.get('display_name') or ''
    external = record.get('externalIds') or {}
    if isinstance(external, dict):
        for field, alias in (('doi', 'DOI'), ('arxiv_id', 'ArXiv')):
            if field not in result and _present(external.get(alias)):
                result[field] = deepcopy(external[alias])
    if isinstance(result.get('doi'), str):
        result['doi'] = normalize_doi(result['doi'])
    if isinstance(result.get('arxiv_id'), str):
        value = _ARXIV_URL.sub('', result['arxiv_id'].strip())
        result['arxiv_id'] = re.sub(r'^arxiv:\s*', '', value, flags=re.I).removesuffix('.pdf')
    return {field: value for field, value in result.items() if _present(value) and (
        field == 'authors' or field == 'host_book' and bool(_host_patch(value)) or (isinstance(value, (str, int, float)) and not isinstance(value, bool)
                              and (not isinstance(value, float) or math.isfinite(value)))
    )}


def _author_names(value):
    if isinstance(value, str):
        # Structured lists preserve commas within a person's name. Historical
        # joined lists use the project's existing citation-name parser.
        from refchecker.utils.text_utils import parse_authors_with_initials
        value = parse_authors_with_initials(value)
    if not isinstance(value, (list, tuple)):
        return []
    names = []
    for author in value:
        name = contributor_name(author)
        if name:
            names.append(name)
    return names


def _review_only_authors(record, issues):
    assessment = record.get('_contributor_assessment') or record.get('contributor_assessment') or {}
    diff = record.get('_author_list_diff') or record.get('author_list_diff') or {}
    if diff.get('reason') == 'institutional_authorship':
        return True
    if assessment.get('status') == 'uncertain' or diff.get('status') in {'different', 'uncertain'}:
        return True
    for issue in issues:
        if issue.get('metadata_classification') in _AUTHOR_REVIEW:
            return True
        if (issue.get('author_list_diff') or {}).get('status') in {'different', 'uncertain'}:
            return True
        if is_author_list_membership_mismatch(_details(issue)):
            return True
        if issue.get('correction_supported') is False and (
            _kind(issue) == 'authors' or issue.get('ref_authors_correct')
        ):
            return True
    return False


def _identity_unresolved(record, issues):
    identity = record.get('_candidate_identity_assessment') or record.get('candidate_identity_assessment') or {}
    if (identity.get('status') == 'same_work_identifier_conflict' or identity.get('conflicting_identifiers')
            or identity.get('possible_other_work')):
        return True
    type_assessment = identity.get('type_assessment') or {}
    if type_assessment == 'incompatible' or (
        isinstance(type_assessment, dict) and type_assessment.get('status') == 'incompatible'
    ):
        return True
    return any(issue.get('metadata_classification') in _IDENTITY_CONFLICTS
               or _kind(issue) == 'identifier_conflict' for issue in issues)


def sanitize_correction_candidate(candidate, findings=()):
    """Return supported canonical candidate fields, preserving review boundaries."""
    if not isinstance(candidate, dict):
        return None
    issues = _issues(findings)
    if _identity_unresolved(candidate, issues):
        return None
    basis = candidate.get('_verification_basis') or candidate.get('verification_basis')
    if basis == 'arxiv_preprint_fallback':
        return None
    normalized = normalize_contributor_record(candidate)
    result = _canonical(candidate)
    if 'host_book' in result:
        result['host_book'] = _host_patch(result['host_book'])
    if 'authors' in result:
        if _review_only_authors(normalized, issues):
            result.pop('authors')
        else:
            authors = _author_names(normalized.get('authors'))
            if authors:
                result['authors'] = authors
            else:
                result.pop('authors')
    for issue in issues:
        if issue.get('correction_supported') is False:
            scoped_host = _kind(issue).startswith('host_book_')
            host_field = _kind(issue).removeprefix('host_book_') if scoped_host else None
            if scoped_host and isinstance(result.get('host_book'), dict):
                result['host_book'].pop(host_field, None)
            if host_field in _HOST_PUBLICATION_FIELDS:
                result.pop(host_field, None)
            denied = {_kind(issue)} | {field for field in CORRECTION_FIELDS if issue.get(f'ref_{field}_correct') is not None
                                      and not (field == 'host_book' and scoped_host)}
            for field in denied:
                result.pop(field, None)
    if candidate.get('web_metadata'):
        result = {field: value for field, value in result.items() if field == 'url'}
    edition = candidate.get('_book_edition_assessment') or candidate.get('book_edition_assessment') or {}
    if edition.get('status') == 'unverified':
        for field in (*PUBLICATION_CORRECTION_FIELDS, 'year', 'isbn', 'doi', 'arxiv_id', 'url'):
            result.pop(field, None)
    host_assessment = candidate.get('_host_book_assessment') or candidate.get('host_book_assessment') or {}
    if host_assessment.get('status') == 'unverified':
        if isinstance(result.get('host_book'), dict):
            for field in ('edition', 'volume', 'publisher', 'series', 'isbn', 'year', 'doi'):
                result['host_book'].pop(field, None)
        for field in _HOST_PUBLICATION_FIELDS:
            result.pop(field, None)
    if result.get('host_book') == {}:
        result.pop('host_book')
    return result or None


def build_correction_patch(reference, findings=(), verified_data=None, candidate=None):
    """Build explicit field replacements from supported findings and a candidate.

    Diagnostic author lists and unresolved candidate identities retain their
    review status. Field-level decisions survive consolidated CLI findings.
    """
    reference = reference or {}
    issues = _issues(findings)
    verified = verified_data if isinstance(verified_data, dict) else {}
    if _identity_unresolved(reference, issues) or _identity_unresolved(verified, issues):
        return {}
    if candidate is None and any(issue.get('requires_user_confirmation') for issue in issues):
        candidate = verified
    result = sanitize_correction_candidate(candidate, issues) or {}
    candidate_fields = set(result)
    candidate_host_fields = set(result.get('host_book') or {})
    source = _canonical(reference.get('cited_metadata') if isinstance(reference.get('cited_metadata'), dict) else reference)
    actual = _canonical(verified)
    authors = _author_names(source.get('authors'))
    positional_authors = list(authors)
    changed_authors = False
    for issue in issues:
        if issue.get('correction_supported') is False:
            continue
        kind = _kind(issue)
        details = _details(issue)
        for field in CORRECTION_FIELDS:
            value = issue.get(f'ref_{field}_correct')
            if field == 'host_book' and isinstance(value, dict):
                host = result.setdefault('host_book', {})
                host.update({key: actual for key, actual in _host_patch(value).items() if key not in candidate_host_fields})
                continue
            if _present(value) and field != 'authors' and field not in candidate_fields:
                result[field] = deepcopy(value)
        if kind == 'authors':
            position = _AUTHOR_POSITION.search(details)
            if position:
                index = int(position.group(1)) - 1
                value = issue.get('actual_value')
                match = _ACTUAL_LINE.search(details)
                value = value or (match.group(1) if match else None)
                names = (_author_names([value]) if isinstance(value, str)
                         and not re.search(r';|\r|\n|\s+and\s+', value, re.I)
                         else _author_names(value) if not isinstance(value, str) else [])
                if 0 <= index < len(positional_authors) and len(names) == 1:
                    positional_authors[index] = names[0]
                    changed_authors = True
            elif 'authors' not in candidate_fields and not is_author_list_membership_mismatch(details):
                value = issue.get('ref_authors_correct') or issue.get('actual_value')
                if _present(value):
                    result['authors'] = _author_names(value)
            continue
        if kind in CORRECTION_FIELDS and kind not in PUBLICATION_CORRECTION_FIELDS and kind not in candidate_fields:
            value = issue.get(f'ref_{kind}_correct')
            if not _present(value):
                value = issue.get('actual_value')
            if not _present(value):
                match = _ACTUAL_LINE.search(details)
                value = match.group(1) if match else actual.get(kind)
            if _present(value):
                result[kind] = deepcopy(value)
    if changed_authors:
        result['authors'] = positional_authors
    proposed = set(result)
    guard_record = {**reference, **verified, **result}
    result = sanitize_correction_candidate(guard_record, issues) or {}
    review = (guard_record.get('extraction_provenance') or {}).get('review') or {}
    reviewed_fields = {_ALIASES.get(field, field) for field in review}
    if 'host_book' in reviewed_fields:
        reviewed_fields.update(_HOST_PUBLICATION_FIELDS)
    for field in _HOST_PUBLICATION_FIELDS:
        if field in reviewed_fields or f'host_book.{field}' in reviewed_fields:
            reviewed_fields.update((field, f'host_book.{field}'))
    if 'source' in reviewed_fields:
        return {}
    if isinstance(result.get('host_book'), dict):
        result['host_book'] = {
            key: value for key, value in result['host_book'].items()
            if 'host_book' not in reviewed_fields and f'host_book.{key}' not in reviewed_fields
            and (value != (source.get('host_book') or {}).get(key) or key in candidate_host_fields)
        }
        if not result['host_book']:
            result.pop('host_book')
    return {field: deepcopy(value) for field, value in result.items()
            if field in proposed and field not in reviewed_fields
            and (value != source.get(field) or field in candidate_fields)}


def apply_correction_patch(reference, patch, *, allow_empty=False, replace_components=False):
    """Merge a supported patch into an independent citation record."""
    result = deepcopy(reference or {})
    supplied = patch or {}
    patch = _canonical(supplied)
    if allow_empty:
        patch.update({field: deepcopy(supplied[field]) for field in CORRECTION_FIELDS
                      if field in supplied and supplied[field] in (None, '', [])})
    for field, value in patch.items():
        if field in CORRECTION_FIELDS and (_present(value) or allow_empty):
            if field == 'host_book':
                if value is None:
                    result[field] = None
                    continue
                previous = result.get('host_book') if isinstance(result.get('host_book'), dict) else {}
                result['host_book'] = deepcopy(value) if replace_components else {**deepcopy(previous), **_host_patch(value)}
                for name, actual in _host_patch(value).items():
                    aliases = (name,)
                    if name == 'title':
                        aliases = ('booktitle', 'container_title', 'container-title')
                        if 'venue' not in patch:
                            aliases += ('venue',)
                            journal = result.get('journal')
                            # A structured journal alias names the host only through its 'name'.
                            if isinstance(journal, str) or isinstance(journal, dict) and 'name' in journal:
                                aliases += ('journal',)
                    for alias in aliases:
                        if alias in result and name != 'year' and name != 'doi':
                            result[alias] = _updated_alias_value(result[alias], actual)
                _synchronize_publication_aliases(result, value)
                if value.get('isbn'):
                    if 'ISBN' in result:
                        result['ISBN'] = _updated_alias_value(result['ISBN'], value['isbn'])
                    for container in ('externalIds', 'external_ids', 'ids'):
                        if isinstance(result.get(container), dict):
                            for key, previous in list(result[container].items()):
                                if str(key).casefold() == 'isbn':
                                    result[container][key] = _updated_alias_value(previous, value['isbn'])
                continue
            result[field] = deepcopy(value)
            for alias in CORRECTION_FIELD_ALIASES.get(field, ()):
                if alias in result:
                    result[alias] = _updated_alias_value(result[alias], value)
    if isinstance(result.get('chapter'), dict):
        for field in ('title', 'authors', 'pages', 'doi', 'year'):
            if field in patch:
                result['chapter'][field] = deepcopy(patch[field])
    for field in ('edition', 'publisher', 'series', 'isbn', 'volume'):
        if (field in patch and isinstance(result.get('host_book'), dict)
                and not (replace_components and 'host_book' in patch)
                and field not in (patch.get('host_book') or {})):
            result['host_book'][field] = deepcopy(patch[field])
    for container in ('journal', 'biblio'):
        if isinstance(result.get(container), dict):
            _synchronize_publication_aliases(result[container], patch)
    _synchronize_publication_aliases(result, patch)
    for container in ('externalIds', 'external_ids', 'ids'):
        if isinstance(result.get(container), dict):
            for key, previous in list(result[container].items()):
                kind = _IDENTIFIER_KEYS.get(re.sub(r'[^a-z0-9]', '', str(key).casefold()))
                if kind in patch:
                    result[container][key] = _updated_alias_value(previous, patch[kind])
    current_url = str(result.get('cited_url') or result.get('url') or '')
    replacement_url = patch.get('url')
    if not replacement_url:
        if patch.get('arxiv_id') and (not current_url or _ARXIV_URL.match(current_url)):
            replacement_url = f"https://arxiv.org/abs/{patch['arxiv_id']}"
        elif patch.get('doi') and _DOI_URL.match(current_url):
            replacement_url = f"https://doi.org/{patch['doi']}"
    if replacement_url or allow_empty and 'url' in patch:
        replacement_url = patch.get('url') if 'url' in patch else replacement_url
        result['url'] = replacement_url
        if 'cited_url' in result:
            result['cited_url'] = replacement_url
    for field in ('doi', 'arxiv_id'):
        if patch.get(field):
            result[field] = patch[field]
    venue_aliases = ('venue', 'journal', 'booktitle', 'container_title', 'container-title')
    if ('venue' in patch or _host_patch(patch.get('host_book')).get('title')) and any(
        result.get(field) != (reference or {}).get(field) for field in venue_aliases
    ):
        from refchecker.utils.reference_metadata import record_extraction_change, record_extraction_source

        # Retain explicit venue selection when a saved chapter is verified again.
        if result.get('extraction_provenance') is None:
            result['extraction_provenance'] = record_extraction_source(dict(reference or {}), 'unknown')
        for field in venue_aliases:
            record_extraction_change(result, field, (reference or {}).get(field), result.get(field), 'correction_patch')
    return result


def _updated_alias_value(previous, replacement):
    """Keep an existing alias's representation while updating its field value."""
    if isinstance(previous, (list, tuple)):
        return [deepcopy(replacement)] if _present(replacement) else []
    if isinstance(previous, dict):
        result = deepcopy(previous)
        for key in ('name', 'display_name', 'title', 'value'):
            if key in result:
                result[key] = deepcopy(replacement)
        return result
    return deepcopy(replacement)


def _synchronize_publication_aliases(record, patch):
    """Refresh existing deposited coordinate aliases alongside canonical fields."""
    for field in PUBLICATION_CORRECTION_FIELDS:
        if field not in patch:
            continue
        for key in (field, *CORRECTION_FIELD_ALIASES.get(field, ())):
            if key in record:
                record[key] = _updated_alias_value(record[key], patch[field])
    if 'pages' in patch and ('first_page' in record or 'last_page' in record):
        parts = re.split(r'\s*[-\u2010-\u2014]\s*', str(patch['pages'] or ''), maxsplit=1)
        if 'first_page' in record:
            record['first_page'] = parts[0]
        if 'last_page' in record:
            record['last_page'] = parts[-1]


def citation_presentation_values(reference):
    """Read scoped chapter/host values for citation renderers and exporters."""
    result = deepcopy(reference or {})
    chapter = result.get('chapter') if isinstance(result.get('chapter'), dict) else {}
    host = result.get('host_book') if isinstance(result.get('host_book'), dict) else {}
    for field in ('title', 'authors', 'pages', 'doi', 'year'):
        if not result.get(field) and chapter.get(field):
            result[field] = deepcopy(chapter[field])
    if host:
        if host.get('title'):
            result['venue'] = host['title']
        for field in ('edition', 'volume', 'publisher', 'series', 'isbn'):
            if _present(host.get(field)):
                result[field] = deepcopy(host[field])
        result['host_editors'] = _author_names(host.get('editors'))
        if host.get('year') and str(host['year']) != str(result.get('year') or ''):
            result['host_year'] = host['year']
    return result
