"""Conservative joins of line-break hyphens without a document spelling.

A regex row keeps the printed line-break hyphen unless the document spells
the word intact. Without such evidence a join is only made in a document with
a large vocabulary, for lowercase fragments that are not words of their own
there. All words are synthetic or common English.
"""

from itertools import product
from string import ascii_lowercase

import pytest

from refchecker.core.refchecker import ArxivReferenceChecker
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


SHORT_WORDS = 'stored in a box on a shelf'


@pytest.mark.parametrize('printed, field, document', [
    # A short word of the document is not a syllable fragment.
    ('on-\ndevice', 'on- device', SHORT_WORDS),
    ('on-\ndevice', 'on- device', f'{SHORT_WORDS} for every device'),
    ('in-\nsitu', 'in- situ', SHORT_WORDS),
    ('in-\ntegrators', 'in- tegrators', SHORT_WORDS),
])
def test_a_short_standalone_fragment_is_not_joined(printed, field, document):
    assert _repair(_row(printed, field), document) == field


def test_an_intact_document_spelling_joins_a_short_fragment():
    assert _repair(_row('on-\ndevice', 'on- device'), f'{SHORT_WORDS} ondevice') == 'ondevice'


def test_a_short_fragment_that_is_no_document_word_is_joined():
    # 'ul' and 'trazorp' occur nowhere else in the document.
    assert _repair(_row('ul-\ntrazorp', 'ul- trazorp'), SHORT_WORDS) == 'ultrazorp'


def test_small_documents_keep_the_printed_hyphen():
    assert _repair(_row('orches-\ntration', 'orches- tration'), filler=False) == 'orches- tration'


def test_llm_values_change_only_where_they_keep_the_split():
    assert _repair(_row('orches-\ntration', 'orches- tration', parser='llm')) == 'orchestration'
    row = _row('orches-\ntration', 'orchestration', parser='llm')
    assert _repair(row) == 'orchestration'
    assert 'repairs' not in row['extraction_provenance']


COMPOUND_ENTRIES = (
    '[1] A. Quill and B. Vemble, \u201cSulfur-\nfree lunar pipelines,\u201d in Proc. Synthetic Workshop, 2020.',
    '[2] C. Pell, \u201cLunar doping-\nfree pebbles,\u201d J. Synthetic Tests, vol. 3, 2018.',
    '[3] G. Moss and H. Fenn, \u201cNotes on an imaginary harbour,\u201d J. Synthetic Tests, vol. 5, 2021.',
)
COMPOUND_BIBLIOGRAPHY = '\n'.join(COMPOUND_ENTRIES)


def test_regex_rows_restore_a_compound_hyphen_at_the_wrap():
    references = ArxivReferenceChecker(llm_config={'disabled': True}).parse_references(COMPOUND_BIBLIOGRAPHY)
    # The deterministic parser takes these wraps for syllable breaks.
    assert [ref['title'] for ref in references[:2]] == ['Sulfurfree lunar pipelines', 'Lunar dopingfree pebbles']

    repair_pdf_citation_wraps(references, f'{FILLER} sulfur doping is free {COMPOUND_BIBLIOGRAPHY}')

    assert [ref['title'] for ref in references] == [
        'Sulfur-free lunar pipelines', 'Lunar doping-free pebbles', 'Notes on an imaginary harbour']
    assert {'field': 'title', 'before': 'Sulfurfree lunar pipelines', 'after': 'Sulfur-free lunar pipelines',
            'reason': 'pdf_layout'} in references[0]['extraction_provenance']['repairs']
    assert [ref['raw_text'] for ref in references] == list(COMPOUND_ENTRIES)


def test_compound_hyphen_needs_both_words_and_a_regex_value():
    assert _repair(_row('Sulfur-\nfree', 'Sulfurfree'), 'it is free') == 'Sulfurfree'
    assert _repair(_row('Sulfur-\nfree', 'Sulfurfree', parser='llm'), 'sulfur is free') == 'Sulfurfree'


TWO_WRAPS = 'doping-\nfree films and doping-\nfree'


@pytest.mark.parametrize('parser, expected', [
    # An LLM value is repaired only where it still shows the printed split.
    ('llm', 'doping-free films and dopingfree'),
    # Only the regex parser joins wraps by its syllable heuristic.
    ('grobid', 'doping-free films and dopingfree'),
    ('regex', 'doping-free films and doping-free'),
])
def test_undocumented_compound_hyphen_is_restored_only_at_the_split(parser, expected):
    row = _row(TWO_WRAPS, 'doping- free films and dopingfree', parser=parser)

    assert _repair(row, 'doping is free') == expected
