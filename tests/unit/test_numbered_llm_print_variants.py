"""LLM rows are assigned to printed entries despite typesetting artifacts.

The printed entry may split a word at a line break, escape an umlaut TeX-style
or set a PDF accent as a separate spacing character. The LLM reads through
these artifacts; the assignment must accept the clean spelling when it is a
variant of the printed words, and only then. All names and titles are
synthetic.
"""

from unittest.mock import Mock

import pytest

from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.text_normalization import compose_spacing_accents, join_line_break_fragments


ENTRIES = (
    '[1] A. Quill and B. Vemble, \u201cAdaptive orches-\ntration of synthetic pipelines,\u201d in Proc. Synthetic Workshop, 2020.',
    '[2] C. Kr"ugel and D. Pell, \u201cSorting lunar pebbles by weight,\u201d J. Synthetic Tests, vol. 3, 2018.',
    '[3] E. Mont\u00b4anez and F. M\u00a8oller, \u201cSparse graphs of tidal moss,\u201d in Proc. Moss Days, 2019.',
    '[4] G. Moss and H. Fenn, \u201cNotes on an imaginary harbour,\u201d J. Synthetic Tests, vol. 5, 2021.',
)
BIBLIOGRAPHY = '\n'.join(ENTRIES)
ROWS = (
    (['A. Quill', 'B. Vemble'], 'Adaptive orchestration of synthetic pipelines', 2020),
    (['C. Kr\u00fcgel', 'D. Pell'], 'Sorting lunar pebbles by weight', 2018),
    (['E. Mont\u00e1nez', 'F. M\u00f6ller'], 'Sparse graphs of tidal moss', 2019),
    (['G. Moss', 'H. Fenn'], 'Notes on an imaginary harbour', 2021),
)


def _row(authors, title, year):
    return f'{"*".join(authors)}#{title}#Synthetic Venue#{year}#'


def _parse(rows):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [_row(*row) for row in rows]
    return checker.parse_references(BIBLIOGRAPHY)


def test_clean_llm_spellings_of_printed_artifacts_are_assigned():
    references = _parse(ROWS)

    assert [ref['extraction_provenance']['parser'] for ref in references] == ['llm'] * 4
    assert [(ref['authors'], ref['title'], ref['year']) for ref in references] == list(ROWS)
    # The printed text stays as it was.
    assert [ref['raw_text'] for ref in references] == list(ENTRIES)
    assert [ref['extraction_provenance']['source_text'] for ref in references] == list(ENTRIES)


@pytest.mark.parametrize('index, row', [
    (0, (ROWS[0][0], 'Adaptive orchestration of imaginary pipelines', 2020)),
    (1, (['C. Kr\u00e4gel', 'D. Pell'], ROWS[1][1], 2018)),
    (2, (['E. Mont\u00e9nez', 'F. M\u00f6ller'], ROWS[2][1], 2019)),
])
def test_words_absent_from_every_printed_variant_stay_unassigned(index, row):
    rows = list(ROWS)
    rows[index] = row

    references = _parse(rows)

    parsers = [ref['extraction_provenance']['parser'] for ref in references]
    assert parsers[index] == 'regex'
    assert parsers.count('llm') == 3
    assert references[index]['title'] != row[1] or references[index]['authors'] != row[0]


def test_print_variant_helpers():
    assert join_line_break_fragments('orches-\ntration and state-of-the-art') == 'orchestration and state-of-the-art'
    # Only a hyphen at a line break of the source joins; a hanging prefix
    # before a conjunction is never a broken word.
    assert join_line_break_fragments('orches- tration') == 'orches- tration'
    assert join_line_break_fragments('pre- and post-processing') == 'pre- and post-processing'
    assert join_line_break_fragments('pre-\nand post-processing') == 'pre-\nand post-processing'
    assert join_line_break_fragments('Vor-\nund Nachbereitung, Ein- bzw. Ausgabe, ex-\nor in-situ') == (
        'Vor-\nund Nachbereitung, Ein- bzw. Ausgabe, ex-\nor in-situ')
    assert join_line_break_fragments('Section 3-\n4') == 'Section 3-\n4'
    # A syllable before a conjunction-like fragment and a following word joins.
    assert join_line_break_fragments('Second Auth-\nor names') == 'Second Author names'
    assert join_line_break_fragments('Kand-\nor post-hoc') == 'Kand-\nor post-hoc'
    assert compose_spacing_accents('M\u00a8oller, Mont\u00b4anez, Garc\u00b8on') == 'M\u00f6ller, Mont\u00e1nez, Gar\u00e7on'
    # An accent without a precomposed letter stays as printed.
    assert compose_spacing_accents('x\u00b4 \u00b42') == 'x\u00b4 \u00b42'


@pytest.mark.parametrize('printed', ['pre- and post-', 'pre-\nand post-'])
def test_hanging_prefix_is_not_joined_into_an_llm_title(printed):
    entries = list(ENTRIES)
    entries[3] = f'[4] G. Moss and H. Fenn, \u201cNotes on {printed}harbour maps,\u201d J. Synthetic Tests, vol. 5, 2021.'
    rows = list(ROWS)
    rows[3] = (['G. Moss', 'H. Fenn'], 'Notes on preand post-harbour maps', 2021)
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [_row(*row) for row in rows]

    references = checker.parse_references('\n'.join(entries))

    parsers = [ref['extraction_provenance']['parser'] for ref in references]
    assert parsers[:3] == ['llm'] * 3
    # The LLM row with the joined prefix is not assigned to the printed entry.
    assert parsers[3] == 'regex'
