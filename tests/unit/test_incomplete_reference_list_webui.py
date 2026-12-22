"""A check whose LLM lost a block of the bibliography says so, and the next check reads the list again."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from backend import main
from backend import refchecker_wrapper as wrapper
from backend.database import Database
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
        return [{**ref, 'index': i, 'status': 'verified', 'errors': [], 'warnings': []}
                for i, ref in enumerate(references, 1)], *[0] * 9

    monkeypatch.setattr(wrapper.ProgressRefChecker, '_check_references_parallel', nothing_to_look_up)
    return saved


def _check(monkeypatch, database, provider, source, source_type):
    class Checker(wrapper.ProgressRefChecker):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.llm = provider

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
