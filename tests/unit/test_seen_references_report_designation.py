"""The library stores one row per work even when a citation appends a report designation.

Grey literature without DOI or arXiv ID is keyed on its title and year. A
bibliography entry that prints the report series and number after the title
("... archives. QRL Technical Report QRL-2019-04") must land on the same row
as the short-titled citation of that report by the same authors in the same
year, and nothing else may collapse because of it.
"""

import asyncio
import os
import sys
import tempfile

import aiosqlite
import pytest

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
