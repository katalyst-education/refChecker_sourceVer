"""Numbered extraction must not trade trustworthy fields for row count."""

from unittest.mock import Mock

import time
import pytest

from backend.refchecker_wrapper import _make_cli_checker
from refchecker.core.bulk_pipeline import parse_references_bulk
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.llm.base import PartialReferences, ReferenceExtractor
from refchecker.utils.text_utils import numbered_author_collapse_issues, validate_parsed_references


ENTRIES = (
    '[8] D. Zabble; Sorting lunar pebbles, 2007, Tumble Press.',
    '[2] A. Author, Methods for observations, 2024. https://example.org/stable',
    '[8] Ada Zabble, Mapping Martian strata, Tumble Press, 2007',
    '[3] D. Zabble et al. Cataloging synthetic fossils. Journal of Tests, 2024.',
    '[4] D. Zabble and R. Vemble. Sampling lunar ice. Tumble Press. 2007.',
    '[5] https://example.org/tool',
    '[6] Research and Development Council. Synthetic measurements specification. 2022.',
    '[7] Li (2021), Ice.',
)
EXPECTED = (
    (8, ['D. Zabble'], 'Sorting lunar pebbles', 2007, ''),
    (2, ['A. Author'], 'Methods for observations', 2024, 'https://example.org/stable'),
    (8, ['Ada Zabble'], 'Mapping Martian strata', 2007, ''),
    (3, ['D. Zabble'], 'Cataloging synthetic fossils', 2024, ''),
    (4, ['D. Zabble', 'R. Vemble'], 'Sampling lunar ice', 2007, ''),
    (5, ['URL Reference'], 'https://example.org/tool', None, 'https://example.org/tool'),
    (6, ['Research and Development Council'], 'Synthetic measurements specification', 2022, ''),
    (7, ['Li'], 'Ice', 2021, ''),
)
SUSPECT = (0, 2, 3, 4)
TRUSTWORTHY = (1, 5, 6, 7)


def _llm_row(index):
    _, authors, title, year, url = EXPECTED[index]
    return f'{"*".join(authors)}#{title}#Synthetic Publisher#{year or ""}#{url}'


def _assert_rows(references, indices):
    assert [
        (ref['entry_number'], ref['authors'], ref['title'], ref['year'], ref['url'])
        for ref in references
    ] == [EXPECTED[index] for index in indices]
    assert [ref['extraction_provenance']['source_text'] for ref in references] == [
        ENTRIES[index] for index in indices
    ]


@pytest.mark.parametrize('path', ['cli', 'web', 'bulk'])
def test_llm_first_assigns_delivered_rows_and_keeps_regex_rows_for_the_rest(path):
    checker = (_make_cli_checker(None) if path == 'web'
               else ArxivReferenceChecker(llm_config={'disabled': True}))
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [_llm_row(index) for index in SUSPECT]
    bibliography = '\n'.join(ENTRIES)

    if path == 'bulk':
        batcher = Mock()
        references = parse_references_bulk(checker, bibliography, batcher)
        batcher.extract_references.assert_not_called()
    else:
        references = checker.parse_references(bibliography)

    _assert_rows(references, range(len(ENTRIES)))
    # LLM-first: the whole bibliography, then one chunk of the unassigned entries.
    assert [call.args[0] for call in checker.llm_extractor.extract_references.call_args_list] == [
        bibliography, '\n'.join(ENTRIES[i] for i in TRUSTWORTHY),
    ]
    assert [ref['extraction_provenance']['parser'] for ref in references] == [
        'llm' if index in SUSPECT else 'regex' for index in range(len(ENTRIES))
    ]
    assert any(repair['field'] == 'authors' and repair['before'] == ['D']
               for repair in references[0]['extraction_provenance']['repairs'])


def test_full_llm_output_is_primary_in_printed_order():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    bibliography = '\n'.join(ENTRIES)
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [_llm_row(index) for index in range(len(ENTRIES))] if text == bibliography else []
    )

    references = checker.parse_references(bibliography)

    _assert_rows(references, range(len(ENTRIES)))
    assert [call.args[0] for call in checker.llm_extractor.extract_references.call_args_list] == [bibliography]
    assert [ref['extraction_provenance']['parser'] for ref in references] == ['llm'] * len(ENTRIES)
    # LLM postprocessing splits the corporate author at 'and'; both parsers
    # agree on the title, so the more complete printed byline is kept.
    assert {'field': 'authors', 'before': ['Development Council'], 'after': ['Research and Development Council'],
            'reason': 'printed_byline'} in references[6]['extraction_provenance']['repairs']
    assert checker.last_reference_parser_method == 'llm'
    assert not checker.fatal_error


@pytest.mark.parametrize('failure', ['offline', 'empty', 'undercount', 'invalid', 'exception'])
def test_failed_fallback_does_not_return_known_bad_regex_fields(failure, caplog):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    if failure != 'offline':
        checker.llm_extractor = Mock()
        checker.llm_extractor.extract_references.return_value = {
            'empty': [],
            'undercount': [_llm_row(1)],
            'invalid': ['D#2007#Synthetic Publisher#2007#'] * len(ENTRIES),
            'exception': [],
        }[failure]
        if failure == 'exception':
            checker.llm_extractor.extract_references.side_effect = RuntimeError('synthetic provider failure')

    references = checker.parse_references('\n'.join(ENTRIES))

    _assert_rows(references, TRUSTWORTHY)
    # An assignable LLM row for a sound entry is now used (LLM-first).
    assert checker.last_reference_parser_method == ('llm' if failure == 'undercount' else 'regex')
    assert not checker.fatal_error
    assert '4 of 8 numbered references' in caplog.text


def test_identical_printed_entries_survive_targeted_llm_processing():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [_llm_row(0), _llm_row(0)]
    indices = (0, 1, 0)
    bibliography = '\n'.join(ENTRIES[index] for index in indices)
    deterministic = checker._parse_references_regex(bibliography)
    for index, reference in enumerate(deterministic):
        reference['ref_uid'] = f'uid-{index}'
    checker._parse_references_regex = Mock(return_value=deterministic)

    references = checker.parse_references(bibliography)

    _assert_rows(references, indices)
    assert [ref['ref_uid'] for ref in references] == ['uid-0', 'uid-1', 'uid-2']
    assert [call.args[0] for call in checker.llm_extractor.extract_references.call_args_list] == [
        bibliography, ENTRIES[1],
    ]


@pytest.mark.parametrize('duplicate_output', [False, True])
def test_llm_output_with_shared_title_is_aligned_by_printed_byline(duplicate_output):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    other = '[8] R. Vemble; Sorting lunar pebbles, 2007, Tumble Press.'
    bibliography = '\n'.join((ENTRIES[0], ENTRIES[1], other))
    checker.llm_extractor = Mock()
    first = _llm_row(0)
    second = first if duplicate_output else 'R. Vemble#Sorting lunar pebbles#Tumble Press#2007#'
    checker.llm_extractor.extract_references.return_value = [second, first]

    references = checker.parse_references(bibliography)

    assert [(ref['entry_number'], ref['authors'], ref['raw_text']) for ref in references] == [
        (8, ['D. Zabble'], ENTRIES[0]), (2, ['A. Author'], ENTRIES[1]),
        *([] if duplicate_output else [(8, ['R. Vemble'], other)]),
    ]


def test_whole_bibliography_call_is_the_primary_llm_request():
    entries = [f'[{index}] D. Zabble; Sorting sample {index}, 2007, Tumble Press.'
               for index in range(1, 11)]
    bibliography = '\n'.join(entries)
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [f'D. Zabble#Sorting sample {index}#Tumble Press#2007#' for index in range(1, 11)]
        if text == bibliography else []
    )

    references = checker.parse_references(bibliography)

    assert [(ref['entry_number'], ref['title']) for ref in references] == [
        (index, f'Sorting sample {index}') for index in range(1, 11)
    ]
    checker.llm_extractor.extract_references.assert_called_once_with(bibliography, progress_callback=None)


def test_last_unpunctuated_year_survives_partial_offline_extraction():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    last = '[8] Ada Author. Methods for observing ice, Journal of Tests. 2024'
    bibliography = '\n'.join((ENTRIES[0], ENTRIES[1], last))

    references = checker.parse_references(bibliography)

    assert [ref['entry_number'] for ref in references] == [2, 8]
    assert references[-1]['year'] == 2024
    assert references[-1]['extraction_provenance']['source_text'] == last


def test_numbered_citation_preserves_name_and_numeric_title():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    source = '[7] St. John Smith. "2007". In: Journal of Tests. 2007.'

    [reference] = checker.parse_references(source)

    assert (reference['entry_number'], reference['authors'], reference['title'], reference['year']) == (
        7, ['St. John Smith'], '2007', 2007,
    )


def test_no_reliable_numbered_reference_sets_fatal_status():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})

    assert checker.parse_references(ENTRIES[0]) == []
    assert checker.fatal_error
    assert checker.fatal_error_message == 'No numbered references could be extracted reliably.'


def test_targeted_repair_keeps_the_cited_identifier_and_printed_label():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [_llm_row(0)]
    source = '[8] D. Zabble; Sorting lunar pebbles, 2007, Tumble Press, doi:10.5555/pebbles'

    [reference] = checker.parse_references(source)

    assert (reference['entry_number'], reference['authors'], reference['title'], reference['year']) == EXPECTED[0][:4]
    assert reference['url'] == 'https://doi.org/10.5555/pebbles'
    assert reference['doi'] == '10.5555/pebbles'
    assert reference['extraction_provenance']['source_text'] == source


# --- Author-list collapse: unremarkable rows whose byline lost names --------

COLLAPSE_ISSUES = {
    'author list shorter than printed byline',
    'bare surname without printed given name',
    'author name truncated after an initial',
}
MANY_NAMES = ', '.join(f'{chr(65 + i % 26)}. Sample{i}son' for i in range(27))


def _collapse_issues(entry, authors, title, year):
    row = {'raw_text': entry, 'authors': authors, 'title': title, 'year': year}
    issues = set(numbered_author_collapse_issues(row))
    assert issues <= COLLAPSE_ISSUES
    return issues


def test_collapse_hints_are_soft_and_not_hard_validation_failures():
    row = {'raw_text': '[3] Micah D. Dorn. 2020. Notes on synthetic ice. Tumble Press.',
           'authors': ['Micah D'], 'title': 'Notes on synthetic ice', 'year': 2020}
    assert numbered_author_collapse_issues(row) == ['author name truncated after an initial']
    assert validate_parsed_references([row], require_all=True)['is_valid']


@pytest.mark.parametrize('entry, authors, title, year, expected', [
    # (a) far fewer extracted names than printed in the byline
    ('[1] A. Quill, B. Vemble, C. Zorn, D. Pell, and E. Tarrow. Synthetic retrieval of lunar facts. arXiv, 2024.',
     ['D. Pell', 'E. Tarrow'], 'Synthetic retrieval of lunar facts', 2024, 'author list shorter than printed byline'),
    ('[1] A. Quill, B. Vemble, C. Zorn, D. Pell, and E. Tarrow. Synthetic retrieval of lunar facts. arXiv, 2024.',
     ['A. Quill', 'B. Vemble', 'C. Zorn'], 'Synthetic retrieval of lunar facts', 2024,
     'author list shorter than printed byline'),
    ('[2] Kara Turner, Serge Bolin, Lia Moss, and Tom Fenn. 2021. Cited sources in synthetic papers. Journal of Tests.',
     ['Turner', 'Serge Bolin'], 'Cited sources in synthetic papers', 2021, 'author list shorter than printed byline'),
    ('[3] Zabble, D., Vemble, R. & Quill, A. (2007). Sampling lunar ice. Tumble Press.',
     ['Zabble, D.'], 'Sampling lunar ice', 2007, 'author list shorter than printed byline'),
    ('[4] Q. Lin; R. Mott; S. Feng. Graph sample models. In Proc. of Tests, 2022.',
     ['Q. Lin'], 'Graph sample models', 2022, 'author list shorter than printed byline'),
    (f'[5] {MANY_NAMES}, and Z. Lastson. Many authors on synthetic ice. arXiv, 2024.',
     ['Lastson'], 'Many authors on synthetic ice', 2024, 'author list shorter than printed byline'),
    # (b) the only author is a bare surname although the byline prints more
    ('[6] A. Krzyżewska. Unicode names in synthetic work. Journal of Tests, 2019.',
     ['Krzyżewska'], 'Unicode names in synthetic work', 2019, 'bare surname without printed given name'),
    ('[7] Ada van Zabble. Sorting lunar pebbles. Tumble Press, 2007.',
     ['Zabble'], 'Sorting lunar pebbles', 2007, 'bare surname without printed given name'),
    ('[8] Zabble, D. Sorting lunar pebbles. Tumble Press, 2007.',
     ['Zabble'], 'Sorting lunar pebbles', 2007, 'bare surname without printed given name'),
    ('[9] Zabble D. Sorting lunar pebbles. J Tests. 2007;3:1-9.',
     ['Zabble'], 'Sorting lunar pebbles', 2007, 'bare surname without printed given name'),
    # (c) a name cut off after a middle initial
    ('[10] Micah D. Dorn. 2020. Notes on synthetic ice. Tumble Press.',
     ['Micah D'], 'Notes on synthetic ice', 2020, 'author name truncated after an initial'),
    ('[11] Micah D. Dorn and Ada Zabble. Notes on synthetic ice. Tumble Press, 2020.',
     ['Micah D', 'Ada Zabble'], 'Notes on synthetic ice', 2020, 'author name truncated after an initial'),
    # Two-letter given-name abbreviations must not end the byline early.
    ('[12] Wm. Zabble and Bo Vemble. Sampling lunar ice. Tumble Press, 2007.',
     ['Vemble'], 'Sampling lunar ice', 2007, 'author list shorter than printed byline'),
    ('[13] Zabble DE, Vemble RF, Quill A. Sampling lunar ice. J Tests. 2007;1:1-9.',
     ['Zabble DE'], 'Sampling lunar ice', 2007, 'author list shorter than printed byline'),
    ('[14] Ł. Krzyżewska and Ö. Ölberg. Sampling lunar ice. Journal of Tests, 2007.',
     ['Krzyżewska'], 'Sampling lunar ice', 2007, 'bare surname without printed given name'),
])
def test_author_collapse_is_flagged_for_numbered_rows(entry, authors, title, year, expected):
    assert expected in _collapse_issues(entry, authors, title, year)


@pytest.mark.parametrize('entry, authors, title, year', [
    ('[1] D. Zabble. Sorting lunar pebbles. Tumble Press, 2007.', ['D. Zabble'], 'Sorting lunar pebbles', 2007),
    ('[2] Zabble, D. Sorting lunar pebbles. Tumble Press, 2007.', ['Zabble, D.'], 'Sorting lunar pebbles', 2007),
    ('[3] Zabble, D., Vemble, R. & Quill, A. (2007). Sampling lunar ice. Tumble Press.',
     ['Zabble, D.', 'Vemble, R.', 'Quill, A.'], 'Sampling lunar ice', 2007),
    ('[4] Zabble D, Vemble R, Quill A. Sampling lunar ice. J Tests. 2007;3:1-9.',
     ['Zabble D', 'Vemble R', 'Quill A'], 'Sampling lunar ice', 2007),
    ('[5] Quill A. Synthetic retrieval of lunar facts. J Tests. 2024;1:1-9.',
     ['Quill A'], 'Synthetic retrieval of lunar facts', 2024),
    ('[6] Ada van Zabble and Bo de Vemble. Sampling lunar ice. Tumble Press, 2007.',
     ['Ada van Zabble', 'Bo de Vemble'], 'Sampling lunar ice', 2007),
    ('[7] van Zabble. Sampling lunar ice. Tumble Press, 2007.', ['van Zabble'], 'Sampling lunar ice', 2007),
    ('[8] D. Zabble et al. Cataloging synthetic fossils. Journal of Tests, 2024.',
     ['D. Zabble'], 'Cataloging synthetic fossils', 2024),
    ('[8] D. Zabble et al. Cataloging synthetic fossils. Journal of Tests, 2024.',
     ['D. Zabble', 'et al.'], 'Cataloging synthetic fossils', 2024),
    ('[9] Research and Development Council. Synthetic measurements specification. 2022.',
     ['Research and Development Council'], 'Synthetic measurements specification', 2022),
    ('[10] Åsa Ølberg and Željko Ćirić. Unicode bylines in tests. Journal of Tests, 2019.',
     ['Åsa Ølberg', 'Željko Ćirić'], 'Unicode bylines in tests', 2019),
    ('[11] Li (2021), Ice.', ['Li'], 'Ice', 2021),
    ('[12] Plato. Synthetic dialogues on ice. Tumble Press, 2007.', ['Plato'], 'Synthetic dialogues on ice', 2007),
    ('[13] Ada Zabble, Mapping Martian strata, Tumble Press, 2007', ['Ada Zabble'], 'Mapping Martian strata', 2007),
    ('[14] Ada Zabble, Mapping Martian strata, Tumble Press, 2007', ['Ada Zabble'], 'Mapping strata of Mars', 2007),
    ('[15] St. John Smith. "2007". In: Journal of Tests. 2007.', ['St. John Smith'], '2007', 2007),
    ('[16] J.-S. Quill and A.C.C. Vemble. Hyphenated initials in tests. Journal of Tests, 2022.',
     ['J.-S. Quill', 'A.C.C. Vemble'], 'Hyphenated initials in tests', 2022),
    ('[17] A. Quill, B. Vemble, C. Zorn, D. Pell, and E. Tarrow. Synthetic retrieval of lunar facts. arXiv, 2024.',
     ['A. Quill', 'B. Vemble', 'C. Zorn', 'D. Pell', 'E. Tarrow'], 'Synthetic retrieval of lunar facts', 2024),
    ('[18] Micah D. Dorn. 2020. Notes on synthetic ice. Tumble Press.', ['Micah D. Dorn'], 'Notes on synthetic ice', 2020),
    ('[19] https://example.org/tool', ['URL Reference'], 'https://example.org/tool', None),
    # Vancouver with a single initial and a 'Word:' or one-word title.
    ('[20] Zabble K, Vemble K. Ice: sampling lunar pebbles. J Tests. 2019;1:1-9.',
     ['Zabble K', 'Vemble K'], 'Ice: sampling lunar pebbles', 2019),
    ('[21] Quill A. Lunarity. J Tests. 2024;1:1-9.', ['Quill A'], 'Lunarity', 2024),
    ('[22] Dorn MD, Zabble A. Notes. J Tests. 2020;1:1-9.', ['Dorn MD', 'Zabble A'], 'Notes', 2020),
    ('[22] Zabble D, Quill A. Ice, snow and pebbles. J Tests. 2020;1:1-9.',
     ['Zabble D', 'Quill A'], 'Ice, snow and pebbles', 2020),
    # Surname-first with spelled-out given names (MLA, Chicago, APA).
    ('[23] Zabble, Ada. Sorting Lunar Pebbles. Tumble Press, 2007.', ['Zabble, Ada'], 'Sorting Lunar Pebbles', 2007),
    ('[24] Zabble, Ada, and Bo Vemble. Sorting Lunar Pebbles. Tumble Press, 2007.',
     ['Zabble, Ada', 'Bo Vemble'], 'Sorting Lunar Pebbles', 2007),
    ('[25] Zabble, Ada B. (2007). Sorting lunar pebbles. Tumble Press.', ['Zabble, Ada B.'], 'Sorting lunar pebbles', 2007),
    ('[26] Zabble, Ada, Vemble, Bo, and Quill, Cy. Sorting Lunar Pebbles. Tumble Press, 2007.',
     ['Zabble, Ada', 'Vemble, Bo', 'Quill, Cy'], 'Sorting Lunar Pebbles', 2007),
    ('[27] Zabble, Ch., Vemble, Th.: Sampling lunar ice. In: Proc. Tests, 1907.',
     ['Zabble, Ch.', 'Vemble, Th.'], 'Sampling lunar ice', 1907),
    # Editor roles are not names.
    ('[28] A. Quill, editor. Sorting lunar pebbles. Tumble Press, 2007.', ['A. Quill'], 'Sorting lunar pebbles', 2007),
    ('[29] A. Quill and B. Vemble, editors. Sorting lunar pebbles. Tumble Press, 2007.',
     ['A. Quill', 'B. Vemble'], 'Sorting lunar pebbles', 2007),
    ('[29] A. Quill, Hrsg. Sorting lunar pebbles. Tumble Press, 2007.', ['A. Quill'], 'Sorting lunar pebbles', 2007),
    ('[29] A. Quill (Hrsg.). Sorting lunar pebbles. Tumble Press, 2007.', ['A. Quill'], 'Sorting lunar pebbles', 2007),
    # A title printed first leaves no byline before it.
    ('[30] Sampling lunar ice. A. Quill and B. Vemble. Tumble Press, 2007.',
     ['A. Quill'], 'Sampling lunar ice', 2007),
    # An extracted title that is not printed verbatim gives no reliable byline end.
    ('[30] A. Quill and B. Vemble, Sampling lunar ice, in Proc. Tests, 2007.',
     ['A. Quill', 'B. Vemble'], 'Sampling the lunar ice', 2007),
    ('[31] Quill, A., Vemble, B.: Sampling lunar ice. In: Proc. Tests, pp. 1-9 (2007)',
     ['Quill, A.', 'Vemble, B.'], 'Sampling of lunar ice', 2007),
    # Deliberate threshold: one missing name out of five is not 'far fewer'.
    ('[32] A. Quill, B. Vemble, C. Zorn, D. Pell, and E. Tarrow. Synthetic retrieval of lunar facts. arXiv, 2024.',
     ['A. Quill', 'B. Vemble', 'C. Zorn', 'D. Pell'], 'Synthetic retrieval of lunar facts', 2024),
    # Unnumbered rows keep the previous behaviour (no printed label to trust).
    ('A. Quill, B. Vemble, and E. Tarrow. Synthetic retrieval of lunar facts. arXiv, 2024.',
     ['Tarrow'], 'Synthetic retrieval of lunar facts', 2024),
])
def test_legitimate_bylines_are_not_flagged_as_collapsed(entry, authors, title, year):
    assert _collapse_issues(entry, authors, title, year) == set()


COLLAPSE_ENTRIES = (
    '[1] A. Quill, B. Vemble, C. Zorn, D. Pell, and E. Tarrow. Synthetic retrieval of lunar facts. arXiv, 2024.',
    '[2] Kara Turner, Serge Bolin, Lia Moss, and Tom Fenn. 2021. Cited sources in synthetic papers. Journal of Tests.',
    '[3] Micah D. Dorn. 2020. Notes on synthetic ice. Tumble Press.',
    '[4] A. Krzyżewska. Unicode names in synthetic work. Journal of Tests, 2019.',
    '[5] Ada van Zabble and Bo de Vemble. Sampling lunar ice. Tumble Press, 2007.',
    '[6] Research and Development Council. Synthetic measurements specification. 2022.',
    '[7] Zabble, D. Sorting lunar pebbles. Tumble Press, 2007.',
    '[8] Åsa Ølberg and Željko Ćirić. Unicode bylines in tests. Journal of Tests, 2019.',
)
COLLAPSE_EXPECTED = (
    (1, ['A. Quill', 'B. Vemble', 'C. Zorn', 'D. Pell', 'E. Tarrow'], 'Synthetic retrieval of lunar facts', 2024),
    (2, ['Kara Turner', 'Serge Bolin', 'Lia Moss', 'Tom Fenn'], 'Cited sources in synthetic papers', 2021),
    (3, ['Micah D. Dorn'], 'Notes on synthetic ice', 2020),
    (4, ['A. Krzyżewska'], 'Unicode names in synthetic work', 2019),
    (5, ['Ada van Zabble', 'Bo de Vemble'], 'Sampling lunar ice', 2007),
    (6, ['Research and Development Council'], 'Synthetic measurements specification', 2022),
    (7, ['Zabble, D.'], 'Sorting lunar pebbles', 2007),
    (8, ['Åsa Ølberg', 'Željko Ćirić'], 'Unicode bylines in tests', 2019),
)
# What the deterministic parser returned in the live failure class.
COLLAPSED_AUTHORS = {0: ['Tarrow'], 1: ['Turner', 'Serge Bolin'], 2: ['Micah D'], 3: ['Krzyżewska']}


def _collapsed_regex_checker():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    rows = []
    for index, entry in enumerate(COLLAPSE_ENTRIES):
        number, authors, title, year = COLLAPSE_EXPECTED[index]
        rows.append({
            'raw_text': entry, 'entry_number': number, 'title': title, 'year': year, 'url': '',
            'authors': COLLAPSED_AUTHORS.get(index, authors),
            'extraction_provenance': {'parser': 'regex', 'source_text': entry},
        })
    checker._parse_references_regex = Mock(return_value=rows)
    return checker


def _collapse_rows(references):
    return [(ref['entry_number'], ref['authors'], ref['title'], ref['year']) for ref in references]


@pytest.mark.parametrize('path', ['cli', 'bulk'])
def test_collapsed_author_lists_are_repaired_by_targeted_llm(path):
    checker = _collapsed_regex_checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [
        f'{"*".join(COLLAPSE_EXPECTED[i][1])}#{COLLAPSE_EXPECTED[i][2]}#Synthetic Publisher#{COLLAPSE_EXPECTED[i][3]}#'
        for i in COLLAPSED_AUTHORS
    ]
    bibliography = '\n'.join(COLLAPSE_ENTRIES)

    if path == 'bulk':
        batcher = Mock()
        references = parse_references_bulk(checker, bibliography, batcher)
        batcher.extract_references.assert_not_called()
    else:
        references = checker.parse_references(bibliography)

    assert _collapse_rows(references) == list(COLLAPSE_EXPECTED)
    assert [ref['extraction_provenance']['source_text'] for ref in references] == list(COLLAPSE_ENTRIES)
    assert [call.args[0] for call in checker.llm_extractor.extract_references.call_args_list] == [
        bibliography, '\n'.join(COLLAPSE_ENTRIES[i] for i in range(len(COLLAPSE_ENTRIES)) if i not in COLLAPSED_AUTHORS),
    ]
    assert [ref['extraction_provenance']['parser'] for ref in references] == [
        'llm' if index in COLLAPSED_AUTHORS else 'regex' for index in range(len(COLLAPSE_ENTRIES))
    ]


def _regex_rows_kept(references):
    return _collapse_rows(references) == [
        (number, COLLAPSED_AUTHORS.get(index, authors), title, year)
        for index, (number, authors, title, year) in enumerate(COLLAPSE_EXPECTED)
    ]


@pytest.mark.parametrize('failure', ['offline', 'empty', 'unmatched', 'exception'])
def test_unrepaired_collapse_hints_keep_the_regex_rows_with_warning(failure, caplog):
    checker = _collapsed_regex_checker()
    if failure != 'offline':
        checker.llm_extractor = Mock()
        checker.llm_extractor.extract_references.return_value = {
            'empty': [], 'exception': [],
            'unmatched': ['D. Zabble#Unrelated synthetic title#Tumble Press#2007#'],
        }[failure]
        if failure == 'exception':
            checker.llm_extractor.extract_references.side_effect = RuntimeError('synthetic provider failure')

    references = checker.parse_references('\n'.join(COLLAPSE_ENTRIES))

    assert _regex_rows_kept(references)
    assert all(ref['extraction_provenance']['parser'] == 'regex' for ref in references)
    assert checker.last_reference_parser_method == 'regex'
    assert not checker.fatal_error
    assert 'numbered references omitted' not in caplog.text and ' of 8 numbered' not in caplog.text
    assert 'Kept 4 numbered regex references with suspected author collapse' in caplog.text


def test_matched_llm_bylines_are_primary_and_unmatched_ones_keep_the_regex_row():
    checker = _collapsed_regex_checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [
        # Not the printed byline before the title: unassignable, keep regex.
        'Micah D#Notes on synthetic ice#Tumble Press#2020#',
        # Not the printed byline before the title: unassignable, keep regex.
        'Kara Turner#Cited sources in synthetic papers#Journal of Tests#2021#',
        # Still incomplete (3 of 5) but corroborated by the printed byline:
        # the soft criteria must not reject an LLM row.
        'C. Zorn*D. Pell*E. Tarrow#Synthetic retrieval of lunar facts#arXiv#2024#',
        'A. Krzyżewska#Unicode names in synthetic work#Journal of Tests#2019#',
    ]

    references = checker.parse_references('\n'.join(COLLAPSE_ENTRIES))

    assert [ref['authors'] for ref in references[:4]] == [
        ['C. Zorn', 'D. Pell', 'E. Tarrow'], ['Turner', 'Serge Bolin'], ['Micah D'], ['A. Krzyżewska'],
    ]
    assert [ref['extraction_provenance']['parser'] for ref in references[:4]] == ['llm', 'regex', 'regex', 'llm']
    assert len(references) == len(COLLAPSE_ENTRIES)


@pytest.mark.parametrize('answers, missing, mark', [
    ([PartialReferences([_llm_row(1)], 1, 3), []], True, {'failed_chunks': 1, 'total_chunks': 3}),
    ([PartialReferences([_llm_row(1)], 1, 3), PartialReferences([], 1, 1)], True, {'failed_chunks': 1, 'total_chunks': 3}),
    ([PartialReferences([], 1, 1), []], True, {'failed_chunks': 1, 'total_chunks': 1}),  # Nothing but reasoning.
    ([[_llm_row(1)], PartialReferences([], 1, 1)], True, {'failed_chunks': 1, 'total_chunks': 1}),
    ([PartialReferences([_llm_row(1)], 1, 3), [_llm_row(index) for index in SUSPECT]], False, None),
    ([[_llm_row(1)], []], True, {
        'missing_entries': 4, 'total_entries': 8,
        'missing_numbers': [8, 8, 3, 4]}),  # As printed: this list repeats a number.  # No answer was cut off.
])
def test_a_numbered_list_stays_marked_only_while_an_entry_is_missing(answers, missing, mark):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    provider = Mock(model='synthetic')
    provider.extract_references.side_effect = answers
    checker.llm_extractor = ReferenceExtractor(provider)

    references = checker.parse_references('\n'.join(ENTRIES))

    _assert_rows(references, TRUSTWORTHY if missing else range(len(ENTRIES)))
    assert checker.incomplete_extraction == mark


def test_the_offline_parser_reports_the_entries_it_omits():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})

    _assert_rows(checker.parse_references('\n'.join(ENTRIES)), TRUSTWORTHY)
    assert checker.incomplete_extraction == {
        'missing_entries': 4, 'total_entries': 8, 'missing_numbers': [8, 8, 3, 4]}

    checker.parse_references('\n'.join(ENTRIES[index] for index in TRUSTWORTHY))
    assert checker.incomplete_extraction is None


STANDARD = 'DIN EN 99999: Examples of synthetic tests'  # No year, so it does not look like a reference.


@pytest.mark.parametrize('llm', [False, True])
@pytest.mark.parametrize('position, number, missing', [
    (1, 2, [2]),  # The printed numbers run on: an entry of the list.
    (1, 9, None),  # They do not: this can be other text.
    (3, 4, None),  # So can text after the last reference, such as a footnote.
])
def test_a_printed_entry_that_does_not_look_like_a_reference_is_reported(llm, position, number, missing):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    numbers = [index for index in (1, 2, 3, 4) if index != number][:3]
    rows = [f'[{index}] A. Author, Methods for observations {index}, 2024. https://example.org/{index}' for index in numbers]
    rows.insert(position, f'[{number}] {STANDARD}')
    if llm:
        checker.llm_extractor = Mock()
        checker.llm_extractor.extract_references.return_value = [
            f'A. Author#Methods for observations {index}#Journal of Tests#2024#https://example.org/{index}' for index in numbers]

    assert len(checker.parse_references('\n'.join(rows))) == 3
    assert checker.incomplete_extraction == (
        {'missing_entries': 1, 'total_entries': 4, 'missing_numbers': missing} if missing else None)


REFERENCES = [f'[{index}] A. Author, Methods for observations {index}, 2024. https://example.org/{index}' for index in (1, 2, 3)]
NOTE = 'This article was originally submitted in 2024. The views expressed are those of the authors.'


@pytest.mark.parametrize('lines', [
    [*REFERENCES, f'[4] {NOTE}'],
    [*REFERENCES, '', 'Footnotes', '', '[4] A. Author, who is now at the Institute of Tests, wrote this in 2024.'],
    [*REFERENCES, '', 'Anmerkungen:', '[4] Data from 2024 are at https://example.org/data', f'[5] {NOTE}'],
    [f'[1] {NOTE}', *(f'[{index + 1}]{row[3:]}' for index, row in enumerate(REFERENCES, 1))],
    ['[1] A. Author, now at the Institute of Tests, wrote this in 2024.', *REFERENCES],
    ['[1] A. Author, "Not in the list," Tests, 2024, pp. 1-2.', '', 'References', '', *REFERENCES],
    [*REFERENCES, '[4] J. Smith reports receiving research support from the Example Foundation in 2024.'],
    [*REFERENCES, '[4] J. Smith, A. Author and B. Writer were supported by a grant in 2024, see https://example.org/grant'],
    [*REFERENCES, '[4] J. Smith, Institute of Tests, received a grant in 2024.'],
    [*REFERENCES, '[4] J. Müller, Universität Bonn, erhielt 2024 Fördermittel der DFG.'],
    [*REFERENCES, '[4] J. Smith and A. Author. Both authors are employees of the Example Foundation, 2024.'],
], ids=['note', 'footnote with a name', 'two notes', 'note before the list', 'same number twice', 'before the heading',
        'disclosure', 'disclosure with a link', 'affiliation', 'German affiliation', 'two sentences'])
def test_numbered_notes_around_a_complete_list_are_not_missing_entries(lines):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})

    assert len(checker.parse_references('\n'.join(lines))) >= 3
    assert checker.incomplete_extraction is None


@pytest.mark.parametrize('filler', ['\n', ' \n', 'x', 'A. Author, ', 'A. ', 'A. B. Author and ', '2020 was ', ' '])
def test_a_long_entry_is_judged_quickly(filler):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    text = '\n'.join([*REFERENCES, '[4] A. Author, 2024 ' + filler * 20_000 + 'x'])
    entries = checker._split_numbered_reference_entries(text, include_invalid=True)
    start = time.process_time()

    checker._note_missing_entries([{'entry_number': 1, 'title': 'Methods for observations 1'}], entries, text)

    assert time.process_time() - start < 2


@pytest.mark.parametrize('llm, inner_gap, missing', [
    (False, True, [2, 4]),
    (True, True, [2, 4]),
    (True, False, [4]),
    (False, False, None),  # It could also be a note, and nothing else says that the list has gaps.
])
@pytest.mark.parametrize('entry', [
    'Author, A.: A last reference. In: Tests, 2024, pp. 1',
    'A. Author et al. "A quoted title," 2020.',
])
def test_a_missing_last_entry_is_reported_if_it_is_evident(entry, llm, inner_gap, missing):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock() if llm else None
    text = '\n'.join([*REFERENCES, f'[4] {entry}'])
    references = [{'entry_number': index, 'title': f'Methods for observations {index}'} for index in (1, 2, 3)]
    if inner_gap:
        del references[1]

    checker._note_missing_entries(references, checker._split_numbered_reference_entries(text), text)

    assert (checker.incomplete_extraction or {}).get('missing_numbers') == missing


@pytest.mark.parametrize('heading', ['Footnotes', '7. Footnotes', '7 Anmerkungen', '4.2 Acknowledgements'])
def test_a_note_after_the_heading_is_not_compared_with_the_list(heading):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    text = '\n'.join([*REFERENCES, '', heading, '', '[4] The authors have no conflicts to declare.',
                      '[5] J. Smith, declares no interests in the “Methods for All” project, 2024.'])

    checker.parse_references(text)

    assert checker.incomplete_extraction is None


def test_the_offline_parser_completes_a_partial_answer():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = PartialReferences([_llm_row(1)], 1, 2)

    assert len(checker.parse_references('\n'.join(ENTRIES[index] for index in TRUSTWORTHY))) == len(TRUSTWORTHY)
    assert checker.incomplete_extraction is None
