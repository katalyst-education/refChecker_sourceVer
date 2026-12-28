"""Find the bibliography of a German text by its heading.

An English text is never searched here, so that it is read as before. Some
headings are nothing but headings, such as "Literaturverzeichnis". "Literatur"
and "Quellen" are also ordinary words and need an entry right below them.
"""

import re
from itertools import pairwise
from typing import Optional

_NUMBER = r'(?:(?:\d+(?:\.\d+)*|[IVX]+|[A-Z])\.?[ \t]+)?'
_STRONG = (
    r'(?:(?:Literatur|Quellen|Referenz|Internetquellen|Rechtsprechungs|Rechtsquellen|Entscheidungs|Urteils)-?(?:verzeichnis|angaben|hinweise|liste|nachweise?)'
    r'|(?:Literatur|Quellen)-?[ \t]*(?:und|u\.|&)[ \t]*(?:Literatur|(?:Internet|Online)?-?quellen)-?(?:verzeichnis|angaben)?'
    r'|(?:Verwendete|Zitierte|Benutzte)[ \t]+(?:Literatur|Quellen)|Verzeichnis[ \t]+der[ \t]+(?:\w+[ \t]+)?(?:Literatur|Quellen)'
    r'|Bibliogra(?:f|ph)ie)'
)
_WEAK = r'(?:(?:Prim.{1,3}r|Sekund.{1,3}r)?Literatur|Quellen|Referenz(?:en)?|(?:Internet|Online-?|Web)quellen)'
_PAGE = r'(?:\d{1,4}|[ivxl]{1,6})'
_STRONG_HEADING = re.compile(rf'^[ \t]*{_NUMBER}{_STRONG}[ \t]*:?[ \t]*$', re.IGNORECASE | re.MULTILINE)
_WEAK_HEADING = re.compile(rf'^[ \t]*{_NUMBER}{_WEAK}[ \t]*:?[ \t]*$', re.IGNORECASE | re.MULTILINE)
_RUNNING_HEADING = re.compile(
    rf'(?:{_PAGE}[ \t]+(?:{_STRONG}|{_WEAK})|(?:{_STRONG}|{_WEAK})[ \t]*:?[ \t]*{_PAGE}|{_NUMBER}{_STRONG}:?|\d[\d.]*[ \t]+{_WEAK}:?)', re.IGNORECASE)
# An umlaut can be two or three characters in the text of a PDF.
_END = re.compile(
    rf'^[ \t]*{_NUMBER}(?:(?:Anh(?:ang|.{{1,3}}nge)|Appendix)(?:[ \t]+(?:[A-Z]|[IVX]+|\d{{1,2}})\b[^\n]{{0,80}}|[ \t]*[:.–-][^\n]{{0,80}})?'
    r'|(?:Abbildungs|Tabellen|Abk.{1,4}rzungs|Stichwort|Symbol|Formel|Anlagen|Sach|Personen)-?(?:verzeichnis|register)|Glossar|Danksagung|Lebenslauf'
    r'|(?:Eidesstattliche|Ehrenw.{1,4}rtliche)[ \t]+(?:Erkl.{1,4}rung|Versicherung)|(?:Selbst(?:st)?.{1,4}ndigkeits)?erkl.{1,4}rung'
    r'|Interessenkonflikte?|Korrespondenzadresse)[ \t]*$', re.IGNORECASE | re.MULTILINE)
_WORD = r'[^\W\d_][\w’\'.-]*'
_ENTRY = re.compile(
    r'\[[^\]\n]{1,20}\]|\(?\d{1,3}[.)]?[ \t]+\S|https?://'  # [1], [Kur15], 1., footnote
    rf'|{_WORD}(?:[ \t]+(?:{_WORD}|&|/)){{0,6}}[ \t]*(?:[,:(\t]|(?:1[5-9]|20)\d{{2}}[a-z]?[ \t]*[=:,.])')  # Kurzweil, Peter / Müller (2019) / Beispiel AG: / BGH, Urteil / Müller 2019 =
_YEAR = r'(?:1[5-9]|20)\d{2}'
_SOURCE = re.compile(rf'(?<!\d){_YEAR}(?!\d)|\bo\.[ \t]*[JD]\.|https?://|\bISBN\b|\bdoi\b|\bAz\.|\bUrteil\b', re.IGNORECASE)
_ENGLISH_HEADING = re.compile(r'^[ \t]*(?:(?:\d+(?:\.\d+)*|[IVX]+)\.?[ \t]*)?(?:references|bibliography|works cited|literature cited|sources)[ \t]*:?[ \t]*(?:$|(?=\[\d+\]))', re.IGNORECASE | re.MULTILINE)
_CONTINUES = re.compile(r'[:,;–-][ \t]*$')  # The next line belongs to the same entry.
_IMPRINT = re.compile(r'(?:[^\n]{0,60}\b(?:\w*verlag|press|springer|beck|hrsg)\b[^\n]{0,60}|[^\n]{0,80}(?:ISBN|doi|https?://)[^\n]*|[^\n]{3,60},[ \t]*(?:19|20)\d{2}\.?)[ \t]*$', re.IGNORECASE)
_GERMAN = re.compile(r'\b(?:der|die|das|und|ist|nicht|werden|wird|eine|mit|für|von|dem|den|auf|auch|sich)\b', re.IGNORECASE)
_ENGLISH = re.compile(r'\b(?:the|and|of|is|are|was|were|this|that|with|for|from|which|not|be|on|by)\b', re.IGNORECASE)
_BEGIN = 800  # Characters below a heading in which a source must appear.
_PER_SOURCE = 400


def german_bibliography(text: str) -> Optional[str]:
    """The entries below the German heading of the bibliography, or None for an English text or without one."""
    text = text.replace('\r\n', '\n')
    strong = next((heading for heading in _STRONG_HEADING.finditer(text) if _lists_sources(text, heading.end())), None)
    # A weak word can head a chapter as well; the bibliography is the last one, perhaps in several lists.
    headings = [heading for heading in _WEAK_HEADING.finditer(text, 0, strong.start() if strong else len(text)) if _lists_entries(text, heading.end())]
    if strong:
        headings.append(strong)
    if not headings:
        return None
    start = headings[-1]
    for one, two in pairwise(reversed(headings)):
        if not _is_dense(text[two.end():one.start()]):
            break
        start = two
    before, body = text[:start.start()], text[start.end():]
    body = body[:_end(body)]
    if _is_english(before) or any(_lists_entries(text, heading.end()) for heading in _ENGLISH_HEADING.finditer(before)):
        return None
    if not strong and _ENGLISH_HEADING.search(body):
        return None
    return _clean(body)


def _is_english(text: str) -> bool:
    english = len(_ENGLISH.findall(text))
    return english > 0 and english >= len(_GERMAN.findall(text))


def _lists_sources(text: str, position: int) -> bool:
    lines = _lines(text[position:position + _BEGIN])
    # In the table of contents, a page number follows.
    return bool(lines) and not re.fullmatch(_PAGE, lines[0]) and bool(_SOURCE.search('\n'.join(lines)))


def _lists_entries(text: str, position: int) -> bool:
    """An entry comes first, and there are several or nothing else in the section."""
    begin = text[position:position + _BEGIN]
    lines = _lines(begin)
    if not lines or re.fullmatch(_PAGE, lines[0]) or not _ENTRY.match(lines[0]):
        return False
    sources = len(_SOURCE.findall(begin))
    if sources != 1:
        return sources > 1
    end = _end(begin)
    return end < min(_PER_SOURCE, len(begin)) or len(begin) < _PER_SOURCE


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _is_dense(text: str) -> bool:
    """Only entries, without a chapter in between."""
    return len(text) < _PER_SOURCE * (len(_SOURCE.findall(text)) + 1)


def _end(body: str) -> int:
    """Where another section begins. The word can also be the title of an entry, on a line of its own."""
    for end in _END.finditer(body):
        before = next((line for line in reversed(body[max(0, end.start() - 400):end.start()].splitlines()) if line.strip()), '')
        after = next((line for line in body[end.end():end.end() + 400].splitlines() if line.strip()), '')
        if not _CONTINUES.search(before) and not _IMPRINT.match(after):
            return end.start()
    return len(body)


def _clean(entries: str) -> str:
    """Without page numbers and the headings repeated on each page or for a kind of source."""
    kept, previous = [], ''
    for line in entries.splitlines():
        stripped = line.strip()
        is_page = re.fullmatch(_PAGE, stripped) and not re.fullmatch(_YEAR, stripped)
        if is_page or _RUNNING_HEADING.fullmatch(stripped) and not _CONTINUES.search(previous):
            continue
        kept.append(line)
        previous = stripped or previous
    return '\n'.join(kept)
