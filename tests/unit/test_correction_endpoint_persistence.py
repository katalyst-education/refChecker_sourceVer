"""Apply/restore requests persist supported publication changes and fresh verdicts."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import aiosqlite
import pytest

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


def test_endpoint_applies_and_restores_every_publication_field(endpoint):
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

        restored = await main._verify_single_reference_impl(
            check_id, route, main._VerifySingleRequest(overrides=ORIGINAL_FIELDS), user,
        )
        persisted = (await database.get_check_references(check_id))[0]
        for field, value in ORIGINAL_FIELDS.items():
            assert inputs[1][field] == value
            assert restored['reference'][field] == persisted[field] == value
            assert persisted['cited_metadata'][field] == value
        assert persisted['authors'] == original['authors']
        assert persisted['title'] == original['title']
        assert len(await database.get_check_references(check_id)) == 1

    asyncio.run(scenario())
    assert verifier.call_count == 2
    main._create_document_reextractor.assert_not_awaited()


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
