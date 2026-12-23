#!/usr/bin/env python3
"""Regression test for the Seen-References live write path.

`upsert_verified_reference` referenced an undefined `result_json` variable, so
EVERY live write raised NameError (silently swallowed by the wrapper's
emit_progress except) — the seen-library count was frozen because new checks
could never add to it. This locks in that the write records refs and dedups.
"""

import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'src'))

from backend.database import Database  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_seen_refs_upsert_records_and_dedups():
    tmp = tempfile.mktemp(suffix='.db')

    async def run():
        db = Database(tmp)
        await db.init_db()
        assert await db.count_verified_references() == 0

        # Would raise NameError('result_json') before the fix.
        key = await db.upsert_verified_reference(
            {'title': 'A study of widgets', 'authors': ['Jane Smith'],
             'year': 2020, 'status': 'verified', 'doi': '10.1/abc',
             # The WebUI result formatter uses this public field name.
             # Preserve it in the seen-references index rather than dropping
             # the source after a completed check is reloaded.
             'matched_database': 'Semantic Scholar'})
        assert key  # a non-None identity key came back

        rows = await db.list_verified_references()
        assert rows[0]['matched_db'] == 'Semantic Scholar'

        await db.upsert_verified_reference(
            {'title': 'A different paper on gadgets', 'authors': ['John Doe'],
             'year': 2021, 'status': 'error', 'doi': '10.2/xyz'})
        assert await db.count_verified_references() == 2  # both recorded

        # Re-seeing the same ref must NOT grow the count (dedup by identity key).
        await db.upsert_verified_reference(
            {'title': 'A study of widgets', 'authors': ['Jane Smith'],
             'year': 2020, 'status': 'verified', 'doi': '10.1/abc'})
        assert await db.count_verified_references() == 2

        growth = (await db.seen_references_page())['recent_growth']
        assert growth.get('last_24_hours', 0) >= 2  # the growth chip will move

    try:
        _run(run())
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def test_seen_refs_list_filters_by_status_and_counts_per_search():
    """The library pills page and count verified / unverified rows on the server."""
    tmp = tempfile.mktemp(suffix='.db')

    async def run():
        db = Database(tmp)
        await db.init_db()
        for index, status in enumerate(['verified', 'verified', 'error', 'unverified', '']):
            await db.upsert_verified_reference(
                {'title': f'Widget study number {index}', 'authors': ['Jane Smith'],
                 'year': 2020, 'status': status, 'doi': f'10.1/widget{index}'})
        await db.upsert_verified_reference(
            {'title': 'Gadget survey', 'authors': ['John Doe'], 'year': 2021,
             'status': 'verified', 'doi': '10.2/gadget'})

        assert await db.count_verified_references() == 6
        assert await db.count_verified_references(status='verified') == 3
        assert await db.count_verified_references(status='unverified') == 3
        assert await db.count_verified_references(q='widget', status='verified') == 2
        assert await db.count_verified_references(q='WIDGET') == 5

        verified = await db.list_verified_references(status='verified')
        assert {row['status'] for row in verified} == {'verified'}
        unverified = await db.list_verified_references(status='unverified')
        assert sorted(row['status'] for row in unverified) == ['', 'error', 'unverified']
        searched = await db.list_verified_references(q='gadget', status='unverified')
        assert searched == []
        # Paging applies after the filter.
        page = await db.list_verified_references(limit=1, offset=1, status='unverified')
        assert len(page) == 1 and page[0]['status'] != 'verified'

        # The venue and year shown on every row are searchable too.
        await db.upsert_verified_reference(
            {'title': 'Counting citations of widget papers', 'authors': ['Ada Brook'],
             'year': 2017, 'venue': 'Quarterly Journal of Widgetry',
             'status': 'verified', 'doi': '10.3/count'})
        assert await db.count_verified_references(q='journal of widgetry') == 1
        assert await db.count_verified_references(q='2017') == 1
        assert [row['doi'] for row in await db.list_verified_references(q='Widgetry')] == ['10.3/count']

    try:
        _run(run())
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def test_library_page_and_its_counters_come_from_one_snapshot(tmp_path, monkeypatch):
    """Checks add rows while the library is open; a page must not mix two states."""
    import sqlite3

    import aiosqlite
    from fastapi.testclient import TestClient

    from backend import main

    database = Database(str(tmp_path / 'library.db'))
    _run(database.init_db())
    _run(database.upsert_verified_reference(
        {'title': 'First verified study', 'authors': ['Jane Smith'], 'year': 2020,
         'status': 'verified', 'doi': '10.1/first'}))
    monkeypatch.setattr(main, 'db', database)
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: main.UserInfo(id=7, provider='test'))

    execute = aiosqlite.Connection.execute
    written = []

    def execute_after_a_concurrent_check_wrote(connection, sql, *args, **kwargs):
        # Another check commits a newly verified reference before each read of the library.
        if 'FROM verified_reference_identity' in sql:
            with sqlite3.connect(database.db_path, timeout=1) as writer:
                writer.execute(
                    "INSERT INTO verified_reference_identity (identity_key, title, status, times_seen, result_json) "
                    "VALUES (?, ?, 'verified', 1, '{}')", (f'doi:10.9/new{len(written)}', f'New study {len(written)}'))
            written.append(sql)
        return execute(connection, sql, *args, **kwargs)

    monkeypatch.setattr(aiosqlite.Connection, 'execute', execute_after_a_concurrent_check_wrote)
    page = TestClient(main.app).get('/api/references/seen').json()

    assert len(written) >= 4, 'the page, its total and both counters were read'
    assert page['counts']['unverified'] == 0
    assert page['counts']['all'] == page['counts']['verified'] == page['matched'] == page['total'] == len(page['items'])
    # All rows in this fixture are recent, including those from the writer.
    assert page['recent_growth'] == {'last_24_hours': page['total'], 'last_7_days': page['total']}
