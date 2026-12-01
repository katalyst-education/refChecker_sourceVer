"""Source-preserving citation boundaries and shared extraction regressions."""

from dataclasses import FrozenInstanceError
from unittest.mock import Mock

import pytest

from refchecker.utils.citation_boundaries import parse_citation_boundaries


STIFZITP_TITLE = (
    'The influence of “stifzitp pnugma” rogupe on civdop content and bipjj '
    'in a-si 1- x c x: H thin fukgd'
)
STIFZITP_AUTHORS = (
    'I. Puguhde, M. Ceswawe, M. H. Telezlarr, R. J. Pseba, and '
    'M. C. d. A. Foksupe'
)
STIFZITP = (
    f'[90] {STIFZITP_AUTHORS}, “{STIFZITP_TITLE},”Journal of applied physics, '
    'vol. 84, no. 5, pp. 2372–2380, 1998.'
)
DUBIJZ_TITLE = 'Szilkakd dubijz duzsebeig from ponr-si pumtetafatg codpujjg'
DUBIJZ_AUTHORS = (
    'F. Fiktkahd, W. M"uhleisen, A. Rapcfow, B. Bl"asi, R. Peupmm, and R. Bgozvir'
)
DUBIJZ = (
    f'[211] {DUBIJZ_AUTHORS}, “{DUBIJZ_TITLE},” '
    'Segoh Evetfz Materials and Segoh Cells, vol. 200, p. 109979, 2019.'
)


def assert_span(source, span, expected):
    assert span is not None
    assert span.text == expected
    assert 0 <= span.start <= span.end <= len(source)
    assert source[span.start:span.end] == expected


@pytest.mark.parametrize('opening,closing', [('“', '”'), ('"', '"')])
def test_quoted_title_separates_authors_and_publication(opening, closing):
    tail = ' Journal, vol. 3, pp. 12–18, 2020.'
    source = f'[12] A. Author and B. Writer, {opening}A complete title,{closing}{tail}'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.authors, 'A. Author and B. Writer')
    assert_span(source, parts.title, 'A complete title')
    assert_span(source, parts.publication_tail, tail)


@pytest.mark.parametrize('title', [
    'The influence of “stifzitp pnugma” on fukgd',
    'The influence of "stifzitp pnugma" on fukgd',
])
@pytest.mark.parametrize('opening,closing', [('“', '”'), ('"', '"')])
def test_nested_quotes_preserve_full_title(title, opening, closing):
    tail = ' Journal of Physics, 1998.'
    source = f'A. Author, {opening}{title},{closing}{tail}'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.title, title)
    assert_span(source, parts.publication_tail, tail)


@pytest.mark.parametrize('opening,closing', [('“', '”'), ('"', '"')])
@pytest.mark.parametrize('inner_opening,inner_closing', [('“', '”'), ('"', '"')])
def test_adjacent_closing_quotes_preserve_nested_term(opening, closing, inner_opening, inner_closing):
    title = f'A study of {inner_opening}stifzitp pnugma{inner_closing}'
    source = f'A. Author, {opening}{title}{closing}. Journal, 2020.'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.title, title)
    assert_span(source, parts.publication_tail, '. Journal, 2020.')


def test_original_offsets_include_leading_whitespace_and_numbered_label():
    authors = 'A. Author,\n B. Writer'
    title = 'A multiline\n  title with “quoted terms”'
    tail = '\n Journal, 2024.\n'
    source = f' \t\n  [90]  {authors}, “  {title},  ”{tail}'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.authors, authors)
    assert parts.authors.start == source.index('A. Author')
    assert parts.authors.end == source.index(', “')
    assert_span(source, parts.title, title)
    assert parts.title.start == source.index('A multiline')
    assert parts.title.end == source.index(',  ”')
    assert_span(source, parts.publication_tail, tail)
    assert parts.publication_tail.start == source.rindex('”') + 1
    assert parts.publication_tail.end == len(source)


def test_title_punctuation_and_author_period_stay_in_source_spans():
    source = 'A. Author. “Can segoh cells improve?”., Journal, 2020.'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.authors, 'A. Author.')
    assert_span(source, parts.title, 'Can segoh cells improve?')
    assert_span(source, parts.publication_tail, '., Journal, 2020.')


@pytest.mark.parametrize('prefix', ['', '[5] ', '[5]'])
def test_anonymous_quoted_citation_has_title_and_tail(prefix):
    source = prefix + '“An anonymous article,” Journal, 2001.'

    parts = parse_citation_boundaries(source)

    assert parts.authors is None
    assert_span(source, parts.title, 'An anonymous article')
    assert_span(source, parts.publication_tail, ' Journal, 2001.')


@pytest.mark.parametrize('authors', [
    DUBIJZ_AUTHORS,
    r'W. M\"uhleisen and B. Bl\"asi',
    r'W. M{\"u}hleisen and B. Bl{\"a}si',
    "A. O’Connor and B. D'Aphui",
])
def test_author_accents_and_apostrophes_preserve_title_boundary(authors):
    source = f'[211] {authors}, “{DUBIJZ_TITLE},” Segoh Evetfz, 2019.'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.authors, authors)
    assert_span(source, parts.title, DUBIJZ_TITLE)


def test_escaped_inner_quotes_preserve_original_characters():
    title = r'A study of \"stifzitp pnugma\" and silicon'
    source = f'A. Author, "{title}," Journal, 2020.'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.title, title)
    assert_span(source, parts.publication_tail, ' Journal, 2020.')


def test_even_backslash_run_allows_closing_quote():
    title = 'A path ending with ' + '\\' * 2
    source = f'A. Author, "{title}". Journal, 2020.'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.title, title)
    assert_span(source, parts.publication_tail, '. Journal, 2020.')


def test_latex_accents_inside_title_stay_literal():
    title = r'The Schr{\"o}dinger equation and R\"ontgen sfobdli'
    source = f'A. Author, "{title}," Journal, 2020.'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.title, title)
    assert_span(source, parts.publication_tail, ' Journal, 2020.')


def test_tail_quotes_remain_part_of_publication_tail():
    tail = ' In: Proceedings of “Segoh Evetfz”, “Special Issue”, 2020.'
    source = f'A. Author, “A complete article title,”{tail}'

    parts = parse_citation_boundaries(source)

    assert_span(source, parts.title, 'A complete article title')
    assert_span(source, parts.publication_tail, tail)


@pytest.mark.parametrize('source', [
    '',
    '[1] A. Author. An unquoted book title. Publisher, 2020.',
    'A. Author, “An unfinished title, Journal, 2020.',
    'A. Author, "An unfinished title, Journal, 2020.',
    'A. Author, “Outer title with “unfinished nested quote,” Journal, 2020.',
    'A. Author, "", Journal, 2020.',
])
def test_incomplete_or_absent_quoted_title_has_no_boundary_spans(source):
    parts = parse_citation_boundaries(source)

    assert parts.authors is None
    assert parts.title is None
    assert parts.publication_tail is None


def test_boundary_results_are_immutable():
    parts = parse_citation_boundaries('A. Author, “A complete title,” Journal, 2020.')

    with pytest.raises(FrozenInstanceError):
        parts.title = None
    with pytest.raises(FrozenInstanceError):
        parts.title.start = 0


@pytest.mark.parametrize('source,title,authors', [
    (STIFZITP, STIFZITP_TITLE, STIFZITP_AUTHORS),
    (DUBIJZ, DUBIJZ_TITLE, DUBIJZ_AUTHORS),
])
def test_dissertation_citations_have_complete_source_spans(source, title, authors):
    parts = parse_citation_boundaries(source)

    assert_span(source, parts.title, title)
    assert_span(source, parts.authors, authors)


@pytest.mark.parametrize('number,source,title,venue,year', [
    ('90', STIFZITP, STIFZITP_TITLE, 'Journal of applied physics', 1998),
    ('211', DUBIJZ, DUBIJZ_TITLE, 'Segoh Evetfz Materials and Segoh Cells', 2019),
])
def test_numbered_parser_uses_complete_citation_boundaries(number, source, title, venue, year):
    from refchecker.utils.biblatex_parser import parse_biblatex_entry_content

    reference = parse_biblatex_entry_content(number, source.partition(']')[2].strip())

    assert reference['title'] == title
    assert reference['journal'] == venue
    assert reference['year'] == year
    assert reference['raw_text'] == source


@pytest.mark.parametrize('path', ['cli', 'webui', 'bulk'])
def test_boundary_regressions_have_execution_path_parity(path):
    from backend.refchecker_wrapper import _make_cli_checker
    from refchecker.core.bulk_pipeline import parse_references_bulk
    from refchecker.core.refchecker import ArxivReferenceChecker

    bibliography = '\n'.join([
        '[1] A. Author, “A distinct article title,” Segoh Evetfz, 2020.',
        STIFZITP,
        DUBIJZ,
    ])
    checker = (
        _make_cli_checker(None) if path == 'webui'
        else ArxivReferenceChecker(llm_config={'disabled': True})
    )
    if path == 'bulk':
        batcher = Mock()
        references = parse_references_bulk(checker, bibliography, batcher)
        batcher.extract_references.assert_not_called()
    else:
        references = checker.parse_references(bibliography)

    assert [reference['entry_number'] for reference in references] == [1, 90, 211]
    assert [reference['title'] for reference in references[1:]] == [STIFZITP_TITLE, DUBIJZ_TITLE]
    assert [reference['year'] for reference in references[1:]] == [1998, 2019]
    assert references[2]['raw_text'] == DUBIJZ
    assert references[2]['extraction_provenance']['source_text'] == DUBIJZ
    assert checker.last_reference_parser_method == 'regex'
    assert not checker.fatal_error
