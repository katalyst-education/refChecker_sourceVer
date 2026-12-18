"""Shared normalization of common text-layer typography."""

import re
import unicodedata


_LIGATURES = str.maketrans({
    '\ufb00': 'ff', '\ufb01': 'fi', '\ufb02': 'fl', '\ufb03': 'ffi',
    '\ufb04': 'ffl', '\ufb05': 'st', '\ufb06': 'st',
})
_SOFT_HYPHEN_BREAK = re.compile(r'(?<=\w)\u00ad\s*(?=\w)')
_LETTER = r'[^\W\d_]'
_WRAPPED_WORD = re.compile(
    rf'(?<!\w)(?P<left>{_LETTER}+)(?P<hyphen>[-\u2010])[^\S\r\n]*\r?\n[^\S\r\n]*'
    rf'(?=(?P<right>{_LETTER}+)(?!\w))'
)
_FLATTENED_WRAP = re.compile(rf'(?<!\w)({_LETTER}+)[-\u2010]\s*(?=({_LETTER}+)(?!\w))')
_UNBROKEN_WORD = re.compile(rf'{_LETTER}+(?:[-\u2010\u2011]{_LETTER}+)*')
_HYPHEN_FORMS = str.maketrans({'\u2010': '-', '\u2011': '-'})
_INITIAL_PERIOD = re.compile(rf'(?<!\w)({_LETTER})\s*\.')
_INITIAL_HYPHEN = re.compile(rf'(?<!\w)({_LETTER}\.)\s*([-\u2010\u2011])\s*(?=({_LETTER})\.)')
_INITIAL_GAP = re.compile(rf'(?<!\w)({_LETTER}\.)\s*(?={_LETTER})')


_GLUED_AND = re.compile(r'(?<![^\s,;])and(?=[A-Z]\.)')
_GLUED_IN = re.compile(r'(?<=[\u201d"\u2019\'][ \t\r\n])in(?=[A-Z0-9])')
_GLUED_ET_AL = re.compile(r'(?<=[^\W\d_])(?<![A-Z])et[ \t]+al\.')
_TEX_UMLAUT = re.compile(r'(?<=[^\W\d_])"([aouAOU])(?=[^\W\d_])')
_TEX_UMLAUTS = {'a': '\u00e4', 'o': '\u00f6', 'u': '\u00fc', 'A': '\u00c4', 'O': '\u00d6', 'U': '\u00dc'}


def repair_pdf_reference_glue(text: str) -> str:
    """Restore word boundaries and umlauts that PDF text layers drop in citations.

    Tightly justified lines lose the space after short words ("andG. Hou",
    "inProc. of", "Liet al."), and bibliographies typeset from unconverted
    BibTeX print German umlauts as a quote escape inside a word (Br"akken).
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
    r"\s*\((?:ph\.?\s*d\.?|doctoral|master(?:'?s)?|diploma)\s*(?:thesis|dissertation)\)\s*$", re.IGNORECASE,
)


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
    stripped = _THESIS_LABEL.sub('', title)
    return (stripped or title), series


_REPORT_DESIGNATION = re.compile(
    r'^(?P<title>.+)[.;]\s+(?P<note>(?:[A-Z][\w&-]*\s+){0,3}?'
    r'(?P<kind>(?i:(?:technical|research)\s+report|tech\.?\s*rep\.?|working\s+paper|report))'
    r'(?:\s*(?i:no\.?|nr\.?|number))?(?:\s+(?P<number>[\w./-]*\d[\w./-]*))?)\s*\.?$'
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
    title = title or ''
    flat = ' '.join(title.replace('{', '').replace('}', '').split())
    match = _REPORT_DESIGNATION.match(flat)
    if not match or (match['kind'].casefold() == 'report' and not match['number']):
        return title, ''
    base = match['title'].strip()
    if len(base.split()) < 2 or len(base) < 12:
        return title, ''
    return base, match['note'].strip()


def normalize_pdf_typography(text: str) -> str:
    """Expand presentation ligatures and remove discretionary soft hyphens."""
    text = _SOFT_HYPHEN_BREAK.sub('', text).replace('\u00ad', '')
    return unicodedata.normalize('NFC', text.translate(_LIGATURES))


def wrapped_word_parts(text: str):
    """Return letter fragments on either side of marked line breaks."""
    for match in _WRAPPED_WORD.finditer(normalize_pdf_typography(text)):
        yield match['left'], match['right']


def normalize_wrapped_hyphens(text: str, join=None) -> str:
    """Unwrap word boundaries, keeping hard hyphens unless the join is supported."""
    def replace(match):
        if join and join(match['left'], match['right']):
            return match['left']
        return match['left'] + match['hyphen']

    return _WRAPPED_WORD.sub(replace, normalize_pdf_typography(text))


def unbroken_words(text: str) -> set[str]:
    """Collect spellings that occur intact in a source document."""
    normalized = normalize_pdf_typography(text).casefold().translate(_HYPHEN_FORMS)
    return set(_UNBROKEN_WORD.findall(normalized))


def align_supported_wraps(
    text: str, unhyphenated: set[tuple[str, str]], hyphenated: set[tuple[str, str]],
) -> str:
    """Apply the intact spelling at an observed wrap boundary."""
    def replace(match):
        pair = match[1].casefold(), match[2].casefold()
        return match[1] if pair in unhyphenated else match[0]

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
