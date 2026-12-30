"""Citation identity and evidence from the bibliography."""

from collections import Counter, defaultdict
from copy import deepcopy
import re
from urllib.parse import urlsplit

from refchecker.utils.citation_boundaries import CitationParts, parse_citation_boundaries
from refchecker.utils.citation_urls import citation_links, strip_citation_url_punctuation
from refchecker.utils.contributors import CONTRIBUTOR_FIELDS, author_names, contributor_snapshot
from refchecker.utils.book_editions import edition_label, split_title_edition
from refchecker.utils.doi_utils import extract_doi_from_url, normalize_doi
from refchecker.utils.web_citations import mark_url_reference
from refchecker.utils.publication_fields import (
    DOCUMENT_KIND_TYPES, GENERIC_REFERENCE_TYPES, PUBLICATION_FIELDS, SPECIFIC_THESIS_TYPES, DocumentKind,
    classify_document_tail, names_container, parse_publication_tail, publication_tail, publication_value_key,
    thesis_institution,
)
from refchecker.utils.text_normalization import (
    align_supported_wraps,
    keeps_wrapped_hyphen,
    normalize_initial_spacing,
    normalize_pdf_typography,
    normalize_wrapped_hyphens,
    split_title_work_notes,
    title_thesis_type,
    unbroken_words,
    wrapped_word_parts,
)


_CITATION_FIELDS = (
    'title', 'year', 'doi', 'arxiv_id', 'pmid', 'isbn', 'issn',
) + PUBLICATION_FIELDS
_CITATION_IDENTITY_FIELDS = (
    'type', 'bibtex_type', 'publication_type', 'media_type', 'print_type', 'genre', 'publicationTypes',
    'booktitle', 'container_title', 'container-title', 'host_book', 'chapter',
    'book_year', 'host_year', 'book_publication_year', 'book_publication_dates',
    'version', 'arxiv_version', 'cited_version', 'externalIds', 'external_ids', 'ids',
    'eprint', 'archiveprefix', 'archivePrefix', 'primaryclass',
    'DOI', 'arxiv', 'ArXiv', 'PMID', 'PubMed', 'pubmed', 'ISBN', 'ISSN',
    'pmcid', 'PMCID', 'paperId', 'corpus_id', 'CorpusId', 'openalex_id',
    'ppn', 'tibkat_id', 'TIBKAT', 'idn', 'zdb_id', 'urn', 'handle',
    'patent_number', 'patent_id', 'report_number', 'thesis_type', 'institution',
    'edition-number', 'edition_number', 'edition_name', 'number', 'page', 'pagination',
    'article-number', 'articleNumber', 'article_id',
    'publisher_values', 'publishers', 'series_values', 'series_title', 'series-title',
    'first_page', 'last_page', 'biblio',
)
CITED_REFERENCE_FIELDS = (
    _CITATION_FIELDS + CONTRIBUTOR_FIELDS + ('venue', 'journal', 'url', 'cited_url', 'url_reference')
    + _CITATION_IDENTITY_FIELDS
)
REFERENCE_SOURCE_FIELDS = ('raw_text', 'entry_number', 'extraction_provenance')

_NUMBERED_ENTRY = re.compile(r'(?m)^[ \t]*\[(\d{1,4})\][ \t]*')
_INITIAL = r'[^\W\d_]\.'
_INITIALLED_NAME = re.compile(
    rf'(?:{_INITIAL}(?:-{_INITIAL})?\s*)+\s+[^\W\d_][\w\s\-’\']*',
)
_FUSED_INITIALS = re.compile(rf'\b{_INITIAL}(?:-{_INITIAL})*(?=[^\W\d_])')
_MISSING_AUTHOR = {'', 'unknown author', 'unknown', 'n/a'}
_MISSING_TITLE = {'', 'unknown title', 'untitled reference'}
_AUTHOR_SEPARATOR = re.compile(r'\s*,\s*(?:and\s+)?|\s+(?:and|&)\s+')
_ET_AL = re.compile(r'et(?:\.\s*|\s+)al\.?$', re.IGNORECASE)
_ATTACHED_ET_AL = re.compile(r'\s+' + _ET_AL.pattern, re.IGNORECASE)
_QUOTED_TITLE = re.compile(r'“([^”]+)”|"([^"]+)"')


def _text(value):
    return ' '.join(str(value).split()) if value is not None else ''


def _authors(reference):
    authors = reference.get('authors') or author_names(reference)
    if isinstance(authors, str):
        authors = [authors]
    names = []
    for author in authors:
        if isinstance(author, dict):
            author = author.get('name') or ' '.join(
                _text(author.get(field)) for field in ('givenName', 'familyName')
            )
        names.append(_text(normalize_wrapped_hyphens(str(author) if author is not None else '')))
    return names


def _split_attached_et_al(authors):
    names = list(authors)
    attached = False
    for index, name in enumerate(authors):
        if isinstance(name, str):
            base = _ATTACHED_ET_AL.sub('', name.rstrip())
            if base and base != name.rstrip():
                names[index] = base
                attached = True
    if attached and not any(isinstance(name, str) and _ET_AL.fullmatch(name.strip()) for name in names):
        names.append('et al')
    return names


def cited_metadata_snapshot(reference):
    """Represent citation values consistently across extracted and saved rows.

    Venue and URL aliases share a slot. Empty values and author representations
    are normalized; case, punctuation, author order, and cited values survive.
    Parser bookkeeping, raw source layout, and verification results have their
    own lifecycles and are excluded from this citation snapshot.
    """
    result = {field: publication_value_key(field, reference.get(field)) for field in _CITATION_FIELDS}
    result['title'] = _text(normalize_wrapped_hyphens(str(reference.get('title') or '')))
    result['venue'] = sorted({_text(reference.get(field)) for field in ('venue', 'journal')} - {''})
    result['url'] = sorted({_text(reference.get(field)) for field in ('cited_url', 'url')} - {''})
    result['authors'] = [
        normalize_initial_spacing(author)
        for author in _authors(reference)
    ]
    result['contributor_roles'] = contributor_snapshot(reference)
    result['document_identity'] = {
        field: deepcopy(reference[field]) for field in _CITATION_IDENTITY_FIELDS if field in reference
        and not (field == 'type' and str(reference[field]).casefold() in {'other', 'unknown', 'misc', ''})
    }
    return result


def cited_metadata_changed(previous, extracted):
    """Return whether any cited bibliographic field changed during extraction."""
    return cited_metadata_snapshot(previous) != cited_metadata_snapshot(extracted)


def normalize_reference_fields(reference):
    """Normalize display fields and lift identifiers from cited text."""
    mark_url_reference(reference)
    for field in ('venue', 'journal', 'publisher', 'title'):
        value = reference.get(field)
        if isinstance(value, str):
            normalized = _text(value)
            if field in ('venue', 'journal'):
                normalized = _strip_venue_prefix(normalized)
            _set_extracted_field(reference, field, normalized, 'field_normalization')
    if reference.get('journal') and not reference.get('venue'):
        _set_extracted_field(reference, 'venue', reference['journal'], 'field_normalization')
    if isinstance(authors := reference.get('authors'), list):
        _set_extracted_field(reference, 'authors', _split_attached_et_al(authors), 'author_truncation_marker')
    _normalize_chapter_venue(reference)

    text = [reference.get(field) for field in ('cited_url', 'url', 'raw_text', 'raw')]
    text = [value for value in text if isinstance(value, str) and value]
    if not reference.get('doi'):
        for value in text:
            resolver_doi = extract_doi_from_url(value.lower())
            if resolver_doi:
                reference['doi'] = resolver_doi
                break
            match = re.search(r'10\.\d{4,9}/[\w.\-;()/:%]+', value)
            if match:
                reference['doi'] = strip_citation_url_punctuation(match[0])
                break
    if not reference.get('arxiv_id'):
        for value in text:
            match = re.search(r'arxiv\.org/abs/([\w.\-/]+)', value, re.IGNORECASE)
            if match:
                reference['arxiv_id'] = re.sub(r'v\d+$', '', match[1].rstrip('.,;)'))
                break
            match = re.search(r'arxiv[: ]\s*(\d{4}\.\d{4,5})', value, re.IGNORECASE)
            if match:
                reference['arxiv_id'] = match[1]
                break
    return reference


def numbered_source_entries(text):
    """Yield the printed label and original text of each numbered entry."""
    matches = list(_NUMBERED_ENTRY.finditer(text or ''))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        yield int(match[1]), text[match.start():end].strip()


def record_extraction_source(reference, parser, *, source_text=None, entry_number=None):
    """Capture the parser output before source-backed repairs are applied."""
    provenance = reference.get('extraction_provenance')
    if provenance is None:
        provenance = {
            'parser': parser,
            'parsed_fields': {
                field: deepcopy(reference[field])
                for field in CITED_REFERENCE_FIELDS if field in reference
            },
        }
        reference['extraction_provenance'] = provenance
    if source_text:
        provenance['source_text'] = source_text
    if entry_number is not None:
        reference['entry_number'] = entry_number
        provenance['entry_number'] = entry_number
    return provenance


def record_extraction_change(reference, field, before, after, reason):
    """Record an actual field change and its origin."""
    if before != after:
        reference['extraction_provenance'].setdefault('repairs', []).append({
            'field': field, 'before': deepcopy(before), 'after': deepcopy(after),
            'reason': reason,
        })


def _set_extracted_field(reference, field, value, reason):
    before = reference.get(field)
    if before != value:
        reference[field] = value
        if reference.get('extraction_provenance') is not None:
            record_extraction_change(reference, field, before, value, reason)


def _strip_venue_prefix(value):
    return value[3:] if value.startswith('in ') and value[3:4].isupper() else value


def has_explicit_venue(reference):
    """Whether the current venue should take precedence over extraction heuristics."""
    manual = reference.get('manual_edit')
    if isinstance(manual, dict) and {'venue', 'journal'}.intersection(
        (*manual.get('edited_fields', ()), *manual.get('resolved_source_fields', ()))
    ):
        return True
    provenance = reference.get('extraction_provenance') or {}
    for repair in reversed(provenance.get('repairs', ())):
        if repair['field'] == 'venue':
            return repair['reason'] == 'correction_patch' and repair['after'] == reference.get('venue')
    return False


def _normalize_chapter_venue(reference):
    host = reference.get('host_book')
    if reference.get('type') == 'book-chapter' and isinstance(host, dict) and (title := _text(host.get('title'))):
        if has_explicit_venue(reference):
            return
        review = (reference.get('extraction_provenance') or {}).get('review', {})
        for field in ('venue', 'journal'):
            _set_extracted_field(reference, field, title, 'bibliography_components')
            # A publication tail may include this same host plus edition or publisher details.
            source = review.get(field, {}).get('source')
            if isinstance(source, str) and (source == title or source.startswith(title + ',')):
                review.pop(field, None)


def _compact(value):
    return ''.join(normalize_pdf_typography(value).split()).casefold()


def _title_key(value):
    return ''.join(character for character in _compact(value) if character.isalnum())


def _quoted_parts(raw_text):
    parts: CitationParts = parse_citation_boundaries(raw_text)
    return tuple(span.text if span else '' for span in (
        parts.authors, parts.title, parts.publication_tail,
    ))


def matches_source_venue(reference, venue):
    """Check a quoted venue against the container bounded by the printed citation."""
    provenance = reference.get('extraction_provenance') or {}
    source = provenance.get('source_text') or reference.get('raw_text') or ''
    parts = parse_citation_boundaries(source)
    if not (parts.title and parts.publication_tail):
        return False
    fields, _ = parse_publication_tail(parts.publication_tail.text, quoted=True)
    source_key = _title_key(_strip_venue_prefix(fields.get('venue', '')))
    return bool(source_key and source_key == _title_key(_strip_venue_prefix(venue)))


def _review_field(provenance, field, parsed, source):
    provenance.setdefault('review', {})[field] = {
        'parsed': deepcopy(parsed), 'source': deepcopy(source),
    }


def _title_truncated(parsed, source):
    key = _title_key(parsed)
    return len(key) >= 12 and len(parsed.split()) >= 3 and _title_key(source).startswith(key)


def _source_anchor(reference, source, *, numbered=False):
    """Require a cited identifier or an author corroborating the title/label."""
    printed = parse_citation_boundaries(source)
    identifiers = normalize_reference_fields({'raw_text': source})
    for field in ('doi', 'arxiv_id'):
        before, after = reference.get(field), identifiers.get(field)
        if before and after and (
            normalize_doi(before) == normalize_doi(after) if field == 'doi'
            else str(before).casefold() == str(after).casefold()
        ):
            return True
    urls = {link.resolved for link in citation_links(source)}
    if any(reference.get(field) in urls for field in ('url', 'cited_url')):
        return True
    if not printed.authors:
        return False
    prefix = _title_key(printed.authors.text)
    source_authors = {
        _compact(name).rstrip('.')
        for name in _AUTHOR_SEPARATOR.split(_text(printed.authors.text))
    }
    authors_match = any(
        len(key := _compact(author).rstrip('.')) >= 6 and key in source_authors
        for author in _authors(reference) if author.casefold() not in _MISSING_AUTHOR
    )
    title = reference.get('title') or ''
    fragment = len(_title_key(title)) >= 12 and _title_key(title) in prefix
    return authors_match and (
        numbered or fragment or bool(printed.title and _title_truncated(title, printed.title.text))
    )


def _reconcile_identifiers(reference, source, tail):
    provenance = reference['extraction_provenance']
    printed = normalize_reference_fields({'raw_text': source})
    complete = 'year' in parse_publication_tail(tail)[0] and not source.rstrip().endswith((',', '-', ';'))
    for field in ('doi', 'arxiv_id'):
        before, after = reference.get(field), printed.get(field)
        if after and not before:
            reference[field] = after
            record_extraction_change(reference, field, before, after, 'bibliography_identifier')
        elif before and after:
            equal = (
                normalize_doi(before) == normalize_doi(after) if field == 'doi'
                else str(before).casefold() == str(after).casefold()
            )
            if not equal:
                _review_field(provenance, field, before, after)
        elif before and complete and provenance.get('parser') == 'llm':
            _review_field(provenance, field, before, None)
    if complete and provenance.get('parser') == 'llm' and not citation_links(source):
        for field in ('url', 'cited_url'):
            if reference.get(field):
                _review_field(provenance, field, reference[field], None)
    _withhold_contradicting_arxiv_links(reference, source)


def _reconcile_citation_urls(reference, source, layout_source=''):
    if '://' not in source:
        return
    links = list(dict.fromkeys(citation_links(source)))
    if not links:
        return
    layout_links = {link.resolved for link in citation_links(layout_source) if not link.alternative}
    provenance = reference['extraction_provenance']
    fields = [field for field in ('url', 'cited_url') if reference.get(field)] or ['url']
    for field in fields:
        before = reference.get(field)
        if before:
            matches = [link for link in links if before in (link.original, link.resolved, link.original.rstrip(')'))]
        else:
            matches = links
        if not matches and len(links) == 1 and before:
            _review_field(provenance, field, before, links[0].resolved)
        if len(matches) != 1:
            continue
        link = matches[0]
        confirmed_by_layout = link.alternative in layout_links and link.resolved not in layout_links
        after = link.alternative if confirmed_by_layout else link.resolved
        if link.alternative and not confirmed_by_layout:
            _review_field(provenance, field, before or after, link.alternative)
        elif field in provenance.get('review', {}):
            provenance['review'].pop(field)
        if not after or after == before or (not before and after == link.original):
            continue
        reason = 'pdf_layout' if confirmed_by_layout else 'bibliography_url'
        reference[field] = after
        record_extraction_change(reference, field, before, after, reason)
        doi = extract_doi_from_url(after)
        previous_doi = reference.get('doi')
        if doi and (not previous_doi or normalize_doi(previous_doi) == normalize_doi(extract_doi_from_url(before or ''))):
            reference['doi'] = doi
            record_extraction_change(reference, 'doi', previous_doi, doi, reason)


def _document_kind_venue(value, document):
    """Whether a venue value only repeats the document type and its issuing body."""
    if not isinstance(value, str) or not value.strip():
        return False
    printed = classify_document_tail(value)
    if printed and printed.kind == document.kind and printed.type_only:
        return True
    institution = document.fields.get('institution')
    # "Univ. of X" or "Univ. of X, Nordstadt": the issuing body with its place.
    return bool(institution) and _title_key(institution) in (_title_key(value), _title_key(thesis_institution(value)))


def _title_label_thesis(thesis_type, tail):
    """A thesis typed by its title label ("Title (Ph.D. thesis)") with its tail institution."""
    institution = thesis_institution(tail)
    fields = {'thesis_type': thesis_type, **({'institution': institution} if institution else {})}
    return DocumentKind('thesis', fields, True)


def _reconcile_document_kind(reference, tail, source, *, printed_venue='', thesis_type='', printed_issues=()):
    """Type a thesis, report, patent or arXiv preprint from its printed marker.

    The source tail decides; a thesis label stripped from the title
    (thesis_type) comes next and wins over a different tail marker, which
    is then kept for review. A parsed venue that consists only of such a
    marker is used when the tail carries none and names no other container
    (printed_venue is the venue read from the tail). A specific parsed type
    is never replaced; a conflicting marker is kept for review instead.
    """
    document = classify_document_tail(tail)
    if thesis_type and document is None:
        document = _title_label_thesis(thesis_type, tail)
    elif thesis_type and document.fields.get('thesis_type') != thesis_type:
        # The title label types the work first, so a conflicting tail marker is kept for review.
        _apply_document_kind(reference, _title_label_thesis(thesis_type, tail), source)
    if document is None and not (printed_venue or names_container(tail)):
        document = next((printed for field in ('venue', 'journal')
                         if (printed := classify_document_tail(reference.get(field) or '')) and printed.type_only),
                        None)
    if document is not None:
        _apply_document_kind(reference, document, source, printed_issues=printed_issues)


_ARXIV_ID = r'\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7}'
_ARXIV_DOCUMENT_PATH = re.compile(rf'/(?:abs|pdf)/(?P<id>{_ARXIV_ID})(?:v\d+)?(?:\.pdf)?/?', re.IGNORECASE)
_PRINTED_ARXIV_ID = re.compile(rf'(?:\barXiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)({_ARXIV_ID})(?!\d)', re.IGNORECASE)


def _arxiv_url_identifier(url):
    """The arXiv identifier of an arxiv.org abstract or PDF URL, or ''."""
    try:
        parts = urlsplit(str(url or '').strip())
    except ValueError:
        return ''
    host = (parts.hostname or '').casefold()
    if host != 'arxiv.org' and not host.endswith('.arxiv.org'):
        return ''
    match = _ARXIV_DOCUMENT_PATH.fullmatch(parts.path)
    return match['id'] if match else ''


# A link to any rendering of a work (abstract, PDF, HTML) names its identifier.
_ARXIV_LINK_PATH = re.compile(rf'/(?:abs|pdf|html)/(?P<id>{_ARXIV_ID})(?:v\d+)?(?:\.pdf)?/?', re.IGNORECASE)


def _arxiv_identifier_key(identifier):
    """Compare old identifiers without their subject class (math.GT/0309136 is math/0309136)."""
    return re.sub(r'\.[a-z]{2}(?=/)', '', str(identifier).casefold())


def _arxiv_link_identifier(url):
    try:
        parts = urlsplit(str(url or '').strip())
    except ValueError:
        return ''
    host = (parts.hostname or '').casefold()
    if host != 'arxiv.org' and not host.endswith('.arxiv.org'):
        return ''
    match = _ARXIV_LINK_PATH.fullmatch(parts.path)
    return match['id'] if match else ''


def _withhold_contradicting_arxiv_links(reference, source):
    """Keep an arXiv link that names another work than the entry prints out of lookups.

    Verification reads the identifier of a work from its link. The parsed
    link stays in the review evidence; the field carries the one printed
    identifier, or nothing when the entry prints several.
    """
    printed = list(dict.fromkeys(match[1] for match in _PRINTED_ARXIV_ID.finditer(source)))
    if not printed:
        return
    known = {_arxiv_identifier_key(identifier) for identifier in printed}
    target = printed[0] if len(printed) == 1 else ''
    for field in ('url', 'cited_url'):
        parsed = reference.get(field)
        url_id = _arxiv_link_identifier(parsed)
        url_key = _arxiv_identifier_key(url_id)
        # A line wrap can cut the printed identifier short; the link then completes it.
        if not url_id or any(url_key.startswith(identifier) for identifier in known):
            continue
        _review_field(reference['extraction_provenance'], field, parsed, printed)
        _set_extracted_field(reference, field, f'https://arxiv.org/abs/{target}' if target else '',
                             'arxiv_identifier_conflict')
        if _arxiv_identifier_key(reference.get('arxiv_id') or '') == url_key:
            _set_extracted_field(reference, 'arxiv_id', target, 'arxiv_identifier_conflict')


def _apply_document_kind(reference, document, source, *, printed_issues=()):
    """Refine a generic type and fill the details a printed document type names."""
    provenance = reference['extraction_provenance']
    if document.kind == 'arxiv' and not (
            reference.get('arxiv_id') or re.search(r'arxiv\.org/(?:abs|pdf)/', source, re.IGNORECASE)):
        return
    parsed_type = reference.get('type')
    current = str(parsed_type or '').casefold()
    if current not in GENERIC_REFERENCE_TYPES and current not in DOCUMENT_KIND_TYPES[document.kind]:
        _review_field(provenance, 'type', parsed_type, document.kind)
        return
    reason = 'bibliography_document_type'
    # Verification reads an 'arxiv' work's identifier from its URL.
    typed = True
    if document.kind == 'arxiv':
        url_id = _arxiv_url_identifier(reference.get('url'))
        printed = list(dict.fromkeys(match[1] for match in _PRINTED_ARXIV_ID.finditer(source)))
        typed = bool(url_id) and (not printed or url_id in printed)
        if url_id and not typed:
            # The URL names another work than the identifier the entry prints.
            _review_field(provenance, 'url', reference.get('url'), printed)
    if current in GENERIC_REFERENCE_TYPES and typed:
        _set_extracted_field(reference, 'type', document.kind, reason)
    for field, value in document.fields.items():
        parsed = reference.get(field)
        # A "mastersthesis" can contradict a PhD marker even if the parsed degree agrees with the marker.
        admitted = SPECIFIC_THESIS_TYPES.get(current, ()) if field == 'thesis_type' else ()
        if parsed and _title_key(parsed) != _title_key(value):
            _review_field(provenance, field, parsed, value)
        elif admitted and value not in admitted:
            _review_field(provenance, field, admitted[0], value)
        elif not parsed:
            _set_extracted_field(reference, field, value, reason)
    number, issue = document.fields.get('report_number'), reference.get('issue')
    number_key = publication_value_key('issue', number)
    if (number and issue and publication_value_key('issue', issue) == number_key
            and all(publication_value_key('issue', printed) != number_key for printed in printed_issues)):
        # The locator parser masks the report number; only a locator that prints this value is an issue.
        _set_extracted_field(reference, 'issue', '', reason)
    if has_explicit_venue(reference):
        return
    venue = 'arXiv' if document.kind == 'arxiv' else ''
    for field in ('venue', 'journal'):
        if _document_kind_venue(reference.get(field), document):
            _set_extracted_field(reference, field, venue, reason)
            provenance.get('review', {}).pop(field, None)
    if venue and not reference.get('venue'):
        _set_extracted_field(reference, 'venue', venue, reason)


def _reconcile_publication_fields(reference, tail, title, *, quoted=False, thesis_type=''):
    fields, ambiguous = parse_publication_tail(tail, quoted=quoted)
    provenance = reference['extraction_provenance']
    for field, values in ambiguous.items():
        _review_field(provenance, field, reference.get(field), values)
    for field in ('year', *PUBLICATION_FIELDS, 'isbn'):
        if field not in fields:
            continue
        source = fields[field]
        parsed = reference.get(field)
        if not parsed:
            reference[field] = source
            record_extraction_change(reference, field, parsed, source, 'bibliography_publication')
        elif publication_value_key(field, parsed) != publication_value_key(field, source):
            _review_field(provenance, field, parsed, source)
    if (printed := classify_document_tail(fields.get('venue', ''))) and printed.type_only:
        # "PhD thesis, 2003" names the kind of work, not a container.
        fields.pop('venue')
    elif thesis_type and fields.get('venue') and _title_key(fields['venue']) == _title_key(thesis_institution(tail)):
        # "Title (Ph.D. thesis)," Univ. of X, 2003: the university issued the thesis.
        fields.pop('venue')
    _reconcile_document_kind(
        reference, tail, provenance.get('source_text') or reference.get('raw_text') or '',
        printed_venue=fields.get('venue', ''), thesis_type=thesis_type,
        printed_issues=(fields.get('issue'), *ambiguous.get('issue', ())),
    )

    title_key = _title_key(title)
    venue = _strip_venue_prefix(fields.get('venue', ''))
    venue_key = _title_key(venue)
    author_keys = [_title_key(author) for author in _authors(reference)]

    def contains_title(value):
        if not title_key or not isinstance(value, str):
            return False
        value_key = _title_key(value)
        # A delimited container can legitimately quote the same work title.
        if value_key == venue_key:
            return False
        if quoted and any(_title_key(match[1] or match[2]) == title_key
                          for match in _QUOTED_TITLE.finditer(value)):
            return True
        if len(title_key) < 12 or title_key not in value_key:
            return False
        # A venue may legitimately share words with the work title. Require
        # either a distinct sourced container or a leading author in the spill.
        prefix = value_key.partition(title_key)[0]
        return (bool(venue_key and title_key not in venue_key and venue_key in value_key)
                or any(len(key) >= 5 and prefix.startswith(key) for key in author_keys))

    for field in ('venue', 'journal'):
        current = reference.get(field)
        if contains_title(current):
            _set_extracted_field(reference, field, venue, 'bibliography_venue')
            if venue:
                provenance.get('review', {}).pop(field, None)
            else:
                _review_field(provenance, field, current, None)
    if not venue:
        return
    current = reference.get('venue') or reference.get('journal') or ''
    if not current or current.startswith(venue + ',') or venue.startswith(current.rstrip('.') + '. '):
        _set_extracted_field(reference, 'venue', venue, 'bibliography_venue')
        if 'journal' in reference:
            _set_extracted_field(reference, 'journal', venue, 'bibliography_venue')
    elif _title_key(venue) != _title_key(current):
        _review_field(provenance, 'venue', current, venue)
    if reference.get('journal') and _title_key(reference['journal']) != _title_key(venue):
        _review_field(provenance, 'journal', reference['journal'], venue)


def recover_cited_book_fields(reference):
    """Read edition details from source text when replaying a saved citation."""
    if reference.get('manual_edit'):
        return
    title = reference.get('title') or ''
    base_title, title_edition = split_title_edition(title)
    provenance = reference.get('extraction_provenance') or {}
    source = provenance.get('source_text') or reference.get('raw_text') or ''
    if not title_edition and not edition_label(source) and 'isbn' not in source.casefold():
        return
    _, printed_title, tail = _quoted_parts(source)
    if printed_title and _title_key(printed_title) != _title_key(base_title):
        return
    fields, ambiguous = parse_publication_tail(tail or publication_tail(source, base_title))
    if title_edition and not printed_title:
        reference['title'] = base_title
        fields.setdefault('edition', title_edition)
    if fields.get('edition') or fields.get('isbn'):
        for field in ('edition', 'isbn', 'volume', 'publisher'):
            if fields.get(field) and field not in ambiguous and not reference.get(field):
                reference[field] = fields[field]


def normalize_reference_components(reference):
    """Preserve a chapter and its containing book as separate cited objects."""
    from refchecker.utils.chapter_components import normalize_citation_components

    components = normalize_citation_components(reference)
    if not components['is_chapter']:
        return reference
    before = {field: deepcopy(reference.get(field)) for field in ('chapter', 'host_book', 'type')}
    reference['chapter'] = components['chapter']
    reference['host_book'] = components['host_book']
    reference['type'] = 'book-chapter'
    for field in ('title', 'authors', 'pages', 'doi', 'year'):
        value = components['chapter'].get(field)
        if not reference.get(field) and value:
            reference[field] = deepcopy(value)
    provenance = reference.get('extraction_provenance')
    if provenance is None and components.get('source_host_book'):
        provenance = record_extraction_source(reference, 'bibliography_components', source_text=reference.get('raw_text'))
    if isinstance(provenance, dict):
        provenance.setdefault('source_spans', {}).update(deepcopy(components['source_spans']))
        if not reference.get('manual_edit'):
            for field, value in (components.get('source_host_book') or {}).items():
                previous = (before.get('host_book') or {}).get(field)
                key = _title_key if field == 'title' else lambda item: publication_value_key(field, item)
                if previous and key(previous) != key(value):
                    _review_field(provenance, 'host_book.' + field, previous, value)
            source = provenance.get('source_text') or reference.get('raw_text') or ''
            parts = parse_citation_boundaries(source)
            printed = normalize_reference_fields({'raw_text': source})
            if parts.title:
                printed['title'] = parts.title.text
            if parts.publication_tail:
                printed.update(parse_publication_tail(parts.publication_tail.text)[0])
            for field in ('title', 'pages', 'doi', 'year'):
                previous = (before.get('chapter') or {}).get(field)
                current = reference['chapter'].get(field)
                value = printed.get(field)
                key = _title_key if field == 'title' else lambda item: publication_value_key(field, item)
                if previous and current and value and key(previous) != key(current) and key(current) == key(value):
                    _review_field(provenance, 'chapter.' + field, previous, value)
        for field, value in before.items():
            record_extraction_change(reference, field, value, reference.get(field), 'bibliography_components')
    _normalize_chapter_venue(reference)
    return reference


def reconcile_reference_source(reference, *, layout_text=None):
    """Use explicit citation boundaries to repair fields and surface uncertainty.

    The quoted title anchors the author prefix and the labeled journal segment.
    An alternate PDF layout may supply spacing when its author characters agree
    with the primary source. Competing readings are kept together for review.
    """
    provenance = reference['extraction_provenance']
    raw_text = provenance.get('source_text', '')
    parts = parse_citation_boundaries(raw_text)
    provenance['source_spans'] = {
        field: {'start': span.start, 'end': span.end}
        for field, span in (
            ('authors', parts.authors), ('title', parts.title),
            ('publication_tail', parts.publication_tail),
        ) if span is not None
    }
    prefix, title, tail = (span.text if span else '' for span in (
        parts.authors, parts.title, parts.publication_tail,
    ))
    # "Title (Ph.D. thesis)": the stripped label still names the kind of work.
    thesis_type = title_thesis_type(title)
    title = split_title_work_notes(title)[0]
    parsed_title = reference.get('title') or ''
    if thesis_type and title_thesis_type(parsed_title):
        # A parser may copy the printed label into the title; drop it only
        # when the remaining title is the source title.
        bare_title = split_title_work_notes(parsed_title)[0]
        if _title_key(bare_title) == _title_key(title):
            reference['title'] = bare_title
            record_extraction_change(reference, 'title', parsed_title, bare_title, 'bibliography_title')
    if not title:
        parsed_title = reference.get('title') or ''
        book_title, edition = split_title_edition(parsed_title)
        if edition and publication_tail(raw_text, book_title):
            reference['title'] = book_title
            record_extraction_change(reference, 'title', parsed_title, book_title, 'bibliography_publication')
            parsed_title = book_title
        if layout_text and {'url', 'cited_url'}.intersection(provenance.get('review', {})):
            provenance['layout_text'] = layout_text
        _reconcile_citation_urls(reference, raw_text, layout_text or '')
        tail = publication_tail(raw_text, parsed_title)
        _reconcile_identifiers(reference, raw_text, tail)
        _reconcile_publication_fields(reference, tail, parsed_title)
        return normalize_reference_components(reference)
    if _title_key(title) != _title_key(reference.get('title') or ''):
        parsed_title = reference.get('title') or ''
        author_fragment = len(_title_key(parsed_title)) >= 12 and _title_key(parsed_title) in _title_key(prefix)
        if parsed_title.casefold() in _MISSING_TITLE or _title_truncated(parsed_title, title) or author_fragment:
            reference['title'] = _text(normalize_wrapped_hyphens(title))
            record_extraction_change(reference, 'title', parsed_title, reference['title'], 'bibliography_title')
            provenance.get('review', {}).pop('title', None)
        else:
            _review_field(provenance, 'title', reference.get('title'), title)

    parsed_title = reference.get('title') or ''
    source_title = _text(normalize_wrapped_hyphens(title))
    if _compact(source_title) == _compact(parsed_title) and len(source_title.split()) > len(parsed_title.split()):
        reference['title'] = source_title
        record_extraction_change(reference, 'title', parsed_title, source_title, 'bibliography_title')

    before = _split_attached_et_al(_authors(reference))
    author_source = prefix
    if layout_text:
        layout_prefix, layout_title, _ = _quoted_parts(layout_text)
        if _title_key(layout_title) == _title_key(title) and layout_prefix != prefix:
            provenance['layout_text'] = layout_text
            if _compact(layout_prefix) == _compact(prefix):
                author_source = layout_prefix
                provenance.get('review', {}).pop('authors', None)
            else:
                _review_field(provenance, 'authors', before, layout_prefix)

    # Do not let a wrapped second surname fragment become a separate name token.
    authors = _split_attached_et_al(_AUTHOR_SEPARATOR.split(_text(normalize_wrapped_hyphens(author_source))))
    initialled = bool(author_source) and all(
        _INITIALLED_NAME.fullmatch(author) or _ET_AL.fullmatch(author) for author in authors
    )
    review = provenance.get('review', {})

    def author_key(name):
        return 'et al' if _ET_AL.fullmatch(name) else _compact(name).rstrip('.')

    same_names = list(map(author_key, before)) == list(map(author_key, authors))
    same_printed_text = _compact(','.join(before)) == _compact(author_source)
    if initialled and 'authors' not in review:
        missing = not before or all(name.casefold() in _MISSING_AUTHOR for name in before)
        truncated = bool(before) and len(before) < len(authors) and (
            [_compact(name) for name in before] == [_compact(name) for name in authors[:len(before)]]
        )
        if missing or truncated or ((same_names or same_printed_text) and before != authors):
            prior = reference.get('authors')
            reference['authors'] = authors
            record_extraction_change(reference, 'authors', prior, authors,
                                     'pdf_layout' if author_source != prefix else 'bibliography_authors')
        elif not same_names:
            from refchecker.utils.text_utils import enhanced_name_match

            if len(before) != len(authors) or not all(
                enhanced_name_match(old, new) for old, new in zip(before, authors)
            ):
                _review_field(provenance, 'authors', before, authors)
    elif _FUSED_INITIALS.search(prefix) and 'authors' not in review:
        _review_field(provenance, 'authors', before, prefix)
    elif prefix and 'authors' not in review and not (same_names or same_printed_text):
        # Full names, organizations, and literal accent commands can require a
        # different author-list grammar. Keep the printed prefix available.
        _review_field(provenance, 'authors', before, prefix)

    _, layout_title, layout_tail = _quoted_parts(layout_text or '')
    if _title_key(layout_title) != _title_key(title):
        layout_tail = ''
    if layout_tail and {'url', 'cited_url'}.intersection(provenance.get('review', {})):
        provenance['layout_text'] = layout_text
    _reconcile_citation_urls(reference, tail, layout_tail)
    _reconcile_identifiers(reference, raw_text, tail)
    _reconcile_publication_fields(reference, tail, title, quoted=True, thesis_type=thesis_type)
    return normalize_reference_components(reference)


def attach_bibliography_sources(references, bibliography_text, parser):
    """Attach original entries using titles, exact text, or corroborated labels."""
    by_number = defaultdict(list)
    by_title = defaultdict(list)
    for number, raw in numbered_source_entries(bibliography_text):
        by_number[number].append(raw)
        _, title, _ = _quoted_parts(raw)
        if title:
            by_title[_title_key(title)].append((number, raw))

    title_keys = [_title_key(reference.get('title') or '') for reference in references]
    parsed_title_counts = Counter(title_keys)
    for reference, title_key in zip(references, title_keys):
        provenance = reference.get('extraction_provenance') or {}
        if provenance.get('source_text'):
            reconcile_reference_source(reference)
            continue
        raw = reference.get('raw_text') or ''
        label = _NUMBERED_ENTRY.match(raw)
        number = reference.get('entry_number') or (int(label[1]) if label else None)
        if isinstance(number, str) and number.isdecimal():
            number = int(number)
        entries = by_number.get(number, [])
        title_entries = by_title.get(title_key, [])
        source_parser = provenance.get('parser') or parser
        candidates = []
        if len(entries) == 1 and (source_parser in {'bib', 'bbl', 'grobid', 'regex'} or raw == entries[0]):
            source = entries[0]
        elif (len(title_entries) == 1 and parsed_title_counts[title_key] == 1
              and (number is None or number == title_entries[0][0])):
            number, source = title_entries[0]
        elif source_parser in {'llm', 'unknown'}:
            pool = [(number, text) for text in entries] if number is not None else [
                (label, text) for label, texts in by_number.items() for text in texts
            ]
            candidates = [(label, text) for label, text in pool if _source_anchor(
                reference, text, numbered=number is not None,
            )]
            if len(candidates) == 1 and len(by_number[candidates[0][0]]) == 1:
                number, source = candidates[0]
            else:
                source = None
        elif parser in {'bib', 'bbl', 'grobid', 'regex'}:
            source = raw
        else:
            source = None
        evidence = record_extraction_source(reference, parser, source_text=source,
                                            entry_number=number if source else None)
        if not source and (candidates or len(entries) > 1 or len(title_entries) > 1):
            _review_field(evidence, 'source', raw or reference.get('title'),
                          [text for _, text in candidates] or entries or [text for _, text in title_entries])
        elif not source and by_number and source_parser in {'llm', 'unknown'}:
            _review_field(evidence, 'source', raw or reference.get('title'), None)
        if source:
            evidence.get('review', {}).pop('source', None)
            reconcile_reference_source(reference)
    return references


def needs_pdf_layout_review(reference):
    """Select entries with ambiguous URL breaks or fused author initials."""
    provenance = reference.get('extraction_provenance') or {}
    prefix, _, _ = _quoted_parts(provenance.get('source_text', ''))
    review = provenance.get('review', {})
    return bool({'url', 'cited_url'} & review.keys() or ('authors' in review and _FUSED_INITIALS.search(prefix)))


# Below this many distinct intact words, a missing spelling says too little.
_MIN_WRAP_VOCABULARY = 2000
_COMPOUND_PREFIXES = frozenset({
    'self', 'non', 'co', 'multi', 'cross', 'inter', 'pre', 'post', 'anti', 'semi', 'sub', 'super',
    'well', 'state', 'high', 'low', 'long', 'short', 'real', 'end',
})


def _undocumented_wraps(wraps, vocabulary):
    """Split wraps without an intact document spelling into (joins, compounds).

    Only for a large vocabulary. Fragments that are both words of the
    document form a compound. A join needs lowercase fragments that are not
    words of their own ('ul|traviolet') and no compound prefix. A short word
    of the document ('on|device', 'in|situ') is not a syllable fragment; such
    a wrap is joined only where the document spells the word intact. Anything
    else stays as printed.
    """
    if len(vocabulary) < _MIN_WRAP_VOCABULARY:
        return set(), set()
    joins, compounds = set(), set()
    for printed_left, printed_right in wraps:
        left, right = printed_left.casefold(), printed_right.casefold()
        if not (printed_left[-1].islower() and printed_right[0].islower()) or keeps_wrapped_hyphen(left, right):
            continue
        if left + right in vocabulary or f'{left}-{right}' in vocabulary:
            continue
        standalone = [part for part in (left, right) if part in vocabulary]
        if len(standalone) == 2:
            if min(len(left), len(right)) > 2:
                compounds.add((left, right))
        elif printed_left[0].islower() and left not in _COMPOUND_PREFIXES and not standalone:
            joins.add((left, right))
    return joins, compounds


def _keeps_split(value, pairs):
    """Pairs whose split form ('left-' plus 'right') is still in 'value'."""
    return {(left, right) for left, right in pairs if re.search(
        rf'(?<![\w-]){re.escape(left)}[-\u2010]\s*{re.escape(right)}(?![\w-])', value, re.IGNORECASE)}


def repair_pdf_citation_wraps(references, paper_text):
    """Resolve marked citation wraps using the source and intact document spellings.

    Wraps without a document spelling are resolved by _undocumented_wraps at
    the occurrences that still show the printed split ('doping- free'); an
    LLM value without such an occurrence stays unchanged. Only a regex value,
    whose syllable heuristic joins wraps, also gets a compound hyphen back
    where it joined the wrap.
    """
    vocabulary = None
    for reference in references:
        provenance = reference.get('extraction_provenance') or {}
        sources = [provenance[field] for field in ('source_text', 'layout_text') if provenance.get(field)]
        wraps = {pair for source in sources for pair in wrapped_word_parts(source)}
        if not wraps:
            continue
        tight_hyphens = {(left.casefold(), right.casefold()) for left, right in wraps
                         if keeps_wrapped_hyphen(left, right)}
        name_hyphens = {
            (left.casefold(), right.casefold()) for source in sources
            for left, right in wrapped_word_parts(_quoted_parts(source)[0]) if right[0].isupper()
        }
        pairs = {
            (left.casefold(), right.casefold()) for left, right in wraps
            if left[-1].islower() and right[0].islower() and not keeps_wrapped_hyphen(left, right)
        }
        if not pairs and not tight_hyphens and not name_hyphens:
            continue
        if vocabulary is None:
            vocabulary = unbroken_words(paper_text or '')
        unhyphenated = {
            (left, right) for left, right in pairs
            if left + right in vocabulary and f'{left}-{right}' not in vocabulary
        }
        hyphenated = {
            (left, right) for left, right in pairs
            if f'{left}-{right}' in vocabulary and left + right not in vocabulary
        }
        joins, compounds = _undocumented_wraps(wraps, vocabulary)
        if not (unhyphenated or hyphenated or joins or compounds or tight_hyphens or name_hyphens):
            continue
        parser = provenance.get('parser')

        def align(value):
            undocumented = _keeps_split(value, joins | compounds) if parser == 'llm' else joins | compounds
            split_compounds = compounds & undocumented
            # A regex value may have lost a compound hyphen to the parser's
            # syllable heuristic; as with documented hyphens, it is restored.
            # Other values keep their joined spellings.
            joined_compounds = split_compounds if parser == 'regex' else set()
            return align_supported_wraps(
                value, unhyphenated | (joins & undocumented),
                hyphenated | joined_compounds, tight_hyphens=tight_hyphens | split_compounds,
            )

        for field in ('title', 'journal', 'venue', 'booktitle', 'publisher', 'institution'):
            value = reference.get(field)
            if isinstance(value, str) and value:
                _set_extracted_field(reference, field, align(value), 'pdf_layout')
        if reference.get('type') == 'book-chapter' and isinstance(host := reference.get('host_book'), dict):
            if isinstance(host.get('title'), str):
                _set_extracted_field(reference, 'host_book', {**host, 'title': align(host['title'])}, 'pdf_layout')
        authors = reference.get('authors')
        author_hyphens = tight_hyphens | name_hyphens
        if isinstance(authors, str):
            repaired = align_supported_wraps(authors, unhyphenated, hyphenated, tight_hyphens=author_hyphens)
        elif isinstance(authors, list):
            repaired = [
                align_supported_wraps(name, unhyphenated, hyphenated, tight_hyphens=author_hyphens)
                if isinstance(name, str) else name
                for name in authors
            ]
        else:
            continue
        _set_extracted_field(reference, 'authors', repaired, 'pdf_layout')
