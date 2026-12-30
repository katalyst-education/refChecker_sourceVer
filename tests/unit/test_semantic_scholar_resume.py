"""An interrupted Semantic Scholar import is completed by the next run, and only then a success."""
import gzip
import io
import json
import os
import sqlite3
import sys

import pytest

from refchecker.database import download_semantic_scholar_db as module
from refchecker.database.download_semantic_scholar_db import SemanticScholarAuthError, SemanticScholarDownloader

R1, R2, R3 = '2026-12-01', '2026-12-08', '2026-12-15'
MODIFIED = 'Tue, 01 Dec 2026 00:00:00 GMT'


def _archive(first, last):
    return gzip.compress(''.join(
        json.dumps({'corpusid': number, 'title': f'Paper {number}', 'authors': [{'name': 'A B'}], 'year': 2024}) + '\n'
        for number in range(first, last + 1)
    ).encode(), 1)


# The importer commits every 10,000 records, so b.gz can be stored in part.
FILES = {'a.gz': _archive(1, 100), 'b.gz': _archive(101, 10_300), 'c.gz': _archive(10_301, 10_400)}
ALL = 10_400
IN_FIRST, BEFORE_COMMIT, AFTER_COMMIT = 50, 5_000, 10_250


def _release(number):
    return {name.replace('.', f'-{number}.'): body for name, body in FILES.items()}


class Killed(BaseException):
    """The process dies here; nothing after it runs."""


class Response:
    def __init__(self, status_code, body=b''):
        self.status_code = status_code
        self.headers = {'Last-Modified': MODIFIED}
        self.raw = io.BytesIO(body)

    def raise_for_status(self):
        assert self.status_code < 400

    def iter_content(self, chunk_size):
        yield self.raw.read()


@pytest.fixture(params=['', '1'], ids=['discard archives', 'keep archives'])
def keep(request, monkeypatch):
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', request.param)
    return bool(request.param)


@pytest.fixture
def run(tmp_path, monkeypatch):
    """One run against a server holding ``files``: (success, requests, recorded release, papers)."""

    def _run(files=FILES, release=R1, diffs=None, prepare=lambda downloader: None,
             action=SemanticScholarDownloader.refresh_database):
        requests = []

        def get(url, headers=None, **kwargs):
            if (headers or {}).get('If-Modified-Since') == MODIFIED:
                requests.append(f'{url} not modified')
                return Response(304)
            requests.append(url)
            if files.get(url) is None:
                raise ConnectionError('connection lost')
            return Response(200, files[url])

        downloader = SemanticScholarDownloader(output_dir=str(tmp_path), db_path=str(tmp_path / 's2.db'))
        with monkeypatch.context() as patch:
            patch.setattr(downloader.session, 'get', get)
            patch.setattr(downloader, 'get_latest_release_id', lambda: release)
            patch.setattr(downloader, 'check_incremental_updates', lambda *args: diffs)
            patch.setattr(downloader, 'list_files', lambda *args, **kwargs: [
                {'path': name, 'url': name, 'size': 10} for name in files])
            prepare(downloader)
            try:
                success = action(downloader)
            except Killed:
                success = 'killed'
        downloader.conn.rollback()
        papers = downloader.conn.execute('SELECT COUNT(*), COUNT(DISTINCT title) FROM papers').fetchone()
        assert papers[0] == papers[1], 'no paper is stored twice'
        recorded = downloader.get_last_release_id()
        downloader.close()
        assert success is not True or recorded, 'no success without a recorded release'
        return success, requests, recorded, papers[0]

    return _run


def _at_record(number, error=Killed):
    """Fail while paper ``number`` is being stored."""

    def prepare(downloader):
        insert = downloader._insert_paper

        def failing_insert(cursor, paper):
            if paper['corpusid'] == number:
                raise error
            insert(cursor, paper)

        downloader._insert_paper = failing_insert

    return prepare


def _forget_markers(tmp_path, like='ingested_archive_%'):
    conn = sqlite3.connect(tmp_path / 's2.db')
    with conn:
        conn.execute("DELETE FROM metadata WHERE key LIKE ? OR key LIKE 'file_%'", (like,))
    conn.close()


def _archives(tmp_path):
    return sorted(path.name for path in tmp_path.glob('*.gz'))


@pytest.mark.parametrize('killed_at, missing', [
    (IN_FIRST, ['a.gz not modified', 'b.gz', 'c.gz']),
    (BEFORE_COMMIT, ['b.gz not modified', 'c.gz']),
    (AFTER_COMMIT, ['b.gz not modified', 'c.gz']),
])
def test_killed_import_is_completed_by_the_next_run(tmp_path, run, keep, killed_at, missing):
    assert run(prepare=_at_record(killed_at))[::2] == ('killed', None)

    assert run() == (True, missing, R1, ALL)
    assert _archives(tmp_path) == (sorted(FILES) if keep else [])
    assert run() == (True, [], R1, ALL)


def test_resumed_import_stays_a_failure_until_every_file_arrived(run, keep):
    run(prepare=_at_record(BEFORE_COMMIT))

    for _ in range(2):
        assert run({**FILES, 'c.gz': None})[::2] == (False, None)

    assert run() == (True, ['c.gz'], R1, ALL)


@pytest.mark.parametrize('in_place', [False, True])
@pytest.mark.parametrize('archive_number', [1, 2])
def test_kill_while_an_archive_is_put_in_place_does_not_complete_the_release(
        run, keep, monkeypatch, archive_number, in_place):
    replace, count = os.replace, 0

    def killed_at_replace(*args):
        nonlocal count
        count += 1
        if in_place or count < archive_number:
            replace(*args)
        if count == archive_number:
            raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(module.os, 'replace', killed_at_replace)
        assert run()[::2] == ('killed', None)

    first, *others = ['a.gz', 'b.gz', 'c.gz'][archive_number - 1:]
    assert run() == (True, [f'{first} not modified' if in_place else first, *others], R1, ALL)


def test_first_archive_left_by_an_older_version_does_not_complete_the_release(tmp_path, run):
    run(prepare=_at_record(IN_FIRST))
    _forget_markers(tmp_path)  # older versions left no trace of the download but the archive itself

    assert run() == (True, ['a.gz not modified', 'b.gz', 'c.gz'], R1, ALL)


def test_missing_archive_is_fetched_although_its_date_is_known(tmp_path, run):
    run(prepare=_at_record(AFTER_COMMIT))
    (tmp_path / 'b.gz').unlink()

    assert run() == (True, ['b.gz', 'c.gz'], R1, ALL)


def test_damaged_leftover_archive_is_fetched_again(tmp_path, run, keep):
    run(prepare=_at_record(AFTER_COMMIT))
    (tmp_path / 'b.gz').write_bytes(FILES['b.gz'][:-12] + bytes(12))  # any other size is taken for a user's file

    assert run()[:3] == (False, ['b.gz not modified', 'c.gz'], None)
    assert run() == (True, ['b.gz'], R1, ALL)


@pytest.mark.parametrize('first_run', [
    {'prepare': _at_record(BEFORE_COMMIT)},
    {'prepare': _at_record(AFTER_COMMIT)},
    {'files': {**FILES, 'b.gz': None}},
], ids=['killed early', 'killed late', 'lost connection'])
def test_new_release_during_an_unfinished_download_is_fetched_completely(run, keep, first_run):
    run(**first_run)
    second = _release(2)

    assert run({**second, 'b-2.gz': None}, R2)[:3] == (False, list(second), None)
    assert run(second, R2) == (True, ['b-2.gz'], R2, ALL)
    assert run(second, R2) == (True, [], R2, ALL)

    # Archives left over from the first release must not hold up later diffs.
    diff = {'to_release': R3, 'update_files': ['diff.gz'], 'delete_files': []}
    assert run({'diff.gz': _archive(20_001, 20_001)}, R3, [diff]) == (True, ['diff.gz'], R3, ALL + 1)


def test_update_by_diff_after_a_complete_import(run, keep):
    assert run() == (True, list(FILES), R1, ALL)

    diff = {'to_release': R2, 'update_files': ['new.gz'], 'delete_files': ['gone.gz']}
    files = {'new.gz': _archive(20_001, 20_002), 'gone.gz': _archive(1, 1)}

    assert run(files, R2, [diff]) == (True, ['new.gz', 'gone.gz'], R2, ALL + 1)
    assert run(files, R2) == (True, [], R2, ALL + 1)


def test_complete_database_of_an_older_version_is_not_fetched_again(tmp_path, run, keep):
    run()
    _forget_markers(tmp_path)

    assert run() == (True, [], R1, ALL)
    diff = {'to_release': R2, 'update_files': ['new.gz'], 'delete_files': []}
    assert run({'new.gz': _archive(20_001, 20_001)}, R2, [diff]) == (True, ['new.gz'], R2, ALL + 1)


def test_interrupted_full_update_keeps_the_old_release_until_complete(run, keep):
    run()
    second, update = _release(2), [{'type': 'full_dataset_update', 'message': 'gap too large'}]

    assert run(second, R2, update, _at_record(BEFORE_COMMIT))[::2] == ('killed', R1)
    assert run(second, R2, update) == (True, ['b-2.gz not modified', 'c-2.gz'], R2, ALL)


def test_interrupted_full_update_is_resumed_when_no_update_is_offered(run, keep):
    run()
    second, update = _release(2), [{'type': 'full_dataset_update', 'message': 'gap too large'}]
    run(second, R2, update, _at_record(IN_FIRST))

    assert run(second, R2) == (True, ['a-2.gz not modified', 'b-2.gz', 'c-2.gz'], R2, ALL)


@pytest.mark.parametrize('error', [sqlite3.OperationalError('database is locked'), sqlite3.DatabaseError('malformed')])
@pytest.mark.parametrize('failing_record', [101, AFTER_COMMIT])
def test_database_error_keeps_the_archive_and_fails_the_run(tmp_path, run, keep, error, failing_record):
    success, requests, release, _ = run(prepare=_at_record(failing_record, error))

    assert (success, requests, release) == (False, ['a.gz', 'b.gz'], None)
    assert 'b.gz' in _archives(tmp_path)
    assert run() == (True, ['b.gz not modified', 'c.gz'], R1, ALL)


def test_record_the_database_cannot_hold_does_not_fail_the_archive(run):
    odd = json.dumps({'corpusid': 7, 'title': 'Odd', 'authors': [], 'year': {'not': 'a year'}}) + '\n'

    assert run({'a.gz': gzip.compress(odd.encode()) + _archive(1, 5)}) == (True, ['a.gz'], R1, 5)


# --- Users who import local archives only ---

LOCAL_IMPORTS = [SemanticScholarDownloader.refresh_database,
                 lambda downloader: downloader.process_local_files(incremental=True)]


@pytest.mark.parametrize('action', LOCAL_IMPORTS, ids=['refresh', 'process local files'])
@pytest.mark.parametrize('killed_at', [None, IN_FIRST, BEFORE_COMMIT, AFTER_COMMIT])
def test_local_archives_complete_the_release_without_a_download(tmp_path, run, action, killed_at):
    for name, body in FILES.items():
        (tmp_path / name).write_bytes(body)
    if killed_at:
        assert run({}, prepare=_at_record(killed_at), action=action)[:3] == ('killed', [], None)

    assert run({}, action=action) == (True, [], R1, ALL)
    assert _archives(tmp_path) == sorted(FILES), 'files this run did not download are left alone'
    assert run({}, action=action) == (True, [], R1, ALL)


@pytest.mark.parametrize('action', LOCAL_IMPORTS, ids=['refresh', 'process local files'])
def test_local_import_killed_before_the_release_is_recorded(tmp_path, run, action):
    (tmp_path / 'a.gz').write_bytes(FILES['a.gz'])

    def killed(*args):
        raise Killed

    run({}, action=action, prepare=lambda downloader: setattr(downloader, 'set_last_release_id', killed))

    assert run({}, action=action) == (True, [], R1, 100)


@pytest.mark.parametrize('action', LOCAL_IMPORTS, ids=['refresh', 'process local files'])
def test_local_archives_complete_the_release_after_a_download_that_brought_nothing(tmp_path, run, action):
    assert run(dict.fromkeys(FILES))[:3] == (False, list(FILES), None)
    for name, body in FILES.items():
        (tmp_path / name).write_bytes(body)

    assert run(action=action) == (True, [], R1, ALL)


def test_kept_archives_rebuild_a_deleted_database(tmp_path, run, monkeypatch):
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '1')
    run()
    for path in tmp_path.glob('s2.db*'):
        path.unlink()

    assert run() == (True, [f'{name} not modified' for name in FILES], R1, ALL)


def test_local_import_does_not_complete_an_unfinished_download(tmp_path, run, monkeypatch):
    run(prepare=_at_record(BEFORE_COMMIT))

    _, requests, release, papers = run(action=lambda downloader: str(downloader.process_local_files(incremental=True)))
    assert (requests, release, papers) == ([], None, 10_300)

    monkeypatch.setattr(sys, 'argv', [
        'download', '--output-dir', str(tmp_path), '--db-path', str(tmp_path / 's2.db'), '--process-local-files'])
    monkeypatch.setattr(SemanticScholarDownloader, 'get_latest_release_id', lambda self: R1)
    assert module.main() == 1, 'the command reports that papers are still missing'


def test_unrelated_archive_does_not_complete_the_release(tmp_path, run):
    (tmp_path / 'other.gz').write_bytes(gzip.compress(b'not a paper\n'))

    assert run() == (True, list(FILES), R1, ALL)


def test_rejected_api_key_is_still_reported_for_an_unfinished_download(run):
    run(prepare=_at_record(BEFORE_COMMIT))

    def rejected():
        raise SemanticScholarAuthError('401')

    with pytest.raises(SemanticScholarAuthError):
        run(prepare=lambda downloader: setattr(downloader, 'get_latest_release_id', rejected))
