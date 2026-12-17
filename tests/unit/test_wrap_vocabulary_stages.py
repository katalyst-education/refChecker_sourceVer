"""Conservative joins of line-break hyphens without a document spelling.

A regex row keeps the printed line-break hyphen unless the document spells
the word intact. Without such evidence a join is only made in a document with
a large vocabulary, for lowercase fragments that are not words of their own
there. All words are synthetic or common English.
"""

from itertools import product
from string import ascii_lowercase

import pytest

from refchecker.utils.reference_metadata import repair_pdf_citation_wraps


# A document vocabulary of 2100 distinct synthetic words.
FILLER = ' '.join(f'zq{a}{b}{c}' for a, b, c in product(ascii_lowercase, repeat=3))[:2100 * 6]


def _row(printed, field, parser='regex'):
    source = f'[1] A. Rivers, \u201cNotes on {printed} maps,\u201d Local History, 2022.'
    return {'title': f'Notes on {field} maps', 'raw_text': source,
            'extraction_provenance': {'parser': parser, 'source_text': source}}


def _repair(row, document='', *, filler=True):
    # The bibliography itself is part of the document text.
    text = ' '.join(part for part in (FILLER if filler else '', document,
                                      row['extraction_provenance']['source_text']) if part)
    repair_pdf_citation_wraps([row], text)
    return row['title'].removeprefix('Notes on ').removesuffix(' maps')


def test_filler_is_large_enough():
    assert len(set(FILLER.split())) >= 2000


def test_join_without_document_spelling_ignores_the_break_fragments():
    row = _row('orches-\ntration', 'orches- tration')

    assert _repair(row) == 'orchestration'
    assert row['raw_text'] == row['extraction_provenance']['source_text']
    assert row['extraction_provenance']['repairs'] == [{
        'field': 'title', 'before': 'Notes on orches- tration maps',
        'after': 'Notes on orchestration maps', 'reason': 'pdf_layout',
    }]


@pytest.mark.parametrize('document, expected', [
    ('The orchestration ran.', 'orchestration'),
    ('The orches-tration ran.', 'orches-tration'),
    ('The orchestration and orches-tration ran.', 'orches-tration'),
])
def test_document_spellings_take_precedence(document, expected):
    assert _repair(_row('orches-\ntration', 'orches-tration'), document) == expected


@pytest.mark.parametrize('printed, field, document, expected', [
    # Both fragments are words of their own: a compound keeps its hyphen.
    ('Sulfur-\nfree', 'Sulfur- free', 'sulfur is free', 'Sulfur-free'),
    # Compound prefixes are not joined.
    ('co-\nsputtered', 'co- sputtered', '', 'co- sputtered'),
    ('state-\nof-the-art', 'state-of-the-art', 'state of art', 'state-of-the-art'),
    # One fragment is a longer word of its own: undecided.
    ('pebble-\nization', 'pebble- ization', 'a pebble', 'pebble- ization'),
    # Names and capitalized fragments are not joined.
    ('Wester-\nmann', 'Wester- mann', '', 'Wester- mann'),
    ('Garcia-\nLopez', 'Garcia- Lopez', '', 'Garcia- Lopez'),
])
def test_compounds_prefixes_and_names_are_not_joined(printed, field, document, expected):
    assert _repair(_row(printed, field), document) == expected


def test_a_short_standalone_fragment_does_not_prevent_the_join():
    assert _repair(_row('in-\ntegrators', 'in- tegrators'), 'stored in a box') == 'integrators'


def test_small_documents_keep_the_printed_hyphen():
    assert _repair(_row('orches-\ntration', 'orches- tration'), filler=False) == 'orches- tration'


def test_llm_values_change_only_where_they_keep_the_split():
    assert _repair(_row('orches-\ntration', 'orches- tration', parser='llm')) == 'orchestration'
    row = _row('orches-\ntration', 'orchestration', parser='llm')
    assert _repair(row) == 'orchestration'
    assert 'repairs' not in row['extraction_provenance']
