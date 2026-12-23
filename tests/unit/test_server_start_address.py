"""A server started directly is reached from this computer only, unless asked otherwise."""

import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import cli

ROOT = Path(__file__).resolve().parents[2]


def _started(monkeypatch, start, *arguments):
    calls = []
    monkeypatch.setitem(sys.modules, 'uvicorn', SimpleNamespace(run=lambda *args, **kwargs: calls.append(kwargs)))
    monkeypatch.setattr(sys, 'argv', ['refchecker-webui', *arguments])
    start()
    return calls[0]['host']


@pytest.mark.parametrize('start', [
    cli.main, lambda: runpy.run_path(str(ROOT / 'run_webui.py'), run_name='__main__'),
], ids=['refchecker-webui', 'run_webui.py'])
@pytest.mark.parametrize('arguments, host', [((), '127.0.0.1'), (('--host', '0.0.0.0'), '0.0.0.0')])
def test_the_network_must_be_asked_for(monkeypatch, start, arguments, host):
    assert _started(monkeypatch, start, *arguments) == host


@pytest.mark.parametrize('name, listens', [
    ('start_webui.bat', 'backend.main:app --host 127.0.0.1'), ('start_webui_vllm.bat', 'backend.main:app --host 127.0.0.1'),
    ('web-ui/start.js', "'backend.main:app', '--host', '127.0.0.1'"), ('backend/main.py', 'uvicorn.run(app, host="127.0.0.1"'),
    # The development server passes the API on, so it opens the app like the backend does.
    ('web-ui/vite.config.js', "process.env.VITE_HOST || '127.0.0.1'"),
])
def test_every_other_way_to_start_keeps_to_this_computer(name, listens):
    text = (ROOT / name).read_text(encoding='utf-8')
    assert listens in text
    assert not [line for line in text.splitlines() if '0.0.0.0' in line and 'VITE_HOST=0.0.0.0' not in line]


def test_the_container_still_listens_for_its_port_mapping():
    assert 'CMD ["--host", "0.0.0.0"]' in (ROOT / 'Dockerfile').read_text(encoding='utf-8')


def test_the_make_targets_publish_the_container_on_this_computer():
    published = [line.split('-p ')[1].split()[0] for line in (ROOT / 'Makefile').read_text(encoding='utf-8').splitlines() if ' -p ' in line and ':8000' in line]
    assert published and all(port.startswith('127.0.0.1:') for port in published)
