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


@pytest.mark.parametrize('name', ['start_webui.bat', 'start_webui_vllm.bat'])
def test_the_start_scripts_keep_to_this_computer(name):
    text = (ROOT / name).read_text(encoding='utf-8')
    assert 'backend.main:app --host 127.0.0.1' in text and 'backend.main:app --host 0.0.0.0' not in text


def test_the_container_still_listens_for_its_port_mapping():
    assert 'CMD ["--host", "0.0.0.0"]' in (ROOT / 'Dockerfile').read_text(encoding='utf-8')
