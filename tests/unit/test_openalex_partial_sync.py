"""A failed OpenAlex partition stays pending instead of being skipped for good."""
import gzip
import io
import json
import sqlite3

import pytest

from refchecker.database import local_database_updater as updater

PARTITIONS = [('2026-02-01', 'p1'), ('2026-02-02', 'p2'), ('2026-02-03', 'p3')]
FILES = {'p1': ['p1/a.gz'], 'p2': ['p2/a.gz', 'p2/b.gz'], 'p3': ['p3/a.gz']}
WORK_IDS = {key: number for number, key in enumerate(sum(FILES.values(), []), 1)}


def _archive(key):
    number = WORK_IDS[key]
    work = {'id': f'https://openalex.org/W{number}', 'display_name': f'Work {number}',
            'type': 'article', 'publication_year': 2024, 'authorships': []}
    return gzip.compress((json.dumps(work) + '\n').encode())


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.raw = io.BytesIO(body)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise updater.requests.HTTPError(f'{self.status_code} Server Error')

    def close(self):
        pass


@pytest.fixture
def bucket(monkeypatch):
    """The fake bucket: map a file key to 503 or 'truncated' to make it fail."""
    faults = {}

    def get(self, url, **kwargs):
        key = url.removeprefix(f'{updater.OPENALEX_BUCKET_URL}/')
        fault = faults.get(key)
        if fault == 503:
            return FakeResponse(503, b'')
        body = _archive(key)
        return FakeResponse(200, body[:-12] if fault == 'truncated' else body)

    monkeypatch.delenv('REFCHECKER_OPENALEX_SINCE', raising=False)
    monkeypatch.delenv('REFCHECKER_OPENALEX_MIN_YEAR', raising=False)
    monkeypatch.setattr(updater.requests.Session, 'get', get)
    monkeypatch.setattr(updater, 'list_openalex_date_partitions', lambda session: list(PARTITIONS))
    monkeypatch.setattr(updater, 'list_openalex_partition_files',
                        lambda session, prefix: [(key, 1) for key in FILES[prefix]])
    return faults


def _paper_ids(path):
    conn = sqlite3.connect(path)
    try:
        return [row[0] for row in conn.execute('SELECT paperId FROM papers ORDER BY paperId')]
    finally:
        conn.close()


@pytest.mark.parametrize('fault', [503, 'truncated'])
def test_failed_partition_is_fetched_again_by_the_next_run(tmp_path, bucket, fault):
    path = str(tmp_path / 'openalex.db')
    bucket['p2/b.gz'] = fault

    outcome = updater.update_openalex_database(path)

    assert (outcome.updated, outcome.skipped) == (False, False)
    assert '2026-02-02' in outcome.message
    assert updater._read_metadata_value(path, 'last_sync_date') == '2026-02-01'
    assert {'openalex:1', 'openalex:2'} <= set(_paper_ids(path)), 'imported records stay'

    bucket.clear()
    outcome = updater.update_openalex_database(path)

    assert (outcome.updated, outcome.skipped) == (True, False)
    assert updater._read_metadata_value(path, 'last_sync_date') == '2026-02-03'
    assert _paper_ids(path) == ['openalex:1', 'openalex:2', 'openalex:3', 'openalex:4']
    assert updater.update_openalex_database(path).message == 'OpenAlex database already up to date'


@pytest.mark.parametrize('stored', [None, '2026-01-01'])
def test_failure_in_the_first_partition_keeps_the_previous_sync_date(tmp_path, bucket, stored):
    path = str(tmp_path / 'openalex.db')
    if stored:
        conn = updater._connect_sqlite(path)
        updater._ensure_common_schema(conn)
        updater._write_metadata(conn, {'last_sync_date': stored})
        conn.close()
    bucket.update(dict.fromkeys(WORK_IDS, 503))

    assert updater.main(['--database', 'openalex', '--db-path', path]) == 1

    assert updater._read_metadata_value(path, 'last_sync_date') == stored
    assert _paper_ids(path) == []
