"""With a configured LLM, numbered plain text is extracted LLM-first.

LLM rows are assigned to printed entries by source evidence; only printed
entries without an assignable LLM row fall back to the deterministic row and
its hard/soft checks. Without an LLM the deterministic path is unchanged.
All names and titles are synthetic.
"""

from unittest.mock import Mock

import pytest

from backend.refchecker_wrapper import _make_cli_checker
from refchecker.core.bulk_pipeline import parse_references_bulk
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.text_utils import numbered_author_collapse_issues, validate_parsed_references


NINE = ['Micah D. Dorn', 'Ada Quill', 'Bo Vemble', 'Cy Zorn', 'Di Pell',
        'Eve Tarrow', 'Fay Lune', 'Gus Moss', 'Hal Fenn']
ENTRIES = (
    '[23] A. Author, Methods for observations, 2024. https://example.org/stable',
    # Live failure class: the regex ends the byline after 'Micah D' and moves
    # the remaining authors into the title without any collapse hint.
    f'[25] {", ".join(NINE)}, Synthetic lunar retrieval benchmarks (2023).',
    '[26] Kara Turner and Serge Bolin. 2021. Cited sources in synthetic papers. Journal of Tests.',
    # The regex row fails hard validation (author 'D').
    '[27] D. Zabble; Sorting lunar pebbles, 2007, Tumble Press.',
)
EXPECTED = (
    (23, ['A. Author'], 'Methods for observations', 2024),
    (25, NINE, 'Synthetic lunar retrieval benchmarks', 2023),
    (26, ['Kara Turner', 'Serge Bolin'], 'Cited sources in synthetic papers', 2021),
    (27, ['D. Zabble'], 'Sorting lunar pebbles', 2007),
)
BIBLIOGRAPHY = '\n'.join(ENTRIES)


def _llm_row(index, *, title=None):
    _, authors, expected_title, year = EXPECTED[index]
    url = 'https://example.org/stable' if index == 0 else ''
    return f'{"*".join(authors)}#{title or expected_title}#Synthetic Venue#{year}#{url}'


def _fields(references):
    return [(ref['entry_number'], ref['authors'], ref['title'], ref['year']) for ref in references]


def _checker(path='cli'):
    if path == 'web':
        return _make_cli_checker(None)
    return ArxivReferenceChecker(llm_config={'disabled': True})


def _parse(checker, bibliography, path):
    if path == 'bulk':
        batcher = Mock()
        references = parse_references_bulk(checker, bibliography, batcher)
        batcher.extract_references.assert_not_called()
        return references
    return checker.parse_references(bibliography)


def _calls(checker):
    return [call.args[0] for call in checker.llm_extractor.extract_references.call_args_list]


def test_fixture_reproduces_the_undetected_regex_collapse():
    rows = _checker()._parse_references_regex(BIBLIOGRAPHY)
    collapsed = next(ref for ref in rows if ref['entry_number'] == 25)

    assert collapsed['authors'] == ['Micah D']
    assert collapsed['title'].startswith('Dorn, Ada Quill')
    assert numbered_author_collapse_issues(collapsed) == []
    assert validate_parsed_references([collapsed], require_all=True)['is_valid']


@pytest.mark.parametrize('path', ['cli', 'web', 'bulk'])
def test_llm_rows_replace_every_regex_field_when_all_entries_are_delivered(path):
    checker = _checker(path)
    checker.llm_extractor = Mock()
    # Shuffled output with a differently cased title: fields come from the
    # LLM, order and labels from the printed entries.
    checker.llm_extractor.extract_references.return_value = [
        _llm_row(3), _llm_row(1), _llm_row(0, title='Methods for Observations'), _llm_row(2),
    ]

    references = _parse(checker, BIBLIOGRAPHY, path)

    assert _fields(references) == [
        (23, ['A. Author'], 'Methods for Observations', 2024), *EXPECTED[1:],
    ]
    assert [ref['extraction_provenance']['parser'] for ref in references] == ['llm'] * 4
    assert [ref['extraction_provenance']['source_text'] for ref in references] == list(ENTRIES)
    assert [ref['raw_text'] for ref in references] == list(ENTRIES)
    assert _calls(checker) == [BIBLIOGRAPHY]
    assert checker.last_reference_parser_method == 'llm'
    assert not checker.fatal_error
    # A primary LLM row is not a repair of a sound regex row ...
    assert 'repairs' not in references[1]['extraction_provenance']
    # ... but a slot whose regex row failed validation documents the fix.
    assert any(repair['field'] == 'authors' and repair['before'] == ['D']
               and repair['reason'] == 'targeted_llm_reparse'
               for repair in references[3]['extraction_provenance']['repairs'])


def test_partial_and_unassignable_llm_rows_fall_back_to_regex_with_targeted_repair():
    checker = _checker()
    checker.llm_extractor = Mock()
    unassignable = 'Kara Turner*Serge Bolin#An unprinted synthetic title#Journal of Tests#2021#'

    def provider(text, **_):
        if text == BIBLIOGRAPHY:
            return [_llm_row(1), unassignable]
        # Targeted request over the still unassigned printed entries.
        return [_llm_row(3)]

    checker.llm_extractor.extract_references.side_effect = provider

    references = checker.parse_references(BIBLIOGRAPHY)

    assert _fields(references) == list(EXPECTED)
    assert [ref['extraction_provenance']['parser'] for ref in references] == ['regex', 'llm', 'regex', 'llm']
    assert _calls(checker) == [BIBLIOGRAPHY, '\n'.join((ENTRIES[0], ENTRIES[2], ENTRIES[3]))]
    assert references[0]['url'] == 'https://example.org/stable'
    assert checker.last_reference_parser_method == 'llm'


def test_unrepaired_hard_failure_is_omitted_as_before(caplog):
    checker = _checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [_llm_row(1)] if text == BIBLIOGRAPHY else []
    )

    references = checker.parse_references(BIBLIOGRAPHY)

    assert _fields(references) == list(EXPECTED[:3])
    assert [ref['extraction_provenance']['parser'] for ref in references] == ['regex', 'llm', 'regex']
    assert '3 of 4 numbered references' in caplog.text


@pytest.mark.parametrize('failure', ['empty', 'exception', 'unmatched'])
def test_failed_llm_returns_the_unchanged_regex_result(failure):
    offline = ArxivReferenceChecker(llm_config={'disabled': True}).parse_references(BIBLIOGRAPHY)
    checker = _checker()
    checker.llm_extractor = Mock()
    if failure == 'exception':
        checker.llm_extractor.extract_references.side_effect = RuntimeError('synthetic provider failure')
    else:
        checker.llm_extractor.extract_references.return_value = (
            [] if failure == 'empty' else ['Q. Nobody#Unprinted synthetic work#Nowhere#1999#']
        )

    references = checker.parse_references(BIBLIOGRAPHY)

    assert references == offline
    assert [ref['entry_number'] for ref in references] == [23, 25, 26]
    assert references[1]['authors'] == ['Micah D']  # the known regex limit stays offline
    assert all(ref['extraction_provenance']['parser'] == 'regex' for ref in references)
    assert checker.last_reference_parser_method == 'regex'
    assert not checker.fatal_error
    # After the whole request only the entry without a usable regex row is
    # retried (targeted repair, as in the regex-first cascade).
    assert _calls(checker) == [BIBLIOGRAPHY, ENTRIES[3]]


LONG_ENTRIES = [f'[{n}] Ada Zabble and Bo Vemble. 2007. Synthetic sample number {n}. Tumble Press.'
                for n in range(1, 21)]


def _long_rows(text):
    return [f'Ada Zabble*Bo Vemble#Synthetic sample number {line.split("]")[0][1:]}#Tumble Press#2007#'
            for line in text.splitlines()]


def test_partial_whole_result_is_completed_by_chunks_of_unassigned_entries():
    bibliography = 'References\n' + '\n'.join(LONG_ENTRIES)
    checker = _checker()
    checker.llm_extractor = Mock()
    # Truncated provider output: only the first three entries come back.
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        _long_rows('\n'.join(LONG_ENTRIES[:3])) if text == bibliography else _long_rows(text)
    )

    references = checker.parse_references(bibliography)

    assert [(ref['entry_number'], ref['extraction_provenance']['parser']) for ref in references] == [
        (n, 'llm') for n in range(1, 21)
    ]
    assert _calls(checker) == [bibliography, '\n'.join(LONG_ENTRIES[3:11]),
                               '\n'.join(LONG_ENTRIES[11:19]), '\n'.join(LONG_ENTRIES[19:])]


@pytest.mark.parametrize('outage', ['empty', 'exception', 'unassignable'])
def test_no_chunk_retries_after_a_whole_call_without_assignable_rows(outage):
    bibliography = 'References\n' + '\n'.join(LONG_ENTRIES)
    checker = _checker()
    checker.llm_extractor = Mock()
    if outage == 'exception':
        checker.llm_extractor.extract_references.side_effect = RuntimeError('synthetic quota error')
    else:
        checker.llm_extractor.extract_references.return_value = (
            [] if outage == 'empty' else ['Q. Nobody#Unprinted synthetic work#Nowhere#1999#'] * 20
        )

    references = checker.parse_references(bibliography)

    assert references == ArxivReferenceChecker(llm_config={'disabled': True}).parse_references(bibliography)
    assert len(references) == 20
    assert _calls(checker) == [bibliography]


def test_soft_hint_slot_without_llm_row_keeps_regex_row_with_warning(caplog):
    checker = _checker()
    entry = ('[1] A. Quill, B. Vemble, C. Zorn, D. Pell, and E. Tarrow. '
             'Synthetic retrieval of lunar facts. arXiv, 2024.')
    bibliography = '\n'.join((entry, ENTRIES[2]))
    collapsed = {
        'raw_text': entry, 'entry_number': 1, 'title': 'Synthetic retrieval of lunar facts', 'year': 2024,
        'url': '', 'authors': ['Tarrow'], 'extraction_provenance': {'parser': 'regex', 'source_text': entry},
    }
    sound = checker._parse_references_regex(ENTRIES[2])
    checker._parse_references_regex = Mock(return_value=[collapsed, *sound])
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [_llm_row(2)] if text == bibliography else []
    )

    references = checker.parse_references(bibliography)

    assert [(ref['entry_number'], ref['authors'], ref['extraction_provenance']['parser'])
            for ref in references] == [
        (1, ['Tarrow'], 'regex'), (26, ['Kara Turner', 'Serge Bolin'], 'llm'),
    ]
    assert _calls(checker) == [bibliography, entry]
    assert 'Kept 1 numbered regex references with suspected author collapse' in caplog.text


def test_offline_numbered_path_is_unchanged():
    checker = _checker()
    deterministic = checker._parse_references_regex(BIBLIOGRAPHY)

    references = checker.parse_references(BIBLIOGRAPHY)

    assert references == [ref for ref in deterministic
                          if validate_parsed_references([ref], require_all=True)['is_valid']]
    assert checker.last_reference_parser_method == 'regex'


def test_printed_order_labels_duplicates_and_uids_survive_llm_first():
    first = '[8] Ada Zabble. 2007. Sorting lunar pebbles. Tumble Press.'
    other = '[2] A. Author, Methods for observations, 2024. https://example.org/stable'
    namesake = '[8] Bo Vemble. 2007. Sorting lunar pebbles. Tumble Press.'
    bibliography = '\n'.join((first, other, first, namesake))
    checker = _checker()
    deterministic = checker._parse_references_regex(bibliography)
    assert len(deterministic) == 4
    for index, reference in enumerate(deterministic):
        reference['ref_uid'] = f'uid-{index}'
    checker._parse_references_regex = Mock(return_value=deterministic)
    checker.llm_extractor = Mock()
    zabble = 'Ada Zabble#Sorting lunar pebbles#Tumble Press#2007#'
    vemble = 'Bo Vemble#Sorting lunar pebbles#Tumble Press#2007#'
    # The whole call deduplicates the repeated entry and reorders the rest.
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [vemble, _llm_row(0), zabble] if text == bibliography else [zabble]
    )

    references = checker.parse_references(bibliography)

    assert [(ref['entry_number'], ref['authors'], ref['raw_text']) for ref in references] == [
        (8, ['Ada Zabble'], first), (2, ['A. Author'], other),
        (8, ['Ada Zabble'], first), (8, ['Bo Vemble'], namesake),
    ]
    assert [ref['ref_uid'] for ref in references] == ['uid-0', 'uid-1', 'uid-2', 'uid-3']
    assert [ref['extraction_provenance']['parser'] for ref in references] == ['llm'] * 4
    assert _calls(checker) == [bibliography, first]


def test_llm_only_mode_keeps_its_own_path():
    checker = ArxivReferenceChecker(llm_config={'disabled': True}, extraction_mode='llm-only')
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [_llm_row(index) for index in range(4)]
    checker._parse_references_regex = Mock(side_effect=AssertionError('llm-only must not use regex'))

    references = checker.parse_references(BIBLIOGRAPHY)

    assert [(ref['authors'], ref['title']) for ref in references] == [(row[1], row[2]) for row in EXPECTED]
    assert _calls(checker) == [BIBLIOGRAPHY]


def test_sound_regex_row_is_kept_when_it_completes_an_llm_byline_with_the_same_title():
    checker = _checker()
    checker.llm_extractor = Mock()
    # Corroborated by the printed byline end, but the first author is lost.
    checker.llm_extractor.extract_references.return_value = [
        _llm_row(0), _llm_row(1), 'Serge Bolin#Cited sources in synthetic papers#Journal of Tests#2021#', _llm_row(3),
    ]

    references = checker.parse_references(BIBLIOGRAPHY)

    assert _fields(references) == list(EXPECTED)
    assert [ref['extraction_provenance']['parser'] for ref in references] == ['llm'] * 4
    assert {'field': 'authors', 'before': ['Serge Bolin'], 'after': ['Kara Turner', 'Serge Bolin'],
            'reason': 'printed_byline'} in references[2]['extraction_provenance']['repairs']
    assert _calls(checker) == [BIBLIOGRAPHY]


def test_soft_hinted_regex_row_still_completes_a_shorter_llm_byline():
    checker = _checker()
    entry = ('[1] A. Quill, B. Vemble, C. Zorn, D. Pell, and E. Tarrow. '
             'Synthetic retrieval of lunar facts. arXiv, 2024.')
    hinted = {
        'raw_text': entry, 'entry_number': 1, 'title': 'Synthetic retrieval of lunar facts', 'year': 2024,
        'url': '', 'authors': ['C. Zorn', 'D. Pell', 'E. Tarrow'],
        'extraction_provenance': {'parser': 'regex', 'source_text': entry},
    }
    assert numbered_author_collapse_issues(hinted)
    checker._parse_references_regex = Mock(return_value=[hinted])
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [
        'E. Tarrow#Synthetic retrieval of lunar facts#arXiv#2024#',
    ]

    [reference] = checker.parse_references(entry)

    assert reference['authors'] == ['C. Zorn', 'D. Pell', 'E. Tarrow']
    assert reference['extraction_provenance']['parser'] == 'llm'


@pytest.mark.parametrize('entry, llm_authors', [
    # LNCS: 'Last, F.:' bylines; the regex row is broken but passes hard checks.
    ('[1] Zabble, A., Vemble, B.: Sorting lunar pebbles quickly. In: Proc. Tests, pp. 1-9 (2007)',
     ['A. Zabble', 'B. Vemble']),
    # Vancouver with spelled-out given names from the LLM.
    ('[1] Zabble A, Vemble BC. Sorting lunar pebbles quickly. J Tests. 2007;3:1-9.',
     ['Ada Zabble', 'Bo C. Vemble']),
])
def test_surname_first_bylines_are_assigned_to_llm_rows(entry, llm_authors):
    bibliography = '\n'.join((ENTRIES[0], entry.replace('[1]', '[24]')))
    checker = _checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [
        _llm_row(0), f'{"*".join(llm_authors)}#Sorting lunar pebbles quickly#Proc. Tests#2007#',
    ]

    references = checker.parse_references(bibliography)

    assert _fields(references) == [EXPECTED[0], (24, llm_authors, 'Sorting lunar pebbles quickly', 2007)]
    assert [ref['extraction_provenance']['parser'] for ref in references] == ['llm', 'llm']
    assert _calls(checker) == [bibliography]


def test_printed_year_suffix_and_early_byline_end():
    entry = '[24] Ada Zabble and Bo Vemble. 2007a. Sorting lunar pebbles quickly. J. Tests, vol. 3, pp. 1-9.'
    bibliography = '\n'.join((ENTRIES[0], entry))
    checker = _checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [_llm_row(0), 'Ada Zabble#Sorting lunar pebbles quickly#Tumble Press#2007#'] if text == bibliography
        else ['Ada Zabble*Bo Vemble#Sorting lunar pebbles quickly#Tumble Press#2007#']
    )

    references = checker.parse_references(bibliography)

    # The byline that stops after the first author is not assigned; the
    # chunk retry for that entry delivers the full byline.
    assert _fields(references)[1] == (24, ['Ada Zabble', 'Bo Vemble'], 'Sorting lunar pebbles quickly', 2007)
    assert _calls(checker) == [bibliography, entry]


def test_unmapped_sound_regex_rows_survive_partial_llm_results():
    checker = _checker()
    deterministic = checker._parse_references_regex(BIBLIOGRAPHY)
    for reference in deterministic[:3]:  # sound rows whose source text was reflowed
        reference['extraction_provenance']['source_text'] += ' (reflowed)'
    checker._parse_references_regex = Mock(return_value=deterministic)
    offline = _checker()
    offline._parse_references_regex = Mock(return_value=deterministic)
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [_llm_row(1)] if text == BIBLIOGRAPHY else []
    )

    references = checker.parse_references(BIBLIOGRAPHY)

    assert [(ref['entry_number'], ref['extraction_provenance']['parser']) for ref in references] == [
        (23, 'regex'), (25, 'llm'), (26, 'regex'),
    ]
    # Offline behaviour is unchanged: its source mapping drops these rows.
    assert offline.parse_references(BIBLIOGRAPHY) == []


def test_llm_row_stays_primary_when_the_regex_title_disagrees():
    entry = ('[25] M. D. Dorn, A. Quill, B. Vemble, C. Zorn, D. Pell, E. Tarrow, F. Lune, G. Moss, and H. Fenn, '
             '"Synthetic lunar retrieval benchmarks," in Proc. Tests, 2023.')
    others = ('[1] D. Zabble. Sorting lunar pebbles. Tumble Press, 2007.',
              '[2] A. Author, Methods for observations, 2024.')
    bibliography = '\n'.join((*others, entry))
    names = ['M. D. Dorn', 'A. Quill', 'B. Vemble', 'C. Zorn', 'D. Pell', 'E. Tarrow', 'F. Lune', 'G. Moss', 'H. Fenn']
    checker = _checker()
    regex_row = next(ref for ref in checker._parse_references_regex(bibliography) if ref['entry_number'] == 25)
    # The regex byline swallows the title and is a superset of the LLM byline.
    assert regex_row['title'] == 'Tests' and len(regex_row['authors']) == 9
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [
        'D. Zabble#Sorting lunar pebbles#Tumble Press#2007#',
        'A. Author#Methods for observations#Synthetic Venue#2024#',
        f'{"*".join(names)}#Synthetic lunar retrieval benchmarks#Proc. Tests#2023#',
    ]

    references = checker.parse_references(bibliography)

    assert _fields(references) == [
        (1, ['D. Zabble'], 'Sorting lunar pebbles', 2007), (2, ['A. Author'], 'Methods for observations', 2024),
        (25, names, 'Synthetic lunar retrieval benchmarks', 2023),
    ]
    assert [ref['extraction_provenance']['parser'] for ref in references] == ['llm'] * 3


def test_byline_that_drops_a_short_last_surname_is_not_assigned():
    entry = '[24] D. Zabble, B. Vemble, C. Qo. Sorting lunar pebbles quickly. J. Tests, vol. 3, pp. 1-9, 2007.'
    bibliography = '\n'.join((ENTRIES[0], entry))
    checker = _checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.side_effect = lambda text, **_: (
        [_llm_row(0), 'D. Zabble*B. Vemble#Sorting lunar pebbles quickly#J. Tests#2007#'] if text == bibliography
        else ['D. Zabble*B. Vemble*C. Qo#Sorting lunar pebbles quickly#J. Tests#2007#']
    )

    references = checker.parse_references(bibliography)

    assert references[1]['authors'] == ['D. Zabble', 'B. Vemble', 'C. Qo']
    assert _calls(checker) == [bibliography, entry]


def test_llm_title_inside_another_printed_title_is_not_assigned_there():
    the_graph = '[1] Ada Zabble. The Graph of pebbles. Journal Xi, vol. 1, 2007.'
    a_graph = '[2] Ada Zabble. A Graph of pebbles. Journal Ypsilon, vol. 2, 2007.'
    other = '[3] Bo Vemble. Zabble on Pebbles. Journal Zeta, vol. 3, 2008.'
    bibliography = '\n'.join((the_graph, a_graph, other))
    checker = _checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [
        # The LLM dropped the leading article of entry 1.
        'Ada Zabble#Graph of pebbles#Journal Xi#2007#',
        'Ada Zabble#A Graph of pebbles#Journal Ypsilon#2007#',
        # A surname that is only printed inside a title is no byline.
        'Zabble#Pebbles#Journal Zeta#2008#',
    ]

    references = checker.parse_references(bibliography)

    assert [(ref['entry_number'], ref['extraction_provenance']['parser']) for ref in references] == [
        (1, 'regex'), (2, 'llm'), (3, 'regex'),
    ]
    assert (references[1]['title'], references[1]['venue']) == ('A Graph of pebbles', 'Journal Ypsilon')
    # Entries 1 and 3 had no assignable row and were retried once as a chunk.
    assert _calls(checker) == [bibliography, f'{the_graph}\n{other}']


@pytest.mark.parametrize('llm_row', [
    'Q. Nobody#Unprinted synthetic work#Nowhere#1999#',  # invented
    'Kara Turner#Cited sources in synthetic papers#Journal of Tests#2021#',  # byline stops early
])
def test_selected_entry_keeps_sound_regex_row_against_uncorroborated_llm_row(llm_row):
    bibliography = '\n'.join(('[1] A. Author, Methods for observations, 2024. https://example.org/stable',
                              '[2] Kara Turner and Serge Bolin. 2021. Cited sources in synthetic papers. '
                              'Journal of Tests.',
                              '[3] Ada Zabble. 2007. Sorting lunar pebbles. Tumble Press.'))
    checker = _checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [llm_row]

    selected = checker.parse_reference_entry(bibliography, 2)

    assert selected['authors'] == ['Kara Turner', 'Serge Bolin']
    assert selected['extraction_provenance']['parser'] == 'regex'


def test_selected_entry_llm_row_keeps_the_printed_link():
    bibliography = '\n'.join(('[1] A. Author, Methods for observations, 2024. https://example.org/stable',
                              '[2] Kara Turner and Serge Bolin. 2021. Cited sources in synthetic papers. '
                              'Journal of Tests.',
                              '[3] Ada Zabble. 2007. Sorting lunar pebbles. Tumble Press.'))
    checker = _checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = ['A. Author#Methods for observations#Tests#2024#']

    selected = checker.parse_reference_entry(bibliography, 1)

    assert (selected['authors'], selected['url'], selected['extraction_provenance']['parser']) == (
        ['A. Author'], 'https://example.org/stable', 'llm')
