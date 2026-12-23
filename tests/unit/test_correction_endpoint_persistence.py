"""Apply/restore requests persist supported publication changes and fresh verdicts."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import aiosqlite
import pytest
from fastapi import HTTPException

from backend.database import Database, current_verification_logic_version
from backend.reference_result import project_verification_result
from refchecker.core.refchecker import ArxivReferenceChecker


ORIGINAL_FIELDS = {
    'volume': '12', 'issue': '2', 'pages': '123–129', 'article_number': 'e123',
    'edition': '2nd edition', 'publisher': 'Original Press', 'series': 'Original Series',
}
CORRECTED_FIELDS = {
    'volume': '13', 'issue': '3', 'pages': '131–140', 'article_number': 'e456',
    'edition': '3rd edition', 'publisher': 'Supported Press', 'series': 'Supported Series',
}


@pytest.fixture
def endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv('REFCHECKER_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('REFCHECKER_MULTIUSER', 'false')
    from backend import main

    database = Database(str(tmp_path / 'corrections.db'))
    asyncio.run(database.init_db())
    check_id = asyncio.run(database.create_pending_check('Reference corrections', 'test-input', source_type='text'))
    row = {
        'index': 1, 'title': 'Publication fields in psomobojrook research',
        'authors': ['Ada Author'], 'year': 2020, 'doi': '10.1000/original',
        'venue': 'Segoh Research', 'status': 'warning', 'errors': [], 'warnings': [],
        **ORIGINAL_FIELDS,
    }
    asyncio.run(database.replace_check_references(check_id, [row]))
    # References are edited after the scan; a running check refuses single-row edits.
    asyncio.run(database.update_check_status(check_id, 'completed'))
    monkeypatch.setattr(main, 'db', database)
    for name in ('_resolve_semantic_scholar_api_key', '_resolve_google_books_api_key', '_resolve_paperclip_api_key'):
        monkeypatch.setattr(main, name, AsyncMock(return_value=None))
    monkeypatch.setattr(main, '_create_reference_search_checker', AsyncMock(return_value=object()))
    extractor = AsyncMock(side_effect=AssertionError('Correction requests verify the chosen citation fields.'))
    monkeypatch.setattr(main, '_create_document_reextractor', extractor)

    def project(reference, data, findings, url, **kwargs):
        kwargs['enrich_enabled'] = False
        return project_verification_result(reference, data, findings, url, **kwargs)

    monkeypatch.setattr(main, 'project_verification_result', project)
    inputs = []

    def verify(_paper, reference, **_kwargs):
        inputs.append(deepcopy(reference))
        actual = {key: deepcopy(value) for key, value in reference.items()
                  if key in {'title', 'authors', 'year', 'venue', 'doi', 'arxiv_id', 'type', 'chapter', 'host_book', *ORIGINAL_FIELDS}}
        actual['_matched_database'] = 'CrossRef'
        return [], 'https://example.test/source', actual

    verifier = Mock(side_effect=verify)
    monkeypatch.setattr(ArxivReferenceChecker, 'verify_reference_standard', verifier)
    user = main.UserInfo(id=0, name='Local', provider='local', is_admin=True)
    return main, database, check_id, user, inputs, verifier


async def _save_row(database, check_id, changes):
    row = (await database.get_check_references(check_id))[0]
    row.update(deepcopy(changes))
    await database.replace_check_references(check_id, [row])
    return (await database.get_check_references(check_id))[0]


@pytest.mark.parametrize('restore_from_cache', [False, True])
def test_endpoint_applies_and_restores_every_publication_field(endpoint, restore_from_cache):
    main, database, check_id, user, inputs, verifier = endpoint

    async def scenario():
        warnings = [{
            'error_type': field, 'is_warning': True, 'error_details': f'{field} mismatch',
            'ref_' + field + '_correct': value, 'correction_supported': True,
        } for field, value in CORRECTED_FIELDS.items()]
        original = await _save_row(database, check_id, {
            'corrected_reference': CORRECTED_FIELDS, 'warnings': warnings,
        })
        route = f"uid:{original['ref_uid']}"
        applied = await main._verify_single_reference_impl(
            check_id, route, main._VerifySingleRequest(apply_correction=True), user,
        )
        persisted = (await database.get_check_references(check_id))[0]
        for field, value in CORRECTED_FIELDS.items():
            assert inputs[0][field] == value
            assert applied['reference'][field] == persisted[field] == value
            assert persisted['cited_metadata'][field] == value
        assert persisted['ref_uid'] == original['ref_uid']
        assert applied['reference']['correction_applied'] is True
        assert persisted['correction_applied'] is True

        if restore_from_cache:
            cached_row = project_verification_result(original, {**original, '_matched_database': 'CrossRef'},
                                                     [], 'https://example.test/cached', enrich_enabled=False)
            await database.upsert_verified_reference(main.merge_fresh_verification(original, cached_row))
        restored = await main._verify_single_reference_impl(
            check_id, route, main._VerifySingleRequest(overrides=ORIGINAL_FIELDS), user,
        )
        assert restored['from_cache'] is restore_from_cache
        persisted = (await database.get_check_references(check_id))[0]
        for field, value in ORIGINAL_FIELDS.items():
            if not restore_from_cache:
                assert inputs[1][field] == value
            assert restored['reference'][field] == persisted[field] == value
            assert persisted['cited_metadata'][field] == value
        assert 'correction_applied' not in restored['reference']
        assert 'correction_applied' not in persisted
        assert persisted['authors'] == original['authors']
        assert persisted['title'] == original['title']
        assert len(await database.get_check_references(check_id)) == 1

    asyncio.run(scenario())
    assert verifier.call_count == (1 if restore_from_cache else 2)
    main._create_document_reextractor.assert_not_awaited()


def test_reverifying_a_row_does_not_count_its_check_again(endpoint):
    main, database, check_id, user, _inputs, verifier = endpoint

    async def scenario():
        row = await _save_row(database, check_id, {'status': 'unverified'})
        await database.upsert_verified_reference(row, check_id=check_id)
        for _ in range(2):
            await main.verify_single_reference(check_id, f"uid:{row['ref_uid']}", None, user)
        return await database.list_verified_references()

    library = asyncio.run(scenario())
    assert verifier.called
    assert [item['times_seen'] for item in library] == [1]
    assert library[0]['status'] != 'unverified'


@pytest.mark.parametrize('cache_hit', [False, True])
def test_corrected_survives_history_reload_and_same_citation_reverify(endpoint, monkeypatch, cache_hit):
    main, database, check_id, user, inputs, verifier = endpoint

    async def scenario():
        row = await _save_row(database, check_id, {'corrected_reference': {'volume': '13'}})
        route = f"uid:{row['ref_uid']}"
        other_id = await database.create_pending_check('Same citation in another check', 'other', source_type='text')
        other_row = {**row, 'volume': '13', 'corrected_reference': None}
        await database.replace_check_references(other_id, [other_row])
        await database.update_check_status(other_id, 'completed')
        if cache_hit:
            cached_row = project_verification_result(other_row, {**other_row, '_matched_database': 'CrossRef'},
                                                     [], 'https://example.test/cached', enrich_enabled=False)
            await database.upsert_verified_reference(cached_row)

        applied = await main.verify_single_reference(check_id, route, main._VerifySingleRequest(apply_correction=True), user)
        assert applied['from_cache'] is cache_hit
        assert applied['reference']['correction_applied'] is True
        assert verifier.call_count == (0 if cache_hit else 1)
        cached = await database.lookup_verified_reference(other_row)
        assert 'correction_applied' not in cached['result_json']
        # Even an externally supplied cache payload cannot grant the badge.
        async with aiosqlite.connect(database.db_path) as connection:
            await connection.execute(
                "UPDATE verified_reference_identity SET result_json = json_set(result_json, '$.correction_applied', json('true')) WHERE identity_key = ?",
                (cached['identity_key'],),
            )
            await connection.commit()

        # Re-open the SQLite file and run the actual history/detail handlers.
        monkeypatch.setattr(main, 'db', Database(database.db_path))
        history = {check['id']: check for check in await main.get_history(current_user=user)}
        detail = await main.get_check_detail(check_id, current_user=user)
        for reopened in (history[check_id], detail):
            persisted = reopened['results'][0]
            assert persisted['correction_applied'] is True
            assert persisted['ref_uid'] == row['ref_uid']
            assert persisted['cited_metadata']['volume'] == '13'
        assert 'correction_applied' not in history[other_id]['results'][0]

        # No-op Apply checks the same global cache identity without inheriting the badge.
        other = await main.verify_single_reference(other_id, route, main._VerifySingleRequest(apply_correction=True), user)
        assert other['from_cache'] is True
        assert 'correction_applied' not in other['reference']
        assert 'correction_applied' not in (await main.db.get_check_references(other_id))[0]

        verified = await main.verify_single_reference(check_id, route, None, user)
        assert verified['reference']['correction_applied'] is True
        assert 'correction_applied' not in inputs[-1]

    asyncio.run(scenario())


def test_endpoint_noop_ignores_client_and_verifier_markers(endpoint):
    main, database, check_id, user, _inputs, verifier = endpoint
    original_verify = verifier.side_effect

    def noisy_verifier(paper, reference, **kwargs):
        findings, url, data = original_verify(paper, reference, **kwargs)
        reference['correction_applied'] = data['correction_applied'] = True
        return findings, url, data

    verifier.side_effect = noisy_verifier

    async def scenario():
        row = await _save_row(database, check_id, {'corrected_reference': {'volume': '12'}})
        response = await main.verify_single_reference(
            check_id, f"uid:{row['ref_uid']}",
            main._VerifySingleRequest(apply_correction=True, overrides={'correction_applied': True}), user,
        )
        assert response['from_cache'] is False
        assert 'correction_applied' not in response['reference']
        assert 'correction_applied' not in (await database.get_check_references(check_id))[0]

    asyncio.run(scenario())


@pytest.mark.parametrize('failure', ['exception', 'provider_failure', 'partial_provider_failure', 'conflict'])
def test_endpoint_failed_apply_does_not_set_marker(endpoint, monkeypatch, failure):
    main, database, check_id, user, _inputs, verifier = endpoint

    async def scenario():
        row = await _save_row(database, check_id, {'corrected_reference': {'volume': '13'}})
        route = f"uid:{row['ref_uid']}"
        body = main._VerifySingleRequest(apply_correction=True)
        if failure.endswith('provider_failure'):
            verifier.side_effect = None
            verifier.return_value = ([{'error_type': 'unverified', 'verification_reason': 'provider_failure',
                                       'sources_negative': int(failure.startswith('partial'))}], None, None)
            response = await main.verify_single_reference(check_id, route, body, user)
            assert 'correction_applied' not in response['reference']
        else:
            if failure == 'exception':
                verifier.side_effect = RuntimeError('verification unavailable')
            else:
                compare_and_swap = database.replace_check_reference_if_unchanged

                async def concurrent_write(*args, **kwargs):
                    await _save_row(database, check_id, {'volume': '99'})
                    return await compare_and_swap(*args, **kwargs)

                monkeypatch.setattr(database, 'replace_check_reference_if_unchanged', concurrent_write)
            with pytest.raises(HTTPException) as error:
                await main.verify_single_reference(check_id, route, body, user)
            assert error.value.status_code == (500 if failure == 'exception' else 409)
            assert await database.lookup_verified_reference(row) is None
        persisted = (await database.get_check_references(check_id))[0]
        assert 'correction_applied' not in persisted
        if not failure.endswith('provider_failure'):
            assert persisted['volume'] == ('12' if failure == 'exception' else '99')

    asyncio.run(scenario())


def test_cancelled_cache_hit_leaves_original_row(endpoint, monkeypatch):
    from refchecker.checkers.enhanced_hybrid_checker import VerificationCancelled

    main, database, check_id, user, _inputs, verifier = endpoint

    async def scenario():
        row = await _save_row(database, check_id, {'corrected_reference': {'volume': '13'}})
        corrected = {**row, 'volume': '13'}
        cached = project_verification_result(corrected, {**corrected, '_matched_database': 'CrossRef'}, [],
                                             'https://example.test/cached', enrich_enabled=False)
        await database.upsert_verified_reference(cached)
        cancel_event = asyncio.Event()
        lookup = database.lookup_verified_reference

        async def cancel_during_lookup(target):
            result = await lookup(target)
            assert result
            cancel_event.set()
            return result

        monkeypatch.setattr(database, 'lookup_verified_reference', cancel_during_lookup)
        with pytest.raises(VerificationCancelled):
            await main._verify_single_reference_impl(
                check_id, f"uid:{row['ref_uid']}", main._VerifySingleRequest(apply_correction=True), user,
                cancel_event=cancel_event,
            )
        verifier.assert_not_called()
        assert (await database.get_check_references(check_id))[0] == row

    asyncio.run(scenario())


def test_reverify_drops_marker_if_verifier_changes_saved_cited_fields(endpoint):
    main, database, check_id, user, _inputs, verifier = endpoint
    original_verify = verifier.side_effect

    def verify_with_cited_change(paper, reference, **kwargs):
        reference['volume'] = '14'
        return original_verify(paper, reference, **kwargs)

    async def scenario():
        row = await _save_row(database, check_id, {'corrected_reference': {'volume': '13'}})
        route = f"uid:{row['ref_uid']}"
        await main.verify_single_reference(check_id, route, main._VerifySingleRequest(apply_correction=True), user)
        verifier.side_effect = verify_with_cited_change
        updated = await main.verify_single_reference(check_id, route, None, user)
        assert 'correction_applied' not in updated['reference']
        persisted = (await database.get_check_references(check_id))[0]
        assert persisted['cited_metadata']['volume'] == '14'
        assert 'correction_applied' not in persisted

    asyncio.run(scenario())


def test_reextract_keeps_marker_until_it_replaces_citation(endpoint):
    main, database, check_id, user, _inputs, _verifier = endpoint

    async def scenario():
        row = await _save_row(database, check_id, {'corrected_reference': {'volume': '13'}})
        route = f"uid:{row['ref_uid']}"
        applied = await main.verify_single_reference(check_id, route, main._VerifySingleRequest(apply_correction=True), user)
        fresh = {**applied['reference']['cited_metadata'], 'correction_applied': True}
        body = main._VerifySingleRequest(force_all_databases=True)
        unchanged = await main._verify_single_reference_impl(check_id, route, body, user, source_reference=fresh)
        assert unchanged['reference']['correction_applied'] is True
        restored = await main._verify_single_reference_impl(
            check_id, route, body, user, source_reference={**fresh, 'volume': '12'},
        )
        assert 'correction_applied' not in restored['reference']
        persisted = (await database.get_check_references(check_id))[0]
        assert 'correction_applied' not in persisted
        assert persisted['ref_uid'] == row['ref_uid']
        assert persisted['cited_metadata']['volume'] == '12'

    asyncio.run(scenario())


def test_recheck_starts_a_new_check_without_copying_saved_corrections(endpoint, monkeypatch):
    main, database, check_id, user, _inputs, _verifier = endpoint
    run_check = AsyncMock()
    monkeypatch.setattr(main, 'run_check', run_check)
    monkeypatch.setattr(main, 'active_checks', {})
    monkeypatch.setattr(main, '_log_usage_event_safe', AsyncMock())

    async def scenario():
        row = await _save_row(database, check_id, {'corrected_reference': {'volume': '13'}})
        await main.verify_single_reference(
            check_id, f"uid:{row['ref_uid']}", main._VerifySingleRequest(apply_correction=True), user,
        )
        recheck = await main.recheck(check_id, user)
        await main.active_checks[recheck['session_id']]['task']
        assert recheck['check_id'] != check_id
        assert await database.get_check_references(recheck['check_id']) == []
        assert (await database.get_check_references(check_id))[0]['correction_applied'] is True
        assert run_check.await_args.args[1:4] == (recheck['check_id'], 'test-input', 'text')

    asyncio.run(scenario())


def test_endpoint_preserves_review_only_authors_while_applying_supported_volume(endpoint):
    main, database, check_id, user, inputs, _verifier = endpoint

    async def scenario():
        cited_authors = ['J. W. Fjicazh', 'M. J. Wawit', 'et al.']
        row = await _save_row(database, check_id, {
            'authors': cited_authors,
            'warnings': [
                {'error_type': 'author', 'is_warning': True, 'error_details': 'The database author list needs review.',
                 'metadata_classification': 'author_list_unverified', 'correction_supported': False,
                 'ref_authors_correct': ['Marvin J. Wawit'], 'author_list_diff': {'status': 'uncertain'}},
                {'error_type': 'volume', 'is_warning': True, 'error_details': 'Volume mismatch',
                 'ref_volume_correct': '13', 'correction_supported': True},
            ],
            'corrected_reference': {'authors': ['Marvin J. Wawit'], 'volume': '13'},
        })
        response = await main._verify_single_reference_impl(
            check_id, f"uid:{row['ref_uid']}", main._VerifySingleRequest(apply_correction=True), user,
        )
        persisted = (await database.get_check_references(check_id))[0]
        assert inputs[0]['authors'] == cited_authors
        assert inputs[0]['volume'] == '13'
        assert response['reference']['authors'] == persisted['authors'] == cited_authors
        assert persisted['cited_metadata']['authors'] == cited_authors
        assert persisted['volume'] == '13'

    asyncio.run(scenario())


def test_endpoint_applies_and_restores_partial_host_fields_with_chapter_identity(endpoint):
    main, database, check_id, user, inputs, verifier = endpoint
    chapter = {'title': 'Secondary ion mejk snimltanucrz', 'authors': ['A. V. Wargik'],
               'year': 2017, 'doi': '10.1234/chapter', 'pages': '44–49'}
    host = {'title': 'Ejlfdmecokee of Spongfodkolj and Snimltanucrz', 'edition': '2nd ed.',
            'publisher': 'Academic Press', 'editors': ['John Host Editor'], 'year': 2017}

    async def scenario():
        original = await _save_row(database, check_id, {
            **chapter, 'chapter': chapter, 'host_book': host, 'type': 'book-chapter',
            'corrected_reference': {'host_book': {'edition': '3rd ed.', 'year': 2018}},
            'warnings': [{'warning_type': 'host_book_edition', 'component': 'host_book',
                          'correction_supported': True,
                          'ref_host_book_correct': {'edition': '3rd ed.', 'year': 2018}}],
        })
        route = f"uid:{original['ref_uid']}"
        applied = await main._verify_single_reference_impl(
            check_id, route, main._VerifySingleRequest(apply_correction=True), user,
        )
        persisted = (await database.get_check_references(check_id))[0]
        corrected_host = {**host, 'edition': '3rd ed.', 'year': 2018}
        for row in (inputs[0], applied['reference'], persisted, persisted['cited_metadata']):
            assert row['host_book'] == corrected_host
            assert row['chapter'] == chapter
            for field, value in chapter.items():
                assert row[field] == value

        restored = await main._verify_single_reference_impl(
            check_id, route, main._VerifySingleRequest(overrides={'host_book': host, 'chapter': chapter}), user,
        )
        persisted = (await database.get_check_references(check_id))[0]
        for row in (inputs[1], restored['reference'], persisted, persisted['cited_metadata']):
            assert row['host_book'] == host
            assert row['chapter'] == chapter
        assert persisted['ref_uid'] == original['ref_uid']
        assert len(await database.get_check_references(check_id)) == 1

    asyncio.run(scenario())
    assert verifier.call_count == 2


@pytest.mark.parametrize('field,before,after', [
    ('doi', '10.1000/original', '10.1000/corrected'),
    ('arxiv_id', '2001.00001', '2001.00002'),
])
def test_endpoint_rechecks_changed_identifiers_through_the_persisted_cache(endpoint, field, before, after):
    main, database, check_id, user, inputs, verifier = endpoint

    async def scenario():
        row = await _save_row(database, check_id, {field: before})
        cached = project_verification_result(
            row, {**row, '_matched_database': 'CrossRef'}, [], 'https://example.test/old', enrich_enabled=False,
        )
        await database.upsert_verified_reference(cached)
        assert await database.lookup_verified_reference(row)
        response = await main._verify_single_reference_impl(
            check_id, f"uid:{row['ref_uid']}", main._VerifySingleRequest(overrides={field: after}), user,
        )
        assert response['from_cache'] is False
        assert inputs[0][field] == after
        stored = (await database.get_check_references(check_id))[0]
        assert stored[field] == stored['cited_metadata'][field] == after
        assert stored['verified_url'] == 'https://example.test/source'

    asyncio.run(scenario())
    verifier.assert_called_once()


def test_endpoint_refreshes_a_previous_logic_version_and_persists_current_stamp(endpoint):
    main, database, check_id, user, inputs, verifier = endpoint

    async def scenario():
        row = (await database.get_check_references(check_id))[0]
        cached = project_verification_result(
            row, {**row, '_matched_database': 'CrossRef'}, [], 'https://example.test/old', enrich_enabled=False,
        )
        identity = await database.upsert_verified_reference(cached)
        async with aiosqlite.connect(database.db_path) as connection:
            await connection.execute('UPDATE verified_reference_identity SET logic_version = ? WHERE identity_key = ?',
                                     (current_verification_logic_version() - 1, identity))
            await connection.commit()
        response = await main._verify_single_reference_impl(
            check_id, f"uid:{row['ref_uid']}", main._VerifySingleRequest(overrides={'doi': row['doi']}), user,
        )
        assert response['from_cache'] is False
        assert inputs[0]['doi'] == row['doi']
        refreshed = await database.lookup_verified_reference(response['reference'])
        assert refreshed['logic_version'] == current_verification_logic_version()
        assert refreshed['result']['verified_url'] == 'https://example.test/source'

    asyncio.run(scenario())
    verifier.assert_called_once()


@pytest.mark.parametrize('original_doi', ['10.1234/original', None])
def test_endpoint_restore_updates_identifier_and_publication_aliases(endpoint, original_doi):
    main, database, check_id, user, inputs, _verifier = endpoint

    async def scenario():
        row = await _save_row(database, check_id, {
            'doi': original_doi, 'DOI': original_doi, 'externalIds': {'DOI': original_doi},
            'issue': '2', 'number': '2', 'pages': '1-2', 'page': '1-2',
            'first_page': '1', 'last_page': '2',
            'corrected_reference': {'doi': '10.1234/corrected', 'issue': '3', 'pages': '3-4'},
        })
        route = f"uid:{row['ref_uid']}"
        await main._verify_single_reference_impl(check_id, route, main._VerifySingleRequest(apply_correction=True), user)
        await main._verify_single_reference_impl(
            check_id, route, main._VerifySingleRequest(overrides={'doi': original_doi, 'issue': '2', 'pages': '1-2'}), user,
        )
        stored = (await database.get_check_references(check_id))[0]['cited_metadata']
        for restored in (inputs[1], stored):
            assert restored['doi'] == restored['DOI'] == restored['externalIds']['DOI'] == original_doi
            assert restored['issue'] == restored['number'] == '2'
            assert restored['pages'] == restored['page'] == '1-2'
            assert restored['first_page'] == '1' and restored['last_page'] == '2'

    asyncio.run(scenario())


@pytest.mark.parametrize('manual', [True, False])
@pytest.mark.parametrize('patch, venue, host', [
    ({'venue': 'Workshop on River Maps'}, 'Workshop on River Maps', 'Maps and Trails'),
    ({'venue': 'Workshop on “River Maps”'}, 'Workshop on “River Maps”', 'Maps and Trails'),
    ({'host_book': {'title': 'Atlas of Rivers'}}, 'Atlas of Rivers', 'Atlas of Rivers'),
    ({'venue': 'Workshop on “River Maps”', 'host_book': {'title': 'Atlas of Rivers'}},
     'Workshop on “River Maps”', 'Atlas of Rivers'),
])
def test_edited_chapter_venue_survives_reverify(endpoint, manual, patch, venue, host):
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker

    main, database, check_id, user, _inputs, verifier = endpoint
    checker = Mock(spec=EnhancedHybridReferenceChecker)
    checker._verify_reference_core.return_value = (None, [], None)
    checker._postprocess_verification.side_effect = lambda data, findings, url, _: (data, findings, url)
    checker._require_author_corroboration.side_effect = lambda _ref, _data, findings: findings

    def verify(_paper, reference, **_kwargs):
        data, findings, url = EnhancedHybridReferenceChecker._verify_reference_once(checker, reference)
        return findings, url, data

    verifier.side_effect = verify
    raw = '[1] A. Rivers, “Axioms on river maps,” in Maps and Trails, 2nd ed., North Press, 2021.'

    async def scenario():
        row = await _save_row(database, check_id, {
            'title': 'Axioms on river maps', 'authors': ['A. Rivers'], 'year': 2021,
            'type': 'book-chapter', 'venue': 'Maps and Trails', 'journal': 'Maps and Trails',
            'host_book': {'title': 'Maps and Trails', 'edition': '2nd ed.'},
            'raw_text': raw, 'extraction_provenance': {'source_text': raw},
            'corrected_reference': patch,
        })
        route = f"uid:{row['ref_uid']}"
        body = (main._VerifySingleRequest(manual_edit=True, overrides=patch) if manual
                else main._VerifySingleRequest(apply_correction=True))
        for request in (body, main._VerifySingleRequest(force_all_databases=True)):
            await main._verify_single_reference_impl(check_id, route, request, user)
            stored = (await database.get_check_references(check_id))[0]
            checked = checker._verify_reference_core.call_args.args[0]
            for citation in (checked, stored['cited_metadata']):
                assert citation['venue'] == citation['journal'] == venue
                assert citation['host_book']['title'] == host
            assert stored['raw_text'] == stored['extraction_provenance']['source_text'] == raw
            assert {repair['field'] for repair in stored['extraction_provenance']['repairs']
                    if repair['reason'] == 'correction_patch'} >= {'venue', 'journal'}

    asyncio.run(scenario())
    assert checker._verify_reference_core.call_count == 2


@pytest.mark.parametrize('manual', [True, False])
def test_host_only_edit_updates_a_structured_journal_alias_through_reverify(endpoint, manual):
    from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker

    main, database, check_id, user, _inputs, verifier = endpoint
    checker = Mock(spec=EnhancedHybridReferenceChecker)
    checker._verify_reference_core.return_value = (None, [], None)
    checker._postprocess_verification.side_effect = lambda data, findings, url, _: (data, findings, url)
    checker._require_author_corroboration.side_effect = lambda _ref, _data, findings: findings

    def verify(_paper, reference, **_kwargs):
        data, findings, url = EnhancedHybridReferenceChecker._verify_reference_once(checker, reference)
        return findings, url, data

    verifier.side_effect = verify
    raw = '[1] A. Rivers, “Axioms on river maps,” in Maps and Trails, 2nd ed., North Press, 2021.'
    patch = {'host_book': {'title': 'Atlas of Rivers'}}

    async def scenario():
        row = await _save_row(database, check_id, {
            'title': 'Axioms on river maps', 'authors': ['A. Rivers'], 'year': 2021,
            'type': 'book-chapter', 'venue': 'Maps and Trails',
            'journal': {'name': 'Maps and Trails', 'volume': '7', 'issn': '1234-5679'},
            'host_book': {'title': 'Maps and Trails', 'edition': '2nd ed.'},
            'raw_text': raw, 'extraction_provenance': {'source_text': raw},
            'corrected_reference': patch,
        })
        route = f"uid:{row['ref_uid']}"
        body = (main._VerifySingleRequest(manual_edit=True, overrides=patch) if manual
                else main._VerifySingleRequest(apply_correction=True))
        for request in (body, main._VerifySingleRequest(force_all_databases=True)):
            await main._verify_single_reference_impl(check_id, route, request, user)
            stored = (await database.get_check_references(check_id))[0]
            checked = checker._verify_reference_core.call_args.args[0]
            for citation in (checked, stored['cited_metadata']):
                assert citation['venue'] == 'Atlas of Rivers'
                assert citation['journal'] == {'name': 'Atlas of Rivers', 'volume': '7', 'issn': '1234-5679'}
                assert citation['host_book']['title'] == 'Atlas of Rivers'
            assert stored['raw_text'] == stored['extraction_provenance']['source_text'] == raw

    asyncio.run(scenario())
    assert checker._verify_reference_core.call_count == 2


def test_endpoint_manual_edit_resolves_its_source_review_and_undo_restores_it(endpoint):
    from refchecker.utils.chapter_components import compare_host_book_fields

    main, database, check_id, user, inputs, _verifier = endpoint
    review = {'host_book.edition': {'parsed': '2nd ed.', 'source': '3rd ed.'},
              'authors': {'parsed': ['A. Author'], 'source': ['A. Other']}}

    async def scenario():
        row = await _save_row(database, check_id, {
            'type': 'book-chapter', 'doi': '10.1234/chapter',
            'host_book': {'title': 'A handbook', 'edition': '2nd ed.', 'isbn': '9780128032244'},
            'extraction_provenance': {'review': review},
        })
        route = f"uid:{row['ref_uid']}"
        await main._verify_single_reference_impl(
            check_id, route, main._VerifySingleRequest(manual_edit=True, overrides={'host_book': {'edition': '3rd ed.'}}), user,
        )
        stored = (await database.get_check_references(check_id))[0]
        assert stored['extraction_provenance']['review'] == {'authors': review['authors']}
        assert stored['manual_edit']['original_source_review'] == review
        actual = {**inputs[0], 'extraction_provenance': {}}
        comparison = compare_host_book_fields(inputs[0], actual)
        assert next(field for field in comparison['fields'] if field['field'] == 'host_book.edition')['status'] == 'confirmed'
        await main._verify_single_reference_impl(
            check_id, route, main._VerifySingleRequest(restore_extracted=True), user,
        )
        restored = (await database.get_check_references(check_id))[0]
        assert restored['host_book']['edition'] == '2nd ed.'
        assert restored['extraction_provenance']['review'] == review
        assert 'manual_edit' not in restored

    asyncio.run(scenario())


VERDICT_BLOCKS_CORRECTION = 'You kept this reference as cited. Undo that decision before applying a correction.'


async def _keep_original(main, check_id, route, user, decision):
    response = await main.decide_reference_warning(
        check_id, route, main._WarningDecisionRequest(decision=decision), user,
    )
    return response['reference']


@pytest.mark.parametrize('decision', ['kept_verified', 'kept_unverified'])
@pytest.mark.parametrize('entry_point', ['verify_single_reference', 'start_single_reference_verification'])
def test_apply_correction_is_refused_while_the_users_verdict_stands(endpoint, monkeypatch, decision, entry_point):
    main, database, check_id, user, inputs, verifier = endpoint
    monkeypatch.setattr(main, 'active_reference_searches', {})

    async def scenario():
        row = await _save_row(database, check_id, {'corrected_reference': {'volume': '13'}})
        route = f"uid:{row['ref_uid']}"
        judged = await _keep_original(main, check_id, route, user, decision)
        # Keep original moved the checker's suggestion out of the active fields.
        assert judged['corrected_reference'] is None
        assert judged['user_verdict']['original']['corrected_reference'] == {'volume': '13'}
        stored = await database.get_check_references(check_id)
        assert stored[0]['user_verdict']['status'] == decision.removeprefix('kept_')

        with pytest.raises(HTTPException) as refused:
            await getattr(main, entry_point)(check_id, route, main._VerifySingleRequest(apply_correction=True), user)
        assert refused.value.status_code == 409
        assert refused.value.detail == VERDICT_BLOCKS_CORRECTION
        assert await database.get_check_references(check_id) == stored
        assert await database.list_active_reference_search_operations() == []
        assert main.active_reference_searches == {}
        assert not inputs, 'a refused correction must not start a verification'

        # The message names the way out: Undo restores the suggestion, which can then be applied.
        await _keep_original(main, check_id, route, user, 'undo_kept')
        applied = await main.verify_single_reference(check_id, route, main._VerifySingleRequest(apply_correction=True), user)
        persisted = (await database.get_check_references(check_id))[0]
        assert applied['reference']['volume'] == persisted['volume'] == '13'
        assert persisted['correction_applied'] is True
        assert 'user_verdict' not in persisted

    asyncio.run(scenario())
    verifier.assert_called_once()


@pytest.mark.parametrize('request_body', [None, {}, {'force_all_databases': True}])
def test_reverify_without_apply_still_supersedes_the_users_verdict(endpoint, request_body):
    main, database, check_id, user, inputs, verifier = endpoint

    async def scenario():
        row = await _save_row(database, check_id, {'corrected_reference': {'volume': '13'}})
        route = f"uid:{row['ref_uid']}"
        await _keep_original(main, check_id, route, user, 'kept_unverified')
        body = None if request_body is None else main._VerifySingleRequest(**request_body)

        verified = await main.verify_single_reference(check_id, route, body, user)

        persisted = (await database.get_check_references(check_id))[0]
        assert verified['from_cache'] is False
        # A fresh verification judges the citation anew; the citation itself stays as the user kept it.
        assert 'user_verdict' not in persisted
        assert persisted['status'] == verified['reference']['status'] == 'verified'
        assert persisted['volume'] == inputs[0]['volume'] == ORIGINAL_FIELDS['volume']
        assert 'correction_applied' not in persisted

    asyncio.run(scenario())
    verifier.assert_called_once()
