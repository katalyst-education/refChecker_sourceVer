"""Find the bibliography of a German text by its heading.

Used only if a document has no English bibliography heading, so that English
documents are read exactly as before. "Literatur", "Quellen" and "Anhang" are
also ordinary words: a heading must fill its line and an entry must follow it.
"""

import re
from typing import Optional

_NUMBER = r'(?:(?:\d+(?:\.\d+)*|[IVX]+|[A-Z])\.?[ \t]+)?'
_LITERATURE = r'(?:Literatur|Quellen|Referenz(?:en)?|Internetquellen|Online-?[Qq]uellen|Webquellen)'
_INDEX = (  # Words that are nothing but a heading.
    r'(?:(?:Literatur|Quellen|Referenz|Internetquellen)-?(?:verzeichnis|angaben|hinweise|liste|nachweise?)'
    r'|(?:Literatur|Quellen)-?[ \t]*(?:und|u\.|&)[ \t]*(?:Literatur|(?:Internet|Online)?-?[Qq]uellen)-?(?:verzeichnis|angaben)?'
    r'|(?:Verwendete|Zitierte|Benutzte)[ \t]+(?:Literatur|Quellen)|Verzeichnis[ \t]+der[ \t]+(?:\w+[ \t]+)?(?:Literatur|Quellen)'
    r'|Bibliogra(?:f|ph)ie)'
)
_HEADING = re.compile(rf'^[ \t]*{_NUMBER}(?:{_INDEX}|{_LITERATURE})[ \t]*:?[ \t]*$', re.IGNORECASE | re.MULTILINE)
_PAGE = r'(?:\d{1,4}|[ivxl]{1,6})'
_RUNNING_HEADING = re.compile(
    rf'[ \t]*(?:{_PAGE}[ \t]+(?:{_INDEX}|{_LITERATURE})|(?:{_INDEX}|{_LITERATURE})[ \t]*:?[ \t]*{_PAGE}|{_INDEX}:?)[ \t]*', re.IGNORECASE)
# An umlaut can be two or three characters in the text of a PDF.
_END = re.compile(
    rf'^[ \t]*{_NUMBER}(?:Anh(?:ang|.{{1,3}}nge)(?:[ \t]+(?:[A-Z]|[IVX]+|\d{{1,2}}))?(?:[ \t]*[:.–-][^\n]{{0,80}})?|Appendix\b[^\n]{{0,80}}'
    r'|(?:Abbildungs|Tabellen|Abk.{1,4}rzungs|Stichwort|Symbol|Formel|Anlagen|Sach|Personen)-?(?:verzeichnis|register)|Glossar|Danksagung|Lebenslauf'
    r'|(?:Eidesstattliche|Ehrenw.{1,4}rtliche)[ \t]+(?:Erkl.{1,4}rung|Versicherung)|(?:Selbst(?:st)?.{1,4}ndigkeits)?erkl.{1,4}rung'
    r'|Interessenkonflikte?|Korrespondenzadresse)[ \t]*$', re.IGNORECASE | re.MULTILINE)
_ENTRY = re.compile(
    r'\[[^\]\n]{1,20}\]|\(?\d{1,3}[.)][ \t]|\d{1,3}[ \t]+[^\W\d_]'  # [1], [Kur15], 1., (1)
    r'|[^\W\d_][\w’\'-]*(?:[ \t][^\W\d_][\w’\'-]*){0,3},[ \t]*[^\W\d_]'  # Kurzweil, Peter
    r'|[^\n]{3,80}\((?:19|20)\d{2}[a-z]?\)')  # Refactoring.Guru (2014)
_EVIDENCE = (r'(?<!\d)(?:19|20)\d{2}(?!\d)', r'https?://|\bdoi\b|\bISBN\b|\bISSN\b',
             r'verlag|zeitschrift|hrsg|auflage|\baufl\.|zugriff|abgerufen|\bS\.[ \t]*\d|\bBd\.|journal|proceedings|press\b|springer|et\sal')
_CONTINUES = re.compile(r'[:,;–-][ \t]*$')  # The next line belongs to the same entry.
_YEAR = re.compile(r'(?:19|20)\d{2}')


def german_bibliography(text: str) -> Optional[str]:
    """The entries below the first German bibliography heading that is followed by entries, or None."""
    for heading in _HEADING.finditer(text):
        begin = text[heading.end():heading.end() + 600]
        lines = (line.strip() for line in begin.splitlines())
        first = next((line for line in lines if line and not _HEADING.fullmatch(line)), '')
        if _ENTRY.match(first) and sum(bool(re.search(sign, begin, re.IGNORECASE)) for sign in _EVIDENCE) >= 2:
            body = text[heading.end():]
            return _clean(body[:_end(body)])
    return None


def _line_before(text: str, position: int) -> str:
    return next((line for line in reversed(text[max(0, position - 400):position].splitlines()) if line.strip()), '')


def _end(body: str) -> int:
    """Where another section begins. The word can also be the title of an entry, on a line of its own."""
    return next((end.start() for end in _END.finditer(body) if not _CONTINUES.search(_line_before(body, end.start()))), len(body))


def _clean(entries: str) -> str:
    """Without page numbers and the headings repeated on each page or for a kind of source."""
    kept, previous = [], ''
    for line in entries.splitlines():
        stripped = line.strip()
        if not _CONTINUES.search(previous):
            heading = _RUNNING_HEADING.fullmatch(stripped) or (re.match(r'\d', stripped) and _HEADING.fullmatch(stripped))
            if heading or re.fullmatch(_PAGE, stripped):
                continue
        elif re.fullmatch(r'\d{1,4}', stripped) and not _YEAR.fullmatch(stripped):
            continue
        kept.append(line)
        previous = stripped or previous
    return '\n'.join(kept)
