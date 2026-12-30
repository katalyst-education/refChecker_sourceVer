import asyncio
import json
import threading
from contextvars import ContextVar
from unittest.mock import AsyncMock

from backend.scan_database_progress import ScanDatabaseProgress, record_scan_database_progress
from refchecker.utils.run_context import ContextThreadPoolExecutor


class Clock:
    def __init__(self):
        self.now = 0
        self.timers = {}

    def schedule(self, delay, callback):
        token = object()
        self.timers[token] = (self.now + round(delay * 1000), callback)

        class Handle:
            def cancel(_self):
                self.timers.pop(token, None)

        return Handle()

    async def advance(self, sink, millis):
        await asyncio.sleep(0)  # let the worker wakeup arm the timer
        self.now += millis
        for token, (when, callback) in list(self.timers.items()):
            if when <= self.now:
                self.timers.pop(token)
                callback()
                await sink._task


def test_websocket_bootstrap_queues_live_results_without_replaying_telemetry():
    from backend.websocket_manager import ConnectionManager

    async def scenario():
        manager = ConnectionManager()
        session = 'synthetic-reconnect'
        replay_started, allow_replay = asyncio.Event(), asyncio.Event()
        received = []

        class Socket:
            async def accept(self):
                pass

            async def send_text(self, text):
                kind = json.loads(text)['type']
                if kind == 'references_extracted':
                    replay_started.set()
                    await allow_replay.wait()
                received.append(kind)

        await manager.send_message(session, 'references_extracted', {})
        reconnect = asyncio.create_task(manager.connect(Socket(), session, scan_snapshot=lambda: {'check_id': 2}))
        await replay_started.wait()
        await manager.send_message(session, 'reference_database_progress', {})
        await manager.send_message(session, 'reference_result', {})
        await manager.send_message(session, 'completed', {})
        allow_replay.set()
        await reconnect
        assert received == ['references_extracted', 'scan_reference_snapshot', 'reference_result', 'completed']

    asyncio.run(scenario())


def test_coalesces_threads_per_uid_and_flushes_in_order():
    async def scenario():
        clock, messages = Clock(), []
        attribution = ContextVar('synthetic_scan')
        attribution.set('check')

        async def emit(kind, payload):
            messages.append((kind, payload))

        sink = ScanDatabaseProgress(emit, schedule=clock.schedule)
        sink.start('row-a')
        sink.start('row-b')

        def provider(source, statuses):
            assert attribution.get() == 'check'
            for status in statuses:
                record_scan_database_progress(dict(database=source, status=status, candidate='not sent'))

        def verify(source, statuses):
            with ContextThreadPoolExecutor(1) as pool:
                pool.submit(provider, source, statuses).result()

        async def events(uid, database, *statuses):
            await asyncio.to_thread(sink.run, uid, verify, database, statuses)

        await asyncio.gather(events('row-a', 'crossref', 'searching', 'matched'),
                             events('row-b', 'crossref', 'searching'))
        await events('row-a', 'openalex', *(['searching'] * 1000))
        await clock.advance(sink, 199)
        assert len(clock.timers) == 1
        assert not messages
        await clock.advance(sink, 1)
        await events('row-b', 'crossref', 'no_match')
        sink.finish('row-b')
        await emit('reference_result', {'ref_uid': 'row-b'})
        await events('row-b', 'late-source', 'matched')
        await events('row-a', 'openalex', 'rate_limited')
        await clock.advance(sink, 200)
        await sink.close()
        await events('row-a', 'late-source', 'matched')
        await emit('completed', {})
        await clock.advance(sink, 200)
        assert messages == [
            ('reference_database_progress', {'sequence': 1, 'references': [
                {'ref_uid': 'row-a', 'done': 1, 'total': 2}, {'ref_uid': 'row-b', 'done': 0, 'total': 1}]}),
            ('reference_result', {'ref_uid': 'row-b'}),
            ('reference_database_progress', {'sequence': 2, 'references': [{'ref_uid': 'row-a', 'done': 2, 'total': 2}]}),
            ('completed', {}),
        ]
        assert not clock.timers

    asyncio.run(scenario())


def test_normal_scan_uses_the_same_uids_for_settled_placeholders_workers_and_rows(monkeypatch, tmp_path):
    from backend import refchecker_wrapper as wrapper
    from backend.database import db, ensure_reference_uids

    citation = {'entry_number': 7, 'title': 'A Synthetic Study', 'authors': ['A. Example'],
                'year': 2020, 'venue': 'Imaginary Journal', 'volume': '2'}
    refs = [dict(citation), dict(citation)]
    document_order = [row['ref_uid'] for row in ensure_reference_uids(refs)]
    release_first = threading.Event()
    monkeypatch.setattr(wrapper, 'cached_bibliography', lambda *args: refs)
    monkeypatch.setattr(db, 'lookup_verified_reference', AsyncMock(return_value=None))

    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.check_id = 1
    checker.cache_dir = str(tmp_path)
    checker.llm = None
    checker.extraction_mode = 'cascade'
    checker._bibliography_cache_identity = lambda: 'synthetic'
    checker._check_cancelled = AsyncMock()
    received = []

    async def emit(kind, payload):
        received.append((kind, payload))
        if kind == 'reference_result' and payload['index'] == 2:
            release_first.set()

    async def unchanged(_ref, result):
        return result

    def verify(reference, index):
        record_scan_database_progress({'database': 'crossref', 'status': 'searching'})
        if index == 1:
            assert release_first.wait(5), 'second row did not finish first'
        record_scan_database_progress({'database': 'crossref', 'status': 'matched'})
        assert reference['ref_uid'] == document_order[index - 1]
        return {**citation, 'index': index, 'status': 'verified'}  # no UID from the verifier

    checker.emit_progress = checker.progress_callback = emit
    checker._check_reference_sync = verify
    checker._add_citation_comparisons = unchanged
    result = asyncio.run(checker.check_paper('Synthetic input for the cached bibliography.', 'text'))
    assert [row['ref_uid'] for row in result['references']] == document_order
    placeholders = next(payload['references'] for kind, payload in received if kind == 'references_extracted')
    assert [(row['entry_number'], row['ref_uid']) for row in placeholders] == list(zip([7, 7], document_order))
    assert [payload['ref_uid'] for kind, payload in received if kind == 'reference_result'] == document_order[::-1]
    for uid in document_order:
        progress = [i for i, (kind, payload) in enumerate(received) if kind == 'reference_database_progress'
                    and any(row['ref_uid'] == uid for row in payload['references'])]
        final = next(i for i, (kind, payload) in enumerate(received) if kind == 'reference_result' and payload['ref_uid'] == uid)
        assert all(position < final for position in progress)
    assert received[-1][0] == 'completed'


def test_slow_progress_socket_cannot_hold_result_ordering():
    async def scenario():
        calls = []

        async def emit(_kind, _payload):
            try:
                await asyncio.Future()
            finally:
                calls.append('send cancelled')

        clock = Clock()
        began = asyncio.Event()
        original_emit = emit

        async def blocked_emit(kind, payload):
            began.set()
            await original_emit(kind, payload)

        sink = ScanDatabaseProgress(blocked_emit, schedule=clock.schedule)
        sink.start('a')
        sink.record('a', {'database': 'crossref', 'status': 'searching'})
        await asyncio.sleep(0)
        _, tick = next(iter(clock.timers.values()))
        tick()
        await began.wait()
        sink.finish('a')
        calls.append('reference_result')
        await sink.abort()
        assert calls == ['reference_result', 'send cancelled']

    asyncio.run(scenario())
