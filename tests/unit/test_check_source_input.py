"""A new check reads what the request uploads, pastes or links, never a path on the server."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.database import Database


@pytest.fixture
def client(monkeypatch, tmp_path):
    database = Database(str(tmp_path / 'checks.db'))
    asyncio.run(database.init_db())
    monkeypatch.setattr(main, 'db', database)
    monkeypatch.setattr(main, 'get_uploads_dir', lambda: tmp_path / 'uploads')
    started = []

    async def run_check(*args, **kwargs):
        started.append(args)

    monkeypatch.setattr(main, 'run_check', run_check)
    client = TestClient(main.app)
    client.started = started
    return client


@pytest.mark.parametrize('source_type', ['file', 'FILE', 'path', ''])
@pytest.mark.parametrize('name', ['notes.txt', 'notes.md'])
def test_a_path_on_the_server_is_no_source(client, tmp_path, source_type, name):
    outside = tmp_path / name
    outside.write_text('synthetic content outside the uploads')
    response = client.post('/api/check', data={
        'source_type': source_type, 'source_value': str(outside), 'use_llm': 'false'})

    assert response.status_code in (400, 422) and str(outside) not in response.text
    assert client.started == [] and asyncio.run(main.db.get_history()) == []
    assert sorted(path.name for path in tmp_path.glob('notes*')) == [name]


def test_an_upload_is_read_from_the_uploads_whatever_else_the_request_names(client, tmp_path):
    outside = tmp_path / 'notes.txt'
    outside.write_text('synthetic content outside the uploads')
    response = client.post('/api/check', files={'file': ('paper.txt', b'uploaded text')}, data={
        'source_type': 'file', 'source_value': str(outside), 'use_llm': 'false'})

    assert response.status_code == 200
    served = client.get(f"/api/file/{response.json()['check_id']}")
    assert served.status_code == 200 and served.text == 'uploaded text'


@pytest.mark.parametrize('data', [
    {'source_type': 'text', 'source_text': 'Pasted bibliography'},
    {'source_type': 'url', 'source_value': '1706.03762'},
])
def test_text_and_links_still_start_a_check(client, data):
    response = client.post('/api/check', data={**data, 'use_llm': 'false'})
    assert response.status_code == 200, response.text
