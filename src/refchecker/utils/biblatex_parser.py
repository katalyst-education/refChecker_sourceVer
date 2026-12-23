#!/usr/bin/env python3
"""
Biblatex format parser utility

Handles parsing of biblatex .bbl format references like:
[1] Author et al. "Title". In: Venue. Year.
[43] Shishir G. Patil, Tianjun Zhang, Xin Wang, and Joseph E. Gonzalez. 
     Gorilla: Large Language Model Connected with Massive APIs. 2023. arXiv: 2305.15334 [cs.CL].
"""

import re
import logging
from typing import List, Dict, Any
from refchecker.utils.citation_boundaries import parse_citation_boundaries
from refchecker.utils.citation_urls import strip_citation_url_punctuation
from refchecker.utils.inverted_bylines import prefer_inverted_byline
from refchecker.utils.publication_fields import PUBLICATION_FIELDS, parse_publication_tail, publication_tail
from refchecker.utils.book_editions import EDITION_LABEL
from refchecker.utils.text_normalization import (
    normalize_wrapped_hyphens, repair_pdf_reference_glue, split_title_work_notes, title_thesis_type,
)
from refchecker.utils.unquoted_books import parse_corporate_author_list
from refchecker.utils.web_citations import without_access_note
from refchecker.utils.bibliography_dates import plausible_bibliography_year

logger = logging.getLogger(__name__)

# Bibliography styles use a dash rule for the complete preceding author list.
_REPEATED_AUTHOR_PREFIX = re.compile(r'^\s*(?:[\u2013\u2014\u2015]+|-{2,}|_{3,})\s*[,.]\s*')


_NON_VENUE_TAIL = re.compile(
    r'dissertation|thesis|masterarbeit|diplomarbeit|tech\.\s*rep|technical report|patent|preprint|'
    r'https?://|www\.|\[online\]|arxiv|\bdoi\b|available', re.IGNORECASE,
)
_TAIL_YEAR = re.compile(r'(?<![\w.\-/])(?:1[5-9]|20)\d{2}(?![\w\-/])')
# 'ICML 2019, pages 1–9', '64, no. 7 (2000): 4–28' or '2021;372:n71', but neither a page range nor a volume.
_YEAR_BESIDE_LOCATORS = re.compile(r'(?<![\w.\-–/:])(?:19|20)\d{2}(?![\w\-–/]|\s*[(:]\s*\w?\d|\s*[-–])')
# An arXiv identifier, link or DOI with the characters glued to it, except for a date in brackets or '#'.
_IDENTIFIER = re.compile(
    r'(?:\barXiv\s*:\s*|\barxiv\.org/)[\w.\-/]+'
    r'|(?:https?://|\bwww\.|\b10\.\d{4,9}/)\S+?'
    r'(?=\((?:19|20)\d{2}\)[.,;]?(?:\s|$)|#(?:19|20)\d{2}#|\s|$)', re.IGNORECASE,
)
# Text glued to the full stop behind a DOI: a label ('PMID:', 'https:'), or a
# capitalised word before further words. 'OASIcs.Tokenomics.2019.1' is one DOI.
_GLUED_TO_DOI = r'(?-i:[A-Za-z]+:|[A-Z][A-Za-z]+(?=\s+\w|,\s+[A-Z][a-z])|PMC\d)'
# A suffix continues after a full stop, or after a line break before digits.
_DOI = re.compile(rf'DOI\s*:\s*(10\.\d+/[^\s.]+(?:\.(?:(?!{_GLUED_TO_DOI})[^\s.]+|\s+\d+))*)', re.IGNORECASE)


def _venue_before_year(tail: str) -> str:
    """Return the venue of a quoted-title entry whose tail is "Venue, year[, note]".

    Entries without volume or page labels carry no locator to anchor the venue,
    and a note printed after the year ("in press", an annotation) used to hide
    it completely. Only a single plain phrase before the first year qualifies;
    theses, reports, patents and links are left to their own handling.
    """
    tail = ' '.join((tail or '').split())
    year = _TAIL_YEAR.search(tail)
    if not year:
        return ''
    venue = re.sub(r'^[\s,.;]*(?:in\s*:?\s+)?', '', tail[:year.start()], flags=re.IGNORECASE).strip(' ,;')
    if not re.fullmatch(r"[^\W\d_][^.;()\[\]\u201c\u201d\"]{2,119}", venue) or _NON_VENUE_TAIL.search(venue):
        return ''
    return venue


# 'Nature 521(7553), 436–444 (2015)' up to the end of the entry or its link.
_JOURNAL_VOLUME_PAGES_YEAR = re.compile(
    r"[\s.]*(?P<journal>[A-Za-z][A-Za-z &'’-]+[A-Za-z])"
    r' (?!(?:1[5-9]|20)\d{2}\b)\d{1,4}(?:\(\d{1,5}\))?, [A-Za-z]{0,4}\d+(?:[-–—][A-Za-z]{0,4}\d+)?'
    r' \((?:1[5-9]|20)\d{2}\)\.?(?:$| (?=doi\b|https?://))', re.IGNORECASE,
)
# A longer name counts as written out in full only with one of these words.
_FULL_JOURNAL_NAME = re.compile(
    r'[A-Za-z]+|.*\b(?:Annals|Bulletin|Communications|Journal|Lancet|Letters|Magazine|Nature|PLoS|'
    r'Quarterly|Reports|Research|Reviews?|Science|Transactions)\b.*', re.IGNORECASE,
)
_NOT_A_JOURNAL = re.compile(
    r'^an?\b|\b(?:in|proceedings|conference|symposium|workshop|session|press|springer|report|paper|abstract|part|'
    r'chapter|section|series|supplement|vol|kapitel|teil|band|heft|tagungsband|book|lecture|'
    r'figure|table|erratum|elsevier|mathematics studies)\b|^(?:bulletin|science china)$',  # "Science China" is printed without its section
    re.IGNORECASE,
)


def _journal_before_volume(tail: str) -> str:
    """Return the written-out journal of a tail that reads "Journal volume(issue), pages (year)".

    An abbreviation, an acronym or a book series can differ from the deposited
    name of a correctly cited work, so these stay unread like any other ending.
    """
    match = _JOURNAL_VOLUME_PAGES_YEAR.match(' '.join((tail or '').split()))
    journal = match['journal'] if match else ''
    if (not _FULL_JOURNAL_NAME.fullmatch(journal) or journal.isupper()
            or _NOT_A_JOURNAL.search(journal) or _NON_VENUE_TAIL.search(journal)):
        return ''
    return journal


def _handle_hyphenated_line_breaks(content: str) -> str:
    """
    Intelligently handle hyphenated words split across lines.
    
    Distinguishes between:
    - Syllable breaks: "Christo-\npher" -> "Christopher" (remove hyphen)
    - Compound words: "Browser-\nassisted" -> "Browser-assisted" (keep hyphen)
    
    Args:
        content: Text content with potential hyphenated line breaks
        
    Returns:
        Content with appropriate hyphen handling
    """
    return normalize_wrapped_hyphens(content, join=_is_syllable_break)


def _is_syllable_break(before_word: str, after_word: str) -> bool:
    """
    Determine if a hyphen represents a syllable break vs compound word.
    
    Args:
        before_word: Word part before the hyphen
        after_word: Word part after the hyphen
        
    Returns:
        True if this appears to be a syllable break, False if compound word
    """
    # A capital after the break can begin the second part of a compound name.
    if after_word[0].isupper():
        return False

    # Convert to lowercase for analysis
    before_lower = before_word.lower()
    after_lower = after_word.lower()
    
    # Common patterns that indicate syllable breaks (should remove hyphen)
    syllable_break_patterns = [
        # Name patterns - first part looks like truncated first name, second part like surname
        (len(before_lower) <= 8 and before_word[0].isupper() and 
         len(after_lower) >= 3 and after_word[0].islower()),
        
        # Common word ending/beginning patterns for syllable breaks
        (before_lower.endswith(('ing', 'tion', 'sion', 'ness', 'ment', 'ful', 'less', 'ity', 'ies', 'ly', 'ed')) and
         len(after_lower) <= 4),
        
        # Short title-cased name fragments, e.g. "Auth-or".
        (before_word[0].isupper() and len(before_lower) <= 4 and len(after_lower) <= 4),
        
        # Common prefixes that typically form single words/suffixes
        (before_lower in ['pre', 'post', 'anti', 'co', 'sub', 'out', 'up', 'non', 'dis', 'mis', 'un', 'in', 're'] or
         after_lower.startswith(('ing', 'ed', 'er', 'est', 'ly', 'ness', 'ment', 'ful', 'less', 'ism', 'ist', 'ity'))),
    ]
    
    # Common patterns that indicate compound words (should keep hyphen)
    compound_word_patterns = [
        # Both parts are substantial words (likely compound)
        (len(before_lower) >= 5 and len(after_lower) >= 5),
        
        # Technical/academic compound words
        (before_lower in ['browser', 'question', 'self', 'multi', 'cross', 'inter', 'state', 'real', 'end'] or
         after_lower in ['assisted', 'answering', 'aware', 'based', 'driven', 'oriented', 'time', 'world', 'user']),
        
        # Common compound word patterns
        (before_lower.endswith('er') and len(before_lower) >= 4 and len(after_lower) >= 6),
        
    ]
    
    # Check compound word patterns first (more specific)
    for pattern in compound_word_patterns:
        if pattern:
            return False  # Keep hyphen (compound word)
            
    # Check syllable break patterns
    for pattern in syllable_break_patterns:
        if pattern:
            return True  # Remove hyphen (syllable break)
    
    # Default: if uncertain, lean towards compound word to preserve meaning
    # This is safer than incorrectly joining compound words
    return False


def has_biblatex_marker(text: str) -> bool:
    return 'biblatex auxiliary file' in text


def detect_biblatex_format(text: str) -> bool:
    """
    Detect if text contains biblatex .bbl format references
    
    Args:
        text: Text to analyze
        
    Returns:
        True if biblatex format detected, False otherwise
    """
    # Look for biblatex patterns like [1] Author. "Title". 
    # This is different from BibTeX (@article{}) and standard numbered lists
    
    # Must have the biblatex auxiliary file marker or numbered reference pattern
    has_numbered_refs = bool(re.search(r'^\[\d+\]\s+[A-Z]', text, re.MULTILINE))
    return has_biblatex_marker(text) or has_numbered_refs


def _validate_parsing_quality(references: List[Dict[str, Any]]) -> bool:
    """
    Validate that biblatex parsing results are of acceptable quality.
    If quality is poor, we should fallback to LLM parsing instead.
    
    Args:
        references: List of parsed reference dictionaries
        
    Returns:
        True if parsing quality is acceptable, False if should fallback to LLM
    """
    if not references:
        return False
    
    # Count problematic entries
    unknown_authors = 0
    unknown_titles = 0
    total_entries = len(references)
    
    for ref in references:
        authors = ref.get('authors', [])
        title = ref.get('title', '')
        
        # Check for "Unknown Author" entries
        if not authors or authors == ['Unknown Author']:
            unknown_authors += 1
        
        # Check for "Unknown Title" entries  
        if not title or title == 'Unknown Title':
            unknown_titles += 1
    
    # Calculate failure rates
    author_failure_rate = unknown_authors / total_entries
    title_failure_rate = unknown_titles / total_entries
    
    # Quality thresholds - if more than 20% of entries have parsing failures,
    # fallback to LLM which is more robust
    MAX_ACCEPTABLE_FAILURE_RATE = 0.2
    
    if author_failure_rate > MAX_ACCEPTABLE_FAILURE_RATE:
        logger.debug(f"Biblatex parsing quality poor: {author_failure_rate:.1%} unknown authors (>{MAX_ACCEPTABLE_FAILURE_RATE:.0%}). Falling back to LLM.")
        return False
        
    if title_failure_rate > MAX_ACCEPTABLE_FAILURE_RATE:
        logger.debug(f"Biblatex parsing quality poor: {title_failure_rate:.1%} unknown titles (>{MAX_ACCEPTABLE_FAILURE_RATE:.0%}). Falling back to LLM.")
        return False
    
    logger.debug(f"Biblatex parsing quality acceptable: {author_failure_rate:.1%} unknown authors, {title_failure_rate:.1%} unknown titles")
    return True


def parse_biblatex_references(text: str, *, read_inverted_bylines: bool = True) -> List[Dict[str, Any]]:
    """
    Parse biblatex formatted references into structured format
    
    Args:
        text: String containing biblatex .bbl entries
        read_inverted_bylines: Whether 'Surname, I.' bylines are read by their name grammar
        
    Returns:
        List of structured reference dictionaries, or empty list if 
        parsing quality is poor (to trigger LLM fallback)
    """
    from refchecker.utils.text_utils import parse_authors_with_initials, clean_title
    from refchecker.utils.doi_utils import construct_doi_url, is_valid_doi_format
    
    if not text or not detect_biblatex_format(text):
        return []
    
    references = []
    
    # First split by entries to handle them individually
    # This is more robust than a single regex for the entire text
    # Use ^ to ensure we only match entries at start of line (bibliography entries)
    entry_starts = []
    for match in re.finditer(r'^\[(\d+)\]', text, re.MULTILINE):
        entry_starts.append((int(match.group(1)), match.start(), match.end()))
    
    # The next source offset is only meaningful in document order. Labels can
    # repeat or be out of order, even when the entries otherwise look valid.
    matches = []
    for i, (entry_num, start, end) in enumerate(entry_starts):
        # Find the content between this entry and the next (or end of text)
        if i + 1 < len(entry_starts):
            next_start = entry_starts[i + 1][1]
            raw_content = text[end:next_start].strip()
        else:
            # Last entry - take everything to end, but be smart about stopping
            remaining = text[end:].strip()
            # Stop at obvious document structure markers
            stop_patterns = [
                r'\n\d+\n',  # Page numbers
                r'\nChecklist\n',
                r'\nA Additional Details',
                r'\nAppendix',
                r'\n\d+\. For all authors',
            ]
            
            min_stop = len(remaining)
            for pattern in stop_patterns:
                match = re.search(pattern, remaining)
                if match and match.start() < min_stop:
                    min_stop = match.start()
            
            raw_content = remaining[:min_stop].strip()
        
        # Clean up content - handle cases where entry might be incomplete or malformed
        if raw_content:
            # Remove stray closing brackets or incomplete markers
            content = raw_content
            # Remove trailing "]" if it's the only thing on the last line
            lines = content.split('\n')
            if len(lines) > 1 and lines[-1].strip() == ']':
                content = '\n'.join(lines[:-1]).strip()
            elif content.strip() == ']':
                # If content is only "], skip this entry as it's incomplete
                continue
            
            matches.append((entry_num, content))
    
    for entry_num, content in matches:
        
        if not content:
            continue
        
        # The content should already be clean from the improved extraction
        # Just do minimal cleaning - remove any obvious appendix content but don't be too aggressive
        
        # Debug logging for specific entries
        if entry_num == 74:
            logger.debug(f"Entry [74] content being parsed: {repr(content[:200])}...")
        
        # Parse the biblatex entry content
        parsed_ref = parse_biblatex_entry_content(
            str(entry_num), content, read_inverted_bylines=read_inverted_bylines)
        
        # Debug logging for results
        if entry_num == 74 and parsed_ref:
            logger.debug(f"Entry [74] parsing result: title={repr(parsed_ref.get('title'))}, authors={len(parsed_ref.get('authors', []))}")
        
        if parsed_ref:
            # Resolve ditto authors from adjacent source entries before the
            # quality gate. Keep raw_text and entry identity exactly as cited.
            if (
                _REPEATED_AUTHOR_PREFIX.match(content)
                and references
                and references[-1]['entry_number'] == entry_num - 1
            ):
                previous_authors = references[-1].get('authors') or []
                if previous_authors and previous_authors != ['Unknown Author']:
                    parsed_ref['authors'] = list(previous_authors)
            references.append(parsed_ref)
    
    logger.debug(f"Extracted {len(references)} biblatex references")
    
    # Validate parsing quality - if poor, return empty list to trigger LLM fallback
    if not _validate_parsing_quality(references):
        return []
    
    return references


def parse_biblatex_entry_content(
    entry_num: str, content: str, *, read_inverted_bylines: bool = True,
) -> Dict[str, Any]:
    """
    Parse the content of a single biblatex entry
    
    Args:
        entry_num: The reference number (e.g., "1", "43")
        content: The full content after the [number]
        read_inverted_bylines: Whether a 'Surname, I.' byline is read by its name grammar
        
    Returns:
        Dictionary with parsed entry data
    """
    from refchecker.utils.text_utils import clean_title, clean_title_basic, parse_authors_with_initials
    from refchecker.utils.doi_utils import construct_doi_url, is_valid_doi_format
    
    # Initialize default values
    title = ""
    authors = []
    year = None
    journal = ""
    doi = ""
    url = ""
    
    # Normalize whitespace and remove line breaks
    # Handle hyphenated words split across lines with intelligence to distinguish
    # between syllable breaks (remove hyphen) and compound words (keep hyphen)
    raw_content = content
    # Restore spaces and umlauts the PDF text layer dropped before any field is read.
    content = repair_pdf_reference_glue(content)
    content = _handle_hyphenated_line_breaks(content)
    # Then normalize all other whitespace
    content = re.sub(r'\s+', ' ', content.strip())

    book_style_authors_text = ""
    book_style_match = re.search(
        r'^((?:[A-Z]\.\s*){1,5}[A-Z][A-Za-z\'-]+(?:\s+[A-Z][A-Za-z\'-]+)*),'
        r'\s*([A-Z][^.]{8,}?)\.\s+([^,]{3,}),\s+((?:19|20)\d{2})\.\s*$',
        content,
    )
    if book_style_match:
        book_style_authors_text = book_style_match.group(1).strip()
        title = clean_title(book_style_match.group(2).strip())
        journal = book_style_match.group(3).strip()
        year = int(book_style_match.group(4))
    elif edition_book := re.match(
        rf'^([^"\u201c\u201d]+),\s+([^,"\u201c\u201d]+?),\s*(?={EDITION_LABEL})',
        content, re.IGNORECASE,
    ):
        book_style_authors_text = edition_book[1].strip()
        title = clean_title(edition_book[2].strip())
    quoted_parts = parse_citation_boundaries(content)
    if read_inverted_bylines:
        # A full stop after an initial does not end a 'Surname, I.' byline.
        quoted_parts = prefer_inverted_byline(content, quoted_parts)
    
    # Pattern matching for different biblatex formats:
    
    # 1. Try to extract title - can be in quotes or as capitalized text after authors
    if quoted_parts.title:
        title = clean_title_basic(quoted_parts.title.text)
    elif not title:
        # If no quoted title, look for title after author names
        # Pattern: "FirstAuthor et al. Title Goes Here. Year." or "Author. Title. Year."
        # Order matters: more specific patterns first
        title_patterns = [
            # Pattern for unquoted books: "Author1 and Author2, Title: Subtitle. Location: Publisher, Year."
            r'(?:and\s+[A-Z][^,]*),\s+([A-Z][^.]*?:\s*[^.]*?)\.\s+[A-Z][^:]*:\s*[^,]*,\s*\d{4}',
            r'[A-Z][^.]+\.\s*([A-Z][^.]*?)\.\s*(?:https?://|arXiv:|\d{4})',  # "Authors. Title. URL/arXiv/Year" (flexible spacing) - MOST SPECIFIC
            r'\.([A-Z][A-Za-z\s]+(?:\?|!)?)\.?\s+\d{4}',  # ".Title. Year" - for cases where authors end without space
            r'[A-Z][a-z]+\.([A-Z][A-Za-z\s\-&]+?)\.\s+\d{4}',  # "Name.Title. Year" - missing space after period
            r'[A-Z][a-z]+(?:\s+et\s+al)?\.?\s+([A-Z][^.]*?)\.\s+\d{4}',  # "Author et al. Title. Year" - LESS SPECIFIC
            r'(?:[A-Z][a-z]+,?\s+)+([A-Z][^.]*?)\.\s+\d{4}',  # "Name, Name. Title. Year"
            r'\b([A-Z][A-Za-z\s\-0-9]+)\s+\.\s+https',  # "Title . https" - handle space before period
        ]
        
        for pattern in title_patterns:
            title_match = re.search(pattern, content)
            if title_match:
                potential_title = title_match.group(1)
                # Make sure it looks like a title and not author names
                # Be more specific about author name patterns - should be "Surname, Initial" not "Word, Word"
                author_like_pattern = r'^[A-Z][a-z]+,\s*[A-Z]\.?$'  # "Smith, J." or "Smith, J"
                multi_word_author = r'^[A-Z][a-z]+,\s*[A-Z][a-z]+$'  # "Smith, John" - but still reject this
                
                is_author_like = (re.match(author_like_pattern, potential_title) or 
                                re.match(multi_word_author, potential_title))
                
                if len(potential_title) > 2 and not is_author_like:
                    title = clean_title(potential_title)
                    break
    
    tail = quoted_parts.publication_tail.text if quoted_parts.title else publication_tail(content, title)
    publication, ambiguous = parse_publication_tail(tail)
    if book_style_match:
        publication.setdefault('publisher', journal)

    # 2. Extract year - prioritize publication-tail dates over title and locator digits.
    year_patterns = [
        r'\((\d{4})\)',  # Year in parentheses like "(2024)" - most reliable
        r'\b(\d{4})\.$',  # Year at end of sentence like "2024."
        r'\b(20\d{2})\b',  # Recent years (2000-2099) - avoid ArXiv IDs like "2403"
        r'\b(\d{4})\b',  # Any 4-digit number as fallback
    ]
    
    if quoted_parts.year:
        # A date printed between byline and title is the publication date.
        year = quoted_parts.year
    elif 'year' in publication:
        year = publication['year']
    has_locators = any(field in publication or field in ambiguous for field in PUBLICATION_FIELDS[:4])
    # The digits of an identifier or link are not a date, nor is the day of the visit; a year printed apart is.
    dated_text = _IDENTIFIER.sub(' ', without_access_note(content))
    for pattern in ([] if year or has_locators else year_patterns):
        year_match = re.search(pattern, dated_text)
        if year_match:
            try:
                potential_year = int(year_match.group(1))
                # Validate it's a reasonable publication year
                if plausible_bibliography_year(potential_year):
                    year = potential_year
                    break
            except ValueError:
                continue
    if not year and has_locators and 'year' not in ambiguous:
        locators = {publication.get(field) for field in PUBLICATION_FIELDS}
        printed_years = [
            int(number) for number in _YEAR_BESIDE_LOCATORS.findall(_IDENTIFIER.sub(' ', tail))
            if number not in locators and plausible_bibliography_year(int(number))
        ]
        year = printed_years[-1] if printed_years else None
    
    # 3. Extract DOI 
    # Handle DOIs that may be split across lines or have spaces
    doi_match = _DOI.search(content)
    if doi_match:
        doi = doi_match.group(1)
        # Clean up DOI - remove spaces, citation punctuation and unmatched brackets
        doi = strip_citation_url_punctuation(re.sub(r'\s+', '', doi))
        if is_valid_doi_format(doi):
            url = construct_doi_url(doi)
    
    # 4. Extract ArXiv ID and construct URL
    if not url:
        arxiv_match = re.search(r'arXiv:\s*(\d{4}\.\d{4,5}(?:v\d+)?)', content, re.IGNORECASE)
        if arxiv_match:
            arxiv_id = re.sub(r'v\d+$', '', arxiv_match.group(1))  # Remove version
            url = f"https://arxiv.org/abs/{arxiv_id}"
    
    # 5. Extract URL if present
    if not url:
        url_match = re.search(r'https?://[^\s]+', content)
        if url_match:
            url = strip_citation_url_punctuation(url_match.group(0))
    
    # 6. Extract authors - improved to handle various biblatex patterns
    authors_text = quoted_parts.authors.text if quoted_parts.authors else book_style_authors_text
    if _REPEATED_AUTHOR_PREFIX.match(content):
        authors_text = ''
    
    # The key insight is that authors come first, then title (often in quotes), then venue/year
    # Examples we need to handle:
    # "Egor Zverev, Sahar Abdelnabi, Mario Fritz, and Christoph H Lampert. \"Title\". In: venue (year)."
    # "Andrej Karpathy. Intro to Large Language Models. https://... year."
    # "A. Author and B. Coauthor, \"Title\","  <- handle this format
    
    # Fallback patterns for entries with an unquoted title.
    author_patterns = [
        # Pattern 2: Authors followed by unquoted title for books: "Author1 and Author2, Title:"
        r'^([^,]+(?:\s+and\s+[^,]+)?),\s+([A-Z][^.]*?):\s*([^.]*?)\.',  # "Author1 and Author2, Title: Subtitle." - book format
        
        # Pattern 3: Authors ending with period, no space, then title (missing space case) - MORE SPECIFIC
        r'^([^.]+?)\.([A-Z][^.]*)\.',  # "Authors.Title." - missing space after period
        
        # Pattern 4: Authors followed by title, then period, then year or venue (with extracted title)
        r'^(.+?)\.\s*([A-Z][^.]+)\.\s+(?:In:|https?://|\d{4})',  # "Authors. Title. In:/URL/Year" (allow no space after period)
        
        # Pattern 5: Authors ending with period followed by capital letter (simpler fallback) - LEAST SPECIFIC
        r'^([^.]+?)\.\s*[A-Z]',  # Allow no space after period
    ]
    
    if not authors_text and not quoted_parts.title:
        for i, pattern in enumerate(author_patterns):
            author_match = re.search(pattern, content)
            if author_match:
                potential_authors = author_match.group(1).strip()

                # For patterns that also capture title, extract it
                if i == 0 and not title and len(author_match.groups()) > 2:
                    # The book pattern captures authors, title, and subtitle.
                    title_part = author_match.group(2).strip()
                    subtitle_part = author_match.group(3).strip()
                    combined_title = f"{title_part}: {subtitle_part}" if subtitle_part else title_part
                    if len(combined_title) > 2:
                        title = clean_title(combined_title)
                elif i in (1, 2) and not title and len(author_match.groups()) > 1:
                    # These sentence patterns capture both authors and title.
                    potential_title = author_match.group(2).strip()
                    if len(potential_title) > 2 and not re.match(r'^[A-Z][a-z]+,', potential_title):
                        title = clean_title(potential_title)

                # Validate that this looks like authors
                if (potential_authors and
                    not potential_authors.startswith(('http', 'DOI', 'arXiv', 'In:')) and
                    len(potential_authors) < 300 and
                    # Accept Unicode names, including scripts without case.
                    any(
                        len(word) >= 2 and (word[0].isupper() or word.lower() == word.upper())
                        for word in re.findall(r'[^\W\d_]+', potential_authors)
                    )):
                    authors_text = potential_authors
                    break
    
    # Remove trailing punctuation and clean up
    authors_text = re.sub(r'[.,;:]$', '', authors_text.strip())
    
    # The inverted-byline grammar already split the source at true author separators.
    authors = list(quoted_parts.author_names)
    if authors_text and not authors:
        try:
            corporate_authors = parse_corporate_author_list(authors_text, parse_authors_with_initials)
            authors = corporate_authors if corporate_authors is not None else parse_authors_with_initials(authors_text)
            # Filter out overly long "authors" that are probably not just names
            authors = [a for a in authors if len(a) < 100 and not re.search(r'\b(http|www|doi|arxiv)\b', a.lower())]
            
            # Clean up "and" prefixes from authors (common in biblatex format)
            cleaned_authors = []
            for author in authors:
                cleaned_author = re.sub(r'^and(?:\s+|(?=[A-Z]\.))', '', author.strip())
                if cleaned_author and len(cleaned_author) > 2:
                    cleaned_authors.append(cleaned_author)
            
            # If we got reasonable results, use them
            if cleaned_authors and all(len(a) > 2 for a in cleaned_authors):
                authors = cleaned_authors
            else:
                authors = []  # Reset to try fallback
                
        except Exception as e:
            logger.debug(f"Author parsing failed for '{authors_text}': {e}")
            authors = []
            
        # Fallback: split by common patterns if parse_authors_with_initials failed
        if not authors:
            if 'et al' in authors_text.lower():
                # Handle "FirstAuthor et al." case - separate base author from "et al"
                base_author = authors_text.split(' et al')[0].strip()
                if base_author:
                    authors = [base_author, 'et al']
            elif ' and ' in authors_text:
                # Handle "Author1 and Author2 and Author3" format
                author_parts = [p.strip() for p in authors_text.split(' and ')]
                authors = []
                for part in author_parts:
                    part = part.strip(' ,.')
                    if part and len(part) > 2:
                        authors.append(part)
            else:
                # Try sophisticated parsing one more time with relaxed constraints
                try:
                    # Remove "and" connectors for cleaner parsing
                    clean_text = re.sub(r'\s+and\s+', ', ', authors_text)
                    fallback_authors = parse_authors_with_initials(clean_text)
                    if fallback_authors and len(fallback_authors) >= 1:
                        authors = fallback_authors
                    else:
                        raise ValueError("Fallback parsing failed")
                except:
                    # Last resort: naive comma separation for "Author1, Author2, Author3"
                    # This should rarely be reached now
                    author_parts = [p.strip() for p in authors_text.split(',')]
                    authors = []
                    for part in author_parts:
                        part = part.strip(' .')
                        # Remove "and" prefix if present
                        if part.startswith('and '):
                            part = part[4:].strip()
                        # Skip parts that are too short or look like initials only
                        if (part and len(part) > 2 and 
                            not re.search(r'\b(http|www|doi|arxiv|proceedings)\b', part.lower())):
                            authors.append(part)
    
    # 7. Extract journal/venue - look for patterns like "In: Conference" or remaining text
    # Also handle cases like "Tasks,"Adv. Neural" where there's missing space after quote-comma
    journal_patterns = [
        r'In:\s*([^.]+?)(?:\.|$)',  # "In: Conference Name"
        r'"[^"]*,"([A-Z][^,]*?\. [A-Z][^,]*)',  # Quote-comma-venue like "Tasks,"Adv. Neural Inf. Process. Syst."
        r'["\u201c\u201d]([A-Z][^.]*(?:Adv\.|Proc\.|IEEE|Journal)[^.]*)',  # Missing space after quote like "Tasks"Adv. Neural"
        r'([A-Z][^.]*(?:Conference|Workshop|Journal|Proceedings)[^.]*)',  # Conference/journal names
    ]
    
    if not publication.get('venue') and quoted_parts.title and not journal:
        trailing_venue = _venue_before_year(tail)
        quoted = re.search('["\u201c]', content[:quoted_parts.title.start])
        if not trailing_venue and not has_locators and (quoted or quoted_parts.author_names):
            trailing_venue = _journal_before_volume(tail)
            # "Title, J. Tests 4, 10 (2022)": without quotes the title can end inside an abbreviated journal.
            # "Title, revisited" does not, and no abbreviated journal goes on with "The" or, after a word, "Nature".
            last_word = None if quoted else re.search(r',\s*(\w+)$', quoted_parts.title.text)
            if last_word and not last_word[1].islower() and (
                    len(last_word[1]) == 1 or not re.match(r'(?:The|Nature)\b', trailing_venue)):
                trailing_venue = ''
        if trailing_venue:
            publication['venue'] = trailing_venue
    if publication.get('venue'):
        journal = publication['venue']
    for pattern in ([] if publication.get('venue') else journal_patterns):
        journal_match = re.search(pattern, content)
        if journal_match:
            potential_journal = journal_match.group(1).strip()
            # Make sure it's not just author names or year
            if not re.match(r'^[A-Z][a-z]+,\s*[A-Z]', potential_journal) and not potential_journal.isdigit():
                journal = potential_journal
                break
    
    # Apply defaults if needed
    if not title:
        # Try to extract title from content if no quotes found
        # Look for capitalized text that could be a title
        title_fallback_match = re.search(r'([A-Z][^.]*[a-z][^.]*)', content)
        if title_fallback_match:
            potential_title = title_fallback_match.group(1)
            # Make sure it doesn't look like author names
            if not re.search(r'[A-Z][a-z]+,\s*[A-Z]', potential_title):
                title = clean_title(potential_title)
    
    if not title:
        title = "Unknown Title"
    
    if not authors:
        authors = ["Unknown Author"]
    
    # Determine reference type
    ref_type = 'other'
    if 'arxiv' in url.lower() if url else False or 'arxiv' in title.lower():
        ref_type = 'arxiv'
    elif url or doi:
        ref_type = 'non-arxiv'
    
    # A series note printed inside the title ("Title, ser. Series Name") and a
    # thesis label in parentheses describe the work; neither is part of its title.
    thesis_type = title_thesis_type(title)
    title, series_note = split_title_work_notes(title)
    if series_note:
        publication.setdefault('series', series_note)
        if journal.casefold().startswith(series_note.casefold() + '.'):
            journal = journal[len(series_note) + 1:].strip()
    journal = ' '.join(journal.split())

    # Create structured reference (matching refchecker expected format)
    reference = {
        'title': title,
        'authors': authors,
        'year': year,
        'journal': journal,
        'doi': doi,
        'url': url,
        'type': ref_type,
        'bibtex_key': f"ref{entry_num}",  # Generate key since biblatex doesn't have explicit keys
        'bibtex_type': 'biblatex',
        'raw_text': f"[{entry_num}] {raw_content}",
        'entry_number': int(entry_num),
        **{field: publication[field] for field in (*PUBLICATION_FIELDS, 'isbn') if field in publication},
    }
    if thesis_type and ref_type != 'arxiv':
        reference.update(type='thesis', thesis_type=thesis_type)
    
    return reference
