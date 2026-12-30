"""Of two library rows for one work that match equally well, the one seen last is used (QA B79)."""
import asyncio
import sqlite3

import pytest

from backend.database import Database

CITED = {"title": "Synthetic widgets in classroom teaching", "authors": ["Ada Muster"], "year": 2019}


def _library(tmp_path, seen):
    database = Database(str(tmp_path / "library.db"))

    async def fill():
        await database.init_db()
        for doi in seen:
            await database.upsert_verified_reference({**CITED, "doi": doi, "status": "verified"})

    asyncio.run(fill())
    with sqlite3.connect(database.db_path) as db:
        for doi, day in seen.items():
            assert db.execute("UPDATE verified_reference_identity SET last_seen = ? WHERE identity_key = ?",
                              (f"2026-12-{day} 10:00:00", f"doi:{doi}")).rowcount == 1
    return database


@pytest.mark.parametrize("newer", ["10.1000/a.1", "10.1000/b.1"])
def test_the_row_seen_last_is_used(tmp_path, newer):
    database = _library(tmp_path, {doi: 20 if doi == newer else 10 for doi in ("10.1000/a.1", "10.1000/b.1")})
    assert asyncio.run(database.find_verified_by_fuzzy(CITED))["identity_key"] == f"doi:{newer}"
    with sqlite3.connect(database.db_path) as db:  # Both rows stay.
        assert db.execute("SELECT COUNT(*) FROM verified_reference_identity").fetchone() == (2,)


def test_a_better_match_wins_over_a_newer_one(tmp_path):
    database = _library(tmp_path, {"10.1000/a.1": 10, "10.1000/b.1": 20})
    with sqlite3.connect(database.db_path) as db:
        db.execute("UPDATE verified_reference_identity SET status = 'warning' WHERE identity_key = 'doi:10.1000/b.1'")
    assert asyncio.run(database.find_verified_by_fuzzy(CITED))["identity_key"] == "doi:10.1000/a.1"


def test_the_exact_title_wins_over_a_newer_longer_one(tmp_path):
    database = _library(tmp_path, {"10.1000/a.1": 10, "10.1000/b.1": 20})
    with sqlite3.connect(database.db_path) as db:
        db.execute("UPDATE verified_reference_identity SET title = title || ' and at home' WHERE identity_key = 'doi:10.1000/b.1'")
    assert asyncio.run(database.find_verified_by_fuzzy(CITED))["identity_key"] == "doi:10.1000/a.1"
