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
    assert compose_spacing_accents('Garc\u00b4\u0131a') == 'Garc\u00eda'
    assert join_line_break_fragments('Marten-\nDuvel, tempera-\ntures', keep_capitalized=True) == (
        'Marten-\nDuvel, temperatures')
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


COMBINED_ENTRIES = (
    '[1] H. Br\\"ollen and K. Pell, \u201cMoss growth at low tempera-\ntures,\u201d J. Synthetic Tests, vol. 3, 2018.',
    '[2] J. M. Garc\u00b4\u0131a-\nLorbe and L. Fenn, \u201cTidal moss at low tempera-\ntures,\u201d in Proc. Moss Days, 2019.',
    '[3] M. Marten-\nDuvel and N. Quill, \u201cGraphs of quiet tempera-\ntures,\u201d J. Synthetic Tests, vol. 5, 2021.',
    '[4] G. Moss and H. Fenn, \u201cNotes on an imaginary harbour,\u201d J. Synthetic Tests, vol. 5, 2021.',
)
COMBINED_ROWS = (
    (['H. Br\u00f6llen', 'K. Pell'], 'Moss growth at low temperatures', 2018),
    (['J. M. Garc\u00eda-Lorbe', 'L. Fenn'], 'Tidal moss at low temperatures', 2019),
    (['M. Marten-Duvel', 'N. Quill'], 'Graphs of quiet temperatures', 2021),
    ROWS[3],
)


def _parse_combined(rows):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [_row(*row) for row in rows]
    return checker.parse_references('\n'.join(COMBINED_ENTRIES))


def test_name_artifacts_combine_with_a_wrapped_title_word():
    # A TeX umlaut with its backslash, a spacing accent on a dotless i and a
    # double surname wrapped before a capital, each with 'tempera-|tures'.
    references = _parse_combined(COMBINED_ROWS)

    assert [ref['extraction_provenance']['parser'] for ref in references] == ['llm'] * 4
    assert [(ref['authors'], ref['title'], ref['year']) for ref in references] == list(COMBINED_ROWS)
    assert [ref['extraction_provenance']['source_text'] for ref in references] == list(COMBINED_ENTRIES)


@pytest.mark.parametrize('index, authors', [
    (0, ['H. Br\u00e4llen', 'K. Pell']),
    (1, ['J. M. Garc\u00eda-Lerbe', 'L. Fenn']),
    (2, ['M. Marten-Duval', 'N. Quill']),
])
def test_invented_names_beside_print_artifacts_stay_unassigned(index, authors):
    rows = list(COMBINED_ROWS)
    rows[index] = (authors, *rows[index][1:])

    references = _parse_combined(rows)

    parsers = [ref['extraction_provenance']['parser'] for ref in references]
    assert parsers[index] == 'regex'
    assert parsers.count('llm') == 3


@pytest.mark.parametrize('printed', ['pre-\nand\npost-processing', 'Vor-\nund\nNachbereitung', 'ex-\nor\nin-situ'])
def test_hanging_prefix_before_a_conjunction_at_a_line_end(printed):
    from refchecker.utils.text_normalization import normalize_wrapped_hyphens

    assert join_line_break_fragments(printed) == printed
    assert normalize_wrapped_hyphens(printed, join=lambda left, right: True) == printed.replace('-\n', '- ', 1)
    # A syllable break before 'or' still joins across lines.
    assert join_line_break_fragments('Second Auth-\nor\nnames') == 'Second Author\nnames'


# One entry wraps a real compound and a syllable, so each break is read on its own.
MIXED_ENTRIES = (
    '[1] A. Quill and B. Vemble, \u201cCost-\nbenefit maps of moss at low tempera-\ntures,\u201d J. Synthetic Tests, vol. 3, 2018.',
    '[2] C. Pell and D. Fenn, \u201cQuiet tempera-\ntures in cost-\nbenefit and long-\nterm harbour orches-\ntration,\u201d'
    ' J. Synthetic Tests, vol. 4, 2019.',
    ENTRIES[3].replace('[4]', '[3]'),
)
MIXED_ROWS = (
    (['A. Quill', 'B. Vemble'], 'Cost-benefit maps of moss at low temperatures', 2018),
    (['C. Pell', 'D. Fenn'], 'Quiet temperatures in cost-benefit and long-term harbour orchestration', 2019),
    ROWS[3],
)


def _parse_mixed(rows):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [_row(*row) for row in rows]
    return checker.parse_references('\n'.join(MIXED_ENTRIES))


def test_each_line_break_of_an_entry_is_joined_or_kept_on_its_own():
    references = _parse_mixed(MIXED_ROWS)

    assert [ref['extraction_provenance']['parser'] for ref in references] == ['llm'] * 3
    assert [(ref['authors'], ref['title'], ref['year']) for ref in references] == list(MIXED_ROWS)
    assert [ref['extraction_provenance']['source_text'] for ref in references] == list(MIXED_ENTRIES)


@pytest.mark.parametrize('index, title', [
    (0, 'Cost-benefit maps of moss at low temperances'),
    (0, 'Cost-benefice maps of moss at low temperatures'),
    (1, 'Quiet temperatures in cost-benefit and long-term harbour orchestrion'),
])
def test_invented_words_beside_mixed_line_breaks_stay_unassigned(index, title):
    rows = list(MIXED_ROWS)
    rows[index] = (rows[index][0], title, rows[index][2])

    references = _parse_mixed(rows)

    parsers = [ref['extraction_provenance']['parser'] for ref in references]
    assert parsers[index] == 'regex' and parsers.count('llm') == 2
    assert references[index]['title'] != title


def test_line_break_readings_are_bounded():
    from refchecker.utils.text_normalization import line_break_fragment_readings

    assert line_break_fragment_readings('cost-\nbenefit at low tempera-\ntures') == [
        'costbenefit at low tempera-\ntures', 'cost-\nbenefit at low temperatures']
    # One break has no mixed reading; a hanging prefix is not a break to join.
    assert line_break_fragment_readings('orches-\ntration and state-of-the-art') == []
    assert line_break_fragment_readings('pre-\nand post-processing of tempera-\ntures') == []
    assert len(line_break_fragment_readings('aa-\nbb cc-\ndd ee-\nff gg-\nhh')) == 14
    # More breaks are only read all joined or all kept.
    assert line_break_fragment_readings('aa-\nbb cc-\ndd ee-\nff gg-\nhh ii-\njj') == []
