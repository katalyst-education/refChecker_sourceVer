"""Numbered extraction must not trade trustworthy fields for row count."""

from unittest.mock import Mock

import pytest

from backend.refchecker_wrapper import _make_cli_checker
from refchecker.core.bulk_pipeline import parse_references_bulk
from refchecker.core.refchecker import ArxivReferenceChecker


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
def test_suspicious_regex_fields_trigger_only_targeted_llm(path):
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
    checker.llm_extractor.extract_references.assert_called_once_with('\n'.join(ENTRIES[i] for i in SUSPECT))
    assert [ref['extraction_provenance']['parser'] for ref in references] == [
        'llm' if index in SUSPECT else 'regex' for index in range(len(ENTRIES))
    ]
    assert any(repair['field'] == 'authors' and repair['before'] == ['D']
               for repair in references[0]['extraction_provenance']['repairs'])


def test_full_llm_fallback_keeps_the_usable_regex_rows_and_printed_order():
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.llm_extractor = Mock()
    bibliography = '\n'.join(ENTRIES)
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [_llm_row(index) for index in range(len(ENTRIES))] if text == bibliography else []
    )

    references = checker.parse_references(bibliography)

    _assert_rows(references, range(len(ENTRIES)))
    assert [call.args[0] for call in checker.llm_extractor.extract_references.call_args_list] == [
        '\n'.join(ENTRIES[i] for i in SUSPECT), bibliography,
    ]
    assert all(references[index]['extraction_provenance']['parser'] == 'regex' for index in TRUSTWORTHY)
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
    assert checker.last_reference_parser_method == 'regex'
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
    checker.llm_extractor.extract_references.assert_called_once_with(f'{ENTRIES[0]}\n{ENTRIES[0]}')


@pytest.mark.parametrize('duplicate_output', [False, True])
def test_llm_output_with_shared_title_is_aligned_by_printed_byline(duplicate_output):
    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    other = '[8] R. Vemble; Sorting lunar pebbles, 2007, Tumble Press.'
    bibliography = '\n'.join((ENTRIES[0], ENTRIES[1], other))
    checker.llm_extractor = Mock()
    first = _llm_row(0)
    second = first if duplicate_output else 'R. Vemble#Sorting lunar pebbles#Tumble Press#2007#'
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [second, first] if text != bibliography else []
    )

    references = checker.parse_references(bibliography)

    assert [(ref['entry_number'], ref['authors'], ref['raw_text']) for ref in references] == [
        (8, ['D. Zabble'], ENTRIES[0]), (2, ['A. Author'], ENTRIES[1]),
        *([] if duplicate_output else [(8, ['R. Vemble'], other)]),
    ]


def test_full_llm_is_attempted_when_every_targeted_chunk_failed():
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
    assert checker.llm_extractor.extract_references.call_args.args == (bibliography,)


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
