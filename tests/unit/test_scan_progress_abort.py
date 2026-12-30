import asyncio

from backend.scan_database_progress import ScanDatabaseProgress


def test_fast_rows_do_not_emit_and_abort_discards_pending_telemetry():
    async def scenario():
        sent = []

        async def emit(kind, payload):
            sent.append((kind, payload))

        ticks = []

        class Handle:
            def cancel(self):
                pass

        def schedule(_delay, tick):
            ticks.append(tick)
            return Handle()

        progress = ScanDatabaseProgress(emit, schedule=schedule)
        for uid in map(str, range(20)):
            progress.start(uid)
            progress.record(uid, {'database': 'test', 'status': 'matched'})
            progress.finish(uid)
        await asyncio.sleep(0)
        assert len(ticks) == 1
        ticks[0]()
        await asyncio.sleep(0)
        assert sent == []
        progress.start('pending')
        progress.record('pending', {'database': 'test', 'status': 'searching'})
        await progress.abort()
        progress.record('pending', {'database': 'test', 'status': 'matched'})
        await progress.close()
        assert sent == []

    asyncio.run(scenario())
