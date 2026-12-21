"""The library stores one row per work even when a citation appends a report designation.

Grey literature without DOI or arXiv ID is keyed on its title and year. A
bibliography entry that prints the report series and number after the title
("... archives. QRL Technical Report QRL-2019-04") must land on the same row
as the short-titled citation of that report by the same authors in the same
year, and nothing else may collapse because of it.
"""

import asyncio
import json
import os
import sys
import tempfile

import aiosqlite
import pytest
from httpx import ASGITransport, AsyncClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'src'))

from backend.database import Database  # noqa: E402
from refchecker.utils.text_normalization import split_title_report_designation  # noqa: E402

SHORT = 'Field guide to auditing synthetic sensor archives'
LONG = SHORT + '. QRL Technical Report QRL-2019-04'
DOCX = {'title': SHORT, 'authors': ['Mara Quell'], 'year': 2019, 'status': 'unverified'}
BIB = {'title': LONG, 'authors': ['Quell, Mara', 'Ostrander, Pim'], 'year': 2019, 'status': 'unverified'}


def _count_after(*refs):
    tmp = tempfile.mktemp(suffix='.db')

    async def run():
        db = Database(tmp)
        await db.init_db()
        for ref in refs:
            await db.upsert_verified_reference(dict(ref))
        return await db.count_verified_references(), await db.list_verified_references()

    try:
        return asyncio.new_event_loop().run_until_complete(run())
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@pytest.mark.parametrize('order', [(DOCX, BIB), (BIB, DOCX), (BIB, DOCX, BIB, DOCX)])
def test_report_designation_does_not_duplicate_library_row(order):
    count, rows = _count_after(*order)
    assert count == 1
    assert rows[0]['times_seen'] == len(order)


def test_existing_row_with_the_exact_key_keeps_its_own_count():
    tmp = tempfile.mktemp(suffix='.db')

    async def run():
        db = Database(tmp)
        await db.init_db()
        # Duplicates stored before the designation was recognised are not
        # migrated: a citation whose own key exists keeps updating that row.
        await db.upsert_verified_reference(dict(DOCX))
        async with aiosqlite.connect(tmp) as conn:
            await conn.execute(
                "INSERT INTO verified_reference_identity"
                " (identity_key, title, authors, year, status, result_json, times_seen)"
                " VALUES (?, ?, ?, 2019, 'unverified', '{}', 1)",
                ('title:field guide to auditing synthetic sensor archives qrl technical report qrl 2019 04:2019',
                 LONG, '["Quell, Mara"]'))
            await conn.commit()
        await db.upsert_verified_reference(dict(BIB))
        return {row['identity_key']: row['times_seen'] for row in await db.list_verified_references()}

    try:
        rows = asyncio.new_event_loop().run_until_complete(run())
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    assert rows == {
        'title:field guide to auditing synthetic sensor archives:2019': 1,
        'title:field guide to auditing synthetic sensor archives qrl technical report qrl 2019 04:2019': 2,
    }


def test_braced_bibtex_designation_joins_the_same_row():
    braced = dict(BIB, title=SHORT + '. {QRL} Technical Report {QRL}-2019-04')
    assert _count_after(DOCX, braced)[0] == 1


@pytest.mark.parametrize('other', [
    dict(BIB, year=2020),
    dict(BIB, authors=['Ostrander, Pim', 'Quell, Mara']),
    dict(BIB, authors=[]),
])
def test_other_year_or_first_author_stays_separate(other):
    assert _count_after(DOCX, other)[0] == 2
    assert _count_after(other, DOCX)[0] == 2


def test_title_that_ends_in_report_is_not_shortened():
    report = dict(DOCX, title='Sensor archive status report')
    assert _count_after(dict(DOCX, title='Sensor archive status'), report)[0] == 2


@pytest.mark.parametrize("second, expected", [("Technical Report 2", 2), ("technical report 1", 1)])
def test_explicit_report_designations_must_agree(second, expected):
    first = dict(BIB, title=SHORT + ". Technical Report 1")
    other = dict(BIB, title=SHORT + ". " + second)
    assert _count_after(first, other)[0] == expected
    assert _count_after(other, first)[0] == expected


@pytest.mark.parametrize("short_first", [False, True])
def test_short_title_does_not_erase_a_previously_seen_designation(short_first):
    one = dict(BIB, title=SHORT + ". Technical Report 1")
    two = dict(BIB, title=SHORT + ". Technical Report 2")
    refs = ([DOCX] if short_first else []) + [one, DOCX, two]
    count, rows = _count_after(*refs)
    assert count == 2
    assert {row["title"]: row["times_seen"] for row in rows} == {
        one["title"]: 2 + short_first,
        two["title"]: 1,
    }


def _structured_report(number, **designation):
    return dict(DOCX, type='techreport', cited_metadata={
        **DOCX, 'type': 'techreport', 'report_number': number, **designation,
    })


@pytest.mark.parametrize('title_first', [False, True])
def test_title_suffix_and_structured_report_number_identify_the_same_work(title_first):
    structured = _structured_report('qrl–2019–04')
    # The outer result can carry a different number; the cited snapshot wins.
    structured['report_number'] = 'QRL-2019-99'
    order = (BIB, structured) if title_first else (structured, BIB)
    qualified = dict(structured, cited_metadata={**structured['cited_metadata'], 'series': 'QRL'})
    assert Database.reference_identity_key(qualified) == Database.reference_identity_key(BIB)
    count, rows = _count_after(*order)
    assert count == 1
    assert rows[0]['title'] == LONG
    assert rows[0]['times_seen'] == 2


def test_different_structured_numbers_do_not_collapse_on_the_same_title():
    first, second = _structured_report('QRL-2019-04'), _structured_report('QRL-2019-05')
    assert Database.reference_identity_key(first) != Database.reference_identity_key(second)
    count, rows = _count_after(first, DOCX, second, BIB)
    assert count == 2
    assert sorted(row['times_seen'] for row in rows) == [1, 3]


def test_bare_title_does_not_pick_between_two_numbered_reports():
    count, rows = _count_after(_structured_report('QRL-04'), _structured_report('QRL-05'), DOCX)
    assert count == 3
    assert {row['times_seen'] for row in rows} == {1}


@pytest.mark.parametrize(('field', 'value', 'key'), [
    ('doi', '10.1234/fixture', 'doi:10.1234/fixture'),
    ('arxiv_id', '2401.01234', 'arxiv:2401.01234'),
])
def test_strong_identifiers_still_take_precedence_over_the_report_number(field, value, key):
    assert Database.reference_identity_key(dict(_structured_report('QRL-04'), **{field: value})) == key


@pytest.mark.parametrize('lookup', ['lookup_verified_reference', 'find_verified_by_fuzzy'])
def test_cache_does_not_replay_a_title_hit_with_another_report_number(tmp_path, lookup):
    async def run():
        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        first = _structured_report('QRL-04')
        await db.upsert_verified_reference(dict(first, status='verified'))

        replay = getattr(db, lookup)
        cached = await replay(first)
        assert cached is not None
        assert cached['result']['cited_metadata']['report_number'] == 'QRL-04'
        assert '_library_report_identity' not in cached['result']
        assert await replay(_structured_report('QRL-05')) is None
        assert await replay(DOCX) is None

    asyncio.run(run())


def test_old_title_key_can_match_a_number_without_rekeying_or_erasing_it(tmp_path):
    async def run():
        path = tmp_path / 'legacy.db'
        db = Database(str(path))
        await db.init_db()
        legacy_key = 'title:field guide to auditing synthetic sensor archives:2019'
        async with aiosqlite.connect(path) as conn:
            await conn.execute(
                "INSERT INTO verified_reference_identity"
                " (identity_key, title, authors, year, status, result_json, times_seen)"
                " VALUES (?, ?, ?, 2019, 'unverified', ?, 7)",
                (legacy_key, SHORT, '["Mara Quell"]',
                 '{"cited_metadata": {"type": "techreport", "report_number": "QRL-2019-04"}}'),
            )
            await conn.commit()

        db = Database(str(path))
        await db.init_db()
        assert [(row['identity_key'], row['times_seen']) for row in await db.list_verified_references()] == [(legacy_key, 7)]
        assert (await db.lookup_reference_identity(DOCX))['identity_key'] == legacy_key
        assert (await db.lookup_reference_identity(_structured_report('QRL-2019-04')))['identity_key'] == legacy_key
        assert await db.lookup_reference_identity(_structured_report('QRL-2019-05')) is None
        assert await db.upsert_verified_reference(DOCX) == legacy_key
        distinct_key = await db.upsert_verified_reference(_structured_report('QRL-2019-05'))
        assert distinct_key != legacy_key
        assert await db.upsert_verified_reference(BIB) == legacy_key
        assert {row['identity_key']: row['times_seen'] for row in await db.list_verified_references()} == {
            legacy_key: 9, distinct_key: 1,
        }

    asyncio.run(run())


async def _remove_reference_as_admin(reference, monkeypatch):
    from backend import main

    monkeypatch.setitem(
        main.app.dependency_overrides, main.require_user,
        lambda: main.UserInfo(id=7, provider='test', is_admin=True),
    )
    transport = ASGITransport(app=main.app)
    async with AsyncClient(transport=transport, base_url='http://testserver') as client:
        response = await client.post('/api/references/seen/remove', json={'reference': reference})
    assert response.status_code == 200, response.text
    return response.json()


def test_remove_by_reference_uses_the_accepted_legacy_key(tmp_path, monkeypatch):
    async def run():
        from backend import main

        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        monkeypatch.setattr(main, 'db', db)
        legacy_key = await db.upsert_verified_reference(DOCX)
        report = _structured_report('QRL-04')
        assert await db.upsert_verified_reference(report) == legacy_key
        distinct_key = await db.upsert_verified_reference(_structured_report('QRL-05'))
        result = await _remove_reference_as_admin(report, monkeypatch)
        assert result == {'removed': True, 'identity_key': legacy_key}
        assert [row['identity_key'] for row in await db.list_verified_references()] == [distinct_key]

    asyncio.run(run())


def test_old_bare_key_does_not_pick_a_number_once_two_are_known():
    count, rows = _count_after(DOCX, _structured_report('QRL-04'), _structured_report('QRL-05'), DOCX)
    assert count == 3
    assert sorted(row['times_seen'] for row in rows) == [1, 1, 2]


def test_removing_an_ambiguous_bare_citation_does_not_delete_a_numbered_legacy_row(tmp_path, monkeypatch):
    async def run():
        from backend import main

        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        monkeypatch.setattr(main, 'db', db)
        for ref in (DOCX, _structured_report('QRL-04'), _structured_report('QRL-05')):
            await db.upsert_verified_reference(ref)
        result = await _remove_reference_as_admin(DOCX, monkeypatch)
        assert result['removed'] is False
        assert await db.count_verified_references() == 2

    asyncio.run(run())


def test_local_undesignated_row_still_wins_after_a_numbered_candidate_disappears(tmp_path, monkeypatch):
    async def run():
        from backend import main

        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        monkeypatch.setattr(main, 'db', db)
        bare_key = await db.upsert_verified_reference(DOCX)
        numbered_key = await db.upsert_verified_reference(_structured_report('QRL-04'))
        assert numbered_key == bare_key
        other_key = await db.upsert_verified_reference(_structured_report('QRL-05'))
        doi_key = await db.upsert_verified_reference(dict(DOCX, doi='10.5555/synthetic-report'))
        async with aiosqlite.connect(db.db_path) as conn:
            await conn.execute('INSERT INTO verified_reference_identity_alias VALUES (?, ?, ?)',
                               (bare_key + ':undesignated', doi_key, 'synthetic-migration'))
            await conn.commit()
        local_key = await db.upsert_verified_reference(DOCX)
        assert local_key not in (bare_key, other_key, doi_key, bare_key + ':undesignated')
        assert await db.delete_verified_reference(other_key)

        assert (await db.lookup_reference_identity(DOCX))['identity_key'] == local_key
        assert await db.upsert_verified_reference(DOCX) == local_key
        assert await _remove_reference_as_admin(DOCX, monkeypatch) == {'removed': True, 'identity_key': local_key}
        remaining = {row['identity_key']: row['times_seen'] for row in await db.list_verified_references()}
        assert remaining == {bare_key: 2, doi_key: 1}

    asyncio.run(run())


@pytest.mark.parametrize('operation', ['lookup', 'upsert', 'body-delete'])
@pytest.mark.parametrize(('first', 'second', 'citation'), [
    (_structured_report('QRL-04'), _structured_report('QRL-05'), DOCX),
    (_structured_report(None, series='QRL'), _structured_report('NRL-17', series='NRL'), DOCX),
    (_structured_report('QRL-04', series='QRL'), _structured_report('QRL-05', series='QRL'),
     _structured_report(None, series='QRL')),
    (_structured_report(None, series='QRL'), _structured_report('QRL-17', series='QRL'),
     _structured_report(None, series='QRL')),
], ids=['number', 'series', 'different-numbers-in-one-series', 'missing-number-in-matching-series'])
def test_reserved_undesignated_key_remains_ambiguous_without_a_local_row(
    tmp_path, monkeypatch, operation, first, second, citation,
):
    from backend.library_dedupe import run as dedupe

    async def run():
        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        legacy_key = await db.upsert_verified_reference(DOCX)
        assert await db.upsert_verified_reference(first) == legacy_key
        other_key = db.reference_identity_key(second)
        reserved_key = legacy_key + ':undesignated'
        doi = '10.5555/synthetic-report'
        # Two legacy rows for the second report carry the same DOI evidence.
        async with aiosqlite.connect(db.db_path) as conn:
            await conn.executemany(
                'INSERT INTO verified_reference_identity (identity_key, title, authors, year, doi, status, result_json)'
                ' VALUES (?, ?, ?, ?, ?, ?, ?)',
                [(key, SHORT, json.dumps(DOCX['authors']), DOCX['year'], doi, DOCX['status'], json.dumps(second))
                 for key in (other_key, reserved_key)],
            )
            await conn.commit()
        assert dedupe(db.db_path, apply=True)['merged_groups'] == 1
        after_merge = {row['identity_key']: row for row in await db.list_verified_references()}
        assert set(after_merge) == {legacy_key, 'doi:' + doi}
        # The surviving numbered report is still addressable by its explicit designation.
        if first['cited_metadata']['report_number']:
            assert (await db.lookup_reference_identity(first))['identity_key'] == legacy_key

        expected_keys = set(after_merge)
        if operation == 'lookup':
            assert await db.lookup_reference_identity(citation) is None
        elif operation == 'upsert':
            local_key = await db.upsert_verified_reference(citation)
            assert local_key.startswith('unmerged:title:')
            assert (await db.lookup_reference_identity(citation))['identity_key'] == local_key
            expected_keys.add(local_key)
        else:
            from backend import main

            monkeypatch.setattr(main, 'db', db)
            assert await _remove_reference_as_admin(citation, monkeypatch) == {'removed': False, 'identity_key': legacy_key}

        remaining = {row['identity_key']: row for row in await db.list_verified_references()}
        assert set(remaining) == expected_keys
        assert {key: remaining[key] for key in after_merge} == after_merge

    asyncio.run(run())


def test_explicit_series_can_disambiguate_live_candidates_without_a_reservation(tmp_path):
    async def run():
        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        legacy_key = await db.upsert_verified_reference(DOCX)
        assert await db.upsert_verified_reference(_structured_report('QRL-04', series='QRL')) == legacy_key
        other_key = await db.upsert_verified_reference(_structured_report('NRL-17', series='NRL'))
        assert other_key != legacy_key
        citation = _structured_report(None, series='QRL')

        assert (await db.lookup_reference_identity(citation))['identity_key'] == legacy_key
        assert await db.upsert_verified_reference(citation) == legacy_key
        assert await db.count_verified_references() == 2

    asyncio.run(run())


def test_real_undesignated_row_takes_precedence_over_an_alias_at_its_key(tmp_path):
    async def run():
        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        legacy_key = await db.upsert_verified_reference(DOCX)
        assert await db.upsert_verified_reference(_structured_report('QRL-04')) == legacy_key
        await db.upsert_verified_reference(_structured_report('QRL-05'))
        exact_key = await db.upsert_verified_reference(DOCX)
        assert exact_key == legacy_key + ':undesignated'
        doi_key = await db.upsert_verified_reference(dict(DOCX, doi='10.5555/synthetic-report'))
        async with aiosqlite.connect(db.db_path) as conn:
            await conn.execute('INSERT INTO verified_reference_identity_alias VALUES (?, ?, ?)',
                               (exact_key, doi_key, 'synthetic-migration'))
            await conn.commit()

        assert (await db.lookup_reference_identity(DOCX))['identity_key'] == exact_key
        assert await db.upsert_verified_reference(DOCX) == exact_key

    asyncio.run(run())


def test_equal_local_numbers_from_different_printed_series_stay_separate():
    first = dict(BIB, title=SHORT + '. QRL Technical Report 17')
    second = dict(BIB, title=SHORT + '. NRL Technical Report 17')
    assert _count_after(first, second)[0] == 2
    assert _count_after(second, first)[0] == 2


# The old no-year key used the last token of 'Quell, Mara', not its surname.
@pytest.mark.parametrize(('fields', 'suffix'), [({'year': None}, ':_:mara'), ({'authors': []}, ':2019')])
def test_exact_legacy_numbered_key_works_without_year_or_author(tmp_path, fields, suffix):
    async def run():
        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        row = dict(BIB, **fields)
        key = 'title:field guide to auditing synthetic sensor archives qrl technical report qrl 2019 04' + suffix
        async with aiosqlite.connect(db.db_path) as conn:
            await conn.execute(
                'INSERT INTO verified_reference_identity (identity_key, title, result_json, times_seen) VALUES (?, ?, ?, 1)',
                (key, LONG, '{}'),
            )
            await conn.commit()
        assert (await db.lookup_reference_identity(row))['identity_key'] == key
        assert await db.upsert_verified_reference(row) == key
        assert await db.count_verified_references() == 1

    asyncio.run(run())


def test_cache_identity_evidence_does_not_fill_a_missing_number_in_the_last_verdict(tmp_path):
    async def run():
        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        first = _structured_report('QRL-04')
        key = await db.upsert_verified_reference(first)
        assert await db.upsert_verified_reference(DOCX) == key
        assert (await db.lookup_reference_identity(first))['times_seen'] == 2
        assert await db.lookup_verified_reference(first) is None
        assert await db.find_verified_by_fuzzy(first) is None

    asyncio.run(run())


def test_unidentified_report_does_not_fuzzy_hit_a_number_mismatch_in_a_doi_row(tmp_path):
    async def run():
        db = Database(str(tmp_path / 'reports.db'))
        await db.init_db()
        await db.upsert_verified_reference(dict(_structured_report('QRL-04'), doi='10.1234/fixture'))
        assert await db.find_verified_by_fuzzy(_structured_report('QRL-05')) is None

    asyncio.run(run())


@pytest.mark.parametrize('title, expected', [
    (LONG, (SHORT, 'QRL Technical Report QRL-2019-04')),
    (SHORT + '. Tech. Rep. 17', (SHORT, 'Tech. Rep. 17')),
    (SHORT + '. Working Paper No. 2019/4', (SHORT, 'Working Paper No. 2019/4')),
    (SHORT + '. Report No. QRL-7', (SHORT, 'Report No. QRL-7')),
    (SHORT + '. Technical report', (SHORT, 'Technical report')),
    # Titles that merely end in or mention a report keep every word.
    ('The Quell Report', ('The Quell Report', '')),
    ('Sensor archives. Annual report', ('Sensor archives. Annual report', '')),
    ('Sensor archives. Technical report writing for engineers',
     ('Sensor archives. Technical report writing for engineers', '')),
    ('Sensor archives. Report of the audit commission',
     ('Sensor archives. Report of the audit commission', '')),
    ('Audits. Technical Report QRL-1', ('Audits. Technical Report QRL-1', '')),
])
def test_split_title_report_designation(title, expected):
    assert split_title_report_designation(title) == expected
