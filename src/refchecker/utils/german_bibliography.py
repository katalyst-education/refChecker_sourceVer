"""Find the bibliography of a German text by its heading.

An English text is never searched here, so that it is read as before. Some
headings are nothing but headings, such as "Literaturverzeichnis". "Literatur"
and "Quellen" are also ordinary words and need an entry right below them.
"""

import re
from itertools import pairwise
from typing import Iterable, Optional

_NUMBER = r'(?:(?:\d+(?:\.\d+)*|[IVX]+|[A-Z])\.?[ \t]+)?'
_STRONG = (
    r'(?:(?:Literatur|Quellen|Referenz|Internetquellen|Rechtsprechungs|Rechtsquellen|Entscheidungs|Urteils)-?(?:verzeichnis|angaben|hinweise|liste|nachweise?)'
    r'|(?:Literatur|Quellen)-?[ \t]*(?:und|u\.|&)[ \t]*(?:Literatur|(?:Internet|Online)?-?quellen)-?(?:verzeichnis|angaben)?'
    r'|(?:Verwendete|Zitierte|Benutzte)[ \t]+(?:Literatur|Quellen)|Verzeichnis[ \t]+der[ \t]+(?:\w+[ \t]+)?(?:Literatur|Quellen)'
    r'|Bibliogra(?:f|ph)ie)'
)
_WEAK = r'(?:(?:Prim.{1,3}r|Sekund.{1,3}r)?Literatur|Quellen|Referenz(?:en)?|(?:Internet|Online-?|Web)quellen)'
_PAGE = r'(?:\d{1,4}|[ivxl]{1,6})'
_STRONG_HEADING = re.compile(rf'^[ \t]*{_NUMBER}{_STRONG}[ \t]*(?::[ \t]*)?$', re.IGNORECASE | re.MULTILINE)
_WEAK_HEADING = re.compile(rf'^[ \t]*{_NUMBER}{_WEAK}[ \t]*(?::[ \t]*)?$', re.IGNORECASE | re.MULTILINE)
_RUNNING_HEADING = re.compile(
    rf'(?:{_PAGE}[ \t]+(?:{_STRONG}|{_WEAK})|(?:{_STRONG}|{_WEAK})[ \t]*(?::[ \t]*)?{_PAGE}|{_NUMBER}{_STRONG}:?|\d[\d.]*[ \t]+{_WEAK}:?)', re.IGNORECASE)
# An umlaut can be two or three characters in the text of a PDF.
_END = re.compile(
    rf'^[ \t]*{_NUMBER}(?:(?:Anh(?:ang|.{{1,3}}nge)|Anlagen?|Appendix)(?:[ \t]+(?:[A-Z]|[IVX]+|\d{{1,2}})\b[^\n]{{0,80}}|[ \t]*[:.–-][^\n]{{0,80}})?'
    r'|(?:Anhangs?|Abbildungs|Tabellen|Abk.{1,4}rzungs|Stichwort|Symbol|Formel|Anlagen|Sach|Personen)-?(?:verzeichnis|register)|Glossar|Danksagung|Lebenslauf'
    r'|(?:Eidesstattliche|Ehrenw.{1,4}rtliche)[ \t]+(?:Erkl.{1,4}rung|Versicherung)|(?:Selbst(?:st)?.{1,4}ndigkeitserkl.{1,4}rung[^\n]{0,30}|Erkl.{1,4}rung(?:en)?)'
    r'|Interessenkonflikte?|Korrespondenzadresse)(?:[ \t]+\d{1,4})?[ \t]*$', re.IGNORECASE | re.MULTILINE)
_WORD = r'[^\W\d_][\w’\'.-]*'
_ENTRY = re.compile(
    r'[-–•▪][ \t]+\S|\[[^\]\n]{1,20}\]|\(?\d{1,3}[.)]?[ \t]+\S|https?://'  # [1], [Kur15], 1., footnote
    rf'|{_WORD}(?:[ \t]+(?:{_WORD}|&|/)){{0,6}}[ \t]*(?:[,:(\t]|(?:1[5-9]|20)\d{{2}}[a-z]?[ \t]*[=:,.])')  # Kurzweil, Peter / Müller (2019) / Beispiel AG: / BGH, Urteil / Müller 2019 =
_YEAR = r'(?:1[5-9]|20)\d{2}'
_SOURCE = re.compile(rf'(?<!\d){_YEAR}(?!\d)|\bo\.[ \t]*[JD]\.|https?://|\bISBN\b|\bdoi\b|\bAz\.|\bUrteil\b', re.IGNORECASE)
_SENTENCE = re.compile(rf'[^\n]{{0,60}}\({_YEAR}[a-z]?(?:,[^)\n]*)?\)[ \t]+(?!in\b)[a-zäöü]{{2}}')  # Müller (2019) beschreibt ...
_KIND = re.compile(r'\w*(?:literatur|quellen|artikel|monogra(?:f|ph)ien|bücher|aufsätze|beiträge|zeitschriften|sammelbände|gesetze)[ \t]*:?', re.IGNORECASE)
_PAGE_FOLLOWS = re.compile(r'(?:\b(?:S|pp?|Nr|Bd|Vol)\.|\d[ \t]*[–-])$')
_CONTINUES = re.compile(r'[:,;–-][ \t]*$')  # The next line belongs to the same entry.
_AWAITS_TITLE = re.compile(rf'[^\W\d][^\n\d.:,(]*(?:\.[ \t]*)?(?<=[ \t])\({_YEAR}[a-z]?\)\.?[ \t]*$')  # Ministerium für Bildung. (2022).
_IMPRINT = re.compile(r'(?:[^\n]{0,60}\b(?:\w*verlag|press|springer|beck|hrsg|gruyter|suhrkamp|reclam|nomos|beltz|hanser)\b[^\n]{0,60}|[^\n]{0,80}(?:ISBN|doi:)[^\n]*|[^\n]{3,80}https?://[^\n]*|[^\n]{3,60},[ \t]*(?:19|20)\d{2}\.?)[ \t]*$', re.IGNORECASE)
_GERMAN = re.compile(r'\b(?:der|die|das|und|ist|nicht|werden|wird|eine|mit|für|von|dem|den|auf|auch|sich)\b', re.IGNORECASE)
_ENGLISH = re.compile(r'\b(?:the|and|of|is|are|was|were|this|that|with|for|from|which|not|be|on|by)\b', re.IGNORECASE)
# Verbs and pronouns: real texts have 5 to 15 of them per 1,000 characters, lists of sources up to 4.
# Without "was" and "it", which are "what" and information technology in German titles.
_PROSE = re.compile(
    r'\b(?:ist|sind|war|wird|werden|wurden?|nicht|auch|sich|dass|kann|können|hat|haben|is|are|were|be|been|that|this|which|we|have|has)\b', re.IGNORECASE)
# The university and at least one more line, such as the faculty; a university alone can end an entry.
_LETTERHEAD = re.compile(rf'\n[ \t]*{_PAGE}[ \t]*\n(?:[ \t]*\n)*[^\n]*\b(?:Universität|Hochschule)\b(?:[^\n]*[^\n.])?\n(?:(?:[ \t]*\n)+(?=[ \t]*(?:Fakultät|Fachbereich)\b))?[^\n]*\S[^\n]*\n(?:[^\n]*\n){{0,7}}\Z')
_BEGIN = 800  # Characters below a heading in which a source must appear.
_SECTION = 2000  # Enough to tell a list from a text.
_PER_SOURCE = 400


def german_bibliography(text: str, english_headings: Iterable[int] = ()) -> Optional[str]:
    """The entries below the German heading of the bibliography, or None for an English text or without one.

    english_headings are the positions right after possible English headings.
    If one of them has entries below, the bibliography is the English one.
    """
    english = [position - text.count('\r\n', 0, position) for position in english_headings]
    text = text.replace('\r\n', '\n')
    # The table of contents has the same heading, with the introduction below it.
    strong = next((heading for heading in _STRONG_HEADING.finditer(text) if _lists_sources(text, heading.end())), None)
    # A weak word can head a chapter as well; the bibliography is the last one, perhaps in several lists.
    headings = [heading for heading in _WEAK_HEADING.finditer(text, 0, strong.start() if strong else len(text)) if _lists_entries(text, heading.end())]
    if strong:
        headings.append(strong)
    if not headings:
        return None
    start = headings[-1]
    for one, two in pairwise(reversed(headings)):
        gap = text[two.end():one.start()]
        if not _is_dense(gap[:_end(gap)]):  # A list that ends before an appendix is the main one.
            break
        start = two
    before, body = text[:start.start()], text[start.end():]
    body = body[:_end(body)]
    letterhead = _LETTERHEAD.search(body[-400:])
    if letterhead and not _SOURCE.search(letterhead.group()):
        body = body[:len(body) - len(letterhead.group())]
    is_certain = strong and _begins_with_entry(_lines(body)) and _is_dense(body[:_SECTION])
    until = start.start() if is_certain else start.end() + len(body)
    if _is_english(before) or any(position <= until and _lists_entries(text, position) for position in english):
        return None
    return _clean(body)


def _is_english(text: str) -> bool:
    english = len(_ENGLISH.findall(text))
    return english > 0 and english >= len(_GERMAN.findall(text))


def _lists_sources(text: str, position: int) -> bool:
    begin = _section(text, position)
    lines = _lines(begin)
    return bool(lines) and not re.fullmatch(_PAGE, lines[0]) and not _is_prose(begin) and bool(_SOURCE.search(begin))


def _lists_entries(text: str, position: int) -> bool:
    """An entry comes first, and there are several or nothing else in the section."""
    begin = text[position:position + _BEGIN]
    lines = _lines(begin)
    if not _begins_with_entry(lines):
        return False
    sources = len(_SOURCE.findall(begin))
    if sources != 1:
        return sources > 1 and not _is_prose(_section(text, position))
    end = _end(begin)
    return end < min(_PER_SOURCE, len(begin)) or len(begin) < _PER_SOURCE


def _begins_with_entry(lines: list[str]) -> bool:
    if len(lines) > 1 and _KIND.fullmatch(lines[0]):
        lines = lines[1:]
    return bool(lines) and not re.fullmatch(_PAGE, lines[0]) and bool(_ENTRY.match(lines[0])) and not _SENTENCE.match(lines[0])


def _section(text: str, position: int) -> str:
    begin = text[position:position + _SECTION]
    return begin[:_end(begin)]


def _is_prose(text: str) -> bool:
    """Titles can contain such words as well, one or two in each entry."""
    words = len(_PROSE.findall(text))
    return words > max(3, len(text) / 200) and words > 2 * sum(
        bool(_SOURCE.search(line)) and (_begins_with_entry([line]) or bool(_IMPRINT.fullmatch(line))) for line in _lines(text))


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _is_dense(text: str) -> bool:
    """Only entries, without a chapter in between."""
    return len(text) < _PER_SOURCE * (len(_SOURCE.findall(text)) + 1) and not _is_prose(text)


def _end(body: str) -> int:
    """Where another section begins. The word can also be the title of an entry, on a line of its own."""
    for end in _END.finditer(body):
        before = next((line for line in reversed(body[max(0, end.start() - 400):end.start()].splitlines()) if line.strip()), '')
        after = next((line for line in body[end.end():end.end() + 400].splitlines() if line.strip()), '')
        if not _CONTINUES.search(before) and not _AWAITS_TITLE.match(before.strip()) and not _IMPRINT.match(after):
            return end.start()
    return len(body)


def _clean(entries: str) -> str:
    """Without page numbers and the headings repeated on each page or for a kind of source."""
    kept, previous = [], ''
    for line in entries.splitlines():
        stripped = line.strip()
        is_page = re.fullmatch(_PAGE, stripped) and not re.fullmatch(_YEAR, stripped) and not _PAGE_FOLLOWS.search(previous)
        if is_page or _RUNNING_HEADING.fullmatch(stripped) and not _CONTINUES.search(previous):
            continue
        kept.append(line)
        previous = stripped or previous
    return '\n'.join(kept)
