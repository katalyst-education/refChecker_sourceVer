"""The bundled fonts: DejaVu Sans, and Droid Sans Fallback for the characters it lacks."""

import struct
import threading
import unicodedata
from functools import lru_cache
from itertools import groupby
from pathlib import Path

DIRECTORY = Path(__file__).with_name("report_fonts")
REGULAR = "SourceVerifierDejaVuSans"
BOLD = "SourceVerifierDejaVuSans-Bold"
FALLBACK = "SourceVerifierDroidSansFallback"
FILES = {REGULAR: "DejaVuSans.ttf", BOLD: "DejaVuSans-Bold.ttf", FALLBACK: "DroidSansFallback.ttf"}
# Variation selectors and bidi controls have no ink; without a glyph they are dropped.
_INVISIBLE = {0x061C, *range(0x2066, 0x206A), *range(0xE0100, 0xE01F0)}
_LOCK = threading.Lock()


class FontError(Exception):
    """The primary fonts could not be read."""


def register():
    """Register the fonts with ReportLab, once. Raise FontError if DejaVu Sans is unusable.

    Returns the characters of DejaVu Sans, and those that only the fallback font has.
    """
    with _LOCK:
        return _register(DIRECTORY)


@lru_cache(maxsize=1)
def _register(directory):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont, TTFError

    errors = (OSError, TTFError, ValueError, struct.error)  # struct.error for a truncated font file.
    try:
        regular, bold = (TTFont(name, str(directory / FILES[name])) for name in (REGULAR, BOLD))
    except errors as exc:
        raise FontError(str(exc)) from exc
    pdfmetrics.registerFont(regular)
    pdfmetrics.registerFont(bold)
    pdfmetrics.registerFontFamily(REGULAR, normal=REGULAR, bold=BOLD)
    primary = regular.face.charToGlyph.keys() & bold.face.charToGlyph.keys()
    try:
        fallback = TTFont(FALLBACK, str(directory / FILES[FALLBACK]))
    except errors:
        return primary, set()
    pdfmetrics.registerFont(fallback)
    # Use the same fallback face in regular and bold text.
    pdfmetrics.registerFontFamily(FALLBACK)
    # The font maps NUL to an empty glyph.
    return primary, fallback.face.charToGlyph.keys() - primary - {0}


def printable(value, glyphs):
    """The text on one line, with only characters that have a glyph."""
    text = unicodedata.normalize("NFC", str(value) if value is not None else "")
    return "".join(_printable(char, glyphs) for char in text)


def _printable(char, glyphs):
    if char.isspace():
        return " "
    if ord(char) in glyphs:
        return char
    if ord(char) in _INVISIBLE:
        return ""
    # Mathematical letters such as U+1D465 stay readable as plain ones.
    plain = unicodedata.normalize("NFKC", char)
    # A visible, extractable replacement is preferable to a blank .notdef glyph.
    return plain if all(ord(c) in glyphs for c in plain) else "�"


def runs(text, fallback):
    """(needs the fallback font, characters) for each part of the text."""
    return groupby(text, key=lambda char: ord(char) in fallback)
