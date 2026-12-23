"""An unreadable or missing dataset archive is a failure to retry, not a success."""
import gzip
import json

import pytest

from refchecker.database.download_semantic_scholar_db import SemanticScholarDownloader

RELEASE = '2026-12-01'


def _archive(*numbers):
    return gzip.compress(''.join(
        json.dumps({'corpusid': number, 'title': f'Paper {number}', 'authors': [{'name': 'A B'}], 'year': 2024}) + '\n'
        for number in numbers
    ).encode())


SECOND = _archive(*range(2, 3002))
ALL_PAPERS = sorted(str(number) for number in range(1, 3002))
UNREADABLE = {
    'truncated': SECOND[:-12],  # most records can still be read
    'not gzip': b'<html>Bad gateway</html>',
}


class FakeResponse:
    def __init__(self, status_code, body=b''):
        self.status_code = status_code
        self.headers = {'Last-Modified': 'Tue, 01 Dec 2026 00:00:00 GMT'}
        self._body = body

    def raise_for_status(self):
        assert self.status_code < 400

    def iter_content(self, chunk_size):
        yield self._body


def _refresh(tmp_path, monkeypatch, bodies):
    """One refresh run against a server holding ``bodies``; returns (success, requested files)."""
    downloader = SemanticScholarDownloader(
        output_dir=str(tmp_path), db_path=str(tmp_path / 'semantic_scholar.db'))
    requested = []

    def get(url, headers=None, **kwargs):
        requested.append(url)
        if 'If-Modified-Since' in (headers or {}):
            return FakeResponse(304)
        if bodies[url] is None:
            raise ConnectionError('connection lost')
        return FakeResponse(200, bodies[url])

    monkeypatch.setattr(downloader.session, 'get', get)
    monkeypatch.setattr(downloader, 'get_latest_release_id', lambda: RELEASE)
    monkeypatch.setattr(downloader, 'check_incremental_updates', lambda *args: [])
    monkeypatch.setattr(downloader, 'list_files',
                        lambda *args, **kwargs: [{'path': name, 'url': name, 'size': 10} for name in bodies])
    try:
        success = downloader.refresh_database()
        papers = [row[0] for row in downloader.conn.execute('SELECT paperId FROM papers ORDER BY paperId')]
        return success, requested, downloader.get_last_release_id(), papers
    finally:
        downloader.close()


@pytest.mark.parametrize('body', UNREADABLE.values(), ids=UNREADABLE.keys())
def test_unreadable_download_is_fetched_again_by_the_next_run(tmp_path, monkeypatch, body):
    good, bad = 'papers-1.gz', 'papers-2.gz'

    success, _, release, papers = _refresh(tmp_path, monkeypatch, {good: _archive(1), bad: body})

    assert (success, release) == (False, None)
    assert '1' in papers, 'the readable archive stays imported'
    assert not (tmp_path / 'latest_snapshot.txt').exists()

    result = _refresh(tmp_path, monkeypatch, {good: _archive(1), bad: SECOND})

    assert result == (True, [bad], RELEASE, ALL_PAPERS)


def test_only_unreadable_download_is_not_a_success(tmp_path, monkeypatch):
    assert _refresh(tmp_path, monkeypatch, {'papers-2.gz': UNREADABLE['truncated']})[0::2] == (False, None)


@pytest.mark.parametrize('keep_archives', [False, True])
def test_failed_download_is_fetched_by_the_next_run(tmp_path, monkeypatch, keep_archives):
    monkeypatch.setenv('REFCHECKER_S2_KEEP_ARCHIVES', '1' if keep_archives else '')
    good, lost = 'papers-1.gz', 'papers-2.gz'

    assert _refresh(tmp_path, monkeypatch, {good: _archive(1), lost: None}) == (False, [good, lost], None, ['1'])
    # Still unreachable: the run stays a failure although nothing is left to import.
    assert _refresh(tmp_path, monkeypatch, {good: _archive(1), lost: None}) == (False, [lost], None, ['1'])

    assert _refresh(tmp_path, monkeypatch, {good: _archive(1), lost: SECOND}) == (True, [lost], RELEASE, ALL_PAPERS)
    assert _refresh(tmp_path, monkeypatch, {good: _archive(1), lost: SECOND}) == (True, [], RELEASE, ALL_PAPERS)


def test_unreadable_local_archive_does_not_complete_the_release(tmp_path, monkeypatch):
    (tmp_path / 'papers-1.gz').write_bytes(_archive(1))
    (tmp_path / 'papers-2.gz').write_bytes(UNREADABLE['truncated'])

    for _ in range(2):  # its first records are stored by now, which must not pass for the whole file
        assert _refresh(tmp_path, monkeypatch, {})[0::2] == (False, None)
        assert (tmp_path / 'papers-2.gz').exists(), 'files this run did not download are left alone'

    (tmp_path / 'papers-2.gz').write_bytes(SECOND)
    assert _refresh(tmp_path, monkeypatch, {}) == (True, [], RELEASE, ALL_PAPERS)
