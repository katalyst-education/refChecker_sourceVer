"""Search in the text of PDF pages. Positions are shares of the page image (0..1, from the top left)."""

import re
import time
import unicodedata
from array import array
from functools import cached_property, lru_cache

from refchecker.utils import pdfium

_READING_SECONDS = 30
_MAX_CHARS = 3_000_000  # About 1,000 pages of a book.
_QUOTES = "\"'`´‘’‚‛“”„‟«»‹›"
_MIN_PART = 12  # A shorter part of a text would be found in other places, too.
_ACCENTS = "¨ˆ^~˜¯˘˙˚¸˝ˇ"


class PdfPages:
    """The pages of a PDF, read when they are needed. Ends early where the file cannot be read any further."""

    def __init__(self, path, max_pages=None):
        self._path = path
        self._pages = []
        count = pdfium.page_count(path)
        self._count = count if max_pages is None else min(count, max_pages)
        self._seconds = _READING_SECONDS
        self._chars = 0
        self._batch = 1  # Many texts are on the first pages, and reading the others takes time.

    def __iter__(self):
        index = 0
        while index < len(self._pages) or self._read_more():
            yield self._pages[index]
            index += 1

    def _read_more(self):
        if len(self._pages) >= self._count or self._seconds <= 0 or self._chars >= _MAX_CHARS:
            return False
        start = time.monotonic()
        try:
            stop = min(self._count, len(self._pages) + self._batch)
            batch, _out_of_time = pdfium.read_pages(self._path, len(self._pages), stop)
        except pdfium.PdfiumError:
            batch = []
        self._batch *= 2
        self._seconds -= time.monotonic() - start
        self._chars += sum(len(text or "") for text, _boxes in batch)
        self._pages += [PageText(text, boxes) for text, boxes in batch]
        if not batch:
            self._count = len(self._pages)
        return bool(batch)


class PageText:
    def __init__(self, text, boxes):
        self.readable = text is not None  # Nothing is known about the text of a damaged page.
        self._text = text or ""
        self._boxes = boxes
        self._searchable = None

    def search(self, needle):
        """Rectangles of all occurrences, one per line of text."""
        return [rect for start, end in self.find(needle) for rect in self.rects(start, end)]

    def find(self, needle):
        """(start, end) of all occurrences; the positions are for rects."""
        if self._searchable is None:
            self._searchable = _searchable(self._text)
        text, positions = self._searchable
        if "\0" in needle:  # A letter that could not be read when the text was extracted.
            needle = max(needle.split("\0"), key=len)
            if len(needle) < _MIN_PART:
                return []
        needle = _searchable(needle)[0]
        found = []
        start = text.find(needle) if needle else -1
        while start >= 0:
            end = start + len(needle)
            found.append((positions[start], positions[end - 1] + 1))
            start = text.find(needle, end)
        return found

    @cached_property
    def words(self):
        """(word, start, end) in reading order; the positions are for rects."""
        return [(word.group(), *word.span()) for word in re.finditer(r"\S+", self._text)]

    def rects(self, start, end):
        """Rectangles around a part of the text, one per line."""
        rects, new_line = [], True
        for index in range(start, end):
            if self._text[index] == "\n":
                new_line = True
            x0, y0, x1, y1 = self._boxes[4 * index:4 * index + 4]
            if x1 <= x0 or y1 <= y0 or self._text[index].isspace():
                continue
            if rects and not new_line:
                last = rects[-1]
                # Text next to it, or below it in a column of turned text.
                new_line = not (y0 < last[3] and y1 > last[1] or x0 < last[2] and x1 > last[0])
            if new_line:
                rects.append([x0, y0, x1, y1])
            else:
                rects[-1] = [min(last[0], x0), min(last[1], y0), max(last[2], x1), max(last[3], y1)]
            new_line = False
        return rects


def _searchable(text):
    """Text without case, accents, quotes, spaces and hyphens, and the position of each remaining character.

    Between two digits a space or hyphen stays: [1-2], [1 2] and [12] are different.
    """
    kept, positions, gap = [], array("I"), ""
    for position, char in enumerate(text):
        plain = _plain(char)
        if not plain:
            if _is_dash(char):
                gap = "-"
            elif char.isspace():
                gap = gap or " "
            continue
        if gap and kept and kept[-1].isdigit() and plain[0].isdigit():
            kept.append(gap)
            positions.append(position)
        gap = ""
        for part in plain:
            kept.append(part)
            positions.append(position)
    return "".join(kept), positions


def _is_dash(char):
    return unicodedata.category(char) == "Pd" or char == "−"


@lru_cache(maxsize=4096)
def _plain(char):
    if char.isspace() or _is_dash(char) or char in _QUOTES or char in _ACCENTS or unicodedata.category(char) in ("Cf", "Mn"):
        return ""
    if unicodedata.decomposition(char).startswith("<super>"):  # A raised 2 is not a 2.
        return char
    plain = unicodedata.normalize("NFKD", char.replace("ı", "i")).casefold()
    return "".join(part for part in plain if not unicodedata.combining(part) and not part.isspace())
