"""One failed request never costs the user an archive or a complete Semantic Scholar database.

Only the HTTP session is faked, so every lookup, retry and decision in between is the real one.
"""
import gzip
import io
import json
import shlex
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

    def __init__(self, latest, fault=None, no_diffs=None):
        self.latest = latest
        self.no_diffs = no_diffs  # how the API says so: an empty list or a 404
        self.where, self.what, self.left = fault or (None, None, 0)
        self.requested, self.not_modified = [], 0

    def get(self, url, headers=None, **kwargs):
        point, status, content = self._answer(url, (headers or {}).get('If-Modified-Since'))
        self.requested.append(point)
        self.not_modified += status == 304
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
        if end == MUCH_LATER or self.no_diffs == 404:
            return 'diffs', 404, b''
        if self.no_diffs == 'empty':
            return 'diffs', 200, b'{"diffs": []}'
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


# --- Every kind of failure at every request, in every state the database can be in ---

FAULTS = [(what, times) for what in ('connection', 503, 500) for times in (1,)] + [(429, 1), (429, 5)]
POINTS = ['latest', 'listing', 'diffs', 'archive', 'update_files', 'delete_files']


def _own_archives(tmp_path, run):
    return R1, _put(tmp_path, _shards(FIRST))


def _unfinished_download(tmp_path, run):
    assert run(Server(R1), _killed_at(4))[::2] == ('killed', None)
    return R1, _put(tmp_path, {'c.gz': b'not an archive, but the only copy of it'})


def _complete(tmp_path, run, latest=R2):
    assert run(Server(R1))[0::2] == (True, R1)
    _forget_import_records(tmp_path)
    return latest, {}


def _complete_with_own_archives(tmp_path, run):
    latest, _ = _complete(tmp_path, run)
    for path in tmp_path.glob('*.gz*'):
        path.unlink()
    return latest, _put(tmp_path, _shards(FIRST))


def _complete_without_diffs(tmp_path, run):
    """Too old for diffs: only this one is meant to be replaced by a full download."""
    latest, _ = _complete(tmp_path, run, MUCH_LATER)
    for path in tmp_path.glob('*.gz*'):
        path.unlink()
    return latest, _put(tmp_path, _shards(FIRST))


@pytest.mark.parametrize('fault', FAULTS, ids=lambda fault: f'{fault[0]} x{fault[1]}')
@pytest.mark.parametrize('point', POINTS)
@pytest.mark.parametrize('state', [_own_archives, _unfinished_download, _complete, _complete_with_own_archives,
                                   _complete_without_diffs])
def test_failed_request_is_made_up_for_by_the_next_run(tmp_path, run, keep, state, point, fault):
    latest, own_files = state(tmp_path, run)
    updated_by_diffs = state in (_complete, _complete_with_own_archives)

    server = Server(latest, (point, *fault))
    success, requested, release, complete = run(server)

    assert _untouched(tmp_path, own_files)
    assert success is (release == latest), 'a success if and only if the latest release is recorded'
    assert complete or not release or not success
    assert not updated_by_diffs or not {'listing', 'archive'} & set(requested), 'no full download'
    if fault != (429, 1) and server.left < fault[1]:
        assert success is False

    success, requested, release, complete = run(Server(latest))

    assert (success, release, complete) == (True, latest, True)
    assert _untouched(tmp_path, own_files)
    assert not updated_by_diffs or not {'listing', 'archive'} & set(requested), 'no full download'
    assert run(Server(latest)) == (True, ['latest'], latest, True)


@pytest.mark.parametrize('fault', FAULTS, ids=lambda fault: f'{fault[0]} x{fault[1]}')
@pytest.mark.parametrize('action', [_refresh_forced, _process_local], ids=['refresh forced', 'process local files'])
def test_failed_release_lookup_leaves_own_archives_for_the_next_run(tmp_path, run, keep, action, fault):
    own_files = _put(tmp_path, _shards(FIRST))

    _, requested, *_ = run(Server(R1, ('latest', *fault)), action)

    assert set(requested) == {'latest'}
    assert _untouched(tmp_path, own_files)
    assert run(Server(R1), action) == (True, ['latest'], R1, True)
    assert _untouched(tmp_path, own_files)


# --- Behind the current release, and the API offers no diffs although the gap is small ---

@pytest.mark.parametrize('no_diffs', ['empty', 404])
@pytest.mark.parametrize('beside', ['kept downloads', 'own archives', 'unrelated archive'])
def test_run_that_leaves_the_database_behind_is_a_failure(tmp_path, run, monkeypatch, caplog, beside, no_diffs):
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '1' if beside == 'kept downloads' else '')
    if beside == 'own archives':
        _put(tmp_path, _shards(FIRST))
    assert run(Server(R1))[0] is True
    if beside == 'unrelated archive':
        _put(tmp_path, {'other.gz': gzip.compress(b'not a paper\n')})
    archives = {path.name: path.read_bytes() for path in tmp_path.glob('*.gz')}

    for _ in range(3):
        caplog.clear()
        result = run(Server(R2, no_diffs=no_diffs))
        assert result == (False, ['latest', 'diffs'], R1, True), 'nor is a complete database downloaded again'
        errors = ' '.join(r.getMessage() for r in caplog.records if r.levelname == 'ERROR')
        assert R1 in errors and R2 in errors and '--download-dataset' in errors

    assert run(Server(R2)) == (True, ['latest', 'diffs', 'update_files', 'delete_files'], R2, True)
    assert _untouched(tmp_path, archives)


@pytest.mark.parametrize('no_diffs', ['empty', 404])
def test_database_without_archives_is_still_downloaded_when_there_are_no_diffs(tmp_path, run, no_diffs):
    run(Server(R1))

    assert run(Server(R2, no_diffs=no_diffs))[:3] == (
        True, ['latest', 'diffs', 'listing', 'archive', 'archive', 'archive'], R2)


# --- The program only overwrites and deletes what it downloaded itself ---

@pytest.mark.parametrize('content', [_archive({1: 'Outdated'}), b'not an archive'], ids=['other papers', 'unreadable'])
def test_download_goes_around_a_file_of_the_user(tmp_path, run, keep, content):
    own_files = _put(tmp_path, {'a.gz': content, 'downloaded-a.gz': content})

    assert run(Server(R1), SemanticScholarDownloader.download_dataset_files)[::3] == (True, True)
    assert _untouched(tmp_path, own_files)


def test_file_that_appears_during_its_download_is_left_alone(tmp_path, run):
    server = Server(R1)
    get = server.get

    def get_while_the_user_copies(url, **kwargs):
        if url.endswith('/b.gz'):
            _put(tmp_path, {'b.gz': b'just copied'})
        return get(url, **kwargs)

    server.get = get_while_the_user_copies

    assert run(server)[::3] == (True, True)
    assert _untouched(tmp_path, {'b.gz': b'just copied'})


@pytest.mark.parametrize('killed_in', ['remove', 'replace', 'after replace'])
def test_kill_while_a_new_version_takes_the_place_of_a_download(tmp_path, run, monkeypatch, killed_in):
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '1')
    run(Server(R1))
    _forget_import_records(tmp_path)
    replace, remove = module.os.replace, module.os.remove

    def killed(*args):
        if killed_in == 'after replace':
            replace(*args)
        raise Killed

    with monkeypatch.context() as patch:
        if killed_in == 'remove':
            patch.setattr(module.os, 'remove', lambda path: killed() if path.endswith('.gz') else remove(path))
        else:
            patch.setattr(module.os, 'replace', killed)
        assert run(Server(MUCH_LATER))[::2] == ('killed', R1)

    assert run(Server(MUCH_LATER))[::2] == (True, MUCH_LATER)
    assert run(Server(MUCH_LATER))[3], 'the old version did not pass for the new one'
    assert sorted(path.name for path in tmp_path.glob('*.gz')) == sorted(_shards({}))


OWN_PAPERS = {number: f'Not from any release {number}' for number in range(1, 10)}


def _killed_while_a_gz_is_put_in_place(tmp_path, run, monkeypatch):
    def killed(*args):
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(module.os, 'replace', killed)
        assert run(Server(R1))[0] == 'killed'
    assert [path.name for path in tmp_path.glob('*.gz*') if path.suffix != '.part'] == ['a.gz.meta']


@pytest.mark.parametrize('content', [_archive(OWN_PAPERS), b'not an archive'], ids=['other papers', 'unreadable'])
def test_file_put_next_to_an_orphaned_meta_belongs_to_the_user(tmp_path, run, keep, monkeypatch, content):
    _killed_while_a_gz_is_put_in_place(tmp_path, run, monkeypatch)
    own_files = _put(tmp_path, {'a.gz': content})

    assert run(Server(R1))[::2] == (True, R1)
    assert run(Server(R1))[3], 'papers of the user do not pass for papers of the release'
    assert _untouched(tmp_path, own_files)


def _delete_database(tmp_path):
    for path in tmp_path.glob('s2.db*'):
        path.unlink()


def _as_7c1305c7_left_it(tmp_path):
    """Its .meta held the date alone and was written right after the archive."""
    for meta in tmp_path.glob('*.gz.meta'):
        meta.write_text(meta.read_text().split(';')[0])
        written = meta.with_suffix('').stat().st_mtime
        module.os.utime(meta, (written + 1, written + 1))


@pytest.mark.parametrize('older_version', [False, True])
@pytest.mark.parametrize('same_size', [False, True])
@pytest.mark.parametrize('latest', [R1, MUCH_LATER])
def test_kept_archive_replaced_by_the_user_is_neither_imported_nor_deleted(
        tmp_path, run, monkeypatch, older_version, same_size, latest):
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '1')
    run(Server(R1))
    if older_version:
        _as_7c1305c7_left_it(tmp_path)
    if latest == R1:
        _delete_database(tmp_path)
    else:
        _forget_import_records(tmp_path)
    archive = tmp_path / 'a.gz'
    own_files = _put(tmp_path, {'a.gz': b'x' * archive.stat().st_size if same_size else _archive(OWN_PAPERS)})
    replaced = archive.stat().st_mtime + 3600
    module.os.utime(archive, (replaced, replaced))
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '')

    assert run(Server(latest))[::3] == (True, True)
    assert _untouched(tmp_path, own_files)


# .meta files of 7c1305c7 cannot prove whose archive it is: it is used, but never deleted.

def test_complete_database_with_archives_of_7c1305c7_is_updated_by_diffs(tmp_path, run, monkeypatch):
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '1')
    run(Server(R1))
    _forget_import_records(tmp_path)
    _as_7c1305c7_left_it(tmp_path)
    kept = {path.name: path.read_bytes() for path in tmp_path.glob('*.gz')}
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '')

    assert run(Server(R1)) == (True, ['latest'], R1, True)
    assert run(Server(R2)) == (True, ['latest', 'diffs', 'update_files', 'delete_files'], R2, True)
    assert len(kept) == 3 and _untouched(tmp_path, kept)


@pytest.mark.parametrize('killed_at', [3, 1], ids=['first archive', 'second archive'])
def test_unfinished_download_of_7c1305c7_is_completed(tmp_path, run, keep, killed_at):
    run(Server(R1), _killed_at(killed_at))
    _forget_import_records(tmp_path)
    _as_7c1305c7_left_it(tmp_path)
    left = {path.name: path.read_bytes() for path in tmp_path.glob('*.gz')}
    server = Server(R1)

    assert run(server) == (True, ['latest', 'listing'] + ['archive'] * 3, R1, True)
    assert server.not_modified == len(left), 'what is already there is not downloaded again'
    assert _untouched(tmp_path, left)
    assert run(Server(R1)) == (True, ['latest'], R1, True)


def test_unreadable_archive_of_7c1305c7_is_downloaded_again(tmp_path, run, keep):
    run(Server(R1), _killed_at(3))
    _forget_import_records(tmp_path)
    left = _put(tmp_path, {'a.gz': b'<html>Bad gateway</html>'})
    _as_7c1305c7_left_it(tmp_path)

    assert run(Server(R1, ('listing', 'connection', 1)))[0] is False
    assert run(Server(R1))[::2] == (False, None)
    assert run(Server(R1))[::3] == (True, True)
    assert _untouched(tmp_path, left)


@pytest.mark.parametrize('operation', [sqlite3.SQLITE_INSERT, sqlite3.SQLITE_DELETE], ids=['update', 'delete'])
def test_diff_the_database_refuses_is_applied_by_the_next_run(tmp_path, run, keep, operation):
    latest, _ = _complete(tmp_path, run)

    def refresh_refused(downloader):
        downloader.conn.set_authorizer(lambda action, table, *_: (
            sqlite3.SQLITE_DENY if (action, table) == (operation, 'papers') else sqlite3.SQLITE_OK))
        try:
            return downloader.refresh_database()
        finally:
            downloader.conn.set_authorizer(None)

    success, requested, release, _ = run(Server(latest), refresh_refused)

    assert (success, release) == (False, R1), 'a refused record is not a malformed line'
    assert not {'listing', 'archive'} & set(requested), 'no full download'
    assert run(Server(latest)) == (True, ['latest', 'diffs', 'update_files', 'delete_files'], latest, True)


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


# --- The command line ---

FORCED = ('--process-local-files', '--force-reprocess')


def _offline():
    return Server(R1, ('latest', 'connection', 99))


def test_offline_import_of_own_archives_is_a_success_without_a_release(tmp_path, run, keep, monkeypatch, caplog):
    own_files = _put(tmp_path, _shards(FIRST))

    assert _command(tmp_path, monkeypatch, _offline(), *FORCED) == 0
    assert 'release' in ' '.join(r.getMessage() for r in caplog.records if r.levelname == 'WARNING')
    assert run(Server(R1))[2] is None
    assert _untouched(tmp_path, own_files)


@pytest.mark.parametrize('option, latest', [('--force-reprocess', R1), ('--download-dataset', R3)])
def test_commands_suggested_after_an_offline_import_complete_this_database(
        tmp_path, run, monkeypatch, caplog, option, latest):
    data = tmp_path / 'my data'  # the command has to survive a space in the path
    data.mkdir()
    _put(data, _shards(FIRST))
    downloads = {'output_dir': str(data), 'db_path': str(data / 's2.db')}
    assert _command(data, monkeypatch, _offline(), *FORCED) == 0
    command, = (line for record in caplog.records for line in record.getMessage().splitlines()
                if line.startswith('  ') and option in line)
    python, *arguments = shlex.split(command)
    assert (python, arguments[:2]) == (sys.executable, ['-m', module.__name__])

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'argv', arguments[1:])
    server = Server(latest)
    monkeypatch.setattr(requests.Session, 'get', lambda self, url, **kwargs: server.get(url, **kwargs))
    assert not module.main()

    assert [path.name for path in tmp_path.iterdir()] == ['my data'], 'no second database elsewhere'
    downloader = SemanticScholarDownloader(**downloads)
    assert downloader.get_last_release_id() == latest
    downloader.close()


@pytest.mark.parametrize('archives_left', [True, False])
@pytest.mark.parametrize('latest', [R1, R2, R3])
def test_release_of_an_offline_import_is_not_guessed_later(
        tmp_path, run, keep, monkeypatch, caplog, latest, archives_left):
    own_files = _put(tmp_path, _shards(FIRST))
    assert _command(tmp_path, monkeypatch, _offline(), *FORCED) == 0
    if not archives_left:
        for name in own_files:
            (tmp_path / name).unlink()
        own_files = {}

    for _ in range(2):
        caplog.clear()
        assert run(Server(latest)) == (False, ['latest'], None, False), 'a failure, and nothing is downloaded'
        errors = ' '.join(r.getMessage() for r in caplog.records if r.levelname == 'ERROR')
        assert '--process-local-files --force-reprocess' in errors and '--download-dataset' in errors
        assert _command(tmp_path, monkeypatch, Server(latest), *FORCED[:1]) == 0
    assert run(Server(latest))[2] is None
    assert _untouched(tmp_path, own_files)


def test_offline_import_is_completed_as_the_message_says(tmp_path, run, keep, monkeypatch):
    own_files = _put(tmp_path, _shards(FIRST))
    _command(tmp_path, monkeypatch, _offline(), *FORCED)

    assert _command(tmp_path, monkeypatch, Server(R1), *FORCED) == 0
    assert run(Server(R3))[::2] == (True, R3)
    assert run(Server(R3))[3]

    _delete_database(tmp_path)
    _command(tmp_path, monkeypatch, _offline(), *FORCED)

    assert _command(tmp_path, monkeypatch, Server(R1, ('archive', 'connection', 1)), '--download-dataset') == 1
    assert run(Server(R1))[::3] == (True, True), 'a download once begun is completed'
    assert _untouched(tmp_path, own_files)


def test_archive_added_online_does_not_date_an_offline_import(tmp_path, run, keep, monkeypatch):
    _put(tmp_path, {**_shards(FIRST), 'b.gz': b'unreadable'})
    assert _command(tmp_path, monkeypatch, _offline(), *FORCED) == 1
    _put(tmp_path, {'b.gz': _shards(FIRST)['b.gz']})

    assert run(Server(R3)) == (False, ['latest'], None, False)


@pytest.mark.parametrize('action', [SemanticScholarDownloader.refresh_database, _refresh_forced],
                         ids=['refresh', 'refresh forced'])
@pytest.mark.parametrize('killed_at', [1, 2, 3])
def test_online_import_continued_after_a_new_release_misses_no_diff(tmp_path, run, keep, killed_at, action):
    """Up to 7c1305c7 the release of the last run was recorded, and the diffs before it were lost."""
    own_files = _put(tmp_path, _shards(FIRST))
    assert run(Server(R1), _killed_at(killed_at, action))[0] == 'killed'
    imported_before = bool(_imported(tmp_path))

    success, _, release, _ = run(Server(R3))

    if imported_before:
        assert (success, release) == (False, R1)
        assert run(Server(R3))[::3] == (True, True)
    else:  # all of it was imported while R3 was current
        assert (success, release) == (True, R3)
    assert _untouched(tmp_path, own_files)


def _imported(tmp_path):
    conn = sqlite3.connect(tmp_path / 's2.db')
    names = [key for key, in conn.execute("SELECT key FROM metadata WHERE key LIKE 'file!_records!_%' ESCAPE '!'")]
    conn.close()
    return names


@pytest.mark.parametrize('files, options', [
    ({**_shards(FIRST), 'b.gz': b'unreadable'}, FORCED),
    (_shards(FIRST), FORCED[:1]),
    ({}, FORCED),
    ({'other.gz': gzip.compress(b'not a paper\n')}, FORCED),
], ids=['unreadable archive', 'not forced', 'no archive', 'no paper'])
def test_offline_import_that_misses_papers_is_a_failure(tmp_path, keep, monkeypatch, files, options):
    _put(tmp_path, files)

    assert _command(tmp_path, monkeypatch, _offline(), *options) == 1
    assert _untouched(tmp_path, files)


@pytest.mark.parametrize('options', [FORCED, FORCED[:1]], ids=['forced', 'not forced'])
@pytest.mark.parametrize('older_version', [False, True])
@pytest.mark.parametrize('finished', [False, True])
def test_kept_downloads_alone_do_not_complete_a_new_database(
        tmp_path, run, monkeypatch, finished, older_version, options):
    """Nothing tells whether they are all there, so only the file list of the release can."""
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '1')
    run(Server(R1, None if finished else ('archive', 'connection', 1)))
    if older_version:
        _as_7c1305c7_left_it(tmp_path)
    _delete_database(tmp_path)
    kept = {path.name: path.read_bytes() for path in tmp_path.glob('*.gz')}
    assert len(kept) == (3 if finished else 2)

    assert _command(tmp_path, monkeypatch, Server(R1), *options) == 1

    server = Server(R1)
    assert run(server) == (True, ['latest', 'listing'] + ['archive'] * 3, R1, True)
    assert server.not_modified == len(kept), 'what is already there is not downloaded again'
    assert _untouched(tmp_path, kept)


@pytest.mark.parametrize('archives_left', [True, False])
def test_offline_import_of_an_unfinished_download_is_a_failure(tmp_path, run, keep, monkeypatch, archives_left):
    _unfinished_download(tmp_path, run)
    (tmp_path / 'c.gz').unlink()
    if not archives_left:
        for path in tmp_path.glob('*.gz*'):
            path.unlink()

    assert _command(tmp_path, monkeypatch, _offline(), *FORCED) == 1
