"""The UI route serves the files of the web UI and nothing else on the disk."""

import os
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from backend import main

SECRET = 'synthetic content outside the web UI'


@pytest.fixture
def client(monkeypatch, tmp_path):
    static = tmp_path / 'static'
    (static / 'fonts').mkdir(parents=True)
    (static / 'index.html').write_text('<title>synthetic UI</title>')
    (static / 'fonts' / 'a b.json').write_text('{"font": 1}')
    (tmp_path / 'secret.txt').write_text(SECRET)
    (tmp_path / 'static-old').mkdir()
    (tmp_path / 'static-old' / 'secret.txt').write_text(SECRET)
    monkeypatch.setattr(main, 'STATIC_DIR', static)
    return TestClient(main.app)


def _get(client, path):
    """Send the path without decoding it; the client itself resolves only a '..' that is not encoded."""
    request = client.build_request('GET', '/')
    request.url = request.url.copy_with(raw_path=path.encode())
    return client.send(request)


@pytest.mark.parametrize('path', [
    '/%2e%2e/secret.txt', '/..%2fsecret.txt', '/%2e%2e%2fsecret.txt',
    '/fonts/%2e%2e%2f%2e%2e%2fsecret.txt', '/missing/%2e%2e/%2e%2e/secret.txt',
    '/%2e%2e/static-old/secret.txt', '/{absolute}', '/%2f{absolute}', '/{encoded}',
])
def test_a_file_outside_the_web_ui_is_not_served(client, tmp_path, path):
    absolute = str(tmp_path / 'secret.txt')
    response = _get(client, path.format(absolute=absolute, encoded=quote(absolute, safe='')))
    assert SECRET not in response.text
    assert response.status_code == 200 and 'synthetic UI' in response.text  # like any unknown address


def test_a_path_outside_the_web_ui_is_refused_before_the_disk_is_touched(client, tmp_path, monkeypatch):
    """On Windows looking at a network path already contacts the host it names."""
    looked_at, is_file = [], main.Path.is_file
    monkeypatch.setattr(main.Path, 'is_file', lambda path, *args, **kwargs: (
        looked_at.append(str(path)), is_file(path, *args, **kwargs))[1])
    _get(client, f'/{tmp_path}/secret.txt')
    _get(client, '/fonts/a%20b.json')
    assert str(tmp_path / 'static' / 'fonts' / 'a b.json') in looked_at
    assert str(tmp_path / 'secret.txt') not in looked_at


@pytest.mark.skipif(not hasattr(os, 'symlink'), reason='needs symbolic links')
def test_a_link_out_of_the_web_ui_is_not_followed(client, tmp_path):
    (tmp_path / 'static' / 'link.txt').symlink_to(tmp_path / 'secret.txt')
    assert SECRET not in _get(client, '/link.txt').text


@pytest.mark.parametrize('path', ['/fonts/a%20b.json', '/fonts/%2e%2e/fonts/a%20b.json'])
def test_files_of_the_web_ui_are_still_served(client, path):
    response = _get(client, path)
    assert response.json() == {'font': 1} and response.headers['content-type'] == 'application/json'


@pytest.mark.parametrize('path', ['/help', '/check/12', '/fonts', '/no%00name', '/'])
def test_other_addresses_open_the_web_ui(client, path):
    response = _get(client, path)
    assert response.status_code == 200 and 'synthetic UI' in response.text


def test_unknown_api_addresses_stay_not_found(client):
    assert _get(client, '/api/no-such-endpoint').status_code == 404
