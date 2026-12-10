"""CLI contract tests for the verification-only command surface."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend import cli
from refchecker.core import retraction


def test_legacy_server_form_still_parses():
    args = cli.parse_args(["--port", "9001", "--host", "127.0.0.1"])
    assert args.command == "serve"
    assert args.port == 9001
    assert args.host == "127.0.0.1"
    assert args._handler is cli.run_serve


def test_explicit_serve_subcommand():
    args = cli.parse_args(["serve", "--reload"])
    assert args.command == "serve"
    assert args.reload is True


def test_check_requires_a_paper_during_argument_parsing():
    with pytest.raises(SystemExit) as exc_info:
        cli.parse_args(["check"])
    assert exc_info.value.code == 2


def test_infer_source_type_for_arxiv_identifier():
    source_type, source = cli._infer_source_type("2406.01234")
    assert source_type == "url"
    assert source == "2406.01234"


def test_infer_source_type_for_local_file(tmp_path):
    bibliography = tmp_path / "refs.bib"
    bibliography.write_text("@article{a, title={X}}", encoding="utf-8")
    source_type, source = cli._infer_source_type(str(bibliography))
    assert source_type == "file"
    assert source == str(bibliography)


def test_json_check_preserves_provider_health_and_screens_retractions(monkeypatch, capsys):
    providers = [
        {'provider': 'crossref', 'label': 'CrossRef', 'status': 'ok', 'enabled': True,
         'checked_at': '2026-12-01T10:00:00+00:00', 'detail': 'Test reference found.'},
    ]
    result = {
        'paper_title': 'A paper', 'paper_source': '2406.01234',
        'references': [{'index': 1, 'title': 'Study', 'verified_doi': '10.1000/study'}],
        'summary': {'total_refs': 1, 'errors_count': 0},
        'provider_health': providers,
    }
    checker = SimpleNamespace(check_paper=AsyncMock(return_value=result))
    monkeypatch.setattr(cli, '_build_checker', lambda args: checker)
    monkeypatch.setattr(retraction, '_default_fetch', lambda dois: {doi: {'is_retracted': True} for doi in dois})
    args = cli.parse_args(['check', '--paper', '2406.01234', '--json'])

    assert cli.run_check(args) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload['provider_health'] == providers
    assert payload['summary']['errors_count'] == 0
    assert payload['retractions']['retracted'] == 1
    checker.check_paper.assert_awaited_once_with('2406.01234', 'url')


def test_human_check_reports_limited_database_coverage(capsys):
    cli._print_human_report({
        'paper_title': 'A paper', 'paper_source': '2406.01234', 'source_type': 'url',
        'summary': {'total_refs': 3, 'errors_count': 0},
        'provider_health': [
            {'provider': 'crossref', 'label': 'CrossRef', 'status': 'ok', 'enabled': True, 'detail': ''},
            {'provider': 'dblp', 'label': 'DBLP', 'status': 'timeout', 'enabled': True, 'detail': ''},
            {'provider': 'paperclip', 'label': 'Paperclip', 'status': 'unconfigured', 'enabled': False, 'detail': ''},
        ],
    })

    output = capsys.readouterr().out
    assert 'Database availability: 1 of 2 available.' in output
    assert 'DBLP (no answer)' in output
    assert 'Errors:       0' in output
