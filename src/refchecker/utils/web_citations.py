"""Read author, title and year of a cited web page that are printed clearly before its URL.

Also compare the text of an entry the parser could not read with the record its link names.
"""

import re
import unicodedata
from typing import List, NamedTuple, Optional

from refchecker.utils.contributors import author_names
from refchecker.utils.error_utils import create_year_warning, format_three_line_mismatch, format_title_mismatch
from refchecker.utils.publication_fields import names_container
from refchecker.utils.unquoted_books import _BYLINE_SEPARATOR, _ORGANIZATION, _personal_name, _plausible_title


# The parsers name an entry of which they could read only the URL this way.
URL_REFERENCE = 'URL Reference'


def mark_url_reference(reference):
    """Keep the parser's stand-in as a flag for the checkers; it is no author to show or to compare."""
    if URL_REFERENCE in (reference.get('authors') or []):
        reference['authors'] = []
        reference['url_reference'] = True
        parsed = (reference.get('extraction_provenance') or {}).get('parsed_fields') or {}
        if URL_REFERENCE in (parsed.get('authors') or []):
            parsed['authors'] = []
    return reference


def without_url_stand_in(saved):
    """Read a reference, or a snapshot around one, that an older version saved with "URL Reference" as author."""
    if not isinstance(saved, dict):
        return saved
    return mark_url_reference({
        key: value if key == 'extraction_provenance' else without_url_stand_in(value) for key, value in saved.items()})


def is_unread_citation(reference):
    """Whether the parser read only a link: its stand-in, or a URL with neither title nor author."""
    authors = reference.get('authors') or []
    if URL_REFERENCE in authors or not authors and reference.get('url_reference'):
        return True
    return bool(reference.get('url') or reference.get('cited_url')) and (
        not str(reference.get('title') or '').strip() and authors in ([], ['Unknown Author']))


class WebCitation(NamedTuple):
    authors: List[str]
    title: str
    year: Optional[int]


_LABEL = re.compile(r'\s*\[\d{1,4}\]\s*')
_URL = re.compile(r'https?://(?P<host>[^\s/:?#]+)\S*', re.I)
# A sentence ends after a word, a year or a bracket. Initials ("J. Miller"),
# ordinals ("3. Mai") and versions ("2.0") do not end one.
_SENTENCE_END = re.compile(r'(?:(?<=[^\W\d_]{2})|(?<=\d{4}))\.\s+|(?<=[)\]])[.:]\s+|(?<=[?!])\s+')

_MONTH = r'(?:jan|feb|m[aä]r|apr|ma[iy]|jun|jul|aug|sep|o[ck]t|nov|de[cz])[^\W\d_]*'
_YEAR = r'(?:19|20)\d{2}'
# "2024", "(2024, May 3)", "3. Mai 2024", "n.d."
_DATE = re.compile(
    rf'(?P<open>\()?(?:{_YEAR}[a-z]?(?:,?\s+{_MONTH}\.?(?:\s+\d{{1,2}})?)?|(?:\d{{1,2}}\.?\s+)?{_MONTH}\.?\s+{_YEAR}'
    r'|n\.\s?d\.?|o\.\s?j\.?)(?(open)\))', re.I)
_DATED_AUTHOR = re.compile(rf'(?P<text>.+?)\s*(?P<date>\((?:{_YEAR}\b|n\.|o\.)[^()]*\))')
_DATED_TITLE = re.compile(
    rf'(?P<text>[^,]+),\s*(?:{_MONTH}\s+)?(?P<date>{_YEAR})|(?P<bracketed>.+)\s\((?P<year>{_YEAR})\)', re.I)
_RECORD_URL = re.compile(r'10\.\d{4,}/|\barxiv\.org/', re.I)
# "E. Coli. Key facts." and "J. S. Bach. Life and works." name their subject first.
_SUBJECT_FOLLOWS = re.compile(
    r'(?:In|Facts|Key facts|Life|Leben|Biograph\w+|(?:(?:The|Die)\s)?(?:\w+\s)?(?:History|Geschichte))\b'
    r'|(?:Overview|Introduction|Einführung|Überblick)$', re.I)

_ACCESS_NOTE = (
    r'(?:(?:last|zuletzt|letzter)\s+)?'
    r'\b(?:accessed|retrieved|visited|viewed|abgerufen|aufgerufen|besucht|zugriff|zugegriffen)\b'
    rf'(?:(?:{_MONTH}|am|on|um|at|uhr)(?![^\W\d_])|\d{{1,4}}(?:st|nd|rd|th)?(?!\d)|[\s.,:/\-])*'
)
# Printed between the citation and its URL: "[Online]. Available:", "Abgerufen am 3. Mai 2024 von".
_BEFORE_URL = re.compile(
    rf'\[?online\]?|(?:available|verfügbar|abrufbar)(?:\s+(?:online|at|from|unter))*|url|link'
    rf'|{_ACCESS_NOTE}(?:from|von|unter)?', re.I)
_AFTER_URL = re.compile(rf'[\s.,;>)]*(?:\(?(?P<year>{_YEAR})\)?|[(\[]?{_ACCESS_NOTE}[)\]]?)?[\s.]*', re.I)

_INITIALED_NAME = re.compile(r"[^\W\d_a-z][\w'’\-]+(?:\s+[^\W\d_a-z]\.)+(?:\s+[^\W\d_a-z][\w'’\-]+){1,2}")
_KNOWN_ORGANIZATIONS = frozenset((
    'ACM', 'BMBF', 'BSI', 'CDC', 'DFG', 'EPA', 'FDA', 'IBM', 'IEA', 'IEEE', 'ILO', 'IMF', 'IPCC', 'NASA', 'NIH',
    'NIST', 'NVIDIA', 'OECD', 'RKI', 'SAP', 'UNESCO', 'UNICEF', 'W3C', 'WHO',
    'Destatis', 'Europäische Kommission', 'European Commission', 'Eurostat', 'GitHub', 'Google', 'Microsoft', 'OpenAI',
    'Pew Research Center', 'Statista', 'Wikipedia', 'World Bank',
))
_CONNECTORS = {'of', 'for', 'on', 'für', 'der', 'des', 'zur', 'the', 'and', '&', 'in', 'de', 'die', 'und'}
_SITE_ORGANIZATION = re.compile(
    rf'(?:.*\s)?(?:{_ORGANIZATION.pattern}|labs|institut|universität|hochschule|gesellschaft|verband|stiftung|zentrum)', re.I)
# "Social Organization", "Digital Society" and "Focus Group" are titles just as
# well, so an organisation word alone is not enough.
_NAMED_ORGANIZATION = re.compile(
    # University of Example, Fraunhofer-Institut für Beispiele
    r'(?:[A-ZÄÖÜ][\w\-]*\s+){0,2}(?:(?:University|Institute|Ministry|Department)\s+(?:of|for)\s+(?!the\b)'
    r'|(?:Universität|Hochschule|\S*Institut|\S*[Mm]inisterium|\S*[Aa]mt|Gesellschaft|Verband)\s+für\s+).+'
    # World Health Organization, National Science Foundation
    r'|(?:World|International|European|National|American|Federal)(?:\s(?!and\s)\S+){1,2}\s'
    r'(?:Organi[sz]ation|Agency|Association|Foundation|Administration|Institute)'
    # Umweltbundesamt, Robert Koch-Institut, World Resources Institute
    r'|(?:.+\s)?\w*(?:[Bb]undes|[Ll]andes)\w*(?:amt|agentur|anstalt|ministerium|verband)|.+-Institut|(?:\S+\s+){2,}Institute'
    r'|.+\s(?:GmbH|AG|Inc|Ltd|LLC)'
    # SourceVerifier QA Team
    r'|[A-Z][a-z]+[A-Z]\w*\s(?:\S+\s)+(?:Team|Group)')


def _is_organization(text, title, host):
    """Only on clear evidence: "Digital Society. An introduction." is a title and its subtitle."""
    if re.match(r'(?:An?|Eine?)\s', title):
        return False
    if text in _KNOWN_ORGANIZATIONS:
        return True
    words = text.split()
    if ('.' in text or re.match(r'(?:The|An?|Der|Die|Das|Eine?)\s', text)
            or not all(word[0].isupper() or word in _CONNECTORS for word in words)):
        return False
    if _NAMED_ORGANIZATION.fullmatch(text):
        return True
    # Otherwise the site has to carry the name: "Example Project Team" on example.org.
    *_, site, _ = ['', *host.casefold().replace('-', '').split('.')]
    name = re.sub(r'\W', '', text).casefold()
    initials = ''.join(word[0] for word in words if word[0].isupper()).casefold()
    return bool(_SITE_ORGANIZATION.fullmatch(text)) and (
        name == site or len(words) > 2 and (site == initials or len(site) > 3 and name.startswith(site)))


def _read_persons(text):
    """Return the names of a byline, or nothing where it could be something else."""
    byline = re.sub(r',?\s+et\s+al\.?$', '', text)
    names = _BYLINE_SEPARATOR.split(byline)
    # Full names look like a title ("Clean Air Act. 1970."), so everyone needs an initial.
    if not all(_personal_name(name) or _INITIALED_NAME.fullmatch(name) for name in names):
        return []
    return names + ['et al'] * (byline != text)


def _may_be_a_source(title, url):
    """What a person's entry prints here can be "Nature 521", "Pebbles, J Stones" or "Pebbles (ICML 2018)"."""
    # A record is compared with the title, and "Nature Medicine" is as likely the journal.
    named = _RECORD_URL.search(url) and all(word[0].isupper() or word in _CONNECTORS for word in title.split())
    return (' ' not in title or names_container(title) or bool(named)
            or bool(re.search(rf',\s+[A-Z\d]|\b{_YEAR}\b|\d$', title)))


def without_access_note(raw_text):
    """Drop the day a page was visited, printed next to its URL; it is not a publication date."""
    url = _URL.search(raw_text)
    if not url:
        return raw_text
    before = re.sub(rf'{_ACCESS_NOTE}(?:from|von|unter)?\W*$', '', raw_text[:url.start()], flags=re.I)
    return before + url[0] + re.sub(_ACCESS_NOTE, '', raw_text[url.end():], flags=re.I)


def read_web_citation(raw_text) -> Optional[WebCitation]:
    """Read "Author. Title. Year. URL" and "Author (Year). Title. URL".

    Every other shape, further details and an unclear byline return None.
    """
    text = ' '.join(_LABEL.sub('', raw_text, count=1).split())
    urls = list(_URL.finditer(text))
    if len(urls) != 1 or re.search('["“”„]', text):
        return None
    url = urls[0]
    tail = _AFTER_URL.fullmatch(text[url.end():])
    if not tail:
        return None
    sentences = [part.strip(' ,;:.') for part in _SENTENCE_END.split(text[:url.start()].rstrip(' <('))]
    while sentences and (not sentences[-1] or _BEFORE_URL.fullmatch(sentences[-1])):
        sentences.pop()

    dates = [tail['year']] if tail['year'] else []
    standalone = [part for part in sentences[1:] if _DATE.fullmatch(part)]
    parts = [part for part in sentences if part not in standalone]
    if len(parts) != 2:
        return None
    dates += standalone
    author, title = parts
    if match := _DATED_AUTHOR.fullmatch(author):
        author = match['text'].rstrip(' .,')
        dates.append(match['date'])
    title = re.sub(r'\s*\[online\]$', '', title, flags=re.I)
    dated_title = None if dates else _DATED_TITLE.fullmatch(title)
    if dated_title:
        title = dated_title['text'] or dated_title['bracketed']
        dates.append(dated_title['date'] or dated_title['year'])
    # A year left behind a comma or in brackets follows a site, publisher or conference.
    if len(dates) > 1 or re.search(rf'\.\s|[,(][^,()]*\b{_YEAR}\)?$', title):
        return None
    if not _plausible_title(title) or _SUBJECT_FOLLOWS.match(title):
        return None
    if not dates and _RECORD_URL.search(url[0]) and re.search(rf'\b{_YEAR}\b', f'{title} {url[0]}'):
        return None  # The record would be compared with a year that is no printed date.
    if _is_organization(author, title, url['host']):
        authors = [author]
    else:
        authors = [] if dated_title or _may_be_a_source(title, url[0]) else _read_persons(author)
    year = re.search(_YEAR, dates[0]) if dates else None
    citation = WebCitation(authors, title, int(year[0]) if year else None)
    # Numbered lists drop an entry that fails this check, e.g. "Ministry of Health and Child Care".
    from refchecker.utils.text_utils import validate_parsed_references
    return citation if validate_parsed_references([citation._asdict()], require_all=True)['is_valid'] else None


_PRINTED_IDENTIFIER = re.compile(r'https?://\S+|\b(?:doi|arxiv)\s*[:.]\s*\S+|\b10\.\d{4,9}/\S+', re.I)
# Words around a link and between bibliographic fields; they name no work and no author.
_FILLER = frozenset(
    'online available at from url link doi arxiv preprint see also cf verfügbar abrufbar unter siehe'
    ' et al and und in the of vol no nr pp ed eds'.replace('ü', 'u').split())


def _words(text):
    text = re.sub(r'</?[a-z]+>', '', str(text or ''))  # Crossref keeps <i> and <sub> in titles
    text = unicodedata.normalize('NFKD', text).casefold()
    text = ''.join(char for char in text if not unicodedata.combining(char))
    return re.findall(r'[^\W_]+', text)


def _find_title(title, words):
    """Return the positions of the title in the words; a hyphenated line break does not hide it."""
    wanted = ''.join(_words(title))
    ends = [0]
    for word in words:
        ends.append(ends[-1] + len(word))
    text = ''.join(words)
    start = text.find(wanted) if wanted else -1
    while start >= 0:
        if start in ends and start + len(wanted) in ends:
            return ends.index(start), ends.index(start + len(wanted))
        start = text.find(wanted, start + 1)
    return None


def unread_text(reference):
    """Return what is printed next to the link of an unread entry."""
    text, title = reference.get('raw_text') or '', reference.get('title') or ''
    if text.lstrip().startswith('@') or ''.join(_words(title)) not in ''.join(_words(text)):
        text = title  # BibTeX source, or a title the user added
    return ' '.join(_PRINTED_IDENTIFIER.sub(' ', _LABEL.sub('', without_access_note(text), count=1)).split())


def compare_unread_text(reference, record):
    """Findings where the text of an unread entry does not fit the record found for its identifier.

    The text has no reliable fields. It fits if it contains the title of the
    record, or nothing the record does not name as well ("Miller 2020").
    """
    printed = unread_text(reference)
    words = _words(printed)
    found_title = record.get('title') or ''
    main_title = found_title.split(':')[0]
    place = _find_title(found_title, words) or (
        _find_title(main_title, words) if len(_words(main_title)) >= 3 else None)
    names = author_names(record)
    author_words = {word for name in names for word in _words(name) if len(word) > 1}

    link = f"{reference.get('url')} {reference.get('cited_url')} {reference.get('doi')}"  # may be wrapped in the text
    known = {*_FILLER, *author_words, *_words(found_title), *_words(link), *(
        word for field in ('venue', 'journal', 'container-title', 'publisher') for word in _words(record.get(field)))}

    def unexplained(part):
        return any(len(word) > 1 and not word.isdigit() and word not in known for word in part)

    if not place and unexplained(words):
        return [{'warning_type': 'title', 'warning_details': format_title_mismatch(printed, found_title),
                 'correction_supported': False}]
    findings = []
    before = words[:place[0]] if place else []
    if author_words and unexplained(before) and author_words.isdisjoint(words):
        findings.append({'warning_type': 'author', 'warning_details': format_three_line_mismatch(
            'Author mismatch', printed, ', '.join(names)), 'correction_supported': False})
    outside = before + words[place[1]:] if place else words
    years = [int(word) for word in outside if re.fullmatch(_YEAR, word)]
    found_year = re.fullmatch(_YEAR, str(record.get('year') or ''))
    if years and found_year and all(abs(year - int(found_year[0])) > 1 for year in years):
        findings.append({**create_year_warning(years[-1], int(found_year[0])), 'correction_supported': False})
    return findings
