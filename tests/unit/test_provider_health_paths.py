"""Availability observations travel with CLI and bulk runs independently of findings."""

import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

from refchecker.core import bulk_pipeline, refchecker
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.core.report_builder import ReportBuilder
from refchecker.utils import provider_health


SNAPSHOT = [
    {'provider': 'crossref', 'label': 'CrossRef', 'status': 'ok', 'enabled': True,
     'checked_at': '2026-12-01T10:00:00+00:00', 'detail': '', 'duration_ms': 100},
    {'provider': 'dblp', 'label': 'DBLP', 'status': 'timeout', 'enabled': True,
     'checked_at': '2026-12-01T10:00:00+00:00', 'detail': 'Request timed out', 'duration_ms': 5000},
]


def _checker(report_file=None):
    checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    checker.non_arxiv_checker = object()
    checker.semantic_scholar_api_key = None
    checker.springer_nature_api_key = 'test-springer-key'
    checker.db_path = None
    checker.db_paths = {'openalex': 'openalex.db', 'acl': 'acl.db'}
    checker.cache_dir = None
    checker.llm_config_override = None
    checker.llm_extractor = None
    checker.llm_enabled = False
    checker.extraction_mode = 'cascade'
    checker.debug_mode = False
    checker.enable_parallel = False
    checker.max_workers = 1
    checker.errors = []
    checker.fatal_error = False
    checker.fatal_error_message = None
    checker.report_file = str(report_file) if report_file else None
    checker.report_format = 'json'
    checker.report_builder = ReportBuilder(checker.report_file)
    checker.verification_output_file = None
    checker._get_source_paper_url = lambda paper: 'fixture.bib'
    checker._build_current_paper_info = lambda paper: {'id': 'local_fixture', 'title': paper.title}
    checker._create_local_file_paper = lambda path: SimpleNamespace(
        file_path=path, title='Example bibliography for availability testing',
        get_short_id=lambda: 'local_fixture',
    )
    checker.extract_bibliography = lambda *args, **kwargs: []
    checker._format_bibliography_extraction_method = lambda: 'BibTeX'
    checker.batch_prefetch_arxiv_references = Mock()
    checker._verify_references_sequential = Mock()
    checker.write_all_errors_to_file = Mock()
    checker.total_references_processed = 0
    checker.total_errors_found = 0
    checker.total_warnings_found = 0
    checker.total_info_found = 0
    checker.total_unverified_refs = 0
    checker.total_arxiv_refs = 0
    checker.total_non_arxiv_refs = 0
    checker.total_other_refs = 0
    checker.papers_with_errors = 0
    checker.papers_with_warnings = 0
    checker.papers_with_info = 0
    checker.used_regex_extraction = False
    checker.used_unreliable_extraction = False
    return checker


def test_cli_probe_is_advisory_and_snapshot_reaches_json(monkeypatch, tmp_path, capsys):
    checker = _checker(tmp_path / 'report.json')
    probe = Mock(return_value=SNAPSHOT)
    monkeypatch.setattr(provider_health, 'check_providers', probe)
    monkeypatch.setattr(refchecker, 'resolve_input_spec', lambda spec: (None, 'fixture.bib'))

    checker.run(input_specs=['fixture.bib'])

    probe.assert_called_once_with(checker.non_arxiv_checker)
    checker._verify_references_sequential.assert_called_once()
    assert checker.errors == []
    assert checker.total_errors_found == checker.total_warnings_found == 0
    payload = json.loads((tmp_path / 'report.json').read_text(encoding='utf-8'))
    assert payload['provider_health'] == SNAPSHOT
    assert payload['summary']['total_errors_found'] == 0
    assert 'Database availability: 1 of 2 available.' in capsys.readouterr().out


def test_cli_probe_failure_still_verifies_and_redacts_exception(monkeypatch, capsys):
    checker = _checker()
    monkeypatch.setattr(provider_health, 'check_providers', Mock(side_effect=RuntimeError('token=secret')))
    monkeypatch.setattr(refchecker, 'resolve_input_spec', lambda spec: (None, 'fixture.bib'))

    checker.run(input_specs=['fixture.bib'])

    checker._verify_references_sequential.assert_called_once()
    assert checker.fatal_error is False
    assert checker.provider_health == []
    output = capsys.readouterr().out
    assert 'Verification continues.' in output
    assert 'secret' not in output


def test_bulk_observes_once_and_saves_snapshot_for_each_paper(monkeypatch, tmp_path):
    checker = _checker(tmp_path / 'bulk.json')
    probe = Mock(return_value=SNAPSHOT)
    monkeypatch.setattr(provider_health, 'check_providers', probe)
    monkeypatch.setenv('REFCHECKER_KEEP_CHECKPOINT', '1')
    monkeypatch.setattr(bulk_pipeline._BulkCheckerConfig, 'create_worker_checker', lambda config: _checker())

    def process(*, checker, job, **kwargs):
        assert checker.provider_health == SNAPSHOT
        return bulk_pipeline._build_bulk_result(checker, job, job.input_spec, job.input_spec, time.perf_counter())

    monkeypatch.setattr(bulk_pipeline, '_process_bulk_paper_job', process)
    bulk_pipeline.run_bulk_paper_check(checker, ['one.bib', 'two.bib'])

    probe.assert_called_once_with(checker.non_arxiv_checker)
    assert checker.total_errors_found == checker.total_warnings_found == 0
    payload = json.loads((tmp_path / 'bulk.json').read_text(encoding='utf-8'))
    assert payload['provider_health'] == SNAPSHOT
    assert len(payload['paper_provider_health']) == 2
    assert all(paper['provider_health'] == SNAPSHOT for paper in payload['paper_provider_health'])
    checkpoint = bulk_pipeline._load_checkpoint(str(tmp_path / 'bulk.checkpoint.jsonl'), ['one.bib', 'two.bib'])
    assert len(checkpoint) == 2
    assert all(result.provider_health == SNAPSHOT for result in checkpoint.values())


def test_bulk_worker_configuration_preserves_database_and_probe_credentials():
    checker = _checker()
    config = bulk_pipeline._BulkCheckerConfig.from_checker(checker)
    constructor = Mock()
    config.checker_cls = constructor

    config.create_worker_checker()

    kwargs = constructor.call_args.kwargs
    assert kwargs['db_paths'] == checker.db_paths
    assert kwargs['db_paths'] is not checker.db_paths
    assert kwargs['extraction_mode'] == checker.extraction_mode
    assert kwargs['springer_nature_api_key'] == checker.springer_nature_api_key


def test_report_preserves_resumed_paper_health_separately(tmp_path):
    checker = _checker(tmp_path / 'resumed.json')
    checker.provider_health = []
    result = SimpleNamespace(paper_id='old-paper', source_url='old.bib', provider_health=SNAPSHOT)
    checker._bulk_paper_results = [result]
    checker.total_papers_processed = 1

    checker.write_structured_report()

    payload = json.loads((tmp_path / 'resumed.json').read_text(encoding='utf-8'))
    assert payload['provider_health'] == []
    assert payload['paper_provider_health'] == [
        {'source_paper_id': 'old-paper', 'source_url': 'old.bib', 'provider_health': SNAPSHOT}
    ]
