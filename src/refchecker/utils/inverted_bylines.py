"""Bound unquoted citations whose byline lists inverted names with initials.

Nature, APA, Springer and author-date styles print 'Surname, I., Surname, I.
and Surname, I. Title. Tail'. A full stop after an initial does not end such
a byline; its name grammar does.
"""

import re

from refchecker.utils.book_editions import EDITION_LABEL
from refchecker.utils.citation_boundaries import CitationParts, CitationSpan
from refchecker.utils.text_normalization import normalize_initial_spacing

# The row check rejects shorter titles, so such an entry would be lost.
_SHORTEST_TITLE = 3
_ENTRY_LABEL = re.compile(r'\s*\[\d{1,4}\]\s*')
_LETTER = r'[^\W\d_]'
_WORD = rf"{_LETTER}+(?:[-'’]{_LETTER}+)*"
# Lower-case words that belong to a surname, as in 'van der Waals'.
_PARTICLES = frozenset('af al av da das de del della den der di dos du el la le ten ter van von zu zur'.split())
_HYPHENATED = rf'(?:\s*[-\u2010\u2011]\s*{_LETTER}\.)*'
# After the first group, a compact group before a word ('J. U.S. policy') and an
# initial before a lower-case word ('J. E. coli') already belong to the title.
_DOTTED_INITIALS = (
    rf'{_LETTER}\.(?:[-\u2010\u2011]?{_LETTER}\.)*{_HYPHENATED}'
    rf'(?:\s+(?:{_LETTER}\.{_HYPHENATED}(?!{_LETTER}\.)(?!\s+[a-zß-öø-ÿ]{{4,}}\b)|(?:{_LETTER}\.)+(?=[,;])))*'
)
_BARE_INITIALS = rf'{_LETTER}{{1,3}}(?!\w)'
_NAME = re.compile(
    rf'(?P<family>{_WORD}(?:\s+{_WORD}){{0,3}}),\s*(?P<initials>{_DOTTED_INITIALS}|{_BARE_INITIALS})'
)
# 'Ahrens, J. J. S. Bach and his time': with nothing printed between them, the
# third initial of an author and those of a person in the title look alike.
_SPACED_INITIALS = re.compile(rf',\s*{_LETTER}\.(?:\s+{_LETTER}\.){{2,}}$')
_ONE_INITIAL = re.compile(rf', {_LETTER}\.?$')
_PERSON = re.compile(rf"\s+[^\W\d_a-z]{_LETTER}+(?:[:,.]|['’]s\b|\s+(?:and|as|at|in|on|und)\b)")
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
# A full stop after one of these words never ends a title.
_ABBREVIATED = ''.join(rf'(?<!\b{word})' for word in ('vs', 'cf', 'St', 'Dr', 'Mr', 'Mrs', 'Ms', 'Prof'))
_LAST_DATE = re.compile(rf'(?<![\w.\-/])({_YEAR})\)?\.?\s*$')
_TITLE_START = re.compile(r'\s+(?=[^\W_])')
_SENTENCE_END = re.compile(rf'[!?](?=\s|$)|{_ABBREVIATED}\.(?=\s|$)')
# Nor does one after the initials of a person, as in 'J. S. Bach' or 'The work of J. S. Bach'.
_PERSON_INITIALS = re.compile(rf'(?:\A|\b(?:of|by|von)\s+)(?:{_LETTER}\.\s+){{2,}}')
# 'coli', but no name printed in lower case: 'eLife', 'arXiv', 'npj Science', 'de Gruyter', a link.
_LOWER_CASE_WORD = re.compile(rf'\s+(?!(?:{"|".join(sorted(_PARTICLES))}|npj|doi|www)\b)[a-zß-öø-ÿ]+(?![\w:])')
# These open the publication details themselves; the title ends before them.
_CONTAINER = re.compile(
    rf'\s+(?:In:|In\s+[^\W\d_a-z]|[a-z]*R?[Xx]iv\b|(?i:{EDITION_LABEL})|Eds?\.|(?:Edited|Translated)\s+by\b|Proceedings\s+of\b)'
)
# The first printed date, volume, page, identifier, link or bracket after the
# title. The name of the venue or publisher stands before it. A number after a
# preposition belongs to its sentence: 'Lessons from 2020'.
_NOT_IN_A_PHRASE = ''.join(rf'(?<!\b{word}\s)' for word in ('and', 'from', 'in', 'of', 'since', 'to'))
# '(Not yet).' behind a question belongs to the title.
_REMARK = r'(?<=[!?]\s\()[^()\d]+\)'
_LOCATOR = re.compile(
    rf'(?<=[.!?])\s+[(\[](?!{_REMARK})'
    rf'|(?<!\w)(?:https?://|www\.|doi\b|(?:Available|Retrieved|Accessed|Advance online)\b)'
    rf'|(?<![\w.\-/]){_NOT_IN_A_PHRASE}{_YEAR}[a-z]?(?=\s*(?:[).,;:]|$)|\s+[A-Z][a-z]{{2}}\b)'
    r'|(?<!\w)(?:[Vv]ol(?:ume)?|[Nn]o|pp?|Bd|Nr|S)\.?\s*\d'
    rf'|(?<=\s){_NOT_IN_A_PHRASE}\d+\s*(?:\(\d|[,:;]\s*\w?\d)'
    r'|,\s*(?:[IVX]+,?\s+)?\d+\s*[-–]\s*\d'
)
# One link of an abbreviated name, as in 'IEEE Trans. Pattern Anal. Mach. Intell.' or 'J. Phys. A: Math. Theor.'
_LINK = re.compile(r"\s+(?:npj\s+)?(?:(?:[^\W\d_a-z][\w.'’-]*,?|[A-Z]:|&)\s+)*[^\W\d_a-z](?:[\w.'’-]*[^\Waeouy_\d])?")
# These words open the name, so no link stands before them, except 'Int. Journal'.
_NAME_START = re.compile(r'\s+(?:IEEE|ACM)\s+Trans')
_NAME_START_IN_FULL = re.compile(r'\s+(?:Journal|Proceedings)\b')
# '?', '!', or a full stop after a number, an initial or a two-letter word such as 'No.' or 'AI.'
_DOUBTFUL_END = re.compile(r'(?:[?!]|(?<!\w)(?:\d+|\w{1,2})\.)$')
_TRAILING_YEAR = re.compile(rf'\s*[,(]\s*{_YEAR}\)?$')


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


def _read_byline(raw_text):
    """Return the offset of the byline and what _read_names finds there."""
    label = _ENTRY_LABEL.match(raw_text)
    start = label.end() if label else len(raw_text) - len(raw_text.lstrip())
    return start, _read_names(raw_text, start)


def has_unclear_initials(raw_text):
    """Whether the last initials of the byline may name a person in the title instead."""
    start, byline = _read_byline(raw_text)
    if not byline:
        return False
    names, names_end, _ = byline
    return bool(
        _SPACED_INITIALS.search(raw_text[start:names_end]) and _PERSON.match(raw_text, names_end)
        and all(map(_ONE_INITIAL.search, names[:-1]))
    )


def _names_venue(text):
    """Whether the text can name a venue or publisher: not empty, not 'A survey', '(Not yet)' or 'coli on cells'."""
    return bool(re.search(_LETTER, text)) and not re.match(r'\s+(?:An?\s|\()', text) and not _LOWER_CASE_WORD.match(text)


def _title_end(source, start):
    """Return the offset of the mark that ends the title, or None.

    A title may contain several full stops, so the first one proves nothing.
    The title ends where the venue or publisher begins, and that name stands
    directly before the first locator.
    """
    initials = {
        start + offset for match in _PERSON_INITIALS.finditer(source[start:]) for offset in range(*match.span())
    }
    ends = [
        match.start() for match in _SENTENCE_END.finditer(source, start + _SHORTEST_TITLE)
        if match.start() not in initials
    ]
    if not ends:
        return None
    locator = _LOCATOR.search(source, ends[0] + 1)
    limit = locator.start() if locator else len(source)
    ends = [end for end in ends if end < limit]
    for end in ends:
        if _CONTAINER.match(source, end + 1):
            return end
    following = [source[end + 1:stop] for end, stop in zip(ends, [*ends[1:], limit])]

    def can_name_venue(index):
        # 'Part 1. Notes on boxes. 2022.': after a doubtful end, a whole sentence without
        # the capitals of a name still belongs to the title.
        if index + 1 == len(ends):
            return _names_venue(following[index])
        doubtful = _DOUBTFUL_END.search(source[start:ends[index] + 1])
        asks = source[ends[index + 1]] in '?!'
        return _names_venue(following[index]) and not asks and not (
            doubtful and re.search(r'\s[a-zß-öø-ÿ]{4,}', following[index]))

    venue = next(filter(can_name_venue, reversed(range(len(ends)))), None)
    if venue is None:
        # 'Network flows, 1994.' prints the date in the sentence of the title.
        year = _TRAILING_YEAR.search(source[start:ends[-1]])
        return start + year.start() if year else ends[-1]
    first = venue
    while (
        first and source[ends[first]] == '.' and _LINK.fullmatch(following[first - 1])
        and not _NAME_START.match(following[first])
        and not (_NAME_START_IN_FULL.match(following[first]) and len(following[first - 1].split()) > 1)
    ):
        first -= 1
    return ends[first]


def _is_title(source, byline_end):
    """Whether the number behind the byline is the title, as in 'Orwell, G. 1984. In Penguin Classics, 2003.'

    Publication details follow it without a sentence between them and end with another date.
    """
    position = byline_end.end()
    date = _LAST_DATE.search(source, position)
    locator = _LOCATOR.search(source, position)
    if not (date and locator) or date[1] == byline_end['bare_year']:
        return False
    return not _SENTENCE_END.search(source, position, locator.start())


def parse_inverted_byline_citation(raw_text):
    """Return exact spans for an entry that opens with 'Surname, I.' names.

    Names are 'surname, initials' units joined by ',', ';', 'and', 'und' or
    '&' and optionally closed by 'et al.'; initials may omit their full stops.
    The title follows the byline, or a date or colon after it, and ends where
    the publication details begin. Any other shape stays unresolved for the
    remaining parsers. Text and offsets refer to the supplied string.
    """
    start, byline = _read_byline(raw_text)
    if not byline or has_unclear_initials(raw_text):
        return CitationParts()
    names, names_end, closed = byline
    byline_end = _BYLINE_END.match(raw_text, names_end)
    if byline_end['bare_year'] and _is_title(raw_text, byline_end):
        return CitationParts()
    title_start = _TITLE_START.match(raw_text, byline_end.end())
    title_end = _title_end(raw_text, title_start.end()) if title_start else None
    if title_end is None or not (closed or byline_end.end() > names_end):
        return CitationParts()
    if raw_text[title_end] in '?!':
        # These belong to the title; a full stop only closes it.
        title_end += 1
    title = CitationSpan(title_start.end(), title_end, raw_text[title_start.end():title_end])
    if not any(map(str.isalpha, title.text)):
        return CitationParts()
    year = byline_end['year'] or byline_end['bare_year']
    return CitationParts(
        authors=CitationSpan(start, names_end, raw_text[start:names_end]),
        title=title,
        publication_tail=CitationSpan(title_end, len(raw_text), raw_text[title_end:]),
        author_names=tuple(names),
        year=int(year) if year else None,
    )


def prefer_inverted_byline(raw_text, parts):
    """Return the reading of the name grammar where 'parts' has no title or an overlong byline.

    An organisation word in the title or publisher makes the book grammar read
    'Meyer, K. The 2008 crisis. Cambridge University Press' as a corporate author.
    Quotation marks bound a title more reliably than either grammar.
    """
    if parts.title and (not parts.authors or re.search('["“]', raw_text[parts.authors.end:parts.title.start])):
        return parts
    inverted = parse_inverted_byline_citation(raw_text)
    if inverted.title and (not parts.title or parts.authors.end > inverted.authors.end):
        return inverted
    return parts
