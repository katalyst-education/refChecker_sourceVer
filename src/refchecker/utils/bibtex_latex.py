r"""Normalize LaTeX accents and case protection in BibTeX field values.

BibTeX files spell non-ASCII names as accent macros: ``Ko{\v{s}}prdi{\'c}``,
``Gro{\ss}e``, ``{\o}stby``. Downstream parsers expect plain text, so the
values are decoded once at the .bib entry boundary. Only clear-cut accent
macros and letter commands are rewritten; other LaTeX (``\cite{}``,
``\vspace{}``, math, protection braces) is left as typed.
"""

import re
import unicodedata

__all__ = ['decode_latex_accents', 'decode_text_escapes', 'strip_case_protection']

# Accent mark -> combining character.
_COMBINING = {
    "'": '\u0301', '`': '\u0300', '^': '\u0302', '"': '\u0308', '~': '\u0303',
    '=': '\u0304', '.': '\u0307',
    'v': '\u030c', 'u': '\u0306', 'H': '\u030b', 'r': '\u030a',
    'c': '\u0327', 'k': '\u0328', 'd': '\u0323', 'b': '\u0331',
}
# Letter commands without argument.
_LETTERS = {
    'ss': 'ß', 'o': 'ø', 'O': 'Ø', 'aa': 'å', 'AA': 'Å', 'ae': 'æ', 'AE': 'Æ',
    'oe': 'œ', 'OE': 'Œ', 'l': 'ł', 'L': 'Ł', 'i': 'ı', 'j': 'ȷ',
}

# The accented letter: a plain letter or a dotless \i / \j.
_BASE = r'(?:\\[ij](?![A-Za-z])|[A-Za-z])'
# Symbol marks may take a bare letter (\'c); letter marks need braces or a space (\v{s}, \v s),
# so commands such as \vspace or \cite never match.
_ACCENT = (
    r'\\(?P<sym>[\'`^"~=.])\s*(?:\{\s*(?P<sarg>' + _BASE + r')\s*\}|(?P<sbare>' + _BASE + r'))'
    r'|\\(?P<let>[vuHrckdb])(?:\s*\{\s*(?P<larg>' + _BASE + r')\s*\}|\s+(?P<lbare>' + _BASE + r'))'
)
# An optional brace group around the macro ({\'c}, {{\v{s}}}) belongs to it.
_ACCENT_RE = re.compile(r'(?<!\\)(?P<open>\{\s*)?(?:' + _ACCENT + r')(?(open)\s*\})')
_LETTER_RE = re.compile(
    r'(?<!\\)(?P<open>\{\s*)?\\(?P<name>' + '|'.join(sorted(_LETTERS, key=len, reverse=True)) +
    r')(?![A-Za-z])(?:\{\})?(?(open)\s*\}| ?)'
)
# A group left with a single decoded letter ({š} from {{\v{s}}}).
_DECODED_GROUP_RE = re.compile(r'(?<!\\)\{([^\x00-\x7f{}\\])\}')


def _accent(match):
    mark = match['sym'] or match['let']
    base = match['sarg'] or match['sbare'] or match['larg'] or match['lbare']
    base = base.lstrip('\\')  # \i -> i, \j -> j: the accent replaces the dot
    return unicodedata.normalize('NFC', base + _COMBINING[mark])


def decode_latex_accents(text):
    """Return ``text`` with LaTeX accent macros and letter commands as Unicode."""
    if not text or '\\' not in text:
        return text
    decoded = _ACCENT_RE.sub(_accent, text)
    decoded = _LETTER_RE.sub(lambda m: _LETTERS[m['name']], decoded)
    previous = None
    while previous != decoded:
        previous, decoded = decoded, _DECODED_GROUP_RE.sub(r'\1', decoded)
    return unicodedata.normalize('NFC', decoded)


# Plain text groups protect case. A leading command or math subscript
# marker instead makes the following group structural LaTeX syntax, as does
# a closed argument directly before it (\frac{a}{b}, \href{url}{text}).
_CASE_TEXT = r"(?:[^\W_]|[\s\-'.+:,!?()/&]|\\[&%#])"
_CASE_GROUP_RE = re.compile(
    r"(?:(?P<prefix>\\[A-Za-z]+\s*|\\|[_^])|(?<!\}))(?P<left>\{+)"
    rf"(?P<text>{_CASE_TEXT}+)(?P<right>\}}+)"
)
# Escaped literal characters; a backslash pair before them is a line break, not an escape.
_TEXT_ESCAPE_RE = re.compile(
    r"(?<!\\)\\(?:(?P<name>textbackslash|textasciitilde|textasciicircum)(?![A-Za-z])(?:\{\})?|(?P<char>[&%#_${}]))")
_NAMED_ESCAPES = {'textbackslash': '\\', 'textasciitilde': '~', 'textasciicircum': '^'}


def decode_text_escapes(text):
    """Return ``text`` with escaped literal characters (``\\&``, ``\\_``, ``\\{``) as typed characters."""
    if not text or '\\' not in text:
        return text
    return _TEXT_ESCAPE_RE.sub(lambda match: match['char'] or _NAMED_ESCAPES[match['name']], text)


def strip_case_protection(text):
    """Unwrap prose case groups without changing letters or command arguments.

    Apply once per value: the decoded result may hold literal braces
    (``\\{a\\}`` becomes ``{a}``), which a second pass would read as a group.
    """
    def unwrap(match):
        if match['prefix']:
            return match[0]
        left, right = match['left'], match['right']
        count = min(len(left), len(right))
        return left[count:] + match['text'] + right[count:]

    # Repeated passes handle groups containing smaller protected words.
    for _ in range(8):
        stripped = _CASE_GROUP_RE.sub(unwrap, text)
        if stripped == text:
            break
        text = stripped
    return decode_text_escapes(text)
