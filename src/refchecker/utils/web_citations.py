"""Read author, title and year of a cited web page that are printed clearly before its URL."""

import re
from typing import List, NamedTuple, Optional

from refchecker.utils.unquoted_books import (
    _BYLINE_SEPARATOR, _ORGANIZATION, _PARTICLES, _personal_name, _plausible_title,
)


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
_DATED_TITLE = re.compile(rf'(?P<text>[^,]+),\s*(?P<date>{_YEAR})|(?P<bracketed>.+)\s\((?P<year>{_YEAR})\)')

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

_GERMAN_ORGANIZATION = re.compile(
    r'\b(?:\w*(?:amt|institut|ministerium|universität|hochschule|gesellschaft|verband|stiftung|behörde|kommission|agentur)'
    r'|verein|gmbh|inc|ltd|llc)\b', re.I)
_ORGANIZATION_OF = {'of', 'for', 'on', 'für', 'der', 'des', 'zur'}
_CONNECTORS = _ORGANIZATION_OF | {'the', 'and', '&', 'in', 'de', 'die', 'und'}
_FULL_NAME = re.compile(r"[^\W\d_][\w'’\-]+(?:\s+(?:[^\W\d_]\.|[^\W\d_][\w'’\-]+)){1,4}")


def _is_organization(text, host):
    """A capitalised name with an organisation word at its end or before "of", or the name of the site."""
    words = text.split()
    if '.' in text or not all(word[0].isupper() or word in _CONNECTORS for word in words):
        return False
    site = host.split('.')[-2:][0].replace('-', '')
    if len(site) > 2 and re.sub(r'\W', '', text).casefold() == site.casefold():
        return True
    for match in (*_ORGANIZATION.finditer(text), *_GERMAN_ORGANIZATION.finditer(text)):
        following = text[match.end():].split()
        # "Example University" and "University of Example", but not "Group Theory".
        if following[0] in _ORGANIZATION_OF if following else match.start():
            return True
    return False


def _is_full_name(text):
    return bool(_FULL_NAME.fullmatch(text)) and all(
        word[0].isupper() or word.casefold() in _PARTICLES for word in text.split())


def _read_authors(text, host, *, dated):
    """Return the names of a byline, or nothing where it could be something else.

    Full names look like a title ("Climate Change. Key facts."), so they need
    an initial or, as in "Jane Miller. 2024. Title", a date right after them.
    """
    if _is_organization(text, host):
        return [text]
    byline = re.sub(r',?\s+et\s+al\.?$', '', text)
    names = _BYLINE_SEPARATOR.split(byline)
    if not all(_personal_name(name) or _is_full_name(name) for name in names):
        return []
    if not dated and not re.search(r'\b[^\W\d_]\.', byline):
        return []
    return names + ['et al'] * (byline != text)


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
    dated_author = len(sentences) > 1 and sentences[1] in standalone
    parts = [part for part in sentences if part not in standalone]
    if len(parts) != 2:
        return None
    dates += standalone
    author, title = parts
    if match := _DATED_AUTHOR.fullmatch(author):
        author = match['text'].rstrip(' .,')
        dates.append(match['date'])
    title = re.sub(r'\s*\[online\]$', '', title, flags=re.I)
    if not dates and (match := _DATED_TITLE.fullmatch(title)):
        title = match['text'] or match['bracketed']
        dates.append(match['date'] or match['year'])
    # A year left in the title follows a site or publisher name of unclear extent.
    if len(dates) > 1 or re.search(rf'\.\s|,\s*{_YEAR}$', title) or not _plausible_title(title):
        return None
    authors = _read_authors(author, url['host'], dated=dated_author)
    if not authors:
        return None
    year = re.search(_YEAR, dates[0]) if dates else None
    return WebCitation(authors, title, int(year[0]) if year else None)
