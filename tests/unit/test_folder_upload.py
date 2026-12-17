import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import pytest
from httpx import ASGITransport, AsyncClient

from backend import check_folders
from backend.auth import UserInfo
from backend.database import Database

pytestmark = pytest.mark.anyio


def override_current_user(monkeypatch, app, factory):
    """Override every live require_user: other tests reload backend.auth/main."""
    import sys

    from backend import folder_routes
    candidates = {sys.modules['backend.auth'].require_user, folder_routes.require_user,
                  getattr(sys.modules.get('backend.main'), 'require_user', None)}
    for dependency in candidates - {None}:
        monkeypatch.setitem(app.dependency_overrides, dependency, factory)


@pytest.fixture
async def database(tmp_path):
    db = Database(str(tmp_path / "history.db"))
    await db.init_db()
    return db


def configure_api(monkeypatch, tmp_path, database, user_id):
    from backend import main as api

    monkeypatch.setattr(api, 'db', database)
    monkeypatch.setattr(api, 'get_uploads_dir', lambda: tmp_path / 'uploads')
    override_current_user(monkeypatch, api.app,
                          lambda: UserInfo(id=user_id, provider='local', name='Fixture'))
    return api


async def create_folder(database, owner):
    async with aiosqlite.connect(database.db_path) as connection:
        folder = await check_folders.create_folder(connection, owner, "Private")
        await connection.commit()
        return folder['id']


async def check_state(database, check_id):
    async with aiosqlite.connect(database.db_path) as connection:
        async with connection.execute(
            "SELECT status, folder_id, pending_folder_id FROM check_history WHERE id = ?", (check_id,),
        ) as cursor:
            return await cursor.fetchone()


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("user_id,foreign_owner", [(0, 11), (11, None), (11, 12)])
async def test_multipart_rejects_foreign_or_missing_target_before_upload(
    database, tmp_path, monkeypatch, batch, user_id, foreign_owner,
):
    folder_id = await create_folder(database, foreign_owner)
    api = configure_api(monkeypatch, tmp_path, database, user_id)
    async with AsyncClient(transport=ASGITransport(app=api.app), base_url='http://test') as client:
        path = '/api/check/batch/files' if batch else '/api/check'
        files = {'files' if batch else 'file': ('paper.txt', b'contents', 'text/plain')}
        for target in (folder_id, 999, 2**63):
            response = await client.post(path, files=files, data={
                'source_type': 'file', 'target_folder_id': str(target), 'use_llm': 'false',
            })
            assert response.status_code == (422 if target == 2**63 else 404)
            if target != 2**63:
                assert response.json() == {'detail': 'Folder not found'}
    assert not (tmp_path / 'uploads').exists()
    assert await database.get_history() == []


async def test_upgrade_preserves_existing_membership(database):
    folder_id = await create_folder(database, None)
    check_id = await database.create_pending_check('Existing', 'paper.txt', 'file')
    async with aiosqlite.connect(database.db_path) as connection:
        await connection.execute("UPDATE check_history SET folder_id = ?, status = 'completed'", (folder_id,))
        await connection.execute("ALTER TABLE check_history DROP COLUMN pending_folder_id")
        await connection.commit()
    await database.init_db()
    await database.init_db()
    assert await check_state(database, check_id) == ('completed', folder_id, None)


async def test_target_requires_file_mode(database, tmp_path, monkeypatch):
    folder_id = await create_folder(database, None)
    api = configure_api(monkeypatch, tmp_path, database, 0)
    async with AsyncClient(transport=ASGITransport(app=api.app), base_url='http://test') as client:
        response = await client.post('/api/check', files={
            'source_type': (None, 'text'), 'source_text': (None, 'Paper'),
            'target_folder_id': (None, str(folder_id)),
        })
    assert response.status_code == 422
    assert await database.get_history() == []


async def complete_upload(database, check_id):
    return await database.update_check_results(
        check_id, paper_title=None, total_refs=0, errors_count=0, warnings_count=0,
        suggestions_count=0, unverified_count=0, refs_with_errors=0, refs_with_warnings_only=0,
        refs_verified=0, results=[], complete_folder_upload=True,
    )


async def test_shared_detail_hides_pending_target_and_final_membership(database):
    folder_id = await create_folder(database, 11)
    check_id = await database.create_pending_check('Shared', 'paper.txt', 'file',
                                                   user_id=11, pending_folder_id=folder_id)
    await database.set_check_team(check_id, 7)
    pending = await database.get_check_by_id(check_id, user_id=12, team_ids=[7])
    assert pending['status'] == 'in_progress'
    assert not {'folder_id', 'pending_folder_id'} & pending.keys()
    assert await complete_upload(database, check_id)
    done = await database.get_check_by_id(check_id, user_id=12, team_ids=[7])
    assert done['status'] == 'completed'
    assert not {'folder_id', 'pending_folder_id'} & done.keys()


@pytest.mark.parametrize('folder_change', ['deleted', 'new_owner'])
async def test_live_completion_rechecks_folder(database, folder_change):
    folder_id = await create_folder(database, 11)
    check_id = await database.create_pending_check('Paper', 'paper.txt', 'file',
                                                   user_id=11, pending_folder_id=folder_id)
    async with aiosqlite.connect(database.db_path) as connection:
        if folder_change == 'deleted':
            await connection.execute("DELETE FROM check_folders WHERE id = ?", (folder_id,))
        else:
            await connection.execute("UPDATE check_folders SET user_id = NULL WHERE id = ?", (folder_id,))
        await connection.commit()
    assert await complete_upload(database, check_id)
    assert await check_state(database, check_id) == ('completed', None, None)


@pytest.mark.parametrize('winner', ['live', 'reconciler', 'batch_cancel'])
async def test_first_terminal_write_wins(database, winner):
    folder_id = await create_folder(database, None)
    check_id = await database.create_pending_check('Paper', 'paper.txt', 'file',
                                                   batch_id='batch', pending_folder_id=folder_id)
    if winner == 'live':
        assert await complete_upload(database, check_id)
        expected = ('completed', folder_id, None)
    elif winner == 'reconciler':
        await database.update_check_progress(check_id, 1, 0, 0, 0, 0, results=[{'status': 'verified'}])
        assert await database.finalize_stale_check(check_id) == 'completed'
        expected = ('completed', None, None)
    else:
        assert await database.cancel_batch('batch') == 1
        expected = ('cancelled', None, None)
    assert not await complete_upload(database, check_id)
    assert not await database.update_check_status(check_id, 'error', only_in_progress=True)
    assert not await database.update_check_status(check_id, 'cancelled', only_in_progress=True)
    assert not await database.finalize_stale_check(check_id)
    assert not await database.cancel_batch('batch')
    assert await check_state(database, check_id) == expected


class ConnectedSessions:
    def __contains__(self, _session_id):
        return True


@pytest.mark.parametrize('batch,user_id,outcome,targeted', [
    (False, 0, 'completed', True), (True, 11, 'completed', True), (False, 0, 'error', True),
    (False, 11, 'cancelled', True), (True, 11, 'cancelled', True), (False, 0, 'completed', False),
    (False, 0, 'cancelled', False), (False, 0, 'completed_stop_late', False),
    (False, 0, 'cancelled_at_write', False), (False, 0, 'completed_reconnect', False),
    (False, 0, 'cancelled_partial', False), (False, 0, 'completed_phase', False),
])
async def test_upload_terminal_event_timing(database, tmp_path, monkeypatch, batch, user_id, outcome, targeted):
    folder_id = await create_folder(database, user_id or None) if targeted else None
    api = configure_api(monkeypatch, tmp_path, database, user_id)
    monkeypatch.setattr(api, 'active_checks', {})
    monkeypatch.setattr(api, '_acquire_user_check_slot', AsyncMock(return_value=True))
    monkeypatch.setattr(api, '_release_user_check_slot', AsyncMock())
    monkeypatch.setattr(api, '_get_configured_database_paths', AsyncMock(return_value={}))
    monkeypatch.setattr(api, '_get_database_health_paths', AsyncMock(return_value={}))
    monkeypatch.setattr(api, '_get_configured_cache_dir', AsyncMock(return_value=None))
    monkeypatch.setattr(api, 'get_text_thumbnail_async', AsyncMock(return_value=None))
    monkeypatch.setattr(api.ScanRun, 'start', lambda *_: SimpleNamespace(set_config=lambda **_: None, finish=AsyncMock()))

    release_checker = asyncio.Event()
    checker_reported = asyncio.Queue()
    committed = asyncio.Event()
    release_after_commit = asyncio.Event()
    if outcome == 'completed_stop_late':
        async def hold_in_seen_refs_backstop(*args, **kwargs):
            committed.set()
            await release_after_commit.wait()

        monkeypatch.setattr(database, 'upsert_verified_reference', hold_in_seen_refs_backstop)
    if outcome == 'cancelled_at_write':
        save = database.update_check_results

        async def hold_before_commit(**kwargs):
            committed.set()
            await release_after_commit.wait()
            return await save(**kwargs)

        monkeypatch.setattr(database, 'update_check_results', hold_before_commit)
    emitted = []
    summary = dict(total_refs=0, errors_count=0, warnings_count=0, unverified_count=0)
    message = 'Preserve the wrapper completion payload'
    row_a = {'index': 1, 'ref_uid': 'a', 'title': 'A'}
    row_b = {'index': 2, 'ref_uid': 'b', 'title': 'B', 'status': 'verified'}
    row_c = {'index': 3, 'ref_uid': 'c', 'title': 'C', 'status': 'verified'}
    if outcome == 'completed_reconnect':
        summary['total_refs'] = 2
    if outcome == 'cancelled_partial':
        summary['total_refs'] = 3

    class Checker:
        def __init__(self, progress_callback, **_):
            self.progress = progress_callback

        async def check_paper(self, source, _source_type):
            if outcome == 'cancelled_partial':
                await self.progress('references_extracted', {'references': [row_a, row_b, row_c], 'total_refs': 3})
                await self.progress('reference_result', row_b)
                await self.progress('summary_update', {**summary, 'processed_refs': 1, 'refs_verified': 1})
                await self.progress('checking_reference', {'ref_uid': 'a'})
                await self.progress('reference_result', row_c)
                checker_reported.put_nowait(True)
                await release_checker.wait()
            if outcome == 'completed_reconnect':
                await self.progress('references_extracted', {'references': [row_a, row_b], 'total_refs': 2})
                await self.progress('reference_result', row_b)
                await self.progress('summary_update', {**summary, 'processed_refs': 1})
            if outcome == 'completed_phase':
                await self.progress('extracting', {'message': 'Extracting text from file...'})
            if outcome == 'error':
                await self.progress('error', {'message': 'checker failure'})
            else:
                await self.progress('completed', {**summary, 'message': message})
            checker_reported.put_nowait(True)
            await release_checker.wait()
            if outcome == 'error':
                raise RuntimeError('checker failure')
            refs = []
            if outcome == 'completed_stop_late':
                refs = [row_b]
            elif outcome == 'completed_reconnect':
                checked_a = {**row_a, 'status': 'verified'}
                await self.progress('reference_result', checked_a)
                refs = [checked_a, row_b]
            return {'paper_title': 'Paper', 'paper_source': source, 'summary': summary, 'references': refs}

        def close(self):
            pass

    async def send(session, event, data):
        if event in {'completed', 'error', 'cancelled'}:
            emitted.append((session, event, data, await check_state(database, data['check_id'])))

    from backend.websocket_manager import ConnectionManager
    manager = ConnectionManager()
    manager.active_connections = ConnectedSessions()
    manager.send_message = send
    monkeypatch.setattr(api, 'ProgressRefChecker', Checker)
    monkeypatch.setattr(api, 'get_available_providers', lambda: [])
    monkeypatch.setattr(api, 'manager', manager)

    path = '/api/check/batch/files' if batch else '/api/check'
    files = [('files' if batch else 'file', ('paper.txt', b'contents', 'text/plain'))]
    if batch:
        files.append(('files', ('second.txt', b'more contents', 'text/plain')))
    form = {'source_type': 'file', 'use_llm': 'false'}
    if targeted:
        form['target_folder_id'] = str(folder_id)
    async with AsyncClient(transport=ASGITransport(app=api.app), base_url='http://test') as client:
        response = await client.post(path, files=files, data=form)
        assert response.status_code == 200, response.text
        result = response.json()
        checks = result['checks'] if batch else [result]
        assert len(checks) == len(files)
        tasks = [api.active_checks[check['session_id']]['task'] for check in checks]
        try:
            for check in checks:
                await asyncio.wait_for(checker_reported.get(), timeout=5)
                assert await check_state(database, check['check_id']) == ('in_progress', None, folder_id)
            # Both normal and folder scans defer terminal events until SQLite commits.
            assert not emitted
            if outcome in {'cancelled', 'cancelled_partial'}:
                cancel = f"batch/{result['batch_id']}" if batch else result['session_id']
                response = await client.post(f'/api/cancel/{cancel}')
                assert response.status_code == 200, response.text
            if outcome == 'completed_phase':
                detail = (await client.get(f"/api/history/{checks[0]['check_id']}")).json()
                assert detail['status_message'] == 'Extracting text from file...'
            if outcome == 'cancelled_partial':
                check_id = checks[0]['check_id']
                detail = (await client.get(f'/api/history/{check_id}')).json()
                assert detail['status'] == 'cancelled'
                assert [row['ref_uid'] for row in detail['results']] == ['b', 'c']
                assert detail['processed_refs'] == detail['refs_verified'] == 2
                assert detail['total_refs'] == 3
                assert detail['unchecked_references'] == [{**row_a, 'status': 'pending'}]
            if outcome == 'completed_reconnect':
                check = checks[0]
                detail = (await client.get(f"/api/history/{check['check_id']}")).json()
                assert [row['ref_uid'] for row in detail['results']] == ['b']
                messages = []

                async def receive():
                    raise api.WebSocketDisconnect()

                async def send_socket(frame):
                    messages.append(json.loads(frame))

                # The history API stays compact; only the live socket has both rows.
                manager.active_connections = {}
                class Socket:
                    accept = AsyncMock()
                    send_text = staticmethod(send_socket)
                    receive_text = staticmethod(receive)

                await api.websocket_endpoint(Socket(), check['session_id'])
                assert messages == [{'type': 'scan_reference_snapshot', 'session_id': check['session_id'],
                                     'check_id': check['check_id'], 'references': [{**row_a, 'status': 'pending'}, row_b]}]
            if outcome in {'completed_stop_late', 'cancelled_at_write'}:
                release_checker.set()
                await asyncio.wait_for(committed.wait(), timeout=5)
                response = await client.post(f"/api/cancel/{checks[0]['session_id']}")
                assert response.status_code == 200, response.text
                winner = 'completed' if outcome == 'completed_stop_late' else 'cancelled'
                assert await check_state(database, checks[0]['check_id']) == (winner, None, None)
                assert not tasks[0].done()
        finally:
            release_checker.set()
            release_after_commit.set()
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=5)

        outcome = outcome.split('_')[0]
        expected = (outcome, folder_id if outcome == 'completed' else None, None)
        assert len(emitted) == len(checks)
        for _, event, data, state_at_emit in emitted:
            assert (event, state_at_emit) == (outcome, expected)
            assert await check_state(database, data['check_id']) == expected
            if outcome == 'completed':
                assert data['message'] == message
            detail = (await client.get(f"/api/history/{data['check_id']}")).json()
            assert detail['status'] == outcome
            assert 'folder_id' not in detail and 'pending_folder_id' not in detail
