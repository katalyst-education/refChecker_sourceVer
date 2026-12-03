"""Conservative source boundaries for initialled, unquoted citations."""

import re


_LABEL = re.compile(r'\s*\[\d{1,4}\]\s*')
_PERSON = re.compile(r"^(?:[^\W\d_]\.\s*)+(?P<family>[^\W\d_][\w'’\-]*(?:\s+[\w'’\-]+){0,4})$", re.UNICODE)
_PARTICLES = {'de', 'del', 'der', 'den', 'van', 'von', 'da', 'dos', 'di', 'du', 'la', 'le'}
_ORGANIZATION = re.compile(
    r'\b(?:institute|institution|university|agency|committee|consortium|collaboration|'
    r'corporation|organization|organisation|department|centre|center|association|'
    r'foundation|society|council|laborator(?:y|ies)|bureau|office|team|group)\b', re.I,
)
_YEAR = re.compile(r'(?<!\d)(?:1\d{3}|2\d{3})(?!\d)')
_EDITION_TAIL = re.compile(
    r',\s*(?:(?:\d+(?:st|nd|rd|th|d)?|first|second|third|fourth|fifth)\s+(?:ed\.?|edition)\b|\d+\.\s*Aufl)', re.I,
)
_TITLE_STARTS_INITIALS = re.compile(r'^(?:[^\W\d_]\.\s*)+', re.UNICODE)
_BYLINE_SEPARATOR = re.compile(r'\s*[,;]\s*(?:and\s+)?|\s+(?:and|&)\s+', re.I)


def _personal_segment(value, *, allow_full_name=True):
    """Recognize a delimited person's name within a mixed contributor list."""
    value = value.strip(' ,;')
    if _ORGANIZATION.search(value):
        return False
    if _personal_name(value):
        return True
    if not allow_full_name:
        return False
    words = re.findall(r"[^\W\d_][\w'’\-]*", value, re.UNICODE)
    return len(words) >= 2 and all(word.casefold() in _PARTICLES or word[0].isupper() for word in words)


def _personal_boundaries(segments, separators):
    """Use explicit names and punctuation to bound mixed corporate bylines."""
    organization = any(_ORGANIZATION.search(part) for part in segments)
    return [_personal_segment(part, allow_full_name=(
        not organization
        or index > 0 and separators[index - 1][0].lstrip().startswith((',', ';'))
        or index < len(separators) and separators[index][0].lstrip().startswith((',', ';'))
        or index == 0 and not _ORGANIZATION.search(part)
    )) for index, part in enumerate(segments)]


def is_corporate_byline(value):
    """Recognize explicit organizational wording and joined acronym bylines."""
    if isinstance(value, dict):
        if str(value.get('type') or value.get('kind') or '').casefold() in {'organization', 'organisation', 'corporate'}:
            return True
        value = value.get('name') or value.get('display_name') or value.get('literal') or ''
    text = ' '.join(str(value or '').split()).strip(' ,.')
    if not text or re.search(r'https?://|\bdoi\s*:', text, re.I):
        return False
    if _ORGANIZATION.search(text):
        return not any(_personal_boundaries(_BYLINE_SEPARATOR.split(text), list(_BYLINE_SEPARATOR.finditer(text))))
    parts = re.split(r'\s+(?:and|&)\s+', text, flags=re.I)
    for part in parts:
        letters = ''.join(character for character in part if character.isalpha())
        acronym = len(letters) >= 2 and letters.isupper() and '.' not in part
        if not acronym:
            return False
    return True


def parse_corporate_author_list(value, parse_personal_names):
    """Parse mixed bylines while retaining conjunctions inside organizations.

    Return ``None`` for ordinary personal lists so their established parser
    remains authoritative. A corporate phrase can contain internal commas and
    conjunctions; clearly personal segments establish contributor boundaries.
    """
    if not isinstance(value, str):
        return None
    text = ' '.join(value.split()).strip(' ,;.')
    matches = list(_BYLINE_SEPARATOR.finditer(text))
    starts = [0] + [match.end() for match in matches]
    ends = [match.start() for match in matches] + [len(text)]
    segments = [text[start:end] for start, end in zip(starts, ends)]
    if not (_ORGANIZATION.search(text) or any(is_corporate_byline(part) for part in segments)):
        return None
    # Initialled names provide an explicit boundary. An organization can
    # contain title-case phrases joined with "and" (e.g. Care Excellence).
    # Full personal names remain usable when a comma/semicolon separates them.
    personal = _personal_boundaries(segments, matches)
    if not any(personal):
        return [text] if text else []
    authors = []
    index = 0
    while index < len(segments):
        if personal[index]:
            authors.extend(parse_personal_names(segments[index]))
            index += 1
            continue
        last = index
        while last + 1 < len(segments) and not personal[last + 1]:
            last += 1
        organization = text[starts[index]:ends[last]].strip(' ,;.')
        if organization:
            authors.append(organization)
        index = last + 1
    return authors


def _personal_name(value):
    value = re.sub(r'\s+et\s+al\.?$', '', value.strip(), flags=re.I)
    match = _PERSON.fullmatch(value)
    if not match:
        return False
    words = match['family'].split()
    return all(word.casefold() in _PARTICLES or word[0].isupper() for word in words)


def _author_prefix(value):
    value = value.strip(' ,')
    # A standalone year sentence ('H. Lim. 2024. Title ...') closes an ACM
    # byline. A longer prefix spans the title and venue; organisation words
    # in it ('... of the Association for Computational Linguistics') must not
    # turn it into a corporate author.
    if re.search(r'\.\s+(?:1\d{3}|2\d{3})[a-z]?\.(?:\s|$)', value):
        return False
    if parse_corporate_author_list(value, lambda part: [part]) is not None:
        return True
    value = re.sub(r'\s+et\s+al\.?$', '', value, flags=re.I)
    names = re.split(r'\s*,\s*(?:and\s+)?|\s+(?:and|&)\s+', value)
    return bool(names) and all(_personal_name(name) for name in names)


def _starts_with_glued_name(text):
    """True for "Sarah Smith.Title ...": a name run into the title without a space.

    The full stop then ends the author list, not a sentence of the title, so
    the title boundary is uncertain and is left to the targeted repair.
    """
    glued = re.match(r"([^.,;:]{3,60})\.(?=[^\W\d_]{2})", text)
    # The title then starts like a sentence ("Complex ..."); "ASP.NET" does not.
    if not glued or not (text[glued.end()].isupper() and text[glued.end() + 1].islower()):
        return False
    words = glued[1].split()
    # Given and family names: capitalised words, not acronyms.
    return 2 <= len(words) <= 4 and all(
        word[0].isupper() and not word.isupper()
        and re.fullmatch(r"[^\W\d_][^\W\d_'’\-]*", word) for word in words
    )


def _plausible_title(value):
    text = ' '.join(value.split()).strip(' ,.;')
    return len(text) >= 4 and any(character.isalpha() for character in text) and not (
        re.match(r'^(?:and|et\s+al|vol\.|pp?\.|https?://)\b', text, re.I)
        or _TITLE_STARTS_INITIALS.match(text) or _personal_name(text)
        or _starts_with_glued_name(text)
    )


def _publication_follows(value):
    text = ' '.join(value.split()).strip(' ,.;')
    year = _YEAR.search(text)
    if not year:
        return False
    before_year = text[:year.start()].strip(' ,;(')
    if not before_year:
        return True
    if re.match(r'^\d+(?:st|nd|rd|th|d)?\s+(?:ed\.?|edition)\b', before_year, re.I):
        return True
    # A publisher/location segment can include abbreviations. An additional
    # sentence leaves the end of a multi-sentence title open to interpretation.
    before_year = re.sub(r'\b(?:Inc|Ltd|Co|St)\.', '', before_year, flags=re.I)
    return '.' not in before_year and bool(re.search(r'[^\W\d_]', before_year))


def parse_unquoted_book_boundaries(raw_text):
    """Return exact spans for strongly delimited unquoted books or author-year URLs.

    Initialled author lists need a comma before the title and a publication
    year after it. Titles end at a publisher sentence, explicit edition label,
    or year delimiter. Ambiguous boundaries remain empty for targeted repair.
    """
    from refchecker.utils.citation_boundaries import CitationParts, CitationSpan

    if not isinstance(raw_text, str):
        return CitationParts()
    label = _LABEL.match(raw_text)
    start = label.end() if label else len(raw_text) - len(raw_text.lstrip())
    # Active quotation marks belong to the quotation parser. Literal accents
    # embedded in words keep their original characters and remain uncertain.
    if re.search(r'(?<![\w\\])["“”]', raw_text[start:]):
        return CitationParts()

    def span(left, right, punctuation=' ,.;'):
        while left < right and raw_text[left].isspace():
            left += 1
        while right > left and (raw_text[right - 1].isspace() or raw_text[right - 1] in punctuation):
            right -= 1
        return CitationSpan(left, right, raw_text[left:right])

    author_year = re.match(r'([^\n.]{2,120})\.\s*\((?:1\d{3}|2\d{3})\)\s+', raw_text[start:])
    if author_year and 'http' in raw_text[start + author_year.end():].casefold():
        author_end = start + author_year.end(1)
        title_start = start + author_year.end()
        end = re.search(r'\.\s+(?:\[Online\]|Available\s*:|https?://)', raw_text[title_start:], re.I)
        if end and _plausible_title(raw_text[title_start:title_start + end.start()]):
            title_end = title_start + end.start()
            return CitationParts(span(start, author_end), span(title_start, title_end),
                                 CitationSpan(title_end, len(raw_text), raw_text[title_end:]))

    possibilities = []
    for comma in re.finditer(',', raw_text[start:]):
        author_end = start + comma.start()
        if not _author_prefix(raw_text[start:author_end]):
            continue
        title_start = author_end + 1
        suffix = raw_text[title_start:]
        endings = [match.start() for match in re.finditer(r'\.\s+(?=\S)', suffix)]
        endings.extend(match.start() for match in _EDITION_TAIL.finditer(suffix))
        endings.extend(match.start() for match in re.finditer(r',\s*(?=(?:1\d{3}|2\d{3})(?!\d))', suffix))
        for relative_end in sorted(set(endings)):
            title_end = title_start + relative_end
            if _plausible_title(raw_text[title_start:title_end]) and _publication_follows(raw_text[title_end:]):
                possibilities.append(CitationParts(span(start, author_end), span(title_start, title_end),
                                                  CitationSpan(title_end, len(raw_text), raw_text[title_end:])))
                break
    return possibilities[0] if len(possibilities) == 1 else CitationParts()
