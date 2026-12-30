"""Text extraction for uploaded HTML and RTF documents: one line for each paragraph."""

import codecs
from html.parser import HTMLParser
import re

_HTML_BLOCKS = frozenset(
    "address article aside blockquote body br caption center dd div dl dt fieldset figcaption figure footer form "
    "h1 h2 h3 h4 h5 h6 head header hr html li main nav ol p pre section table tbody td tfoot th thead title tr ul".split())
_HTML_HIDDEN = frozenset(("noscript", "script", "style", "template"))
_CHARSET = re.compile(rb"charset\s*=\s*[\"']?\s*([\w.:-]+)", re.I)


def decode_html(raw: bytes) -> str:
    """UTF-8, else the encoding the page declares, else that of Windows."""
    declared = _CHARSET.search(raw[:4096])
    for encoding in ("utf-8-sig", declared[1].decode("ascii") if declared else "cp1252"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            pass
    return raw.decode("cp1252", errors="replace")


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
    "colortbl filetbl fonttbl footer footerf footerl footerr header headerf headerl headerr info listoverridetable "
    "listtable nonshppict object pict rsidtbl stylesheet themedata xmlnstbl".split())
_RTF_WORDS = {
    "par": "\n", "sect": "\n", "page": "\n", "cell": "\n", "nestcell": "\n", "row": "\n", "line": "\n", "tab": "\t",
    "emdash": "—", "endash": "–", "bullet": "•", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”",
    "emspace": " ", "enspace": " ", "qmspace": " ",
}
_RTF_SYMBOLS = {b"~": "\u00a0", b"_": "-", b"{": "{", b"}": "}", b"\\": "\\", b"\n": "\n", b"\r": "\n"}


class _RtfGroup:
    """The state that a closing brace restores."""

    __slots__ = ("skipped", "hidden", "fallback", "text")

    def __init__(self, parent=None):
        self.skipped = parent.skipped if parent else False
        self.hidden = parent.hidden if parent else False
        self.fallback = parent.fallback if parent else 1  # How many characters replace a \u.
        self.text = parent.text if parent else []


def extract_rtf_text(raw: bytes) -> str:
    """The text of the body and its footnotes, each footnote after the paragraph that cites it."""
    group, groups = _RtfGroup(), []
    body, notes, lines = group.text, [], []
    codepage, pending, replaced = "cp1252", bytearray(), 0
    position = 0

    def add(text):
        if not (group.skipped or group.hidden):
            group.text.append(text)

    def flush():
        if pending:
            add(pending.decode(codepage, errors="replace"))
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
                add(plain[taken:].decode(codepage, errors="replace"))
            continue
        flush()
        if brace:
            replaced = 0
            if brace == b"{":
                groups.append(group)
                group = _RtfGroup(group)
            elif groups:
                group = groups.pop()
        elif symbol:
            if symbol == b"*":
                group.skipped = True  # A destination that older readers may leave out.
            elif replaced and symbol in _RTF_SYMBOLS:
                replaced -= 1
            else:
                add(_RTF_SYMBOLS.get(symbol, ""))
        elif word:
            word, value = word.decode(), int(number) if number else None
            if word == "bin":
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
            elif word in ("v", "deleted"):
                group.hidden = value != 0
            elif word == "plain":
                group.hidden = False
            elif word in _RTF_SKIPPED:
                group.skipped = True
            elif word == "footnote":
                group.text = []
                notes.append(group.text)
            elif word in _RTF_WORDS:
                add(_RTF_WORDS[word])
                if word == "par" and group.text is body and not group.skipped:
                    lines += ["".join(part) for part in (body, *notes)]
                    body.clear()
                    notes.clear()
    flush()
    lines += ["".join(part) for part in (body, *notes)]
    # Characters outside the basic plane are written as two \u.
    return _lines("\n".join(lines).encode("utf-16", "surrogatepass").decode("utf-16", errors="replace"))


def _lines(text: str) -> str:
    return "\n".join(line for line in (re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")) if line)
