"""What the Semantic Scholar download command tells its caller: the exit code, and a log without credentials."""
import gzip
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
import requests

from refchecker.database.download_semantic_scholar_db import SemanticScholarDownloader

ROOT = Path(__file__).resolve().parents[2]
COMMANDS = {
    'module': [sys.executable, '-m', 'refchecker.database.download_semantic_scholar_db'],
    'script': [sys.executable, str(ROOT / 'scripts' / 'download_db.py')],
}
QUERY = 'AWSAccessKeyId=KEYID&Signature=c2ln%2Bbg%3D&x-amz-security-token=TOKEN&Expires=1797949085'
SIGNED = 'https://files.example/papers/a.gz?' + QUERY


@pytest.mark.parametrize('command', COMMANDS.values(), ids=COMMANDS.keys())
@pytest.mark.parametrize('archive, exit_code', [
    (b'not an archive', 1),
    (json.dumps({'corpusid': 1, 'title': 'Paper 1', 'authors': [], 'year': 2024}).encode() + b'\n', 0),
])
def test_exit_code_tells_whether_the_import_worked(tmp_path, command, archive, exit_code):
    (tmp_path / 'a.gz').write_bytes(archive if exit_code else gzip.compress(archive))
    no_network = dict.fromkeys(('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy'), 'http://127.0.0.1:9')
    environment = {**os.environ, **no_network, 'NO_PROXY': '', 'no_proxy': '',
                   'PYTHONPATH': os.pathsep.join([str(ROOT / 'src'), str(ROOT)])}

    result = subprocess.run(
        [*command, '--output-dir', str(tmp_path), '--db-path', str(tmp_path / 's2.db'),
         '--process-local-files', '--force-reprocess'],
        env=environment, cwd=tmp_path, capture_output=True, text=True, timeout=120)

    assert result.returncode == exit_code, result.stderr[-2000:]


def _status(code):
    def get(url, **kwargs):
        response = requests.Response()
        response.status_code, response.url, response.reason = code, url, 'Forbidden'
        return response
    return get


def _unreachable(url, **kwargs):
    raise requests.ConnectionError(
        f"HTTPSConnectionPool(host='files.example', port=443): Max retries exceeded with url: "
        f"/papers/a.gz?{QUERY} (Caused by NewConnectionError('refused'))")


@pytest.mark.parametrize('get', [_status(403), _unreachable], ids=['HTTP 403', 'unreachable'])
@pytest.mark.parametrize('action', ['archive', 'diff'])
def test_a_failed_request_logs_no_signed_address(tmp_path, monkeypatch, caplog, get, action):
    caplog.set_level(logging.DEBUG)
    downloader = SemanticScholarDownloader(output_dir=str(tmp_path), db_path=str(tmp_path / 's2.db'))
    monkeypatch.setattr(downloader.session, 'get', get)
    monkeypatch.setattr(downloader, 'get_latest_release_id', lambda: '2026-12-01')
    monkeypatch.setattr(downloader, 'list_files', lambda *args, **kwargs: [{'path': 'a.gz', 'url': SIGNED, 'size': 10}])

    if action == 'archive':
        assert downloader.download_dataset_files() is False
    else:
        assert downloader.download_incremental_updates([{
            'from_release': '2026-11-24', 'to_release': '2026-12-01',
            'update_files': [SIGNED], 'delete_files': [SIGNED]}]) is False
    downloader.close()

    log = '\n'.join(record.getMessage() for record in caplog.records)
    assert '/papers/a.gz' in log, 'the log still says which file failed'
    for secret in ('KEYID', 'c2ln', 'TOKEN'):
        assert secret not in log
    assert get is not _unreachable or "Caused by NewConnectionError('refused')" in log, 'the cause stays readable'


def test_other_addresses_are_logged_in_full(caplog):
    logger = logging.getLogger('refchecker.database.download_semantic_scholar_db')
    with caplog.at_level(logging.INFO):
        logger.info('Requesting %s', 'https://api.example/papers?query=boxes&limit=5')

    assert caplog.messages == ['Requesting https://api.example/papers?query=boxes&limit=5']
