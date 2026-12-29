"""A check whose LLM lost a block of the bibliography says so, and the next check reads the list again."""

import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend import cli, main
from backend import refchecker_wrapper as wrapper
from backend.database import Database
from refchecker.llm.base import incomplete_extraction_summary
from tests.unit.test_failed_llm_chunks import COUNT, FakeProvider, _entry, _failing

ENTRIES = [_entry(number) for number in range(1, COUNT + 1)]
TEXT = '\n\n'.join(entry.printed for entry in ENTRIES)
LOST = {'failed_chunks': 1, 'total_chunks': 3}


@pytest.fixture
def database(monkeypatch, tmp_path):
    saved = Database(str(tmp_path / 'checks.db'))
    asyncio.run(saved.init_db())
    monkeypatch.setattr(main, 'db', saved)
    monkeypatch.setattr(main, '_get_configured_cache_dir', AsyncMock(return_value=str(tmp_path / 'cache')))
    monkeypatch.setattr(main, '_get_configured_database_paths', AsyncMock(return_value={}))
    monkeypatch.setattr(main, '_log_usage_event_safe', AsyncMock())
    monkeypatch.setattr(main.manager, 'send_message', AsyncMock())
    monkeypatch.setattr(main.manager, 'active_connections', {'s': []})

    async def nothing_to_look_up(_self, references, _total, *_args, **_kwargs):
        await _self._check_cancelled()
        return [{**ref, 'index': i, 'status': 'verified', 'errors': [], 'warnings': []}
                for i, ref in enumerate(references, 1)], *[0] * 9

    monkeypatch.setattr(wrapper.ProgressRefChecker, '_check_references_parallel', nothing_to_look_up)
    return saved


def _check(monkeypatch, database, provider, source, source_type, cancel_after_reading=False):
    class Checker(wrapper.ProgressRefChecker):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.llm = provider

        async def emit_progress(self, event, data):
            await super().emit_progress(event, data)
            if event == 'references_extracted' and cancel_after_reading:
                self.cancel_event.set()

    async def run():
        monkeypatch.setattr(main, 'ProgressRefChecker', Checker)
        check_id = await database.create_pending_check('A paper', source, source_type)
        await main.run_check('s', check_id, source, source_type, 'fake', None, None, None, False, asyncio.Event())
        in_history = next(item for item in await database.get_history() if item['id'] == check_id)
        return await database.get_check_by_id(check_id), in_history

    return asyncio.run(run())


@pytest.mark.parametrize('kind', ['pasted text', 'text file', 'document'])
def test_a_lost_block_is_saved_with_the_check_and_read_again_by_the_next(monkeypatch, tmp_path, database, kind):
    source, source_type = TEXT, 'text'
    if kind != 'pasted text':
        path = tmp_path / ('list.txt' if kind == 'text file' else 'paper.docx.txt')
        path.write_text(TEXT if kind == 'text file' else f'A body that cites nothing.\n\nReferences\n\n{TEXT}')
        source, source_type = str(path), 'file'

    check, in_history = _check(
        monkeypatch, database, FakeProvider(ENTRIES, _failing(ENTRIES[49].title)), source, source_type)
    assert check['status'] == 'completed' and 0 < check['total_refs'] < COUNT
    assert check['incomplete_extraction'] == in_history['incomplete_extraction'] == LOST

    again, in_history = _check(monkeypatch, database, FakeProvider(ENTRIES), source, source_type)
    assert again['total_refs'] == COUNT
    assert again['incomplete_extraction'] is None and in_history['incomplete_extraction'] is None

    from_cache, _ = _check(monkeypatch, database, FakeProvider([]), source, source_type)
    assert (from_cache['total_refs'], from_cache['extraction_method']) == (COUNT, 'cache')


@pytest.mark.parametrize('source_type', ['text', 'file'])
def test_a_complete_list_from_the_cache_is_not_called_incomplete(monkeypatch, tmp_path, database, source_type):
    """The list is read before the cache is asked. A block without references is never in the LLM cache."""
    path = tmp_path / 'list.txt'
    path.write_text(TEXT + '\n\n' + '\n\n'.join(['A row of an appendix table without any reference.'] * 300))
    first, _ = _check(monkeypatch, database, FakeProvider(ENTRIES), str(path), source_type)
    assert first['incomplete_extraction'] is None

    appendix_fails = FakeProvider(ENTRIES, lambda prompt, _attempt: (
        None if any(entry.printed in prompt for entry in ENTRIES) else RuntimeError('malformed answer')))
    again, _ = _check(monkeypatch, database, appendix_fails, str(path), source_type)

    assert (again['total_refs'], again['extraction_method']) == (first['total_refs'], 'cache')
    assert again['incomplete_extraction'] is None


def test_a_silent_numbered_gap_is_saved_with_the_check_but_not_cached(monkeypatch, database):
    entries = [_entry(number) for number in range(1, 4)]
    for number, entry in enumerate(entries, 1):
        entry.printed = f'[{number}] {entry.printed}'
    text = '\n'.join(entry.printed for entry in entries)
    from refchecker.core.refchecker import ArxivReferenceChecker

    regex_parse = ArxivReferenceChecker._parse_references_regex

    def without_second_entry(self, bibliography):
        return [ref for ref in regex_parse(self, bibliography) if ref.get('entry_number') != 2]

    monkeypatch.setattr(ArxivReferenceChecker, '_parse_references_regex', without_second_entry)

    first, history = _check(monkeypatch, database, FakeProvider([entries[0], entries[2]]), text, 'text')
    assert first['status'] == 'completed' and first['total_refs'] == 2
    assert first['incomplete_extraction'] == history['incomplete_extraction'] == {
        'missing_entries': 1, 'total_entries': 3, 'missing_numbers': [2],
    }
    assert '1 of 3 printed entries could not be extracted: [2]' in incomplete_extraction_summary(first['incomplete_extraction'])

    again, _ = _check(monkeypatch, database, FakeProvider(entries), text, 'text')
    assert again['total_refs'] == 3 and again['incomplete_extraction'] is None


def test_a_cancelled_check_keeps_the_note(monkeypatch, database):
    provider = FakeProvider(ENTRIES, _failing(ENTRIES[49].title))
    check, in_history = _check(monkeypatch, database, provider, TEXT, 'text', cancel_after_reading=True)

    assert check['status'] == 'cancelled'
    assert check['incomplete_extraction'] == in_history['incomplete_extraction'] == LOST


def test_the_command_line_tells_the_lost_block(monkeypatch, tmp_path, database, capsys):
    path = tmp_path / 'list.txt'
    path.write_text(TEXT)
    checker = wrapper.ProgressRefChecker(use_llm=False, progress_callback=AsyncMock())
    checker.llm = FakeProvider(ENTRIES, _failing(ENTRIES[49].title))
    monkeypatch.setattr(cli, '_build_checker', lambda _args: checker)
    monkeypatch.setattr('refchecker.core.retraction.check_retractions', lambda _refs: None)

    output = asyncio.run(cli._analyze_paper(SimpleNamespace(paper=str(path))))
    cli._print_human_report(output)

    assert output['incomplete_extraction'] == LOST
    assert '1 of 3' in capsys.readouterr().out


def test_a_locked_database_costs_neither_the_check_nor_the_note(monkeypatch, database):
    save = AsyncMock(side_effect=sqlite3.OperationalError('database is locked'))
    monkeypatch.setattr(database, 'update_check_incomplete_extraction', save)

    check, _ = _check(monkeypatch, database, FakeProvider(ENTRIES, _failing(ENTRIES[49].title)), TEXT, 'text')

    save.assert_awaited_once()
    assert check['status'] == 'completed' and check['total_refs'] > 0
    assert check['incomplete_extraction'] == LOST


@pytest.mark.parametrize('numbers, end', [
    (None, 'could not be extracted'),  # Saved before the numbers were kept.
    ([3, 7], 'could not be extracted: [3], [7]'),
    ([1, 2, 3, 4, 5, 6, 7, 8], 'could not be extracted: [1], [2], [3], [4], [5] and 3 more'),
])
def test_the_command_line_names_the_first_missing_entries(numbers, end):
    lost = {'missing_entries': len(numbers or [1]), 'total_entries': 9}
    if numbers:
        lost['missing_numbers'] = numbers
    assert incomplete_extraction_summary(lost).endswith(end)


def test_the_command_line_note_prints_on_a_windows_console():
    assert incomplete_extraction_summary(LOST).encode('cp1252')
