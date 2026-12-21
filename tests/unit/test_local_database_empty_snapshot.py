"""An empty snapshot must not replace the records already on disk."""
import gzip
import io
import sqlite3

from refchecker.database import local_database_updater as updater

ROW_COLUMNS = ('paperId,title,normalized_paper_title,venue,year,externalIds_DOI,'
               'externalIds_ArXiv,authors,source_url')


def _make_db(path, rows, metadata):
    conn = updater._connect_sqlite(str(path))
    updater._ensure_common_schema(conn)
    conn.executemany(f'INSERT INTO papers({ROW_COLUMNS}) VALUES(?,?,?,?,?,?,?,?,?)', rows)
    conn.commit()
    updater._write_metadata(conn, metadata)
    conn.close()


def _read(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_crossref_seed_without_doi_records_keeps_existing_database(tmp_path):
    target = tmp_path / 'crossref.db'
    _make_db(target, [
        ('crossref:10.1/a', 'T', 't', 'V', 2020, '10.1/a', None, '[]', None),
        ('crossref:10.1/b', 'T2', 't2', 'V', 2021, '10.1/b', None, '[]', None),
    ], {'database': 'crossref', 'seed_fingerprint': 'old-fingerprint'})
    seed = tmp_path / 'seed_dblp.db'
    _make_db(seed, [('dblp:x', 'No DOI here', 'nodoihere', 'V', 2020, None, None, '[]', None)], {'database': 'dblp'})

    outcome = updater.update_crossref_database(str(target), source_paths={'dblp': str(seed)})

    assert outcome.updated is False
    assert _read(target, 'SELECT COUNT(*) FROM papers') == [(2,)]
    assert _read(target, "SELECT value FROM metadata WHERE key='seed_fingerprint'") == [('old-fingerprint',)]
    assert sorted(item.name for item in tmp_path.iterdir()) == ['crossref.db', 'seed_dblp.db']


def test_empty_dblp_dump_keeps_existing_database_and_etag(tmp_path, monkeypatch):
    target = tmp_path / 'dblp.db'
    _make_db(target, [('dblp:conf/x/1', 'T', 't', 'V', 2020, None, None, '[]', None)],
             {'database': 'dblp', 'etag': 'old-etag'})
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode='wb') as handle:
        handle.write(b'<?xml version="1.0"?>\n<dblp>\n</dblp>\n')

    class FakeResponse:
        status_code = 200
        headers = {'etag': 'new-etag'}

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size=0):
            yield buffer.getvalue()

        def close(self):
            pass

    requested = []

    def get(self, url, **kwargs):
        requested.append(kwargs.get('headers'))
        return FakeResponse()

    monkeypatch.setattr(updater.requests.Session, 'get', get)

    outcome = updater.update_dblp_database(str(target))

    assert requested == [{'If-None-Match': 'old-etag'}]
    assert outcome.updated is False and outcome.skipped is False
    assert 'no paper records' in outcome.message
    assert _read(target, 'SELECT COUNT(*) FROM papers') == [(1,)]
    assert _read(target, "SELECT value FROM metadata WHERE key='etag'") == [('old-etag',)]
