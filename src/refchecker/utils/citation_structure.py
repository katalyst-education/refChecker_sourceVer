"""Source-grounded checks for unfinished or structurally incomplete citations."""

from copy import deepcopy
import re

from refchecker.utils.citation_boundaries import parse_citation_boundaries
from refchecker.utils.doi_utils import normalize_doi


_PLACEHOLDER = r'(?:X{3,}|\?{2,}|TBD|TODO|\[\s*(?:insert|add|missing)[^\]]*\])'
_LABELED_PLACEHOLDER = re.compile(
    rf'(?<!\w)(?P<label>pp?\.|pages?\b|no\.|issue\b|vol\.|volume\b|article(?:\s+number)?\b|'
    rf'DOI\s*:|ISBN(?:-1[03])?\s*:?)\s*(?P<value>{_PLACEHOLDER})(?!\w)', re.I,
)
_DRAFT_NOTE = re.compile(
    r'\bplease\s+(?:verify|check|confirm|complete|update)\b[^.;\n]*(?:\n[^.;]*)?'
    r'|\bbibliographic\s+details\s+to\s+be\s+(?:updated|completed|added)\b[^.;]*'
    r'|\b(?:TODO|TBD)\s*:\s*[^.;]*'
    r'|\[\s*(?:insert|add)\s+(?:title|authors?|pages?|DOI|reference)[^\]]*\]', re.I,
)
_GENERIC_TITLE = re.compile(r'^(?:(?:accepted|submitted|unpublished)\s+manuscript|in\s+press|forthcoming|title\s+(?:missing|pending|to\s+be\s+added)|\[\s*(?:insert\s+)?title\s*\])[,.;\s]*$', re.I)
_VENUE_STATUS_SUFFIX = re.compile(r'[,;]\s*(?:accepted(?:\s+for\s+publication)?|submitted(?:\s+for\s+publication)?|in\s+press|forthcoming)[.;\s]*$', re.I)
_IDENTIFIER_LABEL = re.compile(r'(?<!\w)(?P<kind>doi\s*:|https?://(?:dx\.)?doi\.org/|arxiv\s*:|ISBN(?:-1[03])?\s*:?)\s*(?P<value>[^\s,;]*)', re.I)
_PLACEHOLDER_VALUE = re.compile(rf'^{_PLACEHOLDER}[.;\s]*$', re.I)


def _source(reference):
    cited = reference.get('cited_metadata')
    cited = cited if isinstance(cited, dict) else reference
    provenance = reference.get('extraction_provenance') or cited.get('extraction_provenance') or {}
    text = provenance.get('source_text') or cited.get('raw_text') or reference.get('raw_text') or cited.get('raw') or ''
    return cited, text if isinstance(text, str) else '', provenance


def validate_citation_structure(reference):
    """Return explicit citation findings, preserving source slices and field scope.

    Printed notes are bibliography data. Title contents are excluded from
    editorial-note scans. Optional DOI/ISBN fields may be omitted normally.
    Unknown parser output with an available source stays in extraction review.
    """
    if not isinstance(reference, dict):
        return []
    cited, source, provenance = _source(reference)
    parts = parse_citation_boundaries(source) if source else None
    findings = []
    seen = set()

    def add(code, field, message, start=None, end=None, *, error=False, value=None):
        span = {'start': start, 'end': end, 'text': source[start:end]} if start is not None else None
        key = (code, field, span['text'] if span else str(value))
        if key in seen:
            return
        seen.add(key)
        finding = {
            'error_type' if error else 'warning_type': code,
            'error_details' if error else 'warning_details': message,
            'metadata_classification': 'citation_structure', 'structure_issue': code,
            'field': field, 'cited_value': value if value is not None else span['text'] if span else None,
            'correction_supported': False,
        }
        if span:
            finding['source_span'] = span
        if cited.get('entry_number') or provenance.get('entry_number'):
            finding['entry_number'] = cited.get('entry_number') or provenance.get('entry_number')
        for key in ('pdf_page', 'pdf_pages'):
            if provenance.get(key) is not None:
                finding[key] = deepcopy(provenance[key])
        findings.append(finding)

    tail_start = parts.publication_tail.start if parts and parts.title and parts.publication_tail else 0
    tail = source[tail_start:]
    for match in _LABELED_PLACEHOLDER.finditer(tail):
        label = match['label'].casefold()
        field = ('pages' if label.startswith(('p.', 'pp.', 'page')) else
                 'issue' if label.startswith(('no.', 'issue')) else
                 'volume' if label.startswith(('vol.', 'volume')) else
                 'article_number' if label.startswith('article') else 'doi' if label.startswith('doi') else 'isbn')
        add('citation_placeholder', field, f'The printed citation contains an unfinished {field.replace("_", " ")} placeholder.',
            tail_start + match.start('value'), tail_start + match.end('value'), error=True)
    for match in _DRAFT_NOTE.finditer(tail):
        add('citation_drafting_note', 'publication_tail', 'The printed citation contains a drafting note requiring completion.',
            tail_start + match.start(), tail_start + match.end())
    if not source:
        for field in ('title', 'volume', 'issue', 'pages', 'article_number', 'doi', 'isbn'):
            value = cited.get(field)
            if isinstance(value, str) and _PLACEHOLDER_VALUE.fullmatch(value.strip()):
                add('citation_placeholder', field, f'The citation contains an unfinished {field.replace("_", " ")} placeholder.',
                    error=True, value=value)

    title_span = parts.title if parts else None
    title = title_span.text.strip() if title_span else str(cited.get('title') or '').strip()
    suffix = _VENUE_STATUS_SUFFIX.search(title)
    heading = title[:suffix.start()].strip() if suffix else ''
    heading_key = re.sub(r'\W+', '', heading.casefold())
    cited_venue = cited.get('venue') or cited.get('journal') or ''
    venue_key = re.sub(r'\W+', '', str(cited_venue).casefold())
    venue_heading = bool(heading and (
        heading_key == venue_key or re.match(r'^(?:the\s+)?(?:journal\b|transactions\b|proceedings\b|physica\s+status\s+solidi\b)', heading, re.I)
    ))
    missing_title = bool(_GENERIC_TITLE.fullmatch(title)) or bool(suffix and venue_heading)
    if missing_title and (title_span or not source or title.casefold() in source.casefold()):
        add('citation_missing_title', 'title', 'A manuscript title is required; the cited title contains publication or journal status information.',
            title_span.start if title_span else None, title_span.end if title_span else None, error=True, value=title)
    elif not source and title.casefold() in {'', 'unknown title', 'untitled reference'}:
        if not (cited.get('url') or cited.get('cited_url') or cited.get('doi') or cited.get('arxiv_id') or cited.get('isbn')):
            add('citation_missing_title', 'title', 'The citation supplies neither a title nor a resolvable source identifier.', error=True, value=title)

    bibtex_source = provenance.get('parser') == 'bib' and source.lstrip().startswith('@')
    for match in _IDENTIFIER_LABEL.finditer(tail):
        kind = match['kind'].casefold()
        value = match['value'].rstrip('.,;')
        end = match.end()
        value_start = match.start('value')
        cited_value = None
        field = 'doi' if 'doi' in kind else 'arxiv_id' if 'arxiv' in kind else 'isbn'
        if _PLACEHOLDER_VALUE.fullmatch(value):
            continue  # The labeled placeholder above carries the precise finding.
        if bibtex_source:
            raw_value = match['value']
            # A field assignment (isbn = {…}) labels the field, not printed text:
            # the identifier starts after '=' and the opening delimiter.
            assignment = re.match(r'\s*=\s*[{"]?', tail[match.end('kind'):])
            if assignment:
                value_start = match.end('kind') + assignment.end()
                raw_value = re.match(r'[^\s,;]*', tail[value_start:])[0]
            # Protection braces and a field's closing delimiter are not part of the printed identifier;
            # sentence punctuation may follow the group (note={DOI: {10.1000/x}.}).
            grouped = re.match(r'^\{([^{}"]*)\}(?=[}".,;]|$)', raw_value)
            token = grouped[1] if grouped else re.split(r'[}"]', raw_value, maxsplit=1)[0]
            value = token.rstrip('.,;')
            end = value_start + (grouped.end() if grouped else len(value))
            cited_value = tail[match.start():value_start].rstrip('{"') + value
        if field == 'doi':
            valid = bool(re.fullmatch(r'10\.\d{4,9}/\S+', normalize_doi(value), re.I))
        elif field == 'arxiv_id':
            valid = bool(re.fullmatch(r'(?:\d{4}\.\d{4,5}|[a-z][a-z.\-]*/\d{7})(?:v\d+)?', value, re.I))
        else:
            # Spaced ISBNs are evaluated from the complete label suffix.
            suffix = tail[value_start:]
            if bibtex_source and suffix.startswith('{'):
                suffix = suffix[1:]
            isbn = re.match(r'[\dXx][\dXx\s\-]*', suffix)
            digits = re.sub(r'[\s\-]', '', isbn[0]).rstrip() if isbn else ''
            valid = bool(re.fullmatch(r'(?:\d{9}[\dXx]|\d{13})', digits))
        if not valid:
            add('citation_incomplete_identifier', field, f'The printed {field.replace("_", " ")} identifier is incomplete or malformed.',
                tail_start + match.start(), tail_start + end, value=cited_value)

    if parts and parts.authors:
        malformed = re.compile(r'(?<!\w)(?:[^\W\d_]\.\s*){2,}al\.(?!\w)|(?<!\w)(?:[A-Z]\.\s*)+e\.\s*a\.\s+[^\W\d_][\w\-\']+')
        for match in malformed.finditer(parts.authors.text):
            add('citation_author_abbreviation', 'authors', 'The printed author abbreviation requires review.',
                parts.authors.start + match.start(), parts.authors.start + match.end())
    return findings


def assess_citation_structure(reference, record, findings, *, assessment=None):
    """Merge fresh structural findings idempotently at shared verifier boundaries."""
    assessment = validate_citation_structure(reference) if assessment is None else assessment
    result = [item for item in findings or [] if item.get('metadata_classification') != 'citation_structure']
    result.extend(deepcopy(assessment))
    if isinstance(record, dict):
        record = dict(record, _citation_structure=deepcopy(assessment))
    return record, result
