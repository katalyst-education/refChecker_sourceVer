"""Keep a cited chapter and its containing book in distinct metadata scopes."""

from copy import deepcopy
import re

from refchecker.utils.book_editions import (
    EDITION_LABEL, _volume_key, bibliographic_text_values, book_edition_identity, book_edition_status,
    book_identifiers_agree, book_identifiers_conflict,
    book_publication_dates, edition_key, edition_label, editions_agree, isbn_key,
    publisher_key, series_key,
)
from refchecker.utils.citation_boundaries import parse_citation_boundaries
from refchecker.utils.contributors import contributor_name
from refchecker.utils.doi_utils import extract_cited_doi, normalize_doi
from refchecker.utils.text_normalization import normalize_wrapped_hyphens
from refchecker.utils.text_utils import titles_match_with_typo_tolerance
from refchecker.utils.venue_abbreviations import container_title_candidate, venues_identity_match
from refchecker.utils.venue_utils import crossref_container_titles, record_venue_names, resolve_publication_type


_HOST_ALIASES = {
    'title': ('booktitle', 'container_title', 'container-title'),
    'editors': ('editors', 'editor'),
    'edition': ('edition', 'edition-number', 'edition_number', 'edition_name'),
    'volume': ('volume',), 'publisher': ('publisher', 'publisher_values', 'publishers'),
    'series': ('series', 'series_values', 'series_title', 'series-title'),
    'isbn': ('isbn', 'ISBN', 'isbn_values'),
    'year': ('book_year', 'host_year', 'book_publication_year'),
}
_BOOK_START = re.compile(r'^(?:the\s+)?(?:Handbook|Encyclop(?:a|ae)edia|Encyclopédie|Manual|Treatise|Methods in)\b', re.I)
_BOOK_HEADING = re.compile(r'\b(?:Handbook|Encyclop(?:a|ae)edia|Encyclopédie|Manual\s+(?:of|for|on)|Treatise)\b', re.I)
_BOOK_PUBLISHER = re.compile(r'\b(?:press|publishers?|publishing|verlag|Elsevier|Springer|Wiley|McGraw[-\s]?Hill|Routledge|De\s+Gruyter|IGI\s+Global)\b', re.I)
_CHAPTER_DOI = re.compile(r'(?:\.ch\d+(?:\b|$)|/b978[-.])', re.I)
_IN_PREFIX = re.compile(r'^\s*[,.;]?\s*(?i:in)(?:\s*:\s*|\s+|(?=[A-Z]))')
_HOST_END = re.compile(rf',\s*(?:{EDITION_LABEL}|vol\.|pp?\.|[12]\d{{3}}|edited\s+by\b)', re.I)
_EDITOR_BYLINE = re.compile(r',\s*edited\s+by\s+', re.I)
_TITLE_END = re.compile(rf'[.;(]|,\s*(?:{EDITION_LABEL}|vol(?:ume|\.)|band\b|pp?\.|[12]\d{{3}})', re.I)
_VOLUME = re.compile(r'\b(?:vol(?:ume)?|bd|band|teil|part)\b\.?\s*(\d+|[ivxlcdm]+|[a-z])\b', re.I)
_PART_DOI_SUFFIX = re.compile(r'[._/-](?:ch(?:ap(?:ter)?)?)?\d', re.I)  # "_11", ".3025912", ".ch004"
_CONFERENCE_HOST = re.compile(r'\b(?:proceedings|conference|symposium|workshop|congress)\b|\bproc\.', re.I)


def _text(value):
    if isinstance(value, str):
        from refchecker.utils.biblatex_parser import _handle_hyphenated_line_breaks

        value = _handle_hyphenated_line_breaks(value)
    values = list(dict.fromkeys(bibliographic_text_values(value)))
    return normalize_wrapped_hyphens(values[0]).strip(' ,;.') if len(values) == 1 else None


def _values(record, keys):
    return list(dict.fromkeys(text for key in keys for text in bibliographic_text_values(record.get(key))))


def _editor_names(value):
    if not isinstance(value, (list, tuple)):
        value = [value]
    return list(dict.fromkeys(name for item in value if (name := contributor_name(item))))


def _source_host(record):
    """Read an explicit containing-book segment from the preserved source."""
    raw = (record.get('extraction_provenance') or {}).get('source_text') or record.get('raw_text') or ''
    parts = parse_citation_boundaries(raw)
    if not parts.title or not parts.publication_tail:
        return {}, {}
    offset = parts.publication_tail.start
    tail = raw[offset:]
    prefix = _IN_PREFIX.match(tail)
    start = prefix.end() if prefix else len(tail) - len(tail.lstrip(' ,;.\n\t'))
    if not prefix and not _BOOK_START.match(tail[start:]):
        return {}, {}
    end_match = _HOST_END.search(tail, start)
    end = end_match.start() if end_match else len(tail)
    # A publisher can follow a full stop when the citation omits an edition.
    publisher_match = next((match for match in re.finditer(
        r'\.\s+([^,.;\n]+(?:\s+[^,.;\n]+)*),\s*([12]\d{3})\b', tail[start:],
    ) if re.search(r'[^\W\d_]', match[1]) and _BOOK_PUBLISHER.search(match[1])), None)
    publisher = None
    if publisher_match:
        end = min(end, start + publisher_match.start())
        publisher = publisher_match[1].strip()
    title = _text(tail[start:end])
    if not title or len(title) < 6:
        return {}, {}
    if _CONFERENCE_HOST.search(title) and resolve_publication_type(record).publication_type != 'book-chapter':
        return {}, {}
    from refchecker.utils.publication_fields import parse_publication_tail

    deposited, _ = parse_publication_tail(tail)
    kind = resolve_publication_type(record).publication_type
    explicit_book = (kind == 'book-chapter' or bool(record.get('host_book') or record.get('chapter')))
    # Journal issue coordinates provide strong container evidence even when
    # its title contains a word such as "Manual".
    journal_coordinates = bool(deposited.get('volume') and deposited.get('issue'))
    book_evidence = (explicit_book
                     or bool(_BOOK_HEADING.search(title)) and not journal_coordinates or bool(publisher)
                     or bool(deposited.get('edition') or deposited.get('isbn')))
    if not book_evidence:
        return {}, {}
    host = {field: deposited[field] for field in ('edition', 'volume', 'publisher', 'series', 'isbn', 'year') if deposited.get(field)}
    host['title'] = title
    editor_match = _EDITOR_BYLINE.search(tail, start)
    if editor_match:
        editor_end = start + publisher_match.start() if publisher_match else len(tail)
        following = _HOST_END.search(tail, editor_match.end())
        if following:
            editor_end = min(editor_end, following.start())
        editor_text = tail[editor_match.end():editor_end].strip(' ,;.')
        if editor_text:
            from refchecker.utils.text_utils import parse_authors_with_initials
            host['editors'] = parse_authors_with_initials(editor_text)
    if publisher:
        host.setdefault('publisher', publisher)
    return host, {'host_book.title': {'start': offset + start, 'end': offset + end,
                                      'text': raw[offset + start:offset + end]}}


def normalize_citation_components(record, *, chapter_context=False):
    """Represent chapter identity and host metadata without mixing bylines.

    Canonical citation fields define the chapter identity. A nested chapter
    supplies fields omitted at the root, and explicit host metadata defines
    the containing book. Printed host segments require positive book evidence.
    """
    record = record if isinstance(record, dict) else {}
    resolution = resolve_publication_type(record)
    kind = resolution.publication_type
    weak_book_inference = kind == 'whole-book' and resolution.source in {'citation.publisher', 'citation.isbn'}
    explicit_host = record.get('host_book') if isinstance(record.get('host_book'), dict) else {}
    explicit_chapter = record.get('chapter') if isinstance(record.get('chapter'), dict) else {}
    source_host, spans = _source_host(record)
    container = next((_text(record.get(key)) for key in _HOST_ALIASES['title'] if _text(record.get(key))), None)
    doi = normalize_doi(_text(record.get('doi') or record.get('DOI')) or '')
    identified_chapter = kind == 'book-chapter' or bool(explicit_host or explicit_chapter or source_host) or (
        (kind == 'unknown' or weak_book_inference) and bool(container) and bool(_CHAPTER_DOI.search(doi))
    ) or (chapter_context and (kind == 'unknown' or weak_book_inference))
    if (kind in {'whole-book', 'book-review', 'journal-article', 'conference-paper', 'preprint', 'thesis'} and not weak_book_inference
            and not (explicit_host or explicit_chapter)):
        identified_chapter = False
    if identified_chapter and not container:
        container = _text(record.get('venue')) or _text(record.get('journal'))
        if container:
            container = _IN_PREFIX.sub('', container)
            container = _HOST_END.split(container, maxsplit=1)[0].strip(' ,;.')
        from refchecker.utils.venue_abbreviations import container_title_candidate
        container = container_title_candidate(container) or None
    chapter = deepcopy(explicit_chapter) if identified_chapter else {}
    chapter.update({field: deepcopy(record[field]) for field in (
        'title', 'authors', 'author', 'pages', 'page', 'pagination', 'doi', 'DOI', 'year',
        'publication_year', 'externalIds', 'published', 'published-print', 'published-online',
        'biblio', 'first_page', 'last_page',
    ) if record.get(field)} if identified_chapter else {})
    if identified_chapter and isinstance(record.get('journal'), dict):
        chapter['journal'] = deepcopy(record['journal'])
    if identified_chapter:
        for field, aliases in (
            ('title', ('title',)), ('authors', ('authors', 'author')),
            ('pages', ('pages', 'page', 'pagination')), ('doi', ('doi', 'DOI')),
            ('year', ('year', 'publication_year')),
        ):
            value = next((record[key] for key in aliases if record.get(key)), None)
            if value is not None:
                chapter[field] = deepcopy(value)
    if chapter.get('title'):
        chapter['title'] = _text(chapter['title'])
    if identified_chapter:
        chapter.setdefault('type', 'book-chapter')
        if source_host:
            raw = (record.get('extraction_provenance') or {}).get('source_text') or record.get('raw_text') or ''
            parts = parse_citation_boundaries(raw)
            from refchecker.utils.publication_fields import parse_publication_tail

            fields, _ = parse_publication_tail(parts.publication_tail.text)
            for field in ('pages', 'year'):
                if fields.get(field) and not chapter.get(field):
                    chapter[field] = fields[field]
    host = {}
    if identified_chapter:
        for field, keys in _HOST_ALIASES.items():
            values = (list(dict.fromkeys(name for key in keys for name in _editor_names(record.get(key))))
                      if field == 'editors' else _values(record, keys))
            if values:
                host[field] = values[0] if len(values) == 1 else values
        if container:
            host['title'] = container
        # Registry dates on a chapter describe that chapter. Only explicitly
        # book-scoped dates can establish a containing-book publication year.
        if record.get('book_publication_dates'):
            host['book_publication_dates'] = deepcopy(record['book_publication_dates'])
        host.update(source_host)
        host.update(deepcopy(explicit_host))
        if host.get('editors'):
            host['editors'] = _editor_names(host['editors'])
        host['type'] = 'book'
    return {
        'is_chapter': identified_chapter, 'chapter': chapter, 'host_book': host,
        'source_spans': spans, 'host_metadata_explicit': bool(explicit_host),
        'source_host_book': source_host,
        'host_publisher_source': 'host_book' if explicit_host.get('publisher') else 'chapter_registry',
    }


def _record_doi(record):
    return extract_cited_doi(record) or normalize_doi((record.get('externalIds') or {}).get('DOI') or '')


def _same_title(left, right):
    """Whether two titles can name one book: a subtitle, volume or edition may be missing on one side."""
    match = titles_match_with_typo_tolerance
    return any(match(a, b) or match(a.split(':')[0], b) or match(a, b.split(':')[0])
               for a in (left, _TITLE_END.split(left)[0]) for b in (right, _TITLE_END.split(right)[0]))


def _numbering(title):
    """Volume, edition, year and meeting number printed in a book title."""
    return {
        'volume': {_volume_key(value) for value in _VOLUME.findall(title)},
        'edition': {edition_key(edition_label(title))} - {''},
        'year': set(re.findall(r'\b(?:19|20)\d{2}\b', title)),
        'meeting': set(re.findall(r'\b(\d+)(?:st|nd|rd|th)\b', title, re.I)),
    }


def containing_book(reference, record):
    """Return the book or proceedings volume whose DOI was cited for one of its parts, else None.

    Titles only decide that the part is looked up on its own: the record with
    the cited DOI is a book, it is titled like the cited container, and the
    citation does not name that book as a whole. Whether the DOI belongs to
    the part that is found is decided by record_in_book.
    """
    if not isinstance(record, dict) or not isinstance(reference, dict):
        return None
    doi = extract_cited_doi(reference)
    if not doi or doi != _record_doi(record):
        return None
    kind = resolve_publication_type({}, record)
    if kind.publication_type != 'whole-book' and str(kind.raw_type).casefold() != 'proceedings':
        return None
    title = _text(reference.get('title')) or ''
    book_title = _text(record.get('title')) or ''
    host = normalize_citation_components(reference)['host_book'].get('title')
    for cited in (host, *(_text(reference.get(key)) for key in ('venue', 'journal', *_HOST_ALIASES['title']))):
        cited = container_title_candidate(_IN_PREFIX.sub('', cited)) if isinstance(cited, str) else ''
        if not title or not cited or not (_same_title(cited, book_title) or venues_identity_match(cited, book_title)):
            continue
        # The title can name the whole volume without its wrapper, or by its subtitle.
        subtitles = [_text(record.get('subtitle')) or '', *(name.partition(':')[2].strip() for name in (cited, book_title))]
        whole_book = (_same_title(title, cited) or venues_identity_match(title, cited)
                      or titles_match_with_typo_tolerance(title, book_title)
                      or any(titles_match_with_typo_tolerance(title, subtitle) for subtitle in subtitles))
        return None if whole_book else {
            'doi': doi, 'title': book_title, 'cited_title': cited, 'isbn': _values(record, _HOST_ALIASES['isbn'])}
    return None


def cited_part(reference, book):
    """The citation of a part without the DOI of the book; the book is kept beside it."""
    part = deepcopy(reference)
    for record in (part, part.get('chapter')):
        for field in ('doi', 'DOI', 'url', 'cited_url') if isinstance(record, dict) else ():
            if extract_cited_doi({field: record.get(field)}) == book['doi']:
                record[field] = None
    return dict(part, _containing_books=[*(part.get('_containing_books') or []), book])


def record_in_book(record, book):
    """Whether identifiers prove that a record is a part of exactly this book.

    The proof is a shared ISBN or a DOI built on the DOI of the book. A record
    of a whole book or an article, another ISBN, and another volume, edition
    or year in the title of the record or the citation rule it out. A matching
    title alone proves nothing.
    """
    kind = resolve_publication_type({}, record)
    if kind.publication_type in {'whole-book', 'book-review'} or str(kind.raw_type).casefold() in {
            'proceedings', 'journal-article'}:
        return False
    isbns, book_isbns = ({isbn_key(value) for value in values} - {''}
                         for values in (_values(record, _HOST_ALIASES['isbn']), book['isbn']))
    if isbns and book_isbns and not isbns & book_isbns:
        return False
    printed = _numbering(book['title'])
    for name in (book['cited_title'], *record_venue_names(record)):
        if _same_title(name, book['title']) and any(
                printed[key] and values and not printed[key] & values for key, values in _numbering(name).items()):
            return False
    doi = _record_doi(record)
    if doi == book['doi']:  # a database can file the part under the DOI of its book
        return kind.publication_type in {'book-chapter', 'conference-paper'}
    return bool(isbns & book_isbns) or (
        doi.startswith(book['doi']) and bool(_PART_DOI_SUFFIX.match(doi[len(book['doi']):])))


def _components(reference, evidence):
    cited = normalize_citation_components(reference)
    actual = normalize_citation_components(evidence)
    context = cited['is_chapter'] or actual['is_chapter']
    return (normalize_citation_components(reference, chapter_context=context),
            normalize_citation_components(evidence, chapter_context=context))


def _reviewed(reference, field):
    review = (reference.get('extraction_provenance') or {}).get('review') or {}
    if 'source' in review or field in review:
        return True
    if field.startswith('host_book.'):
        name = field.split('.', 1)[1]
        return name in review or 'host_book' in review
    return False


def _chapter_supported(cited, actual):
    from refchecker.utils.author_lists import diff_author_lists
    from refchecker.utils.text_utils import titles_align_with_subtitle_tolerance

    left, right = cited['chapter'], actual['chapter']
    left_doi = normalize_doi(left.get('doi') or left.get('DOI') or '')
    right_doi = normalize_doi(right.get('doi') or right.get('DOI') or '')
    if left_doi and right_doi:
        return left_doi == right_doi
    return bool(left.get('title') and right.get('title')
                and titles_align_with_subtitle_tolerance(left['title'], right['title'])
                and diff_author_lists(left, right)['status'] == 'confirmed')


def _host_version_conflicts(cited, actual):
    """Keep edition-dependent pagination unresolved for competing host copies."""
    left, right = cited['host_book'], actual['host_book']
    if book_identifiers_conflict(left, right):
        return True
    if left.get('edition') and right.get('edition') and editions_agree(left['edition'], right['edition']) is False:
        return True
    left_volume, right_volume = book_edition_identity(left)[2], book_edition_identity(right)[2]
    if left_volume and right_volume and left_volume != right_volume:
        return True
    cited_years = set(book_publication_dates({'year': left.get('year')}).values())
    actual_years = set(book_publication_dates(right).values())
    return bool(cited_years and actual_years and not cited_years.intersection(actual_years)
                and min(abs(left_year - right_year) for left_year in cited_years for right_year in actual_years) > 1)


def compare_chapter_fields(reference, evidence):
    """Compare chapter pagination independently of the host's whole-book size."""
    from refchecker.utils.publication_fields import _pages_agree, _publication_values

    cited, actual = _components(reference, evidence)
    if not (cited['is_chapter'] or actual['is_chapter']):
        return {'fields': [], 'findings': []}
    left = _publication_values(cited['chapter']).get('pages')
    right = _publication_values(actual['chapter']).get('pages')
    unsupported = (not cited['is_chapter'] or not actual['is_chapter'] or not _chapter_supported(cited, actual)
                   or evidence.get('web_metadata') or evidence.get('_verification_basis') == 'arxiv_preprint_fallback'
                   or _reviewed(reference, 'pages'))
    if not left:
        status = 'not_cited'
    elif unsupported or not right:
        status = 'unknown'
    else:
        agrees = _pages_agree(left, right)
        status = 'confirmed' if agrees is True else 'different' if agrees is False else 'unknown'
        if status == 'different' and _host_version_conflicts(cited, actual):
            status = 'unknown'
    field = {'field': 'pages', 'component': 'chapter', 'cited': left, 'actual': right, 'status': status}
    findings = []
    if status == 'different':
        findings.append({'warning_type': 'pages', 'warning_details': f'Chapter pages mismatch\ncited: {left}\nactual: {right}',
                         'component': 'chapter', 'metadata_classification': 'publication_field_mismatch',
                         'cited_value': left, 'actual_value': right, 'ref_pages_correct': right,
                         'correction_supported': True})
    elif status == 'unknown':
        findings.append({'warning_type': 'chapter_pages_unverified', 'component': 'chapter',
                         'field': 'pages', 'metadata_classification': 'publication_field_unverified',
                         'correction_supported': False,
                         'warning_details': 'The retrieved source does not independently confirm the cited chapter pages.'})
    return {'fields': [field], 'findings': findings}


def compare_host_book_fields(reference, evidence):
    """Compare host titles, editors and edition fields in their own scope."""
    from refchecker.utils.author_lists import diff_author_lists
    from refchecker.utils.text_utils import titles_align_with_subtitle_tolerance

    from refchecker.utils.venue_abbreviations import container_title_candidate, matches_cited_venue

    def host_titles_match(left, right):
        return titles_align_with_subtitle_tolerance(
            container_title_candidate(left), container_title_candidate(right))

    cited, actual = _components(reference, evidence)
    if not (cited['is_chapter'] or actual['is_chapter']):
        return {'fields': [], 'findings': [], 'assessment': None}
    left, right = cited['host_book'], actual['host_book']
    work_supported = bool(cited['is_chapter'] and actual['is_chapter'] and _chapter_supported(cited, actual))
    deposited_titles = bibliographic_text_values(right.get('title'))
    explicit_host = evidence.get('host_book')
    if not (isinstance(explicit_host, dict) and explicit_host.get('title')):
        deposited_titles = list(dict.fromkeys(deposited_titles + crossref_container_titles(evidence)))
    cited_title = _text(left.get('title')) or ''
    books = reference.get('_containing_books') or ()  # the cited DOI already identified the host
    titles_agree = bool(cited_title and (
        any(record_in_book(evidence, book) for book in books)
        or any(host_titles_match(cited_title, choice) for choice in deposited_titles)
        or (len(deposited_titles) > 1 and matches_cited_venue(cited_title, deposited_titles))
    ))
    host_identity = titles_agree or book_identifiers_agree(left, right)
    edition_status = book_edition_status(left, right) if host_identity else 'unverified'
    manifestation_supported = work_supported and host_identity and edition_status == 'matched'
    copied = bool(evidence.get('web_metadata')) or evidence.get('_verification_basis') == 'arxiv_preprint_fallback'
    fields, findings = [], []
    for name in ('title', 'editors', 'edition', 'volume', 'publisher', 'series', 'isbn', 'year'):
        original, deposited = left.get(name), right.get(name)
        choices = bibliographic_text_values(deposited) if name != 'editors' else []
        supported = work_supported and (name == 'title' or manifestation_supported)
        if name == 'title':
            choices = deposited_titles
        elif name == 'year':
            choices = list(dict.fromkeys(book_publication_dates(right).values()))
        if not original:
            status = 'not_cited'
        elif copied or _reviewed(reference, 'host_book.' + name) or not deposited and not choices or not work_supported:
            status = 'unknown'
        else:
            if name == 'title':
                matches = [titles_agree] if choices else []
            elif name == 'editors':
                diff = diff_author_lists({'authors': _editor_names(original)}, {'authors': _editor_names(deposited)})
                matches = [True] if diff['status'] == 'confirmed' else [False] if diff['status'] == 'different' else [None]
            elif name == 'edition':
                matches = [editions_agree(original, choice) for choice in choices]
            elif name == 'year':
                matches = [str(original) == str(choice) for choice in choices]
            else:
                key = {'publisher': publisher_key, 'series': series_key, 'isbn': isbn_key}.get(name, str)
                matches = [key(original) == key(choice) for choice in choices]
            status = 'confirmed' if True in matches else 'different' if matches and all(value is False for value in matches) else 'unknown'
            if name != 'title' and not host_identity:
                status = 'unknown'
            if name == 'publisher' and status == 'different' and actual['host_publisher_source'] == 'chapter_registry':
                status = 'unknown'
            if name in {'volume', 'publisher', 'series', 'isbn', 'year'} and status == 'different' and not manifestation_supported:
                status = 'unknown'
        actual_value = choices if name == 'title' and len(choices) > 1 else deposited or choices or None
        fields.append({'field': 'host_book.' + name, 'component': 'host_book',
                       'cited': original, 'actual': actual_value, 'status': status})
        if status == 'different':
            can_correct = supported and name != 'editors' and len(choices) == 1
            finding = {'warning_type': 'host_book_' + name, 'component': 'host_book',
                       'warning_details': f'Containing book {name} mismatch\ncited: {original}\nactual: {actual_value}',
                       'cited_value': original, 'actual_value': actual_value,
                       'metadata_classification': 'host_book_field_mismatch', 'correction_supported': can_correct}
            if can_correct:
                finding['ref_host_book_correct'] = {name: choices[0]}
            findings.append(finding)
        elif status == 'unknown':
            findings.append({'warning_type': 'host_book_' + name, 'component': 'host_book',
                             'field': 'host_book.' + name, 'correction_supported': False,
                             'metadata_classification': 'host_book_field_unverified',
                             'warning_details': f'The retrieved source does not independently confirm the containing book {name}.'})
    return {'fields': fields, 'findings': findings,
            'assessment': {'status': edition_status, 'identity_supported': host_identity,
                           'chapter_supported': work_supported, 'dates': book_publication_dates(right)}}
