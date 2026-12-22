"""How many references one document checks at the same time: 6, in a batch 4, unless the user chose a number."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from backend import concurrency, main
from backend.database import Database


class _Checker:
    """Reads a list, then reports the limit a scan would use now."""

    limits = []

    def __init__(self, **kwargs):
        self.progress_callback = kwargs['progress_callback']

    async def check_paper(self, paper_source, _source_type):
        await asyncio.sleep(0.05)
        await self.progress_callback('references_extracted', {'total_refs': 1, 'references': []})
        self.limits.append(concurrency.create_limiter().max_concurrent)
        await asyncio.sleep(0.05)
        return {
            'paper_title': 'A paper', 'paper_source': paper_source, 'extraction_method': 'text', 'references': [],
            'summary': {'total_refs': 0, 'errors_count': 0, 'warnings_count': 0, 'unverified_count': 0},
        }


@pytest.fixture
def app(monkeypatch, tmp_path):
    database = Database(str(tmp_path / 'limits.db'))
    asyncio.run(database.init_db())
    events = AsyncMock()
    monkeypatch.setattr(main, 'db', database)
    monkeypatch.setattr(main, 'ProgressRefChecker', _Checker)
    monkeypatch.setattr(main, '_log_usage_event_safe', events)
    monkeypatch.setattr(main.manager, 'send_message', AsyncMock())
    monkeypatch.setattr(main.manager, 'active_connections', dict.fromkeys(('single', 'batch', 'afterwards'), []))
    monkeypatch.setattr(main, 'active_checks', {})
    monkeypatch.setattr(_Checker, 'limits', [])
    asyncio.run(concurrency.init_limiter())
    yield database, events
    asyncio.run(concurrency.init_limiter())


async def _check(database, session, batch_id=None):
    check_id = await database.create_pending_check('A paper', 'text', 'text')
    main.active_checks[session] = {'check_id': check_id, 'batch_id': batch_id, 'user_id': None}
    await main.run_check(session, check_id, 'text', 'text', 'anthropic', None, None, None, False, asyncio.Event())


@pytest.mark.parametrize('chosen, single, batch', [(None, 6, 4), (3, 3, 3), (9, 9, 9)])
def test_a_single_document_checks_more_at_once_than_one_of_a_batch(app, chosen, single, batch):
    database, _events = app

    async def scans():
        if chosen:
            await concurrency.set_default_max_concurrent(chosen)
        await asyncio.gather(_check(database, 'single'), _check(database, 'batch', 'b1'))
        await _check(database, 'afterwards')

    asyncio.run(scans())
    assert sorted(_Checker.limits[:2]) == sorted([single, batch]) and _Checker.limits[2] == single


def test_the_completed_event_tells_how_long_reading_the_list_took(app):
    database, events = app
    asyncio.run(_check(database, 'batch', 'b1'))

    payload = next(call.kwargs['payload'] for call in events.await_args_list if call.args[0] == 'check.completed')
    assert 40 <= payload['extraction_ms'] <= payload['duration_ms'] - 40
    assert payload['max_concurrent_checks'] == 4
