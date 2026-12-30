#!/usr/bin/env python3
"""Explicit, reversible merge of legacy duplicate rows in the global library.

Every fixture below is synthetic. The tests pin the merge rule (same primary
DOI / arXiv ID evidenced outside the stored key on every row, same title, year
and authors), every documented non-merge case, and the operational contract:
dry-run by default, one transaction, idempotent, journalled and reversible,
old strong keys stay resolvable and weak keys are reserved for rollback.
"""

import asyncio
import importlib
import json
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'src'))

from backend.database import Database, current_verification_logic_version  # noqa: E402

DOI = '10.5555/synthetic.1'
KEY = 'doi:' + DOI
OLD_KEY = 'doi:https://doi.org/' + DOI
TITLE = 'Synthetic widgets (a study)'
AUTHORS = ('Ada Example', 'Bo Sample')
ALIASES = 'verified_reference_identity_alias'
JOURNAL = 'verified_reference_identity_dedupe_journal'


def _dedupe():
    return importlib.import_module('backend.library_dedupe')


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / 'library.db')
    asyncio.run(Database(path).init_db())
    return path


def _row(path, key, *, title=TITLE, authors=AUTHORS, year=2020, doi=DOI, arxiv_id=None,
         status='verified', times_seen=1, first_seen='2024-01-01 00:00:00',
         last_seen='2024-01-02 00:00:00', check_id=None, cited=None, extra=None, snapshot=True):
    result = {'title': title, 'authors': list(authors), 'year': year, 'status': status}
    if snapshot:  # rows written by old versions have no cited_metadata
        result['cited_metadata'] = {'title': title, 'authors': list(authors), 'year': year, **(cited or {})}
    if doi:
        result['doi'] = doi
    if arxiv_id:
        result['arxiv_id'] = arxiv_id
    result.update(extra or {})
    with sqlite3.connect(path) as con:
        con.execute(
            "INSERT INTO verified_reference_identity (identity_key, title, authors, year, doi, arxiv_id,"
            " status, result_json, times_seen, first_seen, last_seen, last_seen_check_id, logic_version)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
            (key, title, json.dumps(list(authors)), year, doi, arxiv_id, status, json.dumps(result),
             times_seen, first_seen, last_seen, check_id),
        )


def _tables(path):
    with sqlite3.connect(path) as con:
        return {name for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _rows(path, table='verified_reference_identity'):
    if table not in _tables(path):
        return []
    with sqlite3.connect(path) as con:
        con.row_factory = sqlite3.Row
        return [dict(row) for row in con.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]


def _pair(path, **second):
    _row(path, KEY, times_seen=2, first_seen='2024-03-01 00:00:00', last_seen='2024-03-05 00:00:00', check_id=7)
    _row(path, second.pop('key', OLD_KEY), **{
        'title': 'Synthetic widgets: a study', 'times_seen': 3, 'first_seen': '2024-02-01 00:00:00',
        'last_seen': '2024-02-02 00:00:00', 'check_id': 5, **second,
    })


# --- merge cases ---------------------------------------------------------

def test_same_doi_rows_merge_onto_the_canonical_key(db_path):
    _pair(db_path)

    report = _dedupe().run(db_path, apply=True)

    assert (report['mode'], report['merged_groups'], report['rows_removed']) == ('apply', 1, 1)
    [row] = _rows(db_path)
    assert row['identity_key'] == KEY
    assert row['title'] == TITLE  # the most recently seen citation stays untouched
    assert row['times_seen'] == 5  # sightings add up; they are not unique checks
    assert (row['first_seen'], row['last_seen'], row['last_seen_check_id']) == (
        '2024-02-01 00:00:00', '2024-03-05 00:00:00', 7)
    assert [(a['alias_key'], a['identity_key']) for a in _rows(db_path, ALIASES)] == [(OLD_KEY, KEY)]


def test_same_arxiv_id_rows_merge_onto_the_canonical_key(db_path):
    _row(db_path, 'arxiv:2001.00001', doi=None, arxiv_id='2001.00001')
    _row(db_path, 'title:synthetic widgets a study:2020', doi=None, arxiv_id='arXiv:2001.00001')

    assert _dedupe().run(db_path, apply=True)['merged_groups'] == 1
    assert [row['identity_key'] for row in _rows(db_path)] == ['arxiv:2001.00001']


def test_group_without_a_canonical_row_gets_the_canonical_key(db_path):
    for key in (OLD_KEY, 'doi:doi:' + DOI, 'title:synthetic widgets a study:2020'):
        _row(db_path, key)

    report = _dedupe().run(db_path, apply=True)

    assert (report['merged_groups'], report['rows_removed'], report['aliases_created']) == (1, 2, 3)
    assert [(row['identity_key'], row['times_seen']) for row in _rows(db_path)] == [(KEY, 3)]


# --- non-merge cases -----------------------------------------------------

_REPORT = {'report_number': 'TR-1'}
_NO_MERGE = {
    'different primary DOIs': ({}, {'key': 'doi:10.5555/synthetic.2', 'doi': '10.5555/synthetic.2'}, None),
    'publication vs preprint, same DOI': (
        {'cited': {'doi': DOI}}, {'cited': {'venue': 'arXiv'}}, 'publication_vs_preprint'),
    'publication vs preprint, separate identifiers': (
        {'arxiv_id': '2001.00001'}, {'key': 'arxiv:2001.00001', 'doi': None, 'arxiv_id': '2001.00001'}, None),
    'preprint citation with a verified DOI vs citation without identifier': (
        {'key': 'arxiv:2001.00001', 'doi': None, 'arxiv_id': '2001.00001', 'cited': {'arxiv_id': '2001.00001'},
         'extra': {'verified_doi': DOI}}, {'key': KEY}, 'publication_vs_preprint'),
    'old arXiv-keyed row vs old journal row, no cited metadata': (
        {'key': 'arxiv:2001.00001', 'arxiv_id': '2001.00001', 'snapshot': False, 'extra': {'venue': 'arXiv'}},
        {'key': KEY, 'snapshot': False, 'extra': {'venue': 'Journal of Samples'}}, 'publication_vs_preprint'),
    'preprint on one side, kind unknown on the other': ({'cited': {'venue': 'arXiv'}}, {}, 'publication_vs_preprint'),
    'publication on one side, kind unknown on the other': ({'cited': {'doi': DOI}}, {}, 'publication_vs_preprint'),
    'same DOI, different secondary arXiv IDs': (
        {'arxiv_id': '2001.00001'}, {'arxiv_id': '2001.00002'}, 'secondary_identifier_differs'),
    'DOI differs only after #': ({}, {'key': KEY + '#section', 'doi': DOI + '#section'}, None),
    'DOI differs only after ?': ({}, {'key': OLD_KEY + '?download=1', 'doi': DOI + '?download=1'}, None),
    'same DOI with the same fragment': (
        {'key': KEY + '#section', 'doi': DOI + '#section'}, {'key': OLD_KEY + '#section', 'doi': DOI + '#section'},
        'identifier_ambiguous'),
    'DOI only in the key on one side': ({}, {'doi': None}, 'identifier_one_sided'),
    'second DOI on one side': ({}, {'extra': {'verified_doi': '10.5555/synthetic.9'}}, 'identifier_ambiguous'),
    'first author differs': ({}, {'authors': ('Cy Other', 'Bo Sample')}, 'authors_differ'),
    'author list differs': ({}, {'authors': ('Ada Example',)}, 'authors_differ'),
    'year differs': ({}, {'year': 2021}, 'year_differs'),
    'edition differs': ({'cited': {'edition': '2'}}, {'cited': {'edition': '3'}}, 'edition_type_version_differs'),
    'type differs': ({'cited': {'type': 'article'}}, {'cited': {'type': 'book'}}, 'edition_type_version_differs'),
    'version differs': ({'cited': {'version': 'v1'}}, {'cited': {'version': 'v2'}}, 'edition_type_version_differs'),
    'edition on one side': ({'cited': {'edition': '2'}}, {}, 'edition_type_version_differs'),
    'type on one side': ({'cited': {'type': 'book'}}, {}, 'edition_type_version_differs'),
    'version on one side': ({'cited': {'version': 'v2'}}, {}, 'edition_type_version_differs'),
    'arXiv versions v1 and v2': (
        {'key': 'arxiv:2001.00001v1', 'doi': None, 'arxiv_id': '2001.00001v1'},
        {'key': 'arxiv:2001.00001', 'doi': None, 'arxiv_id': '2001.00001v2'}, 'edition_type_version_differs'),
    'arXiv version on one side': (
        {'key': 'arxiv:2001.00001v1', 'doi': None, 'arxiv_id': '2001.00001v1'},
        {'key': 'arxiv:2001.00001', 'doi': None, 'arxiv_id': '2001.00001'}, 'edition_type_version_differs'),
    'report number differs': ({'cited': _REPORT}, {'cited': {'report_number': 'TR-2'}}, 'report_designation_differs'),
    'report number on one side': ({'cited': _REPORT}, {}, 'report_designation_differs'),
    'series differs': ({'cited': {**_REPORT, 'series': 'Alpha notes'}},
                       {'cited': {**_REPORT, 'series': 'Beta notes'}}, 'report_designation_differs'),
    'series on one side': ({'cited': {**_REPORT, 'series': 'Alpha notes'}}, {'cited': _REPORT},
                           'report_designation_differs'),
    'title similarity only': ({'key': 'title:synthetic widgets a study:2020', 'doi': None},
                              {'key': 'title:synthetic widgets a study:2020:undesignated', 'doi': None}, None),
    'subtitle': ({}, {'title': TITLE + ': extended results'}, 'title_differs'),
    'contracted words': ({}, {'title': 'Syntheticwidgets (a study)'}, 'title_differs'),
    'conflicting checker verdicts': ({}, {'status': 'error'}, 'conflicting_verdicts'),
    'user verdict on one side': ({'extra': {'user_verdict': {'status': 'verified'}}}, {}, 'conflicting_verdicts'),
    'user verdict without a status': (
        {'extra': {'user_verdict': {'note': 'checked by hand'}}},
        {'extra': {'user_verdict': {'note': 'checked by hand'}}}, 'user_verdict_without_status'),
    'user verdict in an unknown shape': (
        {'extra': {'user_verdict': 'verified'}}, {'extra': {'user_verdict': 'verified'}}, 'user_verdict_without_status'),
    'user verdict on different citations': (
        {'extra': {'user_verdict': {'status': 'verified'}}},
        {'extra': {'user_verdict': {'status': 'verified'}}, 'cited': {'venue': 'Journal of Samples'}},
        'user_verdict_citation_differs'),
}


@pytest.mark.parametrize('first, second, reason', list(_NO_MERGE.values()), ids=list(_NO_MERGE))
def test_unsafe_pairs_are_left_alone(db_path, first, second, reason):
    _row(db_path, **{'key': KEY, **first})
    _row(db_path, **{'key': OLD_KEY, 'title': TITLE, **second})
    before = _rows(db_path)

    report = _dedupe().run(db_path, apply=True)

    assert report['merged_groups'] == 0
    assert report['skipped_groups'] == ({reason: 1} if reason else {})
    assert _rows(db_path) == before
    assert _rows(db_path, ALIASES) == []


@pytest.mark.parametrize('suffix', ['', '#chapter', '?download=1', '%23chapter', '%3Fdownload=1', '?', '#'])
@pytest.mark.parametrize('include_clean_url', [False, True])
@pytest.mark.parametrize('resolver', [
    'https://doi.org/', '//doi.org/', 'doi.org/',
    'https://DOI.org:443/', 'http://dx.doi.org:80/', '//www.doi.org:443/',
])
def test_authoritative_doi_url_must_not_lose_a_query_or_fragment(db_path, suffix, include_clean_url, resolver):
    raw_url = resolver + DOI + suffix
    urls = ([{'url': 'https://doi.org/' + DOI}] if include_clean_url else []) + [{'url': raw_url}]
    _row(db_path, KEY)
    _row(db_path, OLD_KEY, doi=None, extra={'authoritative_urls': urls})
    original = _rows(db_path)

    report = _dedupe().run(db_path, apply=True)

    if suffix:
        assert report['merged_groups'] == 0
        assert _rows(db_path) == original
    else:
        assert report['merged_groups'] == 1


@pytest.mark.parametrize('resolver', [
    'https://doi.org.example:443/', 'https://doi.org@other.example:443/',
    'https://other.example@doi.org:443/', 'https://doi.org:80/',
    'http://doi.org:443/', 'https://doi.org:8443/', 'https://doi.org:0443/',
    'https://doi.org:/', 'https://doi.org:not-a-port/', 'ftp://doi.org:443/',
])
def test_noncanonical_doi_resolver_does_not_supply_identifier_evidence(db_path, resolver):
    _row(db_path, KEY)
    _row(db_path, OLD_KEY, doi=None, extra={'authoritative_urls': [{'url': resolver + DOI}]})
    original = _rows(db_path)

    report = _dedupe().run(db_path, apply=True)

    assert report['merged_groups'] == 0
    assert report['skipped_groups'] == {'identifier_one_sided': 1}
    assert _rows(db_path) == original


def test_agreement_is_not_transitive(db_path):
    # First and third each agree with the middle row but not with each other.
    _row(db_path, KEY, cited={'edition': '2'})
    _row(db_path, OLD_KEY)
    _row(db_path, 'doi:doi:' + DOI, cited={'edition': '3'})
    before = _rows(db_path)

    report = _dedupe().run(db_path, apply=True)

    assert report['skipped_groups'] == {'edition_type_version_differs': 1}
    assert _rows(db_path) == before


# --- operation -----------------------------------------------------------

def test_dry_run_is_the_default_and_reports_aggregates_only(db_path):
    _pair(db_path)
    tables, before = _tables(db_path), _rows(db_path)

    report = _dedupe().run(db_path)

    assert report['mode'] == 'dry-run'
    assert (report['rows_total'], report['mergeable_groups'], report['mergeable_rows']) == (2, 1, 2)
    assert (report['merged_groups'], report['migration_id']) == (0, None)
    assert (_tables(db_path), _rows(db_path)) == (tables, before)
    text = json.dumps(report).lower()
    assert 'synthetic' not in text and 'example' not in text


def test_second_apply_changes_nothing(db_path):
    _pair(db_path)
    _dedupe().run(db_path, apply=True)
    snapshot = [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)]

    report = _dedupe().run(db_path, apply=True)

    assert (report['merged_groups'], report['mergeable_groups'], report['migration_id']) == (0, 0, None)
    assert [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)] == snapshot


def test_failure_midway_leaves_no_partial_change(db_path, monkeypatch):
    _pair(db_path)
    _row(db_path, 'doi:10.5555/synthetic.2', doi='10.5555/synthetic.2', title='Another synthetic study')
    _row(db_path, 'doi:doi:10.5555/synthetic.2', doi='10.5555/synthetic.2', title='Another synthetic study')
    before = _rows(db_path)
    dedupe = _dedupe()
    merge, calls = dedupe._merge_group, []

    def fail_on_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError('injected')
        return merge(*args, **kwargs)

    monkeypatch.setattr(dedupe, '_merge_group', fail_on_second)

    with pytest.raises(RuntimeError):
        dedupe.run(db_path, apply=True)

    assert len(calls) == 2
    assert _rows(db_path) == before
    assert _rows(db_path, ALIASES) == [] and _rows(db_path, JOURNAL) == []


def test_journal_keeps_full_before_rows_with_provenance(db_path):
    _pair(db_path)
    before = _rows(db_path)

    report = _dedupe().run(db_path, apply=True)

    journal = _rows(db_path, JOURNAL)
    assert [json.loads(entry['row_json']) for entry in journal if entry['role'] == 'before'] == before
    assert {(entry['migration_id'], entry['target_key'], entry['identifier_kind']) for entry in journal} == {
        (report['migration_id'], KEY, 'doi')}
    assert all(entry['applied_at'] and entry['rules_version'] for entry in journal)


def test_rollback_restores_rows_counters_and_keys(db_path):
    _pair(db_path)
    before = _rows(db_path)
    dedupe = _dedupe()
    migration_id = dedupe.run(db_path, apply=True)['migration_id']
    merged = _rows(db_path)

    preview = dedupe.rollback(db_path)
    assert (preview['mode'], preview['migration_id'], preview['restorable_rows']) == ('dry-run', migration_id, 2)
    assert _rows(db_path) == merged  # preview only

    report = dedupe.rollback(db_path, apply=True)

    assert (report['mode'], report['restored_rows'], report['conflicts']) == ('apply', 2, 0)
    assert _rows(db_path) == before
    assert _rows(db_path, ALIASES) == []
    assert dedupe.rollback(db_path, apply=True)['migration_id'] is None  # nothing left to undo
    assert dedupe.run(db_path, apply=True)['merged_groups'] == 1  # and the merge can be repeated


@pytest.mark.parametrize("merged_before_the_sightings", [True, False])
def test_rows_restored_by_a_rollback_are_not_attributed_to_a_check(db_path, merged_before_the_sightings):
    """The merge united the sightings, and an older journal has none: nobody knows any more who saw which row."""
    from backend import library_check_removal

    _pair(db_path)
    before = _rows(db_path)
    library = Database(db_path)
    dedupe = _dedupe()
    if merged_before_the_sightings:
        with sqlite3.connect(db_path) as con:
            con.execute("DROP TABLE verified_reference_sighting")
    migration_id = dedupe.run(db_path, apply=True)["migration_id"]
    asyncio.run(library.init_db())
    dedupe.rollback(db_path, migration_id, apply=True)
    assert _rows(db_path) == before

    async def seen_and_removed():
        check_id = await library.create_pending_check("Synthetic paper", "synthetic.txt", "file")
        for row in before:
            await library.upsert_verified_reference(json.loads(row["result_json"]), check_id=check_id)
        await library.update_check_status(check_id, "completed")
        return await library_check_removal.remove(library, check_id)

    assert asyncio.run(seen_and_removed())["removed"] == 0
    restored = _rows(db_path)
    assert {row["identity_key"]: row["times_seen"] for row in restored} == {row["identity_key"]: row["times_seen"] for row in before}
    with sqlite3.connect(db_path) as con:
        marked = {key for (key,) in con.execute("SELECT identity_key FROM verified_reference_sighting WHERE check_id <= 0")}
    assert marked == {row["identity_key"] for row in before}


def _sightings(path):
    with sqlite3.connect(path) as con:
        return con.execute("SELECT identity_key, check_id FROM verified_reference_sighting ORDER BY 1, 2").fetchall()


def test_a_rollback_by_the_previous_version_is_marked_once(db_path):
    """It restored the rows but left them the united sightings of the merge."""
    _pair(db_path)
    library = Database(db_path)
    asyncio.run(library.create_pending_check("Synthetic paper", "synthetic.txt", "file"))
    dedupe = _dedupe()
    dedupe.rollback(db_path, dedupe.run(db_path, apply=True)["migration_id"], apply=True)
    with sqlite3.connect(db_path) as con:
        con.execute("DELETE FROM verified_reference_sighting WHERE check_id <= 0")
        con.execute("DELETE FROM schema_meta WHERE key = 'library_sightings_v'")
    asyncio.run(library.init_db())
    assert {entry for entry in _sightings(db_path) if entry[1] <= 0} == {(row["identity_key"], -1) for row in _rows(db_path)}
    repaired = _sightings(db_path)
    asyncio.run(library.create_pending_check("Another paper", "synthetic.txt", "file"))
    asyncio.run(library.init_db())
    assert _sightings(db_path) == repaired


def test_a_merge_does_not_inherit_sightings_of_a_row_that_is_gone(db_path):
    for key in (OLD_KEY, "doi:doi:" + DOI):
        _row(db_path, key)
    with sqlite3.connect(db_path) as con:
        con.execute("INSERT INTO verified_reference_sighting VALUES (?, 7)", (KEY,))
    assert _dedupe().run(db_path, apply=True)["merged_groups"] == 1
    assert (KEY, 7) not in _sightings(db_path)


def test_rollback_aborts_when_a_merged_row_changed_afterwards(db_path):
    _pair(db_path)
    dedupe = _dedupe()
    dedupe.run(db_path, apply=True)
    with sqlite3.connect(db_path) as con:
        con.execute("UPDATE verified_reference_identity SET times_seen = times_seen + 1")
    changed = [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)]

    assert dedupe.rollback(db_path)['conflicts'] == 1
    with pytest.raises(dedupe.RollbackConflict):
        dedupe.rollback(db_path, apply=True)

    assert [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)] == changed


def test_rollback_aborts_when_an_old_key_was_reused(db_path):
    _pair(db_path)
    dedupe = _dedupe()
    dedupe.run(db_path, apply=True)
    _row(db_path, OLD_KEY)

    with pytest.raises(dedupe.RollbackConflict):
        dedupe.rollback(db_path, apply=True)

    assert len(_rows(db_path)) == 2 and len(_rows(db_path, ALIASES)) == 1


def test_group_whose_target_key_belongs_to_another_row_is_skipped(db_path):
    # The arXiv-keyed row carries a DOI, so it is not part of the arXiv group that wants its key.
    _row(db_path, 'arxiv:2001.00001', arxiv_id='2001.00001')
    _row(db_path, TITLE_KEY, doi=None, arxiv_id='2001.00001')
    _row(db_path, TITLE_KEY + ':undesignated', doi=None, arxiv_id='2001.00001')
    tables, before = _tables(db_path), _rows(db_path)
    dedupe = _dedupe()

    preview = dedupe.run(db_path)
    applied = dedupe.run(db_path, apply=True)

    for report in (preview, applied):
        assert (report['mergeable_groups'], report['merged_groups']) == (0, 0)
        assert report['skipped_groups'] == {'key_conflict': 1}
    assert (_tables(db_path), _rows(db_path)) == (tables, before)


def test_dry_run_on_a_database_without_the_alias_table_creates_nothing(db_path):
    _pair(db_path)
    with sqlite3.connect(db_path) as con:
        con.execute(f"DROP TABLE {ALIASES}")
    tables, before = _tables(db_path), _rows(db_path)
    dedupe = _dedupe()

    assert dedupe.run(db_path)['mergeable_groups'] == 1
    assert dedupe.rollback(db_path)['migration_id'] is None

    assert ALIASES not in tables and JOURNAL not in tables
    assert (_tables(db_path), _rows(db_path)) == (tables, before)


def _second_pair(path):
    for key in ('doi:10.5555/synthetic.2', 'doi:doi:10.5555/synthetic.2'):
        _row(path, key, doi='10.5555/synthetic.2', title='Another synthetic study')


def test_each_migration_can_be_rolled_back_by_its_id(db_path):
    dedupe = _dedupe()
    _pair(db_path)
    pair = _rows(db_path)
    first = dedupe.run(db_path, apply=True)['migration_id']
    _second_pair(db_path)
    second = dedupe.run(db_path, apply=True)['migration_id']
    assert first != second and len(_rows(db_path)) == 2

    report = dedupe.rollback(db_path, first, apply=True)

    assert (report['migration_id'], report['restored_rows']) == (first, 2)
    assert [row for row in _rows(db_path) if row['doi'] == DOI] == pair
    assert [(a['alias_key'], a['migration_id']) for a in _rows(db_path, ALIASES)] == [
        ('doi:doi:10.5555/synthetic.2', second)]
    assert dedupe.rollback(db_path)['migration_id'] == second  # the latest one still open
    assert dedupe.rollback(db_path, apply=True)['restored_rows'] == 2
    assert len(_rows(db_path)) == 4 and _rows(db_path, ALIASES) == []


@pytest.mark.parametrize('migration_id', ['', 'no-such-migration', 'rolled back'])
def test_rollback_of_an_unknown_or_finished_migration_is_refused(db_path, migration_id):
    _pair(db_path)
    dedupe = _dedupe()
    done = dedupe.run(db_path, apply=True)['migration_id']
    dedupe.rollback(db_path, apply=True)
    _second_pair(db_path)
    dedupe.run(db_path, apply=True)
    snapshot = [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)]

    for apply in (False, True):
        with pytest.raises(dedupe.UnknownMigration):
            dedupe.rollback(db_path, done if migration_id == 'rolled back' else migration_id, apply=apply)

    assert [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)] == snapshot


def test_rollback_restores_a_group_of_three(db_path):
    for number, key in enumerate((OLD_KEY, 'doi:doi:' + DOI, KEY), start=1):
        _row(db_path, key, times_seen=number, last_seen=f'2024-01-0{number} 00:00:00', check_id=number)
    before = _rows(db_path)
    dedupe = _dedupe()
    assert dedupe.run(db_path, apply=True)['rows_removed'] == 2

    assert dedupe.rollback(db_path, apply=True)['restored_rows'] == 3

    assert _rows(db_path) == before and _rows(db_path, ALIASES) == []


@pytest.mark.parametrize('change', [
    f"DELETE FROM {ALIASES}",
    f"UPDATE {ALIASES} SET identity_key = 'doi:10.5555/synthetic.9'",
    f"UPDATE {ALIASES} SET migration_id = 'another-migration'",
    f"INSERT INTO {ALIASES} SELECT 'doi:doi:{DOI}', identity_key, migration_id FROM {ALIASES}",
], ids=['alias missing', 'alias points elsewhere', 'alias of another migration', 'additional alias'])
def test_rollback_aborts_when_an_alias_changed_afterwards(db_path, change):
    _pair(db_path)
    dedupe = _dedupe()
    dedupe.run(db_path, apply=True)
    with sqlite3.connect(db_path) as con:
        con.execute(change)
    changed = [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)]

    assert dedupe.rollback(db_path)['conflicts'] == 1
    with pytest.raises(dedupe.RollbackConflict):
        dedupe.rollback(db_path, apply=True)

    assert [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)] == changed


# --- old keys stay usable ------------------------------------------------

_OLD_REFERENCE = {'title': TITLE, 'authors': list(AUTHORS), 'year': 2020, 'status': 'verified',
                  'doi': 'https://doi.org/' + DOI}


def test_old_key_resolves_for_lookup_upsert_and_delete(db_path):
    _pair(db_path)
    _dedupe().run(db_path, apply=True)
    database = Database(db_path)
    assert Database.reference_identity_key(_OLD_REFERENCE) == OLD_KEY

    assert asyncio.run(database.lookup_reference_identity(_OLD_REFERENCE))['identity_key'] == KEY
    assert asyncio.run(database.upsert_verified_reference(_OLD_REFERENCE)) == KEY
    assert [(row['identity_key'], row['times_seen']) for row in _rows(db_path)] == [(KEY, 6)]
    comparison = asyncio.run(database.citation_comparison(_OLD_REFERENCE, {'cached_identity': OLD_KEY}))
    assert comparison['previous_citation']['title'] == TITLE

    assert asyncio.run(database.delete_verified_reference(OLD_KEY)) is True
    assert _rows(db_path) == []
    assert asyncio.run(database.upsert_verified_reference(_OLD_REFERENCE)) == KEY
    assert [row['identity_key'] for row in _rows(db_path)] == [KEY]


TITLE_KEY = 'title:synthetic widgets a study:2020'
_SAME_WORK_WITHOUT_DOI = {'title': 'Synthetic widgets a study', 'authors': list(AUTHORS),
                          'year': 2020, 'status': 'verified'}
_TWIN = {**_SAME_WORK_WITHOUT_DOI, 'authors': ['Cy Other']}
_SAME_SURNAME_TWIN = {**_SAME_WORK_WITHOUT_DOI, 'authors': ['Ayla Example', AUTHORS[1]], 'status': 'error'}


def _merge_weak_row_onto_doi(path, key=TITLE_KEY):
    for row_key in (KEY, key):
        _row(path, row_key, title='Synthetic widgets a study')  # Also matches the fuzzy title prefix.
    with sqlite3.connect(path) as con:
        con.execute('UPDATE verified_reference_identity SET logic_version = ?', (current_verification_logic_version(),))
    assert _dedupe().run(path, apply=True)['merged_groups'] == 1
    assert [(a['alias_key'], a['identity_key']) for a in _rows(path, ALIASES)] == [(key, KEY)]


def test_same_authors_without_a_strong_identifier_still_get_a_local_row(db_path):
    _merge_weak_row_onto_doi(db_path)
    database = Database(db_path)
    assert Database.reference_identity_key(_SAME_WORK_WITHOUT_DOI) == TITLE_KEY

    assert asyncio.run(database.lookup_reference_identity(_SAME_WORK_WITHOUT_DOI)) is None
    own_key = asyncio.run(database.upsert_verified_reference(_SAME_WORK_WITHOUT_DOI))
    assert own_key not in (KEY, TITLE_KEY)
    assert [row['identity_key'] for row in _rows(db_path) if row['identity_key'] != own_key] == [KEY]


@pytest.mark.parametrize('twin', [_TWIN, {**_TWIN, 'authors': []}, _SAME_SURNAME_TWIN],
                         ids=['other first author', 'no author', 'same surname, different given name'])
def test_title_twin_never_reads_or_writes_the_merged_row(db_path, twin):
    _merge_weak_row_onto_doi(db_path)
    database = Database(db_path)
    [merged] = _rows(db_path)
    assert Database.reference_identity_key(twin) == TITLE_KEY

    assert asyncio.run(database.lookup_reference_identity(twin)) is None
    assert asyncio.run(database.lookup_verified_reference(twin)) is None
    assert asyncio.run(database.find_verified_by_fuzzy(twin)) is None
    own_key = asyncio.run(database.upsert_verified_reference(twin))
    assert asyncio.run(database.upsert_verified_reference(twin)) == own_key  # and it stays on its own row

    assert own_key not in (KEY, TITLE_KEY)
    rows = {row['identity_key']: row for row in _rows(db_path)}
    assert rows[KEY] == merged
    assert (json.loads(rows[own_key]['authors']), rows[own_key]['times_seen']) == (twin['authors'], 2)
    assert (rows[own_key]['status'], rows[own_key]['doi']) == (twin['status'], None)
    assert asyncio.run(database.lookup_reference_identity(twin))['identity_key'] == own_key
    assert asyncio.run(database.find_verified_by_fuzzy(twin)) is None
    strong_ref = {**_SAME_WORK_WITHOUT_DOI, 'doi': DOI}
    by_doi = asyncio.run(database.lookup_verified_reference(strong_ref))
    assert json.loads(by_doi['authors']) == list(AUTHORS)
    assert asyncio.run(database.find_verified_by_fuzzy(strong_ref))['identity_key'] == KEY

    report = _dedupe().rollback(db_path, apply=True)  # the twin did not block the way back

    assert (report['restored_rows'], report['conflicts']) == (2, 0)
    assert {row['identity_key'] for row in _rows(db_path)} == {KEY, TITLE_KEY, own_key}


def test_weak_local_identity_does_not_depend_on_the_merged_rows_author_format(db_path):
    _merge_weak_row_onto_doi(db_path)
    database = Database(db_path)
    weak = _SAME_SURNAME_TWIN
    refreshed_target = {**_SAME_WORK_WITHOUT_DOI, 'authors': ['Example, Ada', 'Sample, Bo'], 'doi': DOI}
    assert asyncio.run(database.upsert_verified_reference(refreshed_target)) == KEY
    [target] = _rows(db_path)

    own_key = asyncio.run(database.upsert_verified_reference(weak))
    assert own_key not in (KEY, TITLE_KEY)
    weak_same_work = _SAME_WORK_WITHOUT_DOI
    same_work_key = asyncio.run(database.upsert_verified_reference(weak_same_work))
    assert same_work_key not in (KEY, TITLE_KEY, own_key)
    formatted = {**weak, 'authors': ['Example, Ayla', 'Sample, Bo']}
    assert asyncio.run(database.upsert_verified_reference(formatted)) == own_key
    assert asyncio.run(database.lookup_reference_identity(formatted))['times_seen'] == 2
    assert {row['identity_key']: row for row in _rows(db_path)}[KEY] == target


def test_hash_alias_never_reaches_a_doi_target_without_an_identifier(db_path):
    database = Database(db_path)
    weak = {'id': 'synthetic-import', 'authors': list(AUTHORS), 'status': 'error'}
    weak_key = Database.reference_identity_key(weak)
    assert weak_key.startswith('hash:')
    _merge_weak_row_onto_doi(db_path, weak_key)
    [target] = _rows(db_path)

    assert asyncio.run(database.lookup_reference_identity(weak)) is None
    own_key = asyncio.run(database.upsert_verified_reference(weak))
    assert own_key not in (weak_key, KEY)
    assert asyncio.run(database.lookup_reference_identity(weak))['identity_key'] == own_key
    assert {row['identity_key']: row for row in _rows(db_path)}[KEY] == target
    assert _dedupe().rollback(db_path, apply=True)['restored_rows'] == 2


def test_title_alias_is_not_resolved_when_the_merged_row_is_gone(db_path):
    _merge_weak_row_onto_doi(db_path)
    database = Database(db_path)
    assert asyncio.run(database.delete_verified_reference(KEY)) is True

    assert asyncio.run(database.lookup_reference_identity(_SAME_WORK_WITHOUT_DOI)) is None
    assert asyncio.run(database.upsert_verified_reference(_SAME_WORK_WITHOUT_DOI)) != KEY


def test_a_real_row_under_an_old_key_takes_precedence_over_the_alias(db_path):
    _pair(db_path)
    _dedupe().run(db_path, apply=True)
    _row(db_path, OLD_KEY, title='Reused synthetic key')
    database = Database(db_path)

    assert asyncio.run(database.lookup_reference_identity(_OLD_REFERENCE))['identity_key'] == OLD_KEY
    comparison = asyncio.run(database.citation_comparison(_OLD_REFERENCE, {'cached_identity': OLD_KEY}))
    assert comparison['previous_citation']['title'] == 'Reused synthetic key'
    assert asyncio.run(database.upsert_verified_reference(_OLD_REFERENCE)) == OLD_KEY
    assert {row['identity_key']: row['times_seen'] for row in _rows(db_path)} == {KEY: 5, OLD_KEY: 2}

    assert asyncio.run(database.delete_verified_reference(OLD_KEY)) is True
    assert [row['identity_key'] for row in _rows(db_path)] == [KEY]


@pytest.mark.parametrize('clear', ['clear_verified_references', 'clear_reference_caches'])
def test_emptying_the_library_drops_the_aliases_too(db_path, clear):
    _pair(db_path)
    _dedupe().run(db_path, apply=True)
    database = Database(db_path)

    asyncio.run(getattr(database, clear)())

    assert _rows(db_path) == [] and _rows(db_path, ALIASES) == []
    # A reference seen afterwards is stored under its own key again.
    assert asyncio.run(database.upsert_verified_reference(_OLD_REFERENCE)) == OLD_KEY


def test_starting_the_app_does_not_merge(db_path):
    _pair(db_path)
    before = _rows(db_path)

    asyncio.run(Database(db_path).init_db())

    assert _rows(db_path) == before
    assert _rows(db_path, ALIASES) == []


# --- command line --------------------------------------------------------

def _cli(capsys, *argv):
    from backend import cli

    args = cli.parse_args(['library-dedupe', *argv])
    code = args._handler(args)
    return code, capsys.readouterr()


def test_command_previews_by_default_and_writes_only_with_apply(db_path, capsys):
    _pair(db_path)

    code, output = _cli(capsys, '--db', db_path)
    assert code == 0 and json.loads(output.out)['mode'] == 'dry-run'
    assert 'synthetic' not in output.out.lower()
    assert len(_rows(db_path)) == 2

    code, output = _cli(capsys, '--db', db_path, '--apply')
    assert code == 0 and json.loads(output.out)['merged_groups'] == 1
    assert len(_rows(db_path)) == 1

    code, output = _cli(capsys, '--db', db_path, '--rollback', '--apply')
    assert code == 0 and json.loads(output.out)['restored_rows'] == 2
    assert len(_rows(db_path)) == 2


def test_command_reports_a_rollback_conflict_without_writing(db_path, capsys):
    _pair(db_path)
    _cli(capsys, '--db', db_path, '--apply')
    with sqlite3.connect(db_path) as con:
        con.execute("UPDATE verified_reference_identity SET status = 'error'")

    code, output = _cli(capsys, '--db', db_path, '--rollback', '--apply')

    assert code == 1 and json.loads(output.out)['conflicts'] == 1
    assert len(_rows(db_path)) == 1


def test_command_refuses_a_missing_database(tmp_path, capsys):
    missing = str(tmp_path / 'absent.db')

    code, _ = _cli(capsys, '--db', missing, '--apply')

    assert code == 2 and not os.path.exists(missing)


_RAW = ('synthetic', 'widgets', 'example', 'sample', '10.5555', 'doi:', 'title:')


def _assert_no_raw_data(output):
    text = (output.out + output.err).lower()
    assert not [word for word in _RAW if word in text]
    assert 'traceback' not in text


def test_command_output_never_contains_row_data(db_path, capsys):
    _row(db_path, KEY)
    _row(db_path, OLD_KEY, authors=('Cy Other',))  # skipped group
    _row(db_path, 'arxiv:2001.00001', arxiv_id='2001.00001')  # key conflict, see above
    _row(db_path, TITLE_KEY, doi=None, arxiv_id='2001.00001')
    _row(db_path, TITLE_KEY + ':undesignated', doi=None, arxiv_id='2001.00001')
    _second_pair(db_path)

    for argv in ([], ['--apply'], ['--rollback']):
        code, output = _cli(capsys, '--db', db_path, *argv)
        assert code == 0
        _assert_no_raw_data(output)
    with sqlite3.connect(db_path) as con:
        con.execute("UPDATE verified_reference_identity SET status = 'error'")
    code, output = _cli(capsys, '--db', db_path, '--rollback', '--apply')
    assert code == 1
    _assert_no_raw_data(output)


@pytest.mark.parametrize('argv', [[], ['--apply'], ['--rollback'], ['--rollback', '--apply']])
def test_command_refuses_a_file_that_is_no_database(tmp_path, capsys, argv):
    path = tmp_path / 'notes.db'
    path.write_text('Synthetic widgets, not a database. ' * 40)
    content = path.read_bytes()

    code, output = _cli(capsys, '--db', str(path), *argv)

    assert code == 2 and output.out == ''
    _assert_no_raw_data(output)
    assert path.read_bytes() == content


@pytest.mark.parametrize('apply', [[], ['--apply']])
@pytest.mark.parametrize('migration_id', ['', 'no-such-migration'])
def test_command_refuses_an_unknown_rollback_id(db_path, capsys, apply, migration_id):
    _pair(db_path)
    _cli(capsys, '--db', db_path, '--apply')
    merged = _rows(db_path)

    code, output = _cli(capsys, '--db', db_path, '--rollback', migration_id, *apply)

    assert code == 1 and output.out == '' and output.err
    assert _rows(db_path) == merged and len(_rows(db_path, ALIASES)) == 1


@pytest.mark.parametrize('argv', [['--apply'], ['--rollback', '--apply']])
def test_command_gives_up_on_a_locked_database_without_changes(db_path, capsys, monkeypatch, argv):
    _pair(db_path)
    _second_pair(db_path)
    _cli(capsys, '--db', db_path, '--apply')
    _row(db_path, 'doi:10.5555/synthetic.3', doi='10.5555/synthetic.3', title='Third synthetic study')
    _row(db_path, 'doi:doi:10.5555/synthetic.3', doi='10.5555/synthetic.3', title='Third synthetic study')
    snapshot = [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)]
    monkeypatch.setattr(_dedupe(), 'BUSY_TIMEOUT_MS', 50)
    writer = sqlite3.connect(db_path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    try:
        code, output = _cli(capsys, '--db', db_path, *argv)
    finally:
        writer.execute("ROLLBACK")
        writer.close()

    assert code == 2 and output.out == ''
    _assert_no_raw_data(output)
    assert [_rows(db_path, table) for table in ('verified_reference_identity', ALIASES, JOURNAL)] == snapshot
