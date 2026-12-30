"""Text extraction for uploaded HTML and RTF documents: one line for each paragraph."""

import codecs
from html.parser import HTMLParser
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .document_xml import DOCUMENT_TEXT_XML_BYTES, read_unpacked_xml

MARKUP_SUFFIXES = frozenset((".odt", ".rtf", ".md", ".markdown", ".html", ".htm"))

_HTML_BLOCKS = frozenset(
    "address article aside blockquote body br caption center dd details div dl dt fieldset figcaption figure footer form "
    "h1 h2 h3 h4 h5 h6 head header hr html legend li main nav noscript ol option p pre section summary table tbody td tfoot "
    "th thead title tr ul".split())
_HTML_HIDDEN = frozenset(("script", "style"))
_HTML_ENCODINGS = ("cp", "iso8859", "iso2022", "koi8", "mac", "gb", "hz", "big5", "euc", "shift_jis", "johab", "tis")
_CHARSET = re.compile(rb"charset\s*=\s*[\"']?\s*([\w.:-]+)", re.I)


def decode_html(raw: bytes) -> str:
    """UTF-8 with single damaged bytes left out, else the encoding the page declares, else that of Windows."""
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", errors="replace")
    declared = _CHARSET.search(raw[:4096])
    try:
        encoding = codecs.lookup(declared[1].decode("ascii")).name if declared else ""
    except LookupError:
        encoding = ""
    text = raw.decode("utf-8-sig", errors="replace")
    damaged = text.count("\ufffd")
    # Text in another encoding hardly ever holds valid UTF-8 beyond ASCII.
    intact = sum(1 for char in text if char > "\x7f") - damaged
    if not damaged or intact and (encoding == "utf-8" or intact >= damaged):
        return text.replace("\ufffd", "")
    # Browsers read Latin-1 as the encoding of Windows, which adds dashes and quotation marks.
    # A page whose declaration was readable as ASCII cannot be UTF-16.
    if encoding == "iso8859-1" or not encoding.startswith(_HTML_ENCODINGS):
        encoding = "cp1252"
    return raw.decode(encoding, errors="replace")


class _HtmlText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = self.preformatted = 0

    def handle_starttag(self, tag, attrs):
        self._tag(tag, 1)

    def handle_startendtag(self, tag, attrs):
        self._tag(tag, 0)

    def handle_endtag(self, tag):
        self._tag(tag, -1)

    def _tag(self, tag, step):
        if tag in _HTML_HIDDEN:
            self.hidden = max(0, self.hidden + step)
        if tag == "pre":
            self.preformatted = max(0, self.preformatted + step)
        if tag in _HTML_BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data if self.preformatted else re.sub(r"[ \t\r\n\f]+", " ", data))


def extract_html_text(source: str | bytes) -> str:
    parser = _HtmlText()
    parser.feed(source if isinstance(source, str) else decode_html(source))
    parser.close()
    return _lines("".join(parser.parts))


# A control word with its parameter, a byte in hex, another control symbol, a brace, or plain text.
_RTF_TOKEN = re.compile(rb"\\([a-zA-Z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|([^\\{}\r\n]+)|[\r\n]+")
_RTF_SKIPPED = frozenset(
    "colortbl filetbl fldinst fonttbl footer footerf footerl footerr header headerf headerl headerr info "
    "listoverridetable listtable nonshppict objclass objdata objname pict rsidtbl shprslt sp stylesheet themedata "
    "xmlnstbl".split())
# Destinations marked as optional that hold text of the document.
_RTF_OPTIONAL_TEXT = frozenset(("do", "dptxbxtext", "footnote", "shpinst", "shptxt"))
_RTF_NOTES = frozenset(("dptxbxtext", "footnote", "shptxt"))
_RTF_CHARACTERS = {
    "emdash": "—", "endash": "–", "bullet": "•", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”",
    "emspace": " ", "enspace": " ", "qmspace": " ",
}
_RTF_BREAKS = {"par": "\n", "sect": "\n", "page": "\n", "column": "\n", "cell": "\n", "nestcell": "\n", "row": "\n", "line": "\n", "tab": "\t"}
_RTF_SYMBOLS = {b"~": "\u00a0", b"_": "-", b"{": "{", b"}": "}", b"\\": "\\", b"\n": "\n", b"\r": "\n"}
_RTF_CHARSETS = {
    0: "cp1252", 77: "mac_roman", 128: "cp932", 129: "cp949", 134: "gbk", 136: "big5", 161: "cp1253", 162: "cp1254",
    163: "cp1258", 177: "cp1255", 178: "cp1256", 186: "cp1257", 204: "cp1251", 222: "cp874", 238: "cp1250",
}
_RTF_DEPTH = 1000


class _RtfGroup:
    """The state that a closing brace restores."""

    __slots__ = ("skipped", "hidden", "fallback", "font", "text")

    def __init__(self, parent=None):
        self.skipped = parent.skipped if parent else False
        self.hidden = parent.hidden if parent else False
        self.fallback = parent.fallback if parent else 1  # How many characters replace a \u.
        self.font = parent.font if parent else None
        self.text = parent.text if parent else []


def has_raised_text(path: Path) -> bool:
    """Whether the original of a converted text formats anything as superscript."""
    if path.suffix.lower() == ".odt":
        return _odt_has_raised_text(path)
    raw = path.read_bytes()
    if path.suffix.lower() == ".rtf":  # The style sheet before the first section defines styles without using them.
        return re.search(rb"\\(?:super|up[1-9]\d*)(?![a-z])", raw[max(raw.find(rb"\sectd"), 0):]) is not None
    marks = rb"<sup[\s>]|vertical-align:\s*super"
    if path.suffix.lower() in (".md", ".markdown"):
        marks += rb"|\^\[?\d"
    return re.search(marks, raw, re.IGNORECASE) is not None


def _odt_has_raised_text(path: Path) -> bool:
    raised, used, parents = set(), set(), {}
    with ZipFile(path) as archive:
        for part in ("styles.xml", "content.xml"):
            if part not in archive.namelist():
                continue
            root = ET.fromstring(read_unpacked_xml(archive, part, DOCUMENT_TEXT_XML_BYTES, format_name="ODT"))
            for node in root.iter():
                names = {key.rpartition("}")[2]: value for key, value in node.attrib.items()}
                if node.tag.endswith("}style"):
                    parents[names.get("name")] = names.get("parent-style-name")
                    if any(
                            re.match(r"super|[1-9]", value) for child in node for key, value in child.attrib.items()
                            if key.endswith("}text-position")):
                        raised.add(names.get("name"))
                elif part == "content.xml" and node.tag.endswith("}span"):
                    used.add(names.get("style-name"))
    for style in used:
        seen = set()
        while style and style not in seen:
            if style in raised:
                return True
            seen.add(style)
            style = parents.get(style)
    return False


def extract_rtf_text(raw: bytes) -> str:
    """The text of the body; a footnote or text box follows the paragraph it belongs to."""
    group, groups = _RtfGroup(), []
    body, notes, lines = group.text, [], []
    codepage, fonts, default_font = "cp1252", {}, None
    pending, replaced, optional, position = bytearray(), 0, False, 0

    def add(text):
        if not (group.skipped or group.hidden):
            group.text.append(text)

    def encoding():
        return fonts.get(default_font if group.font is None else group.font) or codepage

    def flush():
        if pending:
            add(pending.decode(encoding(), errors="replace"))
            pending.clear()

    while position < len(raw):
        token = _RTF_TOKEN.match(raw, position)
        if not token:  # A lone backslash at the end.
            break
        position = token.end()
        word, number, byte, symbol, brace, plain = token.groups()
        if byte:
            if replaced:
                replaced -= 1
            else:
                pending += bytes.fromhex(byte.decode())
            continue
        if plain:
            taken = min(replaced, len(plain))
            replaced -= taken
            if plain[taken:]:
                flush()
                add(_rtf_plain(plain[taken:], encoding()))
            continue
        flush()
        starred, optional = optional, False
        if brace:
            replaced = 0
            if brace == b"{":
                if len(groups) >= _RTF_DEPTH:
                    raise ValueError("The RTF file is nested too deeply.")
                groups.append(group)
                group = _RtfGroup(group)
            elif groups:
                group = groups.pop()
        elif symbol:
            if symbol == b"*":
                optional = True
            elif replaced and symbol in _RTF_SYMBOLS:
                replaced -= 1
            else:
                add(_RTF_SYMBOLS.get(symbol, ""))
        elif word:
            word, value = word.decode(), int(number) if number else None
            if word in _RTF_SKIPPED or starred and word not in _RTF_OPTIONAL_TEXT:
                group.skipped = True
            elif word == "bin":
                position += max(0, value or 0)
            elif word == "u" and value is not None:
                add(chr(value % 65536))
                replaced = group.fallback
            elif word == "uc":
                group.fallback = max(0, value or 0)
            elif word == "ansicpg":
                try:
                    codepage = codecs.lookup(f"cp{value}").name
                except LookupError:
                    pass
            elif word == "f":
                group.font = value
            elif word == "deff":
                default_font = value
            elif word == "fcharset" and value in _RTF_CHARSETS:
                # A font of the ANSI set uses the code page of the document.
                fonts[group.font] = _RTF_CHARSETS[value] if value else None
            elif word in ("v", "deleted"):
                group.hidden = value != 0
            elif word == "plain":
                group.hidden, group.font = False, None
            elif word in _RTF_NOTES:
                group.text = []
                notes.append(group.text)
            elif word in _RTF_CHARACTERS:
                if replaced:
                    replaced -= 1
                else:
                    add(_RTF_CHARACTERS[word])
            elif word in _RTF_BREAKS:
                add(_RTF_BREAKS[word])
                if word == "par" and group.text is body and not group.skipped:
                    lines += ["".join(part) for part in (body, *notes)]
                    body.clear()
                    notes.clear()
    flush()
    lines += ["".join(part) for part in (body, *notes)]
    # Characters outside the basic plane are written as two \u.
    return _lines("\n".join(lines).encode("utf-16", "surrogatepass").decode("utf-16", errors="replace"))


def _rtf_plain(text: bytes, codepage: str) -> str:
    """RTF is ASCII, but some programs write UTF-8."""
    try:
        return text.decode("utf-8")
    except UnicodeDecodeError:
        return text.decode(codepage, errors="replace")


def _lines(text: str) -> str:
    return "\n".join(line for line in (re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")) if line)
