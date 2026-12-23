"""One-reference re-extraction limits generative work to its source entry."""

import asyncio
from unittest.mock import Mock

import pytest

from backend.refchecker_wrapper import ProgressRefChecker, _make_cli_checker


def bibliography():
    entries = [
        f'[{number}] A. Author, “A cited article numbered {number},” Journal, 2020.'
        for number in range(1, 263)
    ]
    # An unrelated damaged author must not force full-bibliography repair.
    entries[21] = '[22] ——, “An unrelated segoh article,” Journal, 2020.'
    entries[20] = '[21] “An anonymous article,” Journal, 2020.'
    entries[38] = '[39] A. G. Agejbi, “Surface padhihebaep of silicon,” Journal, 2001.'
    entries[39] = '[40] ——, “Surface padhihebaep of silicon,” Journal, 2001.'
    return '\n'.join(entries)


@pytest.mark.parametrize('failure', ['empty', 'exception'])
def test_valid_selected_entry_falls_back_to_shared_regex_parser(failure):
    checker = _make_cli_checker(None)
    checker.llm_extractor = Mock()
    if failure == 'exception':
        checker.llm_extractor.extract_references.side_effect = RuntimeError('synthetic provider failure')
    else:
        checker.llm_extractor.extract_references.return_value = []

    selected = checker.parse_reference_entry(bibliography(), 49)

    assert selected['entry_number'] == 49
    assert selected['authors'] == ['A. Author']
    assert selected['title'] == 'A cited article numbered 49'
    # Selected re-extraction is LLM-first like the full parse: one request
    # for the selected source entry only.
    checker.llm_extractor.extract_references.assert_called_once_with(
        '[49] A. Author, “A cited article numbered 49,” Journal, 2020.')
    assert checker.last_reference_parser_method == 'regex'


def test_selected_entry_with_collapsed_regex_byline_is_extracted_by_llm():
    names = ['Micah D. Dorn', 'Ada Quill', 'Bo Vemble', 'Cy Zorn', 'Di Pell',
             'Eve Tarrow', 'Fay Lune', 'Gus Moss', 'Hal Fenn']
    entries = [
        '[1] A. Author, Methods for observations, 2024.',
        '[2] B. Author, Methods for comparison, 2023.',
        f'[25] {", ".join(names)}, Synthetic lunar retrieval benchmarks (2023).',
    ]
    checker = _make_cli_checker(None)
    assert checker.parse_reference_entry('\n'.join(entries), 25)['authors'] == ['Micah D']  # offline limit
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [
        f'{"*".join(names)}#Synthetic lunar retrieval benchmarks#Synthetic Venue#2023#',
    ]

    selected = checker.parse_reference_entry('\n'.join(entries), 25)

    assert (selected['entry_number'], selected['authors'], selected['title'], selected['year']) == (
        25, names, 'Synthetic lunar retrieval benchmarks', 2023)
    assert selected['extraction_provenance']['parser'] == 'llm'


def test_selected_entry_preserves_repeated_author_context():
    checker = _make_cli_checker(None)

    selected = checker.parse_reference_entry(bibliography(), 40)

    assert selected['entry_number'] == 40
    assert selected['authors'] == ['A. G. Agejbi']
    assert '——' in selected['raw_text']


@pytest.mark.parametrize('mode', ['cascade', 'llm-only'])
def test_selected_llm_repair_receives_only_requested_source_entry(mode):
    checker = _make_cli_checker(None, mode)
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [
        'A. Author#An anonymous article#Journal#2020#',
    ]

    selected = checker.parse_reference_entry(bibliography(), 21)

    assert selected['authors'] == ['A. Author']
    assert selected['entry_number'] == 21
    args = checker.llm_extractor.extract_references.call_args.args
    assert args == ('[21] “An anonymous article,” Journal, 2020.',)
    assert checker.llm_extractor.extract_references.call_count == 1
    assert checker.last_reference_parser_method == 'llm'


def test_empty_selected_extraction_stops_after_one_attempt():
    checker = _make_cli_checker(None)
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = []

    with pytest.raises(ValueError, match='reference 21'):
        checker.parse_reference_entry(bibliography(), 21)

    assert checker.llm_extractor.extract_references.call_count == 1


@pytest.mark.parametrize('number', [None, 999, 'invalid'])
def test_unavailable_source_number_defers_to_document_pipeline(number):
    checker = _make_cli_checker(None)
    assert checker.parse_reference_entry(bibliography(), number) is None


def test_webui_selected_extraction_uses_shared_core():
    wrapper = ProgressRefChecker.__new__(ProgressRefChecker)
    wrapper.llm = None
    wrapper.extraction_mode = 'cascade'
    wrapper.check_id = None

    selected = asyncio.run(wrapper._extract_reference(
        'Introduction\nSome discussion.\n\nReferences\n' + bibliography(), 49,
    ))

    assert selected['entry_number'] == 49
    assert selected['authors'] == ['A. Author']
