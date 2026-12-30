import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from backend.database import Database
from backend.refchecker_wrapper import ProgressRefChecker
from refchecker.utils.reference_metadata import CITED_REFERENCE_FIELDS


@pytest.fixture
def setup_batch(tmp_path, monkeypatch):
    monkeypatch.setenv('REFCHECKER_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('REFCHECKER_MULTIUSER', 'false')
    from backend import main

    database = Database(str(tmp_path / 'batch.db'))
    asyncio.run(database.init_db())
    check_id = asyncio.run(database.create_pending_check('Segoh paper', str(tmp_path / 'paper.pdf'), source_type='file'))
    rows = [
        {'index': i, 'title': f'Article number {i}', 'authors': ['Unknown Author'] if i < 3 else ['A. Author'],
         'status': status, 'errors': [], 'warnings': []}
        for i, status in enumerate(['error', 'unverified', 'verified', 'warning'], 1)
    ]
    asyncio.run(database.replace_check_references(check_id, rows))
    # Re-extraction edits a finished check; a running check refuses single-row edits.
    asyncio.run(database.update_check_status(check_id, 'completed'))
    monkeypatch.setattr(main, 'db', database)
    monkeypatch.setattr(main, '_reference_search_global_lane', asyncio.Semaphore(2))
    monkeypatch.setattr(main, '_reference_search_lanes', {})
    monkeypatch.setattr(main, 'active_reference_searches', {})
    monkeypatch.setattr(main, 'manager', SimpleNamespace(send_message=AsyncMock()))
    monkeypatch.setattr(main, '_source_pdf_path_for_check', AsyncMock(return_value=str(tmp_path / 'paper.pdf')))
    text = 'Introduction\nText.\n\nReferences\n' + '\n'.join(
        f'[{i}] A. Author, “Article number {i},” Segoh evetfz, 2020.' for i in range(1, 5)
    )
    extractor = ProgressRefChecker.__new__(ProgressRefChecker)
    extractor.llm = None
    extractor.extraction_mode = 'cascade'
    extractor.check_id = check_id
    extractor.cancel_event = threading.Event()
    extractor.progress_callback = None
    extractor._extract_pdf_text = Mock(return_value=text)
    monkeypatch.setattr(main, '_create_document_reextractor', AsyncMock(return_value=extractor))
    user = main.UserInfo(id=0, name='Local', provider='local', is_admin=True)
    return main, database, check_id, extractor, user


def test_batch_reads_source_once_and_only_updates_errors_and_unverified(setup_batch, monkeypatch):
    main, database, check_id, extractor, user = setup_batch
    verified_uids = []

    async def verify(_check_id, ref_id, body, _user, *, source_reference, cancel_event, expected_reference):
        rows = await database.get_check_references(check_id)
        old = next(ref for ref in rows if f'uid:{ref["ref_uid"]}' == ref_id)
        assert old == expected_reference
        updated = {**old, **source_reference, 'status': 'verified'}
        assert body.force_all_databases
        assert not body.reextract_from_document
        assert await database.replace_check_reference_if_unchanged(check_id, old, updated) == 'saved'
        verified_uids.append(old['ref_uid'])
        return {'reference': updated}

    monkeypatch.setattr(main, '_verify_single_reference_impl', verify)

    async def scenario():
        rows = await database.get_check_references(check_id)
        rows[2].update(status='unverified', review_list='further_checks')
        await database.replace_check_references(check_id, rows)
        before = await database.get_check_references(check_id)
        await database.create_reference_search_operation('op', 'session', check_id, 'check:reextract-errors')
        await main._run_reference_reextraction_job(
            operation_id='op', session_id='session', check_id=check_id,
            current_user=user, cancel_event=threading.Event(),
        )
        after = await database.get_check_references(check_id)
        assert len(after) == len(before)
        assert [ref['ref_uid'] for ref in after] == [ref['ref_uid'] for ref in before]
        assert verified_uids == [ref['ref_uid'] for ref in before[:2]]
        assert after[2:] == before[2:]
        assert [ref['authors'] for ref in after[:2]] == [['A. Author'], ['A. Author']]
        operation = await database.get_reference_search_operation('op')
        assert operation['status'] == 'completed'
        assert operation['progress']['updated'] == operation['progress']['total'] == 2
        assert operation['progress']['failures'] == []

    asyncio.run(scenario())
    extractor._extract_pdf_text.assert_called_once()
    main._create_document_reextractor.assert_awaited_once()


def test_batch_keeps_failed_reference_and_continues(setup_batch, monkeypatch):
    main, database, check_id, extractor, user = setup_batch
    original = extractor._extract_references_for_reverification

    async def partial(text, numbers, **kwargs):
        refs, _ = await original(text, numbers, **kwargs)
        return refs[1:], [{'index': 1, 'message': 'Model returned no final answer text.'}]

    monkeypatch.setattr(extractor, '_extract_references_for_reverification', partial)
    verify = AsyncMock(return_value={'reference': {'index': 2, 'title': 'Article number 2'}})
    monkeypatch.setattr(main, '_verify_single_reference_impl', verify)

    async def scenario():
        before = await database.get_check_references(check_id)
        await database.create_reference_search_operation('op', 'session', check_id, 'check:reextract-errors')
        await main._run_reference_reextraction_job(
            operation_id='op', session_id='session', check_id=check_id,
            current_user=user, cancel_event=threading.Event(),
        )
        after = await database.get_check_references(check_id)
        assert after[0] == before[0]
        operation = await database.get_reference_search_operation('op')
        assert operation['progress']['completed'] == 2
        assert operation['progress']['updated'] == 1
        assert operation['progress']['failures'][0]['index'] == 1
    asyncio.run(scenario())
    assert verify.await_count == 1


@pytest.mark.parametrize('changed_title', [None, 'Correctly re-extracted title'])
def test_batch_searches_only_changed_records_and_preserves_unchanged_results(setup_batch, monkeypatch, changed_title):
    main, database, check_id, extractor, user = setup_batch
    verify = AsyncMock(return_value={'reference': {'index': 2, 'title': changed_title}})
    monkeypatch.setattr(main, '_verify_single_reference_impl', verify)
    original_extract = extractor._extract_references_for_reverification

    async def scenario():
        # Save the same citation data that a fresh source parse will produce,
        # retaining the original error and unverified results.
        fresh, _ = await original_extract(extractor._extract_pdf_text.return_value, [1, 2])
        rows = await database.get_check_references(check_id)
        for i in range(2):
            rows[i].update({field: fresh[i][field] for field in CITED_REFERENCE_FIELDS if field in fresh[i]})
        rows[0]['cited_metadata'] = {
            field: fresh[0][field] for field in CITED_REFERENCE_FIELDS if field in fresh[0]
        }
        rows[0]['authors'] = ['Display Author']
        rows[0]['doi'] = '10.1000/verified'
        rows[1].update(index=99, entry_number=2)
        rows[0]['errors'] = [{'error_type': 'author', 'error_details': 'Existing finding'}]
        rows[1]['errors'] = [{'error_type': 'unverified', 'error_details': 'Existing lookup result'}]
        await database.replace_check_references(check_id, rows)
        before = await database.get_check_references(check_id)

        async def reextract(text, numbers, **kwargs):
            parsed, failures = await original_extract(text, numbers, **kwargs)
            if changed_title:
                parsed[1]['title'] = changed_title
            return parsed, failures

        monkeypatch.setattr(extractor, '_extract_references_for_reverification', reextract)
        await database.create_reference_search_operation('op', 'session', check_id, 'check:reextract-errors')
        await main._run_reference_reextraction_job(
            operation_id='op', session_id='session', check_id=check_id,
            current_user=user, cancel_event=threading.Event(),
        )
        operation = await database.get_reference_search_operation('op')
        assert operation['status'] == 'completed'
        assert operation['progress']['unchanged'] == (1 if changed_title else 2)
        assert operation['progress']['updated'] == (1 if changed_title else 0)
        assert operation['progress']['failures'] == []
        after = await database.get_check_references(check_id)
        assert after[0]['errors'] == before[0]['errors']
        assert after[0]['authors'] == ['Display Author']
        assert after[0]['extraction_provenance']['source_text'].startswith('[1]')
        if changed_title:
            assert verify.await_count == 1
            assert verify.call_args.args[2].force_all_databases is True
            assert verify.call_args.kwargs['source_reference']['title'] == changed_title
        else:
            verify.assert_not_awaited()
            assert after[1]['errors'] == before[1]['errors']
            assert after[1]['extraction_provenance']['source_text'].startswith('[2]')

    asyncio.run(scenario())
    extractor._extract_pdf_text.assert_called_once()


def test_batch_cancellation_prevents_source_reads_and_updates(setup_batch):
    main, database, check_id, extractor, user = setup_batch
    cancelled = threading.Event()
    cancelled.set()

    async def scenario():
        await database.create_reference_search_operation('op', 'session', check_id, 'check:reextract-errors')
        await main._run_reference_reextraction_job(
            operation_id='op', session_id='session', check_id=check_id,
            current_user=user, cancel_event=cancelled,
        )
        assert (await database.get_reference_search_operation('op'))['status'] == 'cancelled'
    asyncio.run(scenario())
    extractor._extract_pdf_text.assert_not_called()


def test_central_action_is_owner_scoped_and_recovers_duplicate_job(setup_batch, monkeypatch):
    main, database, check_id, _extractor, user = setup_batch

    async def scenario():
        await database.create_reference_search_operation('op', 'session', check_id, 'check:reextract-errors')
        main.active_reference_searches['session'] = {'operation_id': 'op'}
        response = await main.start_reference_reextraction(check_id, user)
        assert response['operation_id'] == 'op'
        assert response['operation_type'] == 'reextract-errors'
        monkeypatch.setattr(main, 'get_user_id_filter', lambda _user: 999)
        with pytest.raises(HTTPException) as exc:
            await main.start_reference_reextraction(check_id, user)
        assert exc.value.status_code == 404
    asyncio.run(scenario())


def test_concurrent_reextraction_starts_share_one_worker(setup_batch, monkeypatch):
    main, database, check_id, _extractor, user = setup_batch
    original_update = database.update_reference_search_operation
    persisted = asyncio.Event()
    release = asyncio.Event()
    worker = AsyncMock()

    async def hold_first_operation(operation_id, **kwargs):
        if kwargs.get('progress') == {'operation_type': 'reextract-errors'} and not persisted.is_set():
            persisted.set()
            await release.wait()
        return await original_update(operation_id, **kwargs)

    monkeypatch.setattr(database, 'update_reference_search_operation', hold_first_operation)
    monkeypatch.setattr(main, '_run_reference_reextraction_job', worker)

    async def second_request():
        await persisted.wait()
        try:
            return await main.start_reference_reextraction(check_id, user)
        finally:
            release.set()

    async def scenario():
        first, second = await asyncio.wait_for(asyncio.gather(
            main.start_reference_reextraction(check_id, user), second_request(),
        ), timeout=3)
        await asyncio.gather(*(job['task'] for job in main.active_reference_searches.values()))
        assert worker.await_count == 1
        assert second['operation_id'] == first['operation_id']
        operation = await database.get_reference_search_operation(first['operation_id'])
        assert operation['error_code'] is None

    asyncio.run(scenario())


def test_reextraction_start_rejects_an_unfinished_scan(setup_batch, monkeypatch):
    main, database, check_id, _extractor, user = setup_batch
    worker = AsyncMock()
    monkeypatch.setattr(main, '_run_reference_reextraction_job', worker)

    async def scenario():
        await database.update_check_status(check_id, 'in_progress')
        with pytest.raises(HTTPException) as exc:
            await main.start_reference_reextraction(check_id, user)
        assert exc.value.status_code == 409
        worker.assert_not_awaited()
        assert await database.list_reference_search_operations_for_check(check_id, 'check:reextract-errors') == []

    asyncio.run(scenario())


def test_saved_reextraction_history_restores_active_and_completed_runs(setup_batch, monkeypatch):
    main, database, check_id, _extractor, user = setup_batch

    async def scenario():
        await database.create_reference_search_operation('finished', 'session-old', check_id, 'check:reextract-errors')
        await database.update_reference_search_operation('finished', status='completed', terminal=True,
            progress={'message': '53 of 73 verified; 20 need review.', 'completed': 73, 'updated': 53})
        await database.create_reference_search_operation('running', 'session-live', check_id, 'check:reextract-errors')
        await database.update_reference_search_operation('running', status='running',
            progress={'sequence': 20, 'completed': 5, 'total': 73, 'message': 'Re-extracting…'})
        result = await main.get_reference_reextractions(check_id, user)
        assert [op['operation_id'] for op in result['operations']] == ['running', 'finished']
        assert result['operations'][0]['progress']['completed'] == 5
        assert result['operations'][1]['progress']['updated'] == 53
        # Read-only restoration preserves the live job and its saved progress.
        assert (await database.get_reference_search_operation('running'))['status'] == 'running'
        monkeypatch.setattr(main, 'get_user_id_filter', lambda _user: 999)
        with pytest.raises(HTTPException) as exc:
            await main.get_reference_reextractions(check_id, user)
        assert exc.value.status_code == 404
        assert await database.list_reference_search_operations_for_check(check_id, 'check:reextract-errors', 999) == []
    asyncio.run(scenario())


def test_atomic_single_row_updates_preserve_other_rows_and_reject_stale_data(setup_batch):
    _main, database, check_id, _extractor, _user = setup_batch

    async def scenario():
        rows = await database.get_check_references(check_id)
        decisions = await asyncio.gather(*[
            database.replace_check_reference_if_unchanged(check_id, row, {**row, 'status': 'verified'})
            for row in rows[:2]
        ])
        assert decisions == ['saved', 'saved']
        assert await database.replace_check_reference_if_unchanged(check_id, rows[0], {**rows[0], 'title': 'Stale title'}) == 'reference_changed'
        stored = await database.get_check_references(check_id)
        assert [row['status'] for row in stored[:2]] == ['verified', 'verified']
        assert stored[2:] == rows[2:]
    asyncio.run(scenario())


def test_ordinary_card_reverification_runs_fresh_without_document_extraction(setup_batch, monkeypatch):
    main, database, check_id, _extractor, user = setup_batch
    from refchecker.core.refchecker import ArxivReferenceChecker

    verifier = Mock(return_value=({'unused': 'unused'}, None, None))
    # The service consumes the shared verifier's (findings, URL, metadata) tuple.
    verifier.return_value = ([], 'https://example.test/article', {'title': 'Article number 1'})
    monkeypatch.setattr(ArxivReferenceChecker, 'verify_reference_standard', verifier)
    monkeypatch.setattr(main, '_create_reference_search_checker', AsyncMock(return_value=object()))
    monkeypatch.setattr(main, 'project_verification_result', lambda target, *_args, **_kwargs: {
        **target, 'status': 'verified', 'errors': [], 'warnings': [],
    })
    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr(database, 'lookup_verified_reference', lookup)

    async def scenario():
        rows = await database.get_check_references(check_id)
        response = await main.verify_single_reference(check_id, f'uid:{rows[0]["ref_uid"]}', main._VerifySingleRequest(), user)
        assert response['reference']['status'] == 'verified'
        assert response['reference']['authors'] == rows[0]['authors']
        assert len(await database.get_check_references(check_id)) == len(rows)
    asyncio.run(scenario())
    main._create_document_reextractor.assert_not_awaited()
    lookup.assert_not_awaited()
    verifier.assert_called_once()


@pytest.fixture
def cancelled_partial(setup_batch):
    """A scan cancelled after entries 3 and 1 finished (in that order); 2 and 4 were never checked."""
    main, database, check_id, extractor, user = setup_batch

    async def cancel():
        rows = await database.get_check_references(check_id)
        # What the live scan saves for a row it never reached: no DOI, source text or findings.
        unchecked = [
            {'index': row['index'], 'ref_uid': row['ref_uid'], 'entry_number': entry_number, 'title': row['title'],
             'authors': ['A. Author'], 'year': 2020, 'venue': None, 'cited_url': None, 'status': 'pending'}
            for row, entry_number in ((rows[1], 2), (rows[3], None))
        ]
        await database.update_check_status(check_id, 'cancelled', cancelled_snapshot=([rows[2], rows[0]], unchecked))
        return [row['ref_uid'] for row in rows]

    return main, database, check_id, extractor, user, asyncio.run(cancel())


def _stub_verifier(main, monkeypatch):
    from refchecker.core.refchecker import ArxivReferenceChecker

    verifier = Mock(return_value=([], 'https://example.test/article', {'title': 'Verified title'}))
    monkeypatch.setattr(ArxivReferenceChecker, 'verify_reference_standard', verifier)
    monkeypatch.setattr(main, '_create_reference_search_checker', AsyncMock(return_value=object()))
    monkeypatch.setattr(main, 'project_verification_result', lambda target, *_args, **_kwargs: {
        **target, 'status': 'verified', 'errors': [], 'warnings': [],
    })
    return verifier


async def _run_reextraction(main, database, check_id, user):
    await database.create_reference_search_operation('op', 'session', check_id, 'check:reextract-errors')
    await main._run_reference_reextraction_job(
        operation_id='op', session_id='session', check_id=check_id,
        current_user=user, cancel_event=threading.Event(),
    )
    return await database.get_reference_search_operation('op')


def test_batch_checks_the_never_checked_rows_of_a_cancelled_check(cancelled_partial, monkeypatch):
    main, database, check_id, extractor, user, uids = cancelled_partial
    verifier = _stub_verifier(main, monkeypatch)
    # Continuing works on the saved rows; it never scans the bibliography anew.
    monkeypatch.setattr(extractor, '_extract_references', AsyncMock(side_effect=AssertionError('new extraction')))

    async def scenario():
        before = await database.get_check_by_id(check_id)
        assert [ref['index'] for ref in before['unchecked_references']] == [2, 4]
        operation = await _run_reextraction(main, database, check_id, user)
        assert operation['status'] == 'completed'
        assert operation['progress']['failures'] == []
        assert operation['progress']['completed'] == operation['progress']['total'] == 3
        assert operation['progress']['checked'] == 2
        assert operation['progress']['message'].endswith('Checked 2 references for the first time.')
        after = await database.get_check_by_id(check_id)
        assert not after.get('unchecked_references')
        # The same rows of the same check, now all checked and in document order.
        assert [ref['ref_uid'] for ref in after['results']] == uids
        assert [ref['status'] for ref in after['results']] == ['verified'] * 4
        assert after['results'][2] == before['results'][0]
        assert after['processed_refs'] == after['total_refs'] == 4
        assert [ref['authors'] for ref in after['results']] == [['A. Author']] * 4
        assert after['results'][1]['extraction_provenance']['source_text'].startswith('[2]')
        assert after['results'][3]['extraction_provenance']['source_text'].startswith('[4]')

    asyncio.run(scenario())
    extractor._extract_pdf_text.assert_called_once()
    # The changed error row is searched everywhere; a first check is the ordinary one.
    assert {call.args[1]['index']: call.kwargs['force_all_databases'] for call in verifier.call_args_list} == {
        1: True, 2: False, 4: False,
    }


def test_batch_leaves_a_never_checked_row_unchecked_when_its_source_entry_is_not_found(cancelled_partial, monkeypatch):
    main, database, check_id, extractor, user, uids = cancelled_partial
    _stub_verifier(main, monkeypatch)
    original = extractor._extract_references_for_reverification

    async def partial(text, numbers, **kwargs):
        refs, _ = await original(text, numbers, **kwargs)
        return ([ref for ref in refs if ref.get('entry_number') != 2],
                [{'index': 2, 'message': 'Source entry could not be located safely.'}])

    monkeypatch.setattr(extractor, '_extract_references_for_reverification', partial)

    async def scenario():
        before = await database.get_check_by_id(check_id)
        operation = await _run_reextraction(main, database, check_id, user)
        assert operation['status'] == 'completed'
        assert operation['progress']['failures'] == [{'index': 2, 'message': 'Source entry could not be located safely.'}]
        after = await database.get_check_by_id(check_id)
        assert after['unchecked_references'] == before['unchecked_references'][:1]
        assert [ref['ref_uid'] for ref in after['results']] == [uids[0], uids[2], uids[3]]
        assert after['processed_refs'] == 3 and after['total_refs'] == 4

    asyncio.run(scenario())


def test_batch_leaves_ambiguous_unnumbered_source_unchecked(setup_batch, monkeypatch):
    main, database, check_id, extractor, user = setup_batch
    verifier = _stub_verifier(main, monkeypatch)
    common = {'title': 'Same title', 'authors': ['A. Author'], 'year': 2024}
    first = {**common, 'venue': 'Journal A', 'doi': '10.1000/a'}
    second = {**common, 'venue': 'Journal B', 'doi': '10.1000/b'}
    monkeypatch.setattr(extractor, '_extract_references_for_reverification', AsyncMock(
        return_value=([first, second, {'title': 'Other work'}], []),
    ))

    async def scenario():
        pending = {**common, 'venue': 'Journal A', 'index': 1, 'ref_uid': 'row-a', 'status': 'pending'}
        finished = [
            {**second, 'index': 2, 'ref_uid': 'row-b', 'status': 'verified'},
            {'title': 'Other work', 'index': 3, 'ref_uid': 'row-c', 'status': 'verified'},
        ]
        await database.update_check_status(check_id, 'cancelled', cancelled_snapshot=(finished, [pending]))
        operation = await _run_reextraction(main, database, check_id, user)
        after = await database.get_check_by_id(check_id)
        assert [(row['ref_uid'], row.get('doi')) for row in after['results']] == [
            ('row-b', '10.1000/b'), ('row-c', None),
        ]
        assert after['unchecked_references'] == [pending]
        assert operation['progress']['failures'] == [
            {'index': 1, 'message': 'The source entry could not be matched safely.'},
        ]
        verifier.assert_not_called()

    asyncio.run(scenario())


def test_first_check_moves_one_unchecked_row_into_the_results_in_document_order(cancelled_partial):
    _main, database, check_id, _extractor, _user, uids = cancelled_partial

    async def scenario():
        second, fourth = await database.get_unchecked_references(check_id)
        # Entry 3 is removed while entry 2 is still unchecked; Undo must find its place again.
        await database.remove_check_reference(check_id, None, lambda rows: 0)
        checked = {**second, 'status': 'verified', 'errors': [], 'warnings': []}
        assert await database.save_first_reference_check(check_id, {**second, 'title': 'Stale'}, checked) == 'reference_changed'
        assert await database.save_first_reference_check(check_id, second, checked) == 'saved'
        # A row is checked for the first time only once.
        assert await database.save_first_reference_check(check_id, second, checked) == 'reference_changed'
        stored = await database.get_check_by_id(check_id)
        assert stored['unchecked_references'] == [fourth]
        assert [ref['ref_uid'] for ref in stored['results']] == uids[:2]
        assert stored['processed_refs'] == 2 and stored['total_refs'] == 4
        await database.restore_check_reference(check_id, None, uids[2])
        assert [ref['ref_uid'] for ref in await database.get_check_references(check_id)] == uids[:3]
        await database.update_check_status(check_id, 'in_progress')
        assert await database.save_first_reference_check(check_id, fourth, {**fourth, 'status': 'verified'}) == 'check_running'

    asyncio.run(scenario())
