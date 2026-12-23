"""Extract publication details from the part of a printed citation after its title."""

import re
from typing import NamedTuple

from refchecker.utils.text_normalization import (
    compose_spacing_accents, normalize_wrapped_hyphens, repair_pdf_reference_glue,
)
from refchecker.utils.book_editions import (
    bibliographic_text_values, book_edition_status, book_identifiers_agree, book_publication_dates,
    book_volume, edition_evidence_key, edition_label, editions_agree,
    isbn_digits, isbn_key, is_book_citation, publisher_key, series_key,
)


PUBLICATION_FIELDS = ('volume', 'issue', 'pages', 'article_number', 'publisher', 'series', 'edition')
STRUCTURED_CITATION_BASIS = 'structured_citation'

_NUMBER = r'[A-Za-z]?\d+[A-Za-z]?'
_RANGE = rf'{_NUMBER}(?:\s*[-\u2010-\u2014]+\s*{_NUMBER})?'
_MONTH = (
    r'Jan(?:uary|uar)?|Feb(?:ruary|ruar)?|Mar(?:ch)?|März|Mär|Mrz|'
    r'Apr(?:il)?|May|Mai|Jun(?:e|i)?|Jul(?:y|i)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|'
    r'Oct(?:ober)?|Okt(?:ober)?|Nov(?:ember)?|Dec(?:ember)?|Dez(?:ember)?'
)
_DAY = r'(?:0?[1-9]|[12]\d|3[01])'
_MONTH_DATE = rf'(?:{_DAY}\.?\s+)?(?:{_MONTH})\.?\s+(?:{_DAY},?\s+)?'
_YEAR_NUMBER = r'[12]\d{3}'
_YEAR_END = r'(?=\s*[,.;]|\s*$)'
_END = (
    r'(?=\s*(?:[,;.]\s|[,;.]?$|\([12]\d{3}\)|\b(?:vol\.|no\.|pp?\.|art\.|Bd\.|Nr\.|S\.))'
    rf'|\s+(?i:{_MONTH_DATE}){_YEAR_NUMBER}{_YEAR_END})'
)
_TEXT_FIELD = r'[^,;]+?(?=\s*(?:[,;]|\.?$))'
_LABELS = (
    ('volume', r'vol(?:ume)?\.|volume\b|bd\.|band\b', _RANGE + _END),
    ('issue', r'no\.|nos\.|number\b|issue\b|nr\.|heft\b', _RANGE + _END),
    ('pages', r'pp?\.|pages?\b|s\.|seiten?\b', _RANGE + _END),
    ('article_number', r'(?:art\.|article\b)(?:\s*(?:no\.|number))?|artikel(?:\s*(?:-\s*nr\.|nummer))?', _NUMBER + _END),
    ('publisher', r'publisher\s*:|verlag\s*:', _TEXT_FIELD),
    ('series', r'(?:report\s+)?series\s*:|schriftenreihe\s*:|reihe\s*:', _TEXT_FIELD),
)
_LABELED_FIELD = re.compile(
    r'(?<!\w)(?:' + '|'.join(
        rf'(?:{label})\s*(?::\s*)?(?P<{field}>{value})'
        for field, label, value in _LABELS
    ) + ')', re.IGNORECASE,
)
_COMPACT_LOCATOR = re.compile(
    rf'[,.;\s]\s*(?P<volume>\d+)\s*(?:\(\s*(?P<issue>{_RANGE})\s*\))?'
    rf'\s*:\s*(?P<pages>{_RANGE}){_END}'
)
_YEAR = re.compile(
    rf'\(({_YEAR_NUMBER})\)|(?:(?<!\w){_MONTH_DATE}|(?:^|[,.;])\s*)({_YEAR_NUMBER}){_YEAR_END}',
    re.IGNORECASE,
)
_DOCUMENT_NUMBER = re.compile(
    r'\b(?:Tech\.?\s+Rep\.|(?:Report|Patent)(?:\s+(?:No\.|Number))?)\s*[12]\d{3}\b',
    re.IGNORECASE,
)
_VENUE_LOCATION = re.compile(r",\s*[^,;:\d]+,\s*[A-Z]{2}$")
_TRAILING_LINK = re.compile(
    r'https?://|\b(?:DOI|arXiv|URL|ISBN|ISSN)\s*:|\bDOI\s+(?=10\.)|\[\s*(?:Online|\d+)\s*\]',
    re.IGNORECASE,
)
# "arXiv:2501.01234, 2025." ends the entry with its year after the identifier.
_YEAR_AFTER_ARXIV_ID = re.compile(
    r'\barXiv\s*:\s*(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?(?:\s*\[[\w.-]+\])?'
    rf'(?:\s*\(({_YEAR_NUMBER})\)|(?:\s*[,.;]\s*|\s+)(?:(?:{_MONTH})\.?\s+)?({_YEAR_NUMBER}))\s*[.;]?\s*$',
    re.IGNORECASE,
)
_PLACE_AND_PUBLISHER = re.compile(
    r'[^,:;\d]+(?:,\s*[^,:;\d]+)?\s*:\s*([^,;]+),\s*[12]\d{3}[.;]?\s*$'
)


class JournalCitationLocator(NamedTuple):
    venue: str
    volume: str
    issue: str
    first_page: str
    article_number: str


def first_cited_page(value):
    pages = publication_value_key('pages', value)
    if re.fullmatch(_RANGE, pages):
        return pages.split('–', 1)[0].casefold()
    return ''


def journal_citation_locator(reference):
    """Use cited fields that can anchor a journal search independently of the title."""
    review = (reference.get('extraction_provenance') or {}).get('review') or {}
    if review.keys() & {'venue', 'journal', 'volume', 'issue', 'pages', 'article_number'}:
        return None
    if reference.get('bibtex_type') not in (None, '', 'article', 'biblatex'):
        return None
    venue = ' '.join(str(reference.get('venue') or reference.get('journal') or '').split())
    volume = publication_value_key('volume', reference.get('volume')).casefold()
    issue = publication_value_key('issue', reference.get('issue')).casefold()
    page = first_cited_page(reference.get('pages'))
    article = publication_value_key('article_number', reference.get('article_number')).casefold()
    if not venue or not re.fullmatch(_RANGE, volume) or not (article or page):
        return None
    if article and not re.fullmatch(r'[a-z0-9][a-z0-9.-]*', article):
        return None
    return JournalCitationLocator(venue, volume, issue, page, article)


def publication_tail(source, title):
    """Find the tail of an unquoted entry using its already parsed title."""
    words = title.split()
    if not words or title == 'Unknown Title':
        return ''
    pattern = r'(?<!\w)' + r'\s+'.join(map(re.escape, words)) + r'(?=\s*[,.;])'
    matches = list(re.finditer(pattern, source, re.IGNORECASE))
    return source[matches[0].end():] if len(matches) == 1 else ''


def _locator(value):
    return re.sub(r'\s*[-\u2010-\u2014]+\s*', '\u2013', value)


def publication_value_key(field, value):
    """Treat typographic variants of the same printed range as equivalent."""
    value = ' '.join(str(value).split()) if value is not None else ''
    if field == 'edition':
        return edition_evidence_key(value)
    if field == 'publisher':
        return publisher_key(value)
    if field == 'series':
        return series_key(value)
    if field == 'isbn':
        return isbn_key(value) or value
    return _locator(value) if field in {'volume', 'issue', 'pages'} else value


def _publication_values(record):
    """Read deposited journal coordinates across the supported provider shapes."""
    nested = [record]
    nested.extend(record[key] for key in ('journal', 'biblio') if isinstance(record.get(key), dict))
    aliases = {
        'volume': ('volume',), 'issue': ('issue', 'number'),
        'pages': ('pages', 'page', 'pagination'),
        'article_number': ('article_number', 'article-number', 'articleNumber'),
    }
    values = {}
    for field, keys in aliases.items():
        values[field] = next((data[key] for data in nested for key in keys if data.get(key)), None)
    # Some providers deposit "volume issue" in the volume field ("38 14").
    merged = re.fullmatch(r'\s*(\d+)\s+(\d+[A-Za-z]?)\s*', str(values['volume'] or ''))
    if merged:
        values['volume'] = merged[1]
        values['issue'] = values['issue'] or merged[2]
    if not values['pages']:
        for data in nested:
            first, last = data.get('first_page'), data.get('last_page')
            if first:
                values['pages'] = f'{first}–{last}' if last and str(last) != str(first) else str(first)
                break
    return values


def _page_parts(value):
    key = publication_value_key('pages', value).casefold().strip()
    match = re.fullmatch(r'([a-z]*)(\d+)([a-z]*)(?:–([a-z]*)(\d+)([a-z]*))?', key)
    if not match:
        roman = re.fullmatch(r'([ivxlcdm]+)(?:–([ivxlcdm]+))?', key)
        return roman.groups() if roman else None
    prefix, first, suffix, last_prefix, last, last_suffix = match.groups()
    start = prefix + first + suffix
    if last is None:
        return start, None
    if len(last) < len(first) and (not last_prefix or last_prefix == prefix):
        expanded = int(first[:-len(last)] + last)
        if expanded < int(first):
            expanded += 10 ** len(last)
        last = str(expanded)
    return start, (last_prefix or prefix) + last + (last_suffix or suffix)


def _volumes_agree(cited, actual):
    """Equal volumes, or a combined volume ("308–309") cited against one of its parts."""
    left = publication_value_key('volume', cited).casefold()
    right = publication_value_key('volume', actual).casefold()
    if left == right:
        return True
    for combined, single in ((left, right), (right, left)):
        parts = re.fullmatch(r'(\d+)\s*[–\-/]\s*(\d+)', combined)
        if parts and single in parts.groups() and 0 < int(parts[2]) - int(parts[1]) <= 3:
            return True
    return False


def _pages_agree(cited, actual):
    left, right = _page_parts(cited), _page_parts(actual)
    if left is None or right is None:
        return True if publication_value_key('pages', cited).casefold() == publication_value_key('pages', actual).casefold() else None
    if left[0] != right[0]:
        return False
    if left[1] is None:
        return True
    return left[1] == right[1] if right[1] is not None else None


def compare_publication_fields(reference, evidence):
    """Assess cited publication fields against independently retrieved metadata.

    Full ranges use both endpoints; a cited first page can match a full range.
    Missing or contested metadata remains unknown. Electronic article locators
    can be deposited in Crossref's single-page field.
    """
    evidence = evidence or {}
    from refchecker.utils.chapter_components import (
        compare_chapter_fields, compare_host_book_fields, normalize_citation_components,
    )

    if (normalize_citation_components(reference)['is_chapter']
            or normalize_citation_components(evidence)['is_chapter']):
        chapter = compare_chapter_fields(reference, evidence)
        host = compare_host_book_fields(reference, evidence)
        return {'fields': chapter['fields'] + host['fields'],
                'findings': chapter['findings'] + host['findings'],
                'host_book_assessment': host['assessment']}
    cited_values, actual_values = _publication_values(reference), _publication_values(evidence)
    review = (reference.get('extraction_provenance') or {}).get('review') or {}
    copied = bool(evidence.get('web_metadata')) or evidence.get('_verification_basis') == 'arxiv_preprint_fallback'
    non_journal = evidence.get('type') in {'book', 'book-chapter', 'monograph', 'dissertation'}
    fields, findings = [], []
    for field in ('volume', 'issue', 'pages', 'article_number'):
        cited, actual = cited_values[field], actual_values[field]
        if field == 'article_number' and not actual:
            page = actual_values['pages']
            if page and re.fullmatch(_NUMBER, str(page)):
                actual = page
        elif field == 'pages' and not actual and actual_values['article_number']:
            if cited and '–' not in publication_value_key('pages', cited):
                actual = actual_values['article_number']
        if cited in (None, '', []):
            status = 'not_cited'
        elif copied or non_journal or field in review or actual in (None, '', []):
            status = 'unknown'
        else:
            matches = _pages_agree(cited, actual) if field == 'pages' else _volumes_agree(cited, actual) if field == 'volume' else (
                publication_value_key(field, cited).casefold() == publication_value_key(field, actual).casefold()
            )
            status = 'unknown' if matches is None else 'confirmed' if matches else 'different'
        fields.append({'field': field, 'cited': cited, 'actual': actual, 'status': status})
        if status == 'different':
            label = field.replace('_', ' ')
            findings.append({
                'warning_type': field,
                'warning_details': f'{label.capitalize()} mismatch\ncited: {cited}\nactual: {actual}',
                'cited_value': cited, 'actual_value': actual, f'ref_{field}_correct': actual,
                'metadata_classification': 'publication_field_mismatch',
            })
        elif status == 'unknown':
            findings.append({
                'error_type': 'unverified',
                'error_details': f'The retrieved source does not independently confirm the cited {field.replace("_", " ")}.',
            })
    from refchecker.utils.venue_utils import resolve_publication_type

    actual_kind = resolve_publication_type({}, evidence).publication_type
    book_context = actual_kind == 'whole-book' or (
        actual_kind == 'unknown' and is_book_citation(reference)
    ) or bool(evidence.get('_book_edition_assessment'))
    edition_status = book_edition_status(reference, evidence) if book_context else None
    exact_identifier = book_identifiers_agree(reference, evidence)
    edition_supported = bool(reference.get('edition') or reference.get('edition-number')) and editions_agree(
        reference.get('edition') or reference.get('edition-number'),
        evidence.get('edition') or evidence.get('edition-number'),
    ) is True
    year_supported = bool(set(book_publication_dates({'year': reference.get('year')}).values())
                          & set(book_publication_dates(evidence).values()))
    manifestation_supported = not book_context or (
        edition_status == 'matched' and (exact_identifier or edition_supported or year_supported)
    )
    aliases = {
        'edition': ('edition', 'edition-number', 'edition_number', 'edition_name'),
        'publisher': ('publisher', 'publisher_values', 'publishers'),
        'series': ('series', 'series_values', 'series_title', 'series-title'),
    }
    unavailable = {'unknown', 'unknown publisher', 'unknown series', 'n/a', 'none',
                   'not available', 's.n.', '[s.n.]', 'verlag nicht ermittelbar'}
    for field, keys in aliases.items():
        cited_values = [text for key in keys for text in bibliographic_text_values(reference.get(key))]
        cited = cited_values[0] if cited_values else None
        choices = list(dict.fromkeys(text for key in keys for text in bibliographic_text_values(evidence.get(key))
                                    if text.casefold().strip() not in unavailable))
        key_fn = {'edition': edition_evidence_key, 'publisher': publisher_key, 'series': series_key}[field]
        unique = {}
        for value in choices:
            if key := key_fn(value):
                unique.setdefault(key, value)
        choices = list(unique.values())
        actual = choices[0] if len(choices) == 1 else choices or None
        supported = manifestation_supported or field == 'edition' and exact_identifier
        if cited is None:
            status = 'not_cited'
        elif copied or evidence.get('_book_work_level') or field in review or not choices or not supported:
            status = 'unknown'
        else:
            matches = [editions_agree(cited, value) if field == 'edition' else key_fn(cited) == key_fn(value)
                       for value in choices]
            if True in matches:
                status, actual = 'confirmed', choices[matches.index(True)]
            else:
                status = 'different' if all(match is False for match in matches) else 'unknown'
        fields.append({'field': field, 'cited': cited, 'actual': actual, 'status': status})
        if status == 'different':
            display = ' / '.join(choices)
            finding = {
                'warning_type': field,
                'warning_details': f'{field.capitalize()} mismatch\ncited: {cited}\nactual: {display}',
                'cited_value': cited, 'actual_value': actual,
                'metadata_classification': 'publication_field_mismatch',
                'correction_supported': len(choices) == 1 and manifestation_supported,
            }
            if len(choices) == 1 and manifestation_supported:
                finding[f'ref_{field}_correct'] = actual
            findings.append(finding)
        elif status == 'unknown':
            findings.append({
                'error_type': 'unverified',
                'error_details': f'The retrieved source does not independently confirm the cited {field}.',
            })
    return {'fields': fields, 'findings': findings}


def parse_publication_tail(tail, *, quoted=False):
    """Return unambiguous fields and competing values from a delimited citation tail."""
    from refchecker.utils.bibliography_dates import plausible_bibliography_year
    from refchecker.utils.web_citations import without_access_note

    tail = without_access_note(tail)
    isbn_label = re.search(r'(?:^|[\s,;])ISBN(?:-1[03])?\s*:?\s*(?=\d)', tail, re.IGNORECASE)
    isbn = isbn_digits(tail[isbn_label.end():]) if isbn_label else ''
    # Read the tail as classify_document_tail does, so a wrapped marker is recognized.
    printed = _document_text(tail)
    tail = ' '.join(_TRAILING_LINK.split(printed, maxsplit=1)[0].split())
    if quoted:
        # A citation comma before the year can sit inside the venue's closing quote.
        tail = re.sub(r',([”"])(?=\s+[12]\d{3}\b)', r'\1,', tail)
    tail = re.sub(r'^\s*[,.;]?\s*(?:In\s*:\s*|In\s+)', '', tail, flags=re.IGNORECASE)
    # "Tech. Rep. No. 31" and "US Patent No. 5" name a document number, not an issue or a year.
    locator_text = tail
    if span := _document_number_span(tail):
        locator_text = tail[:span[0]] + ' ' * (span[1] - span[0]) + tail[span[1]:]
    labeled = list(_LABELED_FIELD.finditer(locator_text))
    compact = list(_COMPACT_LOCATOR.finditer(locator_text))
    values = {}
    for match in labeled + compact:
        for field, value in match.groupdict().items():
            if value is None:
                continue
            value = value.strip(' ,;')
            display = publication_value_key(field, value) if field in {'volume', 'issue', 'pages'} else value
            values.setdefault(field, {}).setdefault(publication_value_key(field, value), display)

    fields = {field: next(iter(items.values())) for field, items in values.items() if len(items) == 1}
    ambiguous = {field: list(items.values()) for field, items in values.items() if len(items) > 1}
    if isbn:
        fields['isbn'] = isbn
    edition = edition_label(tail)
    if edition:
        fields['edition'] = edition
        volume = book_volume(tail)
        if volume and 'volume' not in ambiguous:
            fields.setdefault('volume', volume)
    # Mask locators before date search: a locator can resemble either a day or a year.
    year_text = _DOCUMENT_NUMBER.sub(lambda match: ' ' * len(match[0]), locator_text)
    matches = sorted(labeled + compact, key=lambda match: match.start())
    for match in reversed(matches):
        year_text = year_text[:match.start()] + ' ' * len(match[0]) + year_text[match.end():]
    years = list(_YEAR.finditer(year_text))
    year = years[-1] if years else None
    cited_years = list(dict.fromkeys(int(match[1] or match[2]) for match in years))
    if len(cited_years) > 1:
        ambiguous['year'] = cited_years
    elif cited_years and plausible_bibliography_year(cited_years[0]):
        fields['year'] = cited_years[0]

    if edition and year and tail[:tail.index(edition)].strip(' ,;.(') == '':
        edition_end = tail.index(edition) + len(edition)
        publication = tail[edition_end:year.end()].strip(' ,;.')
        publisher = _PLACE_AND_PUBLISHER.fullmatch(publication)
        if publisher:
            fields.setdefault('publisher', publisher[1].strip())
        else:
            name = tail[edition_end:year.start()].strip(' ,;.')
            if re.fullmatch(r'[^,:;()\d]+', name) and not book_volume(name):
                fields.setdefault('publisher', name)
    elif matches:
        end = min(matches[0].start(), year.start() if year else len(tail))
        venue = tail[:end].strip(' ,;')
        if venue.startswith('.'):
            venue = venue[1:].lstrip()
        if quoted and 'year' in fields and end == year.start():
            venue = _VENUE_LOCATION.sub('', venue).rstrip()
        if venue and venue[0] not in ':(' and any(char.isalpha() for char in venue):
            if not {'publisher', 'series'}.intersection(values) or matches[0].lastgroup in PUBLICATION_FIELDS[:4]:
                fields['venue'] = venue
    elif tail.startswith('.'):
        publisher = _PLACE_AND_PUBLISHER.fullmatch(tail.strip(' .'))
        if publisher:
            fields['publisher'] = publisher[1].strip()

    if (quoted and 'year' in fields and not fields.keys() & {'venue', 'publisher'}
            and tail[year.end():].strip() in {'', '.', ';'}):
        # A quoted work can cite a container without volume or page locators.
        venue = tail[:year.start()].strip(' ,;').removeprefix('.').lstrip()
        venue = _VENUE_LOCATION.sub('', venue).rstrip()
        if re.fullmatch(r'[^,;:]+', venue) and any(char.isalpha() for char in venue):
            fields['venue'] = venue
    if not years and (after_link := _YEAR_AFTER_ARXIV_ID.search(printed)):
        # The text after a trailing link is not parsed; without another year, this one dates the entry.
        if plausible_bibliography_year(int(after_link[1] or after_link[2])):
            fields['year'] = int(after_link[1] or after_link[2])
    return fields, ambiguous


GENERIC_REFERENCE_TYPES = frozenset({'', 'other', 'unknown', 'misc', 'non-arxiv'})
DOCUMENT_KIND_TYPES = {
    'thesis': frozenset({'thesis', 'phdthesis', 'mastersthesis', 'dissertation'}),
    'report': frozenset({'report', 'techreport'}),
    'patent': frozenset({'patent'}),
    'arxiv': frozenset({'arxiv', 'preprint'}),
}
# The degrees a specific thesis type admits, the implied one first. BibTeX
# knows two thesis entries, so "mastersthesis" also holds a diploma or bachelor thesis.
SPECIFIC_THESIS_TYPES = {'phdthesis': ('phd',), 'mastersthesis': ('master', 'diploma', 'bachelor')}
_KIND_END = r'(?=\s*(?:[,.;(]|$))'
_THESIS_MARKER = re.compile(
    r'^[\s,.;]*(?:'
    r"(?P<phd>(?:Ph\.?\s*D\.?|Doctoral|Doktor)\s*(?:dissertation|thesis)|Dissertation|Doktorarbeit)|"
    r"(?P<master>Master(?:['’]?s)?\s+(?:thesis|dissertation)|Masterarbeit|Magisterarbeit)|"
    r'(?P<diploma>Diplom(?:a)?\s+thesis|Diplomarbeit)|'
    r"(?P<bachelor>Bachelor(?:['’]?s)?\s+thesis|Bachelorarbeit)"
    r')' + _KIND_END,
    re.IGNORECASE,
)
_REPORT_MARKER = re.compile(
    r'^[\s,.;]*(?:(?P<org>[^,;\d]+?)\s*,\s*)?'
    r'(?P<marker>Tech(?:nical)?\.?\s*Rep(?:ort)?\.?|Technischer\s+Bericht|Forschungsbericht)'
    r'(?:\s+(?:No\.|Nr\.|Number)?\s*(?P<number>(?=[\w./-]*\d)[A-Za-z0-9](?:[\w/-]|\.(?=\w))*))?\.?' + _KIND_END,
    re.IGNORECASE,
)
# Words that name a container (journal, proceedings): such a segment is
# neither the issuing body of a thesis or report nor a place.
_CONTAINER = re.compile(
    r'\b(?:Proc(?:eedings)?|Journal|Conference|Symposium|Transactions|Workshop|Letters|Review|'
    r'Bulletin|Annals|Magazine|Zeitschrift)\b', re.IGNORECASE,
)
_PATENT_MARKER = re.compile(
    r'(?<![\w.])(?P<country>U\.?\s?S\.?|EP|DE|WO)\s+Patent(?:\s+(?:No\.|Nr\.|Number))?\s*'
    r'(?P<number>\d+(?:(?:[,./]|[^\S\r\n](?=\d))\d+)*(?:[^\S\r\n]?(?-i:[A-Z]\d?))?)(?![\w/])',
    re.IGNORECASE,
)
_PREPRINT_MARKER = re.compile(
    r'^[\s,.;]*arXiv\s+preprint(?:\s+arXiv\s*:\s*[\w./-]+?)?' + _KIND_END, re.IGNORECASE,
)
_DATE_RESIDUE = re.compile(rf'(?i:\b(?:{_MONTH})\b)|\d|[\s,.;()]')


class DocumentKind(NamedTuple):
    """A work type printed in a citation tail with the details it names."""
    kind: str
    fields: dict
    type_only: bool


_MARKER_WORD = re.compile(
    r'thesis|dissertation|doctoral|master|bachelor|diploma|\w*arbeit|technical|report|bericht|patent|preprint',
    re.IGNORECASE,
)


def _document_text(tail):
    """Read a tail as the parser reads a venue: glued words, umlauts and wraps repaired.

    A wrapped type marker ("Pat-\\nent") is joined; other wraps follow the
    parser's syllable heuristic, so a compound name keeps its hyphen.
    """
    from refchecker.utils.biblatex_parser import _is_syllable_break

    def join(left, right):
        return bool(_MARKER_WORD.fullmatch(left + right)) or _is_syllable_break(left, right)

    text = normalize_wrapped_hyphens(repair_pdf_reference_glue(tail or ''), join=join)
    return compose_spacing_accents(text)


def _segments(text):
    return [segment.strip(' .') for segment in re.split(r'[,;]', text) if segment.strip(' .')]


def _is_date(segment):
    return not _DATE_RESIDUE.sub('', segment)


def names_container(text):
    """Whether a printed text names a journal, proceedings or similar container."""
    return bool(_CONTAINER.search(text or ''))


_INSTITUTION = re.compile(
    r'(?<!\w)(?:Univ\.|Universit\w*|Hochschule|Institut\w*|College|School|Acad[eé]m\w*|Akademie|'
    r'Polytechni\w*|Labs?|Laborator\w*|Bureau|Agency|Agentur|Office|Amt)(?!\w)',
    re.IGNORECASE,
)
# A press or publishing house may carry a university's name; it does not issue a thesis.
_PUBLISHER_MARKER = re.compile(r'(?<!\w)(?:Press(?:es)?|Publish\w*|Publications?|\w*verlag\w*)(?!\w)', re.IGNORECASE)


def _names_institution(segment):
    """Whether a segment names a university, institute or agency (not a container or publisher)."""
    return bool(_INSTITUTION.search(segment)) and not names_container(segment) and not _PUBLISHER_MARKER.search(segment)


def _institution(segments):
    """Read the issuing body from the segments after a type marker.

    Only a segment with an institution word is the issuing body; any other
    segment may be a container or publisher and is left alone.
    """
    if segments and _names_institution(segments[0]):
        return segments[0], segments[1:]
    return '', segments


def _only_places_and_dates(segments, places=1):
    names = [segment for segment in segments if not _is_date(segment)]
    return len(names) <= places and not any(map(names_container, names)) and all(
        re.fullmatch(r"[^\W\d_][^\W\d_ .'’-]*(?:[ .'’-]+[^\W\d_]+)*", name) for name in names)


def thesis_institution(tail):
    """Read the issuing body of a thesis whose type is printed in its title only.

    The tail must name exactly one university or institute and otherwise only
    a place and dates ("Univ. of Nordstadt, Nordstadt, 2003"); anything else
    may be a container or publisher, so nothing is returned.
    """
    text = ' '.join(_TRAILING_LINK.split(_document_text(tail), maxsplit=1)[0].split())
    segments = _segments(text)
    bodies = [segment for segment in segments if _names_institution(segment)]
    if len(bodies) != 1 or not _only_places_and_dates([segment for segment in segments if segment != bodies[0]]):
        return ''
    return bodies[0]


def _document_marker(text):
    """The leading document type marker of a normalized tail as (kind, match), or (None, None)."""
    if match := _THESIS_MARKER.match(text):
        return 'thesis', match
    if (match := _REPORT_MARKER.match(text)) and not names_container(match['org']):
        return 'report', match
    match = _PATENT_MARKER.search(text)
    if match and _is_date(text[:match.start()]):
        return 'patent', match
    if match := _PREPRINT_MARKER.match(text):
        return 'arxiv', match
    return None, None


def _document_number_span(text):
    """The span of a recognized report or patent marker with its number, or None."""
    kind, match = _document_marker(text)
    if kind == 'report' and match['number']:
        return match.start('marker'), match.end('number')
    if kind == 'patent':
        return match.span()
    return None


def classify_document_tail(tail):
    """Recognize a thesis, report, patent or arXiv preprint marker in a citation tail.

    The marker must lead the tail (a report may follow its issuing body; a
    patent may follow its date), so a title or a container that merely
    contains such a word is not a document type. The type_only flag tells
    whether the text consists only of the marker and its details, i.e.
    carries no other container that could be the venue.
    """
    text = ' '.join(_TRAILING_LINK.split(_document_text(tail), maxsplit=1)[0].split())
    kind, match = _document_marker(text)
    if kind == 'thesis':
        institution, rest = _institution(_segments(text[match.end():]))
        fields = {'thesis_type': match.lastgroup}
        if institution:
            fields['institution'] = institution
        # Without an issuing body, an unclear segment may be a container, not a place.
        return DocumentKind('thesis', fields, _only_places_and_dates(rest, places=int(bool(institution))))
    if kind == 'report':
        rest = _segments(text[match.end():])
        leading = (match['org'] or '').strip()
        # Text before the marker may be a publisher or a place; only an institution word names the issuing body.
        institution = leading if _names_institution(leading) else ''
        if not leading:
            institution, rest = _institution(rest)
        fields = {'institution': institution} if institution else {}
        if match['number']:
            fields['report_number'] = match['number']
        type_only = bool(institution or not leading) and _only_places_and_dates(rest, places=int(bool(institution)))
        return DocumentKind('report', fields, type_only)
    if kind == 'patent':
        country = re.sub(r'[.\s]', '', match['country']).upper()
        rest = _segments(text[match.end():])
        return DocumentKind('patent', {'patent_number': country + ' ' + match['number']},
                            _only_places_and_dates(rest, places=0))
    if kind == 'arxiv':
        return DocumentKind('arxiv', {}, _only_places_and_dates(_segments(text[match.end():]), places=0))
    return None
