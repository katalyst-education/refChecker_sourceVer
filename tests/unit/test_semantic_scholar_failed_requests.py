"""One failed request never costs the user an archive or a complete Semantic Scholar database.

Only the HTTP session is faked, so every lookup, retry and decision in between is the real one.
"""
import gzip
import io
import json
import sqlite3
import sys

import pytest
import requests

from refchecker.database import download_semantic_scholar_db as module
from refchecker.database.download_semantic_scholar_db import SemanticScholarDownloader

API = 'https://api.semanticscholar.org/datasets/v1/'
FILES = 'https://files.example/'
R1, R2, R3, MUCH_LATER = '2026-12-01', '2026-12-08', '2026-12-15', '2027-03-01'


def _archive(papers):
    return gzip.compress(''.join(
        json.dumps({'corpusid': number, 'title': title, 'authors': [], 'year': 2024}) + '\n'
        for number, title in papers.items()
    ).encode())


def _shards(papers):
    """The same three file names in every release: a name says nothing about the content."""
    return {name: _archive({n: t for n, t in papers.items() if n % 3 == index})
            for index, name in enumerate(['a.gz', 'b.gz', 'c.gz'])}


FIRST = {number: f'Paper {number}' for number in range(1, 10)}
# The next release drops the first paper of a.gz and renames the first one of b.gz.
SECOND = {**{n: t for n, t in FIRST.items() if n != 3}, 1: 'Renamed 1', 100: 'Paper 100'}
THIRD = {**SECOND, 200: 'Paper 200'}
PAPERS = {R1: FIRST, R2: SECOND, R3: THIRD, MUCH_LATER: {**THIRD, 3: 'Paper 3 is back'}}
DIFFS = {
    (R1, R2): {'update_files': {1: 'Renamed 1', 100: 'Paper 100'}, 'delete_files': {3: ''}},
    (R2, R3): {'update_files': {200: 'Paper 200'}, 'delete_files': {5000: ''}},
}


class Killed(BaseException):
    """The process dies here; nothing after it runs."""


class Server:
    """The datasets API holding every release up to ``latest``; ``fault`` = (where, what, how often)."""

    def __init__(self, latest, fault=None):
        self.latest = latest
        self.where, self.what, self.left = fault or (None, None, 0)
        self.requested = []

    def get(self, url, headers=None, **kwargs):
        point, status, content = self._answer(url, (headers or {}).get('If-Modified-Since'))
        self.requested.append(point)
        if point == self.where and self.left:
            self.left -= 1
            if self.what == 'connection':
                raise requests.ConnectionError('connection lost')
            status, content = self.what, b'<html>error</html>'
        response = requests.Response()
        response.status_code, response.url, response.raw = status, url, io.BytesIO(content)
        response.headers['Last-Modified'] = url
        return response

    def _answer(self, url, modified_since):
        if url.startswith(FILES):
            kind, release, name = url[len(FILES):].split('/')
            if kind == 'papers':
                return ('archive', 304, b'') if modified_since == url else (
                    'archive', 200, _shards(PAPERS[release])[name])
            return kind, 200, _archive(DIFFS[tuple(release.split('_'))][kind])
        path = url[len(API):].split('/')
        if path == ['release', 'latest']:
            return 'latest', 200, json.dumps({'release_id': self.latest}).encode()
        if path[0] == 'release':
            return 'listing', 200, json.dumps(
                {'files': [f'{FILES}papers/{path[1]}/{name}' for name in _shards({})]}).encode()
        start, end = path[1], path[3]
        if end == MUCH_LATER:
            return 'diffs', 404, b''
        return 'diffs', 200, json.dumps({'diffs': [
            {'from_release': old, 'to_release': new,
             **{kind: [f'{FILES}{kind}/{old}_{new}/diff.gz'] for kind in files}}
            for (old, new), files in DIFFS.items() if start <= old and new <= end]}).encode()


@pytest.fixture(params=['', '1'], ids=['discard archives', 'keep archives'])
def keep(request, monkeypatch):
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', request.param)


@pytest.fixture
def run(tmp_path, monkeypatch):
    """One run: (success, requests, recorded release, whether the papers are exactly the release's)."""
    monkeypatch.setattr(module.time, 'sleep', lambda seconds: None)

    def _run(server, action=SemanticScholarDownloader.refresh_database):
        downloader = SemanticScholarDownloader(output_dir=str(tmp_path), db_path=str(tmp_path / 's2.db'))
        with monkeypatch.context() as patch:
            patch.setattr(downloader.session, 'get', server.get)
            try:
                success = action(downloader)
            except Killed:
                success = 'killed'
            except (requests.RequestException, module.SemanticScholarRateLimitError):
                success = False
        downloader.conn.rollback()
        papers = {int(row[0]): row[1] for row in downloader.conn.execute('SELECT paperId, title FROM papers')}
        release = downloader.get_last_release_id()
        downloader.close()
        return success, server.requested, release, papers == PAPERS.get(release)

    return _run


def _refresh_forced(downloader):
    return downloader.refresh_database(force_reprocess=True)


def _process_local(downloader):
    return downloader.process_local_files(incremental=True)


def _command(tmp_path, monkeypatch, server, *options):
    monkeypatch.setattr(sys, 'argv', [
        'download', '--output-dir', str(tmp_path), '--db-path', str(tmp_path / 's2.db'), *options])
    monkeypatch.setattr(requests.Session, 'get', lambda self, url, **kwargs: server.get(url, **kwargs))
    return module.main()


def _killed_at(number, action=SemanticScholarDownloader.refresh_database):
    def killed(downloader):
        insert = downloader._insert_paper

        def failing_insert(cursor, paper):
            if paper['corpusid'] == number:
                raise Killed
            insert(cursor, paper)

        downloader._insert_paper = failing_insert
        return action(downloader)

    return killed


def _forget_import_records(tmp_path):
    """Leave the database as an older version did: a release, but no usable record of its archives."""
    conn = sqlite3.connect(tmp_path / 's2.db')
    with conn:
        conn.execute("DELETE FROM metadata WHERE key LIKE 'ingested_archive_%' OR key LIKE 'file_%'")
    conn.close()


def _put(tmp_path, files):
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    return files


def _untouched(tmp_path, files):
    return all((tmp_path / name).exists() and (tmp_path / name).read_bytes() == content
               for name, content in files.items())


# --- An old archive never overwrites newer papers ---

@pytest.mark.parametrize('own', [False, True], ids=['kept downloads', 'own archives'])
@pytest.mark.parametrize('touched', [False, True])
def test_archives_kept_by_an_older_version_do_not_undo_the_diffs(tmp_path, run, monkeypatch, own, touched):
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '1')
    if own:
        _put(tmp_path, _shards(FIRST))
    run(Server(R1))
    if not touched:
        _forget_import_records(tmp_path)

    assert run(Server(R2)) == (True, ['latest', 'diffs', 'update_files', 'delete_files'], R2, True)
    if touched:  # as after moving the data to another disk
        for path in tmp_path.glob('*.gz'):
            module.os.utime(path, (4_000_000_000, 4_000_000_000))
    assert run(Server(R3)) == (True, ['latest', 'diffs', 'update_files', 'delete_files'], R3, True)


def test_interrupted_import_of_an_old_archive_is_not_resumed_over_a_newer_release(tmp_path, run):
    own_files = _put(tmp_path, _shards(FIRST))
    run(Server(R1))
    assert run(Server(R1), _killed_at(4, _refresh_forced))[0] == 'killed'
    assert run(Server(MUCH_LATER), SemanticScholarDownloader.download_dataset_files)[0] is True

    downloader = SemanticScholarDownloader(output_dir=str(tmp_path), db_path=str(tmp_path / 's2.db'))
    assert not any(downloader._needs_import(str(tmp_path / name)) for name in own_files)
    downloader.close()
