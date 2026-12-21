"""Shared normalization of common text-layer typography."""

import re
import unicodedata


_LIGATURES = str.maketrans({
    '\ufb00': 'ff', '\ufb01': 'fi', '\ufb02': 'fl', '\ufb03': 'ffi',
    '\ufb04': 'ffl', '\ufb05': 'st', '\ufb06': 'st',
})
_SOFT_HYPHEN_BREAK = re.compile(r'(?<=\w)\u00ad\s*(?=\w)')
_LETTER = r'[^\W\d_]'
_WRAP_LEFT = rf'(?:[\w()\[\]{{}}]*[\d)\]}}]|{_LETTER}+)'
_WRAP_RIGHT = r'[^\W_]+'
_WRAPPED_WORD = re.compile(
    rf'(?<!\w)(?P<left>{_WRAP_LEFT})(?P<hyphen>[-\u2010])[^\S\r\n]*\r?\n[^\S\r\n]*'
    rf'(?=(?P<right>{_WRAP_RIGHT})(?!\w))'
)
_FLATTENED_WRAP = re.compile(
    rf'(?<!\w)(?P<left>{_WRAP_LEFT})(?P<hyphen>[-\u2010])\s*(?=(?P<right>{_WRAP_RIGHT})(?!\w))'
)
_UNBROKEN_WORD = re.compile(rf'{_LETTER}+(?:[-\u2010\u2011]{_LETTER}+)*')
_HYPHEN_FORMS = str.maketrans({'\u2010': '-', '\u2011': '-'})
_INITIAL_PERIOD = re.compile(rf'(?<!\w)({_LETTER})\s*\.')
_INITIAL_HYPHEN = re.compile(rf'(?<!\w)({_LETTER}\.)\s*([-\u2010\u2011])\s*(?=({_LETTER})\.)')
_INITIAL_GAP = re.compile(rf'(?<!\w)({_LETTER}\.)\s*(?={_LETTER})')


_GLUED_AND = re.compile(r'(?<![^\s,;])and(?=[A-Z]\.)')
_GLUED_IN = re.compile(r'(?<=[\u201d"\u2019\'][ \t\r\n])in(?=[A-Z0-9])')
_GLUED_ET_AL = re.compile(r'(?<=[^\W\d_])(?<![A-Z])et[ \t]+al\.')
_TEX_UMLAUT = re.compile(r'(?<=[^\W\d_])\\?"([aouAOU])(?=[^\W\d_])')
_TEX_UMLAUTS = {'a': '\u00e4', 'o': '\u00f6', 'u': '\u00fc', 'A': '\u00c4', 'O': '\u00d6', 'U': '\u00dc'}


def repair_pdf_reference_glue(text: str) -> str:
    """Restore word boundaries and umlauts that PDF text layers drop in citations.

    Tightly justified lines lose the space after short words ("andG. Hou",
    "inProc. of", "Liet al."), and bibliographies typeset from unconverted
    BibTeX print German umlauts as a quote escape inside a word (Br"akken,
    also with its backslash: Br\\"akken).
    Each rule needs a context that ordinary prose does not produce, so text
    without these artifacts is returned unchanged.
    """
    if not text:
        return text
    text = _GLUED_AND.sub('and ', text)
    text = _GLUED_IN.sub('in ', text)
    text = _GLUED_ET_AL.sub(' et al.', text)
    return _TEX_UMLAUT.sub(lambda match: _TEX_UMLAUTS[match[1]], text)


_SERIES_NOTE = re.compile(r',\s*ser\.\s+([^,.;]+?)\s*$')
_THESIS_LABEL = re.compile(
    r"\s*\((?:"
    r"(?P<phd>(?:ph\.?\s*d\.?|doctoral)\s*(?:thesis|dissertation)|dissertation|doktorarbeit)|"
    r"(?P<master>master(?:['\u2019]?s)?\s*(?:thesis|dissertation)|masterarbeit|magisterarbeit)|"
    r"(?P<diploma>diploma\s*(?:thesis|dissertation)|diplomarbeit)|"
    r"(?P<bachelor>bachelor(?:['\u2019]?s)?\s*thesis|bachelorarbeit)"
    r")\)\s*$",
    re.IGNORECASE,
)


# A label word can be split at a line break ("the-\nsis"); no label word
# carries a hyphen of its own.
_LABEL_WORD_HYPHEN = re.compile(r'(?<=[^\W\d_])[-\u2010]\s*(?=[^\W\d_])')


def _thesis_label(title: str) -> tuple[int, str]:
    """Return the start and thesis kind of a trailing parenthesized thesis label, or (-1, '')."""
    title = title or ''
    start = title.rfind('(')
    if start < 0:
        return -1, ''
    match = _THESIS_LABEL.fullmatch(_LABEL_WORD_HYPHEN.sub('', title[start:]))
    return (start, match.lastgroup) if match else (-1, '')


def title_thesis_type(title: str) -> str:
    """Name the thesis kind ('phd', 'master', 'diploma', 'bachelor') a title label prints.

    Returns an empty string when the title carries no trailing thesis label.
    """
    return _thesis_label(title)[1]


def split_title_work_notes(title: str) -> tuple[str, str]:
    """Separate a printed title from a trailing series note or thesis label.

    "Title, ser. Series Name" and "Title (Ph.D. thesis)" describe the work;
    searching or comparing with them attached misses the catalogued title.
    Returns ``(title, series)`` with an empty series when none was printed.
    """
    title = title or ''
    series = ''
    match = _SERIES_NOTE.search(' '.join(title.split()))
    if match:
        title = ' '.join(title.split())[:match.start()].rstrip()
        series = match[1]
    start, _ = _thesis_label(title)
    stripped = title[:start].rstrip() if start >= 0 else title
    return (stripped or title), series


_REPORT_DESIGNATION = re.compile(
    r'^(?P<title>.+)[.;]\s+(?P<note>(?P<series>(?:[A-Z][\w&-]*\s+){0,3}?)'
    r'(?P<kind>(?i:(?:technical|research)\s+report|tech\.?\s*rep\.?|working\s+paper|report))'
    r'(?:\s*(?i:no\.?|nr\.?|number))?(?:\s+(?P<number>[\w./\u2010-\u2014-]*\d[\w./\u2010-\u2014-]*))?)\s*\.?$'
)


def split_title_report_designation(title: str) -> tuple[str, str]:
    """Separate a printed title from a trailing report series and number.

    Grey literature is often cited as "Title. ABC Technical Report ABC-2007-01";
    the designation names the document, not the work. Only a final sentence
    made of an optional series acronym, a report kind and a number is split
    off; a bare "Report" needs a number, and the remaining title must keep at
    least two words. Returns ``(title, designation)``, unchanged with an empty
    designation when none was printed.
    """
    base, designation, _, _ = title_report_designation_parts(title)
    return base, designation


def title_report_designation_parts(title: str) -> tuple[str, str, str, str]:
    """Return base title, printed designation, report number and series."""
    title = title or ''
    flat = ' '.join(title.replace('{', '').replace('}', '').split())
    match = _REPORT_DESIGNATION.match(flat)
    if not match or (match['kind'].casefold() == 'report' and not match['number']):
        return title, '', '', ''
    base = match['title'].strip()
    if len(base.split()) < 2 or len(base) < 12:
        return title, '', '', ''
    return base, match['note'].strip(), (match['number'] or '').rstrip('.'), match['series'].strip()


def normalize_pdf_typography(text: str) -> str:
    """Expand presentation ligatures and remove discretionary soft hyphens."""
    text = _SOFT_HYPHEN_BREAK.sub('', text).replace('\u00ad', '')
    return unicodedata.normalize('NFC', text.translate(_LIGATURES))


def wrapped_word_parts(text: str):
    """Return token fragments on either side of marked line breaks."""
    for match in _WRAPPED_WORD.finditer(normalize_pdf_typography(text)):
        yield match['left'], match['right']


def keeps_wrapped_hyphen(left: str, right: str) -> bool:
    """Single-letter and nonletter fragments cannot be discretionary syllable breaks."""
    return len(left) == 1 or len(right) == 1 or not left.isalpha() or not right.isalpha()


def normalize_wrapped_hyphens(text: str, join=None) -> str:
    """Unwrap word boundaries, keeping hard hyphens unless the join is supported."""
    def replace(match):
        left, right = match['left'], match['right']
        if _leaves_prefix_hanging(match.string, left, right, match.end()):
            return left + match['hyphen'] + ' '
        if join and not keeps_wrapped_hyphen(left, right) and join(left, right):
            return left
        return left + match['hyphen']

    return _WRAPPED_WORD.sub(replace, normalize_pdf_typography(text))


# A hanging prefix before a conjunction ('pre- and post-', 'Vor- und Nach-')
# is a word of its own, also when the line breaks after its hyphen. A word
# must follow the conjunction, and either the left fragment is a prefix that
# stands alone or the following word is itself hyphenated ('ex- or in-situ');
# otherwise 'Auth-|or names' and 'Edm-|und Quill' are syllables of one word.
_HANGING_PREFIX = re.compile(r'(?:and|or|nor|und|oder|bzw)', re.IGNORECASE)
# The next word may also follow on the next line ('pre-|and|post-processing').
_HANGING_PREFIX_CONTINUATION = re.compile(rf'\.?\s+(?={_LETTER})')
_HYPHENATED_WORD = re.compile(rf'{_LETTER}+[-\u2010]')
_STANDALONE_PREFIXES = frozenset({
    'pre', 'post', 'anti', 'co', 'sub', 'super', 'inter', 'intra', 'multi', 'non', 'over', 'under', 'semi',
    'micro', 'macro', 'mono', 'poly', 'uni', 'bi', 'tri', 'in', 'ex', 'de', 're', 'self', 'cross', 'hyper',
    'hypo', 'ultra', 'extra', 'pro', 'counter', 'out', 'up', 'down',
    'vor', 'nach', 'ein', 'aus', 'auf', 'ab', 'an', 'zu', 'mit', 'über', 'unter', 'ober', 'haupt', 'neben',
    'innen', 'außen', 'hoch', 'tief', 'klein', 'groß', 'mittel', 'teil', 'voll',
})


def _leaves_prefix_hanging(text: str, left: str, right: str, start: int) -> bool:
    """Whether 'left-' before the conjunction 'right' at text[start:] is a prefix of its own."""
    if not _HANGING_PREFIX.fullmatch(right):
        return False
    continuation = _HANGING_PREFIX_CONTINUATION.match(text, start + len(right))
    return bool(continuation) and (
        left.casefold() in _STANDALONE_PREFIXES or bool(_HYPHENATED_WORD.match(text, continuation.end())))


_LINE_BREAK_FRAGMENTS = re.compile(
    rf'(?<!{_LETTER})(?P<left>{_LETTER}{{2,}})[-\u2010][^\S\r\n]*\r?\n\s*(?=(?P<right>{_LETTER}+))',
)
# PDF text layers often set an accent as a spacing character next to its
# letter: before it for most accents ("M\u00a8oller"), after it for cedillas
# and ogoneks ("Gar\u00b8con").
_LEADING_ACCENTS = {
    '\u00a8': '\u0308', '\u00b4': '\u0301', '\u0060': '\u0300', '\u02c6': '\u0302',
    '\u02dc': '\u0303', '\u02c7': '\u030c', '\u02da': '\u030a', '\u02dd': '\u030b',
}
_TRAILING_ACCENTS = {'\u00b8': '\u0327', '\u02db': '\u0328'}
_SPACING_ACCENT = re.compile(
    rf'([{"".join(_LEADING_ACCENTS)}])({_LETTER})|({_LETTER})([{"".join(_TRAILING_ACCENTS)}])'
)


def join_line_break_fragments(text: str, *, keep_capitalized: bool = False) -> str:
    """Join word fragments split by a hyphen at a line break, without judging the hyphen.

    Only a hyphen followed by a line break of the source is joined; a hyphen
    followed by spaces ('pre- and post-') or a hanging prefix before a
    conjunction is not a broken word. With keep_capitalized, a fragment that
    starts with a capital ('Marten-|Duvel') keeps its hyphen, as the second
    part of a compound name. Only for matching another spelling against the
    printed words; the result is not a faithful reading of the source.
    """
    def replace(match):
        if _leaves_prefix_hanging(match.string, match['left'], match['right'], match.end()):
            return match[0]
        if keep_capitalized and match['right'][0].isupper():
            return match[0]
        return match['left']

    return _LINE_BREAK_FRAGMENTS.sub(replace, text or '')


def line_break_fragment_readings(text: str, *, limit: int = 4) -> list:
    """Read each line-break hyphen of the text joined or kept on its own.

    One entry can wrap a real compound and a syllable ('cost-|benefit at low
    tempera-|tures'), which neither joining all breaks nor keeping all reads
    correctly. Returns the mixed readings only; texts with a single break or
    more than 'limit' breaks have none, which bounds the combinations to
    2**limit - 2. As join_line_break_fragments, only for matching.
    """
    text = text or ''
    breaks = [match.start() for match in _LINE_BREAK_FRAGMENTS.finditer(text)
              if not _leaves_prefix_hanging(text, match['left'], match['right'], match.end())]
    if not 1 < len(breaks) <= limit:
        return []
    readings = []
    for mask in range(1, 2 ** len(breaks) - 1):
        joined = {start for bit, start in enumerate(breaks) if mask >> bit & 1}
        readings.append(_LINE_BREAK_FRAGMENTS.sub(
            lambda match: match['left'] if match.start() in joined else match[0], text))
    return readings


def compose_spacing_accents(text: str) -> str:
    """Attach PDF spacing accents to their letter if a precomposed letter exists."""
    def replace(match):
        if match[1]:
            # TeX sets an accented i on a dotless i ("Garc\u00b4\u0131a").
            letter = 'i' if match[2] == '\u0131' else match[2]
            combined = letter + _LEADING_ACCENTS[match[1]]
        else:
            letter, combined = match[3], match[3] + _TRAILING_ACCENTS[match[4]]
        composed = unicodedata.normalize('NFC', combined)
        return composed if len(composed) == 1 else match[0]

    return _SPACING_ACCENT.sub(replace, text or '')


def _mask_wrapped_words(text: str) -> str:
    """Blank out words split at a marked line break, including their right fragment."""
    parts, end = [], 0
    for match in _WRAPPED_WORD.finditer(text):
        if match.start() >= end:
            parts.append(text[end:match.start()] + ' ')
        end = max(end, match.end() + len(match['right']))
    return ''.join(parts) + text[end:]


def unbroken_words(text: str) -> set[str]:
    """Collect spellings that occur intact in a source document.

    Line-break fragments are not intact spellings, so they are not collected.
    """
    normalized = _mask_wrapped_words(normalize_pdf_typography(text)).casefold().translate(_HYPHEN_FORMS)
    return set(_UNBROKEN_WORD.findall(normalized))


def align_supported_wraps(
    text: str, unhyphenated: set[tuple[str, str]], hyphenated: set[tuple[str, str]],
    *, tight_hyphens: frozenset[tuple[str, str]] | set[tuple[str, str]] = frozenset(),
) -> str:
    """Apply the intact spelling at an observed wrap boundary."""
    def replace(match):
        pair = match['left'].casefold(), match['right'].casefold()
        if pair in hyphenated or pair in tight_hyphens:
            return match['left'] + match['hyphen']
        return match['left'] if pair in unhyphenated else match[0]

    text = _FLATTENED_WRAP.sub(replace, text)
    for left, right in sorted(hyphenated):
        text = re.sub(
            rf'(?<![\w-])({re.escape(left)})({re.escape(right)})(?![\w-])',
            r'\1-\2', text, flags=re.IGNORECASE,
        )
    return text


def normalize_initial_spacing(name: str) -> str:
    """Restore gaps around punctuated initials without splitting hyphenated initials."""
    name = _INITIAL_PERIOD.sub(lambda match: match[1] + '.' if match[1].isupper() else match[0], name)
    name = _INITIAL_HYPHEN.sub(
        lambda match: match[1] + match[2] if match[1][0].isupper() and match[3].isupper() else match[0],
        name,
    )
    return _INITIAL_GAP.sub(lambda match: match[1] + ' ' if match[1][0].isupper() else match[0], name)
