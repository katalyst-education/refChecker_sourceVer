"""Locate quoted citation fields while preserving the original source offsets."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class CitationSpan:
    """A source slice with half-open Python string offsets."""

    start: int
    end: int
    text: str


@dataclass(frozen=True)
class CitationParts:
    """Citation boundaries; absent fields have no reliable source span."""

    authors: CitationSpan | None = None
    title: CitationSpan | None = None
    publication_tail: CitationSpan | None = None
    # Set by grammars that read these fields while they locate the spans.
    author_names: tuple[str, ...] = ()
    year: int | None = None


_ENTRY_LABEL = re.compile(r'\s*\[\d{1,4}\]\s*')
_OPEN_BOUNDARIES = ',.;:([{'
_CLOSE_BOUNDARIES = ',.;:!?)]}”"'


def _span(source: str, start: int, end: int, *, citation_comma=False) -> CitationSpan:
    while start < end and source[start].isspace():
        start += 1
    while end > start and source[end - 1].isspace():
        end -= 1
    if citation_comma:
        while end > start and source[end - 1] == ',':
            end -= 1
        while end > start and source[end - 1].isspace():
            end -= 1
    return CitationSpan(start, end, source[start:end])


def _quote_context(source: str, index: int) -> tuple[str, str]:
    before = index - 1
    # An even backslash run leaves the following quote active. Read its
    # surrounding text across that run when deciding whether it opens.
    while before >= 0 and source[before] == '\\':
        before -= 1
    previous = source[before] if before >= 0 else ''
    following = source[index + 1] if index + 1 < len(source) else ''
    return previous, following


def _can_open(previous: str, following: str, *, allow_padding=False) -> bool:
    return bool(following and (allow_padding or not following.isspace())) and (
        not previous or previous.isspace() or previous in _OPEN_BOUNDARIES
    )


def _can_close(previous: str, following: str) -> bool:
    return bool(previous and not previous.isspace()) and (
        not following or following.isspace() or following in _CLOSE_BOUNDARIES
        or previous in _CLOSE_BOUNDARIES
    )


def parse_citation_boundaries(raw_text: str) -> CitationParts:
    """Split an author-first, quoted citation into source spans.

    Curly double quotes nest explicitly. Straight double quotes use their
    surrounding whitespace/punctuation to open and close nested quotations.
    Odd backslash runs escape quotes, including literal LaTeX accent commands.
    Quotes within words (such as ``M"uhleisen``) remain part of the source.
    Strongly delimited unquoted book entries use the shared fallback grammar.
    Incomplete quotations produce empty parts. Text and offsets always refer
    to the supplied string, including its original line breaks and typography.
    """
    label = _ENTRY_LABEL.match(raw_text)
    content_start = label.end() if label else len(raw_text) - len(raw_text.lstrip())
    stack = []
    opening = None
    escaped = False
    for index in range(content_start, len(raw_text)):
        character = raw_text[index]
        if character == '\\':
            escaped = not escaped
            continue
        is_escaped, escaped = escaped, False
        if is_escaped or character not in '“”"':
            continue
        previous, following = _quote_context(raw_text, index)
        if not stack:
            if index == content_start:
                previous = ''
            if character == '”' or not _can_open(previous, following, allow_padding=True):
                continue
            opening = index
            stack.append(character)
            continue
        if character == '“':
            stack.append(character)
        elif character == '”':
            if stack[-1] != '“':
                return CitationParts()
            stack.pop()
        elif stack[-1] == '"' and _can_close(raw_text[index - 1], following):
            stack.pop()
        elif _can_open(previous, following):
            stack.append(character)
        if stack:
            continue
        authors = _span(raw_text, content_start, opening, citation_comma=True)
        title = _span(raw_text, opening + 1, index, citation_comma=True)
        if title.text:
            return CitationParts(
                authors=authors if authors.text else None,
                title=title,
                publication_tail=CitationSpan(index + 1, len(raw_text), raw_text[index + 1:]),
            )
    from refchecker.utils.unquoted_books import parse_unquoted_book_boundaries
    return parse_unquoted_book_boundaries(raw_text)
