"""Deterministic source boundaries for books and organizational bylines."""

from datetime import date

import pytest

from backend.refchecker_wrapper import _make_cli_checker
from refchecker.utils.bibliography_dates import plausible_bibliography_year
from refchecker.utils.biblatex_parser import parse_biblatex_entry_content
from refchecker.utils.citation_boundaries import parse_citation_boundaries
from refchecker.utils.text_utils import _parsed_author_issues, validate_parsed_references
from refchecker.utils.unquoted_books import is_corporate_byline, parse_unquoted_book_boundaries


BOOKS = [
    ('A. Giuzwrifhat, J. Ktohsalr, and B. Voss,Cchlsebnule silicon segoh\ncells. Wiley Online Library, 1998, vol. 1.',
     ['A. Giuzwrifhat', 'J. Ktohsalr', 'B. Voss'], 'Cchlsebnule silicon segoh cells'),
    ('S. M. Sze and K. K. Ng,Physics of Suhejipjoncov Dokajed. Wiley,\n2007.',
     ['S. M. Sze', 'K. K. Ng'], 'Physics of Suhejipjoncov Dokajed'),
    ('L. Fuju and M. Yimedozze,Advanced segoh cell methods, practice,\nplanning, and evaluation. IGI Global, 2012.',
     ['L. Fuju', 'M. Yimedozze'], 'Advanced segoh cell methods, practice, planning, and evaluation'),
    ('M. A. Luucesrij and A. J. Lifjtacrupc,Principles of Pnugma Dashbandur and Materials Processing. Wiley, 2005.',
     ['M. A. Luucesrij', 'A. J. Lifjtacrupc'], 'Principles of Pnugma Dashbandur and Materials Processing'),
    ('M. Ddepjad and G. Grükib,Esunzsomfvobigp of Sodakc: Ondatah Properties of Egidmtirj in Matter. Cambridge University Press, 2002.',
     ['M. Ddepjad', 'G. Grükib'], 'Esunzsomfvobigp of Sodakc: Ondatah Properties of Egidmtirj in Matter'),
    ('R. W. G. Wbtdihk,Cjvbrah Structures, 2nd ed. New York, New York: Interscience Publishers, 1963, vol. 1.',
     ['R. W. G. Wbtdihk'], 'Cjvbrah Structures'),
    ('P. J. Korch and R. D. Adfodj,Mensofnol sfetnecigz, 2000, vol. 56.',
     ['P. J. Korch', 'R. D. Adfodj'], 'Mensofnol sfetnecigz'),
    ('J. e. a. Girbjbaaz,Scanning Electron Mutlafmudr and X-Ray Momzaofehcvil. Springer, 2018.',
     ['J. e. a. Girbjbaaz'], 'Scanning Electron Mutlafmudr and X-Ray Momzaofehcvil'),
]


@pytest.mark.parametrize('raw,authors,title', BOOKS)
def test_unquoted_book_parser_preserves_complete_authors_and_title(raw, authors, title):
    reference = parse_biblatex_entry_content('1', raw)
    assert reference['authors'] == authors
    assert reference['title'] == title
    assert validate_parsed_references([reference], require_all=True)['is_valid']


@pytest.mark.parametrize('raw,authors,title', BOOKS)
def test_unquoted_book_spans_are_slices_of_the_original_source(raw, authors, title):
    source = '[37] ' + raw
    parts = parse_unquoted_book_boundaries(source)
    assert parts == parse_citation_boundaries(source)
    assert ' '.join(parts.title.text.split()) == title
    for part in (parts.authors, parts.title, parts.publication_tail):
        assert source[part.start:part.end] == part.text
    assert source[parts.title.end:] == parts.publication_tail.text


def test_corporate_report_and_author_year_webpage_share_the_parser():
    source = (
        '[1] IBULU and IEA-PVPS, “End-of-life management: Segoh psomobojrook panels,” '
        'IBULU and IEA-PVPS, Tech. Rep., 2016.\n'
        '[2] LepjaTexts. (2023) Hybrid ovsabedc. [Online]. Available: https://example.org/ovsabedc\n'
        '[3] S. M. Sze and K. K. Ng,Physics of Suhejipjoncov Dokajed. Wiley, 2007.'
    )
    references = _make_cli_checker(None).parse_references(source)
    assert len(references) == 3
    by_number = {ref['entry_number']: ref for ref in references}
    assert by_number[1]['authors'] == ['IBULU and IEA-PVPS']
    assert by_number[2]['authors'] == ['LepjaTexts']
    assert by_number[2]['title'] == 'Hybrid ovsabedc'
    assert by_number[2]['year'] == 2023
    assert by_number[3]['authors'] == ['S. M. Sze', 'K. K. Ng']
    assert validate_parsed_references(references, require_all=True)['is_valid']


@pytest.mark.parametrize('byline', [
    'IBULU and IEA-PVPS', 'National Institute of Standards and Technology',
    'Research and Development Department', {'name': 'IBULU and IEA-PVPS', 'type': 'organization'},
])
def test_supported_corporate_bylines_pass_author_shape_checks(byline):
    assert is_corporate_byline(byline)
    assert _parsed_author_issues([byline]) == []


@pytest.mark.parametrize('byline', ['Alice Smith and Bob Jones', 'A. Author and B. Writer', 'McDonald and McGregor'])
def test_collapsed_personal_names_remain_extraction_issues(byline):
    assert not is_corporate_byline(byline)
    assert 'multiple authors collapsed into one entry' in _parsed_author_issues([byline])


@pytest.mark.parametrize('byline,expected', [
    ('J. Smith and The ATLAS Collaboration', ['J. Smith', 'The ATLAS Collaboration']),
    ('The ATLAS Collaboration and J. Smith', ['The ATLAS Collaboration', 'J. Smith']),
    ('Jane Smith and National Institute of Standards and Technology',
     ['Jane Smith', 'National Institute of Standards and Technology']),
    ('J. Smith, M. Doe, and National Institute of Standards and Technology',
     ['J. Smith', 'M. Doe', 'National Institute of Standards and Technology']),
])
def test_mixed_corporate_and_personal_bylines_keep_each_contributor_in_both_parsers(byline, expected):
    raw = byline + ', Important Research Methods. Academic Press, 2020.'
    assert parse_biblatex_entry_content('1', raw)['authors'] == expected
    checker = _make_cli_checker(None)
    assert checker.extract_authors_list(byline) == expected
    assert not is_corporate_byline(byline)
    assert 'multiple authors collapsed into one entry' in _parsed_author_issues([byline])


@pytest.mark.parametrize('source', [
    'Materials Science, Cambridge, 2000.',
    'A. Author, A possible title with no publication tail.',
    'A. Author, “An unfinished title. Wiley, 2000.',
    'A. Author, B. Writer, C. Publisher, 2000.',
])
def test_ambiguous_or_unfinished_unquoted_entries_remain_unresolved(source):
    assert parse_unquoted_book_boundaries(source).title is None


def test_historical_book_years_survive_extraction_quality_validation():
    reference = parse_biblatex_entry_content('1', 'C. Darwin,On the Origin of Species. London: John Murray, 1859.')
    assert reference['title'] == 'On the Origin of Species'
    assert reference['authors'] == ['C. Darwin']
    assert reference['year'] == 1859
    assert validate_parsed_references([reference], require_all=True)['is_valid']


def test_bibliography_year_bounds_follow_the_current_year():
    assert plausible_bibliography_year(1859)
    assert plausible_bibliography_year(date.today().year + 5)
    assert not plausible_bibliography_year(date.today().year + 6)
    assert not plausible_bibliography_year(True)
    assert not plausible_bibliography_year('2026')


def test_name_glued_to_the_title_leaves_the_boundary_unresolved():
    """"Author.Title" (space lost after the author list) is not a book title."""
    from refchecker.utils.unquoted_books import parse_unquoted_book_boundaries
    from refchecker.utils.biblatex_parser import parse_biblatex_references

    glued = "J. L. D'Amato, M. O'Brien, Sarah Smith.Complex Title With Multiple Issues Here. 2023."
    assert parse_unquoted_book_boundaries(glued).title is None
    reference = parse_biblatex_references('[42] ' + glued)[0]
    assert reference['title'] == 'Complex Title With Multiple Issues Here'
    assert len(reference['authors']) == 3


def test_full_stop_inside_a_title_word_is_still_a_title():
    from refchecker.utils.unquoted_books import parse_unquoted_book_boundaries

    parts = parse_unquoted_book_boundaries('M. Cantelon, Node.js in Action. Manning, 2014.')
    assert parts.title.text == 'Node.js in Action'
    parts = parse_unquoted_book_boundaries('A. Freeman, Pro ASP.NET Core. Apress, 2020.')
    assert parts.title.text == 'Pro ASP.NET Core'
