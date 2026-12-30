"""Citation fingerprints for reusing a complete verification judgment."""

from collections.abc import Mapping
from copy import deepcopy
import hashlib
import json
import re

from refchecker.utils.arxiv_versions import has_unchecked_versions
from refchecker.utils.contributors import contributor_name
from refchecker.utils.doi_utils import normalize_doi
from refchecker.utils.publication_fields import publication_value_key
from refchecker.utils.reference_metadata import (
    cited_metadata_snapshot, normalize_reference_components, normalize_reference_fields,
)
from refchecker.utils.web_citations import is_unread_citation, unread_text


_FIELD_ALIASES = {
    'doi': ('DOI',),
    'arxiv_id': ('arxiv', 'ArXiv', 'eprint'),
    'pmid': ('PMID', 'PubMed', 'pubmed'),
    'isbn': ('ISBN',),
    'issn': ('ISSN',),
    'edition': ('edition-number', 'edition_number', 'edition_name'),
    'issue': ('number',),
    'pages': ('page', 'pagination'),
    'article_number': ('article-number', 'articleNumber', 'article_id'),
    'publisher': ('publisher_values', 'publishers'),
    'series': ('series_values', 'series_title', 'series-title'),
}
_TYPE_FIELDS = ('type', 'bibtex_type', 'publication_type', 'media_type', 'print_type', 'genre', 'publicationTypes')
_IDENTIFIER_FIELDS = (
    'pmcid', 'PMCID', 'paperId', 'corpus_id', 'CorpusId', 'openalex_id',
    'ppn', 'tibkat_id', 'TIBKAT', 'idn', 'zdb_id', 'urn', 'handle',
    'patent_number', 'patent_id', 'report_number',
)
_ARXIV_ID = r'(?:\d{4}\.\d{4,5}|[a-z][a-z.\-]*/\d{7})(?:v\d+)?'
_ARXIV_SOURCE = re.compile(
    rf'(?:arxiv\.org/(?:abs|pdf|html)/|arxiv\s*:\s*|10\.48550/arxiv\.)(?P<id>{_ARXIV_ID})',
    re.IGNORECASE,
)
_IDENTIFIER_KINDS = {
    'doi': 'doi', 'arxiv': 'arxiv', 'arxivid': 'arxiv', 'pmid': 'pmid', 'pubmed': 'pmid',
    'isbn': 'isbn', 'issn': 'issn', 'corpusid': 'corpusid', 's2paperid': 's2paperid',
    'paperid': 's2paperid', 'openalexid': 'openalex', 'tibkatid': 'ppn', 'tibkat': 'ppn',
}


def _stable_value(value):
    """Make nested citation evidence deterministic and JSON serializable."""
    if isinstance(value, Mapping):
        return {str(key): _stable_value(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        return [_stable_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_stable_value(item) for item in value), key=lambda item: json.dumps(item, sort_keys=True))
    if isinstance(value, str):
        return ' '.join(value.split())
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


def _present(value):
    return value is not None and value != '' and value != [] and value != {}


def _identifier_snapshot(cited):
    identifiers = {}

    def add(kind, value):
        kind = re.sub(r'[^a-z0-9]', '', str(kind).casefold())
        kind = _IDENTIFIER_KINDS.get(kind, kind)
        if isinstance(value, (list, tuple, set, frozenset)):
            for item in value:
                add(kind, item)
            return
        if not _present(value):
            return
        if kind == 'doi':
            value = normalize_doi(str(value))
        elif kind == 'isbn':
            value = publication_value_key('isbn', value)
        else:
            value = _stable_value(value)
        identifiers.setdefault(kind, {})[_json_value(value)] = value

    for field in ('doi', 'arxiv_id', 'pmid', 'isbn', 'issn'):
        for alias in (field, *_FIELD_ALIASES[field]):
            add(field, cited.get(alias))
    for field in _IDENTIFIER_FIELDS:
        add(field, cited.get(field))
    for field in ('externalIds', 'external_ids', 'ids'):
        values = cited.get(field)
        if isinstance(values, Mapping):
            for kind, value in values.items():
                add(kind, value)
    return {kind: [values[key] for key in sorted(values)] for kind, values in sorted(identifiers.items())}


def _cited_input(reference):
    """Read the source citation from either an input or a projected result."""
    cited = reference.get('cited_metadata')
    result = deepcopy(dict(cited if isinstance(cited, Mapping) else reference))
    for field in ('raw_text', 'raw', 'extraction_provenance', 'manual_edit'):
        if field not in result and field in reference:
            result[field] = deepcopy(reference[field])
    return result


def build_verification_cache_key(reference, *, logic_version=None):
    """Fingerprint all cited fields and grounding decisions used by verification.

    The input may be a citation or a saved result carrying ``cited_metadata``.
    Name order, every identifier, arXiv version, document type, publication
    coordinates and extraction review survive. Clean citations can reuse a
    judgment across source locations. Findings tied to printed defects retain
    their exact spans and locations in the fingerprint.
    """
    if logic_version is None:
        from refchecker.core.verification_logic_version import VERIFICATION_LOGIC_VERSION
        logic_version = VERIFICATION_LOGIC_VERSION
    from refchecker.utils.citation_structure import validate_citation_structure
    cited = _cited_input(reference)
    aliases = {}
    for field, alternatives in _FIELD_ALIASES.items():
        explicit = {key: cited[key] for key in (field, *alternatives) if _present(cited.get(key))}
        if not _present(cited.get(field)) and explicit:
            cited[field] = next(iter(explicit.values()))
        # Keep contradictory alias values as evidence instead of silently
        # choosing a single identifier or publication coordinate.
        values = {_json_value(normalize_doi(str(value)) if field == 'doi'
                              else publication_value_key(field, value)) for value in explicit.values()}
        if len(values) > 1:
            aliases[field] = explicit

    identifiers = _identifier_snapshot(cited)
    for field, kind in (('doi', 'doi'), ('arxiv_id', 'arxiv'), ('pmid', 'pmid'), ('isbn', 'isbn'), ('issn', 'issn')):
        values = identifiers.get(kind) or []
        if not _present(cited.get(field)) and len(values) == 1:
            cited[field] = values[0]

    # Raw source identifiers influence routing even when the parser left the
    # corresponding typed field empty. The explicit arXiv version is retained
    # separately because the shared extraction helper returns its base ID.
    provenance = cited.get('extraction_provenance') or {}
    if not isinstance(provenance, Mapping):
        provenance = {}
    source_texts = [str(cited.get(field) or '') for field in ('raw_text', 'raw', 'url', 'cited_url')]
    source_texts.append(str(provenance.get('source_text') or ''))
    if not cited.get('raw_text') and provenance.get('source_text'):
        cited['raw_text'] = provenance['source_text']
    normalize_reference_fields(cited)
    normalize_reference_components(cited)
    provenance = cited.get('extraction_provenance') or {}
    if not isinstance(provenance, Mapping):
        provenance = {}
    if cited.get('doi'):
        cited['doi'] = normalize_doi(str(cited['doi']))
    # Include source-lifted IDs alongside all explicitly supplied IDs.
    source_identifiers = _identifier_snapshot(cited)
    for kind, values in source_identifiers.items():
        identifiers[kind] = list({_json_value(value): value for value in identifiers.get(kind, []) + values}.values())
        identifiers[kind].sort(key=_json_value)
    authors = cited.get('authors')
    if isinstance(authors, (list, tuple)):
        cited['authors'] = [dict(author, name=contributor_name(author)) if isinstance(author, Mapping)
                            else author for author in authors]
    snapshot = cited_metadata_snapshot(cited)
    # Cache-specific identifier and document slots below normalize their input
    # aliases. The extraction snapshot preserves those original alias names.
    snapshot.pop('document_identity', None)
    snapshot['title'] = snapshot['title'].casefold()
    arxiv_ids = {match['id'].casefold() for text in source_texts for match in _ARXIV_SOURCE.finditer(text)}
    if cited.get('arxiv_id'):
        arxiv_ids.add(str(cited['arxiv_id']).strip().casefold())
    payload = {
        'schema': 1,
        'logic_version': logic_version,
        'citation': snapshot,
        'alias_conflicts': aliases,
        'identifiers': identifiers,
        'arxiv_identifiers_with_versions': sorted(arxiv_ids),
        'versions': {field: cited[field] for field in ('version', 'arxiv_version', 'cited_version', 'archiveprefix', 'archivePrefix', 'primaryclass')
                     if _present(cited.get(field))},
        'document_types': {field: cited[field] for field in _TYPE_FIELDS if _present(cited.get(field))},
        'containers': {field: cited[field] for field in ('booktitle', 'container_title', 'container-title', 'host_book', 'chapter')
                       if _present(cited.get(field))},
        'grounding_review': provenance.get('review') or {},
        'publication_sources': {field: cited[field] for field in (
            'publisher_values', 'publishers', 'series_values', 'series_title', 'series-title',
            'first_page', 'last_page', 'biblio',
        ) if _present(cited.get(field))},
        'manual_edit': bool(cited.get('manual_edit')),
        'citation_structure': [
            {'issue': finding['structure_issue'], 'field': finding['field'],
             'value': ' '.join(str(finding.get('cited_value') or '').split()).casefold(),
             'source_span': finding.get('source_span'),
             'source_location': {key: finding[key] for key in ('entry_number', 'pdf_page', 'pdf_pages') if key in finding}}
            for finding in validate_citation_structure(cited)
        ],
    }
    if is_unread_citation(cited) and (cited.get('doi') or cited.get('arxiv_id')) and (text := unread_text(cited)):
        payload['unread_text'] = text  # compared with the record instead of the fields
    return hashlib.sha256(_json_value(payload).encode('utf-8')).hexdigest()


def _json_value(value):
    return json.dumps(_stable_value(value), sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def has_pending_pdf_evidence(result):
    """A temporary failure to read primary evidence is not a verified outcome."""
    if not isinstance(result, Mapping):
        return False
    difference = result.get('_author_list_diff') or result.get('author_list_diff')
    return isinstance(difference, Mapping) and difference.get('pdf_evidence_pending') is True


def cached_verification_matches(reference, cached_result):
    """Require citation-specific evidence before replaying a saved judgment.

    Logic-version eligibility remains the cache transport's responsibility.
    Newly projected results carry their original verification fingerprint;
    older projected records can supply their explicit cited snapshot. A result
    for which arXiv did not deliver every version is never replayed. Nor is the
    result of a mere link that has no finding and names no record or page:
    earlier versions confirmed such links without checking them. An author
    finding against a GitHub account is checked again as well: earlier versions
    took the account for the author.
    """
    if not isinstance(cached_result, Mapping):
        return False
    only_link = is_unread_citation(reference) or not str(reference.get('title') or '').strip()
    if only_link and not cached_result.get('errors') and not any(cached_result.get(field) for field in (
        'matched_database', 'matched_db', 'verified_title', 'verified_via_website',
    )):
        return False
    findings = [*(cached_result.get('errors') or []), *(cached_result.get('warnings') or [])]
    if has_unchecked_versions(findings) or has_pending_pdf_evidence(cached_result):
        return False
    if str(cached_result.get('matched_database') or cached_result.get('matched_db')).startswith('GitHub') and any(
            finding.get('error_type') == 'author' for finding in findings if isinstance(finding, Mapping)):
        return False
    current = build_verification_cache_key(reference)
    saved = cached_result.get('verification_cache_key')
    if isinstance(saved, str) and saved:
        return saved == current
    if not isinstance(cached_result.get('cited_metadata'), Mapping):
        return False
    return build_verification_cache_key(cached_result) == current
