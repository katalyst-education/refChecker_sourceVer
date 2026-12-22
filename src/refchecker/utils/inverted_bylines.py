"""Bound unquoted citations whose byline lists inverted names with initials.

Nature, APA, Springer and author-date styles print 'Surname, I., Surname, I.
and Surname, I. Title. Tail'. A full stop after an initial does not end such
a byline; its name grammar does.
"""

import re

from refchecker.utils.citation_boundaries import CitationParts, CitationSpan
from refchecker.utils.text_normalization import normalize_initial_spacing

_ENTRY_LABEL = re.compile(r'\s*\[\d{1,4}\]\s*')
_LETTER = r'[^\W\d_]'
_WORD = rf"{_LETTER}+(?:[-'’]{_LETTER}+)*"
# Lower-case words that belong to a surname, as in 'van der Waals'.
_PARTICLES = frozenset('af al av da das de del della den der di dos du el la le ten ter van von zu zur'.split())
_DOTTED_INITIALS = rf'{_LETTER}\.(?:\s*[-\u2010\u2011]?\s*{_LETTER}\.)*'
_BARE_INITIALS = rf'{_LETTER}{{1,3}}(?!\w)'
_NAME = re.compile(
    rf'(?P<family>{_WORD}(?:\s+{_WORD}){{0,3}}),\s*(?P<initials>{_DOTTED_INITIALS}|{_BARE_INITIALS})'
)
# Only a separator *after* the initials starts another name.
_SEPARATOR = re.compile(r'\s*(?:[,;]\s*(?:(?:and|und)\b|&)?|(?:and|und)\b|&)\s*')
_ET_AL = re.compile(r',?\s+et\s+al\.')
_YEAR = r'(?:1[5-9]|20)\d{2}'
# Between byline and title, styles print nothing (Nature), a colon (Springer)
# or the date (APA, author-date).
_BYLINE_END = re.compile(
    rf'\.?(?:\s*:|\s*\((?:(?P<year>{_YEAR})[a-z]?(?:,[^()]*)?|n\.\s?d\.)\)[.,:]?'
    rf'|\s+(?P<bare_year>{_YEAR})[a-z]?\.(?=\s))?'
)
# A full stop after one of these words continues the title.
_ABBREVIATED = '|'.join(rf'(?<=\b{word})' for word in ('vs', 'cf', 'St', 'Dr', 'Mr', 'Mrs', 'Ms', 'Prof'))
_TITLE = re.compile(
    rf'\s+(?P<title>[^\W_](?:[^.!?]|[.!?](?!\s|$)|(?:{_ABBREVIATED})\.)*?)'
    rf'(?P<stop>(?!(?:{_ABBREVIATED})\.)[.!?])(?=\s|$)'
)


def _is_surname(family):
    words = family.split()
    return any(word[0].isupper() for word in words) and all(
        word in _PARTICLES or (word[0].isupper() and len(word) > 1) for word in words
    )


def _read_names(source, position):
    """Read consecutive 'Surname, I.' names; None unless every unit is one.

    Returns the printed names, the offset behind them and whether their own
    punctuation already ended the byline.
    """
    units = []
    while True:
        name = _NAME.match(source, position)
        if not name or not _is_surname(name['family']) or any(c.islower() for c in name['initials']):
            return None
        units.append((' '.join(name['family'].split()), name['initials']))
        position = name.end()
        if et_al := _ET_AL.match(source, position):
            names = [f'{family}, {normalize_initial_spacing(initials)}' for family, initials in units]
            return [*names, 'et al'], et_al.end(), True
        separator = _SEPARATOR.match(source, position)
        if not separator:
            break
        position = separator.end()
    family, initials = units[-1]
    if len(units) == 1 and len(initials) > 1 and '.' not in initials:
        # 'Example Research, UK.' names a place; a second name would show the undotted style.
        return None
    closed = initials.endswith('.')
    if closed and len(initials) == 2 and len(units) > 1 and not any('.' in other for _, other in units[:-1]):
        # After undotted initials, the last full stop ends the byline, not the initial.
        units[-1] = (family, initials[0])
    return [f'{family}, {normalize_initial_spacing(initials)}' for family, initials in units], position, closed


def parse_inverted_byline_citation(raw_text):
    """Return exact spans for an entry that opens with 'Surname, I.' names.

    Names are 'surname, initials' units joined by ',', ';', 'and', 'und' or
    '&' and optionally closed by 'et al.'; initials may omit their full stops.
    The first sentence after the byline, and after a date or colon that
    follows it, is the title. Any other shape stays unresolved for the
    remaining parsers. Text and offsets refer to the supplied string.
    """
    label = _ENTRY_LABEL.match(raw_text)
    start = label.end() if label else len(raw_text) - len(raw_text.lstrip())
    byline = _read_names(raw_text, start)
    if not byline:
        return CitationParts()
    names, names_end, closed = byline
    byline_end = _BYLINE_END.match(raw_text, names_end)
    title = _TITLE.match(raw_text, byline_end.end())
    if not (closed or byline_end.end() > names_end) or not title or not any(map(str.isalpha, title['title'])):
        return CitationParts()
    # '?' and '!' belong to the title; a full stop only closes it.
    title_end = title.end('title') if title['stop'] == '.' else title.end()
    year = byline_end['year'] or byline_end['bare_year']
    return CitationParts(
        authors=CitationSpan(start, names_end, raw_text[start:names_end]),
        title=CitationSpan(title.start('title'), title_end, raw_text[title.start('title'):title_end]),
        publication_tail=CitationSpan(title_end, len(raw_text), raw_text[title_end:]),
        author_names=tuple(names),
        year=int(year) if year else None,
    )
