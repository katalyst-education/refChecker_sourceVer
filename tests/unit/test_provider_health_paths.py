"""Availability observations travel with CLI and bulk runs independently of findings."""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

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
    checker.citation_order = None
    checker.retractions = None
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
    result = SimpleNamespace(
        paper_id='old-paper', source_url='old.bib', provider_health=SNAPSHOT,
        citation_order=None, retractions=None, incomplete_extraction=None,
    )
    checker._bulk_paper_results = [result]
    checker.total_papers_processed = 1

    checker.write_structured_report()

    payload = json.loads((tmp_path / 'resumed.json').read_text(encoding='utf-8'))
    assert payload['provider_health'] == []
    assert payload['paper_provider_health'] == [
        {'source_paper_id': 'old-paper', 'source_url': 'old.bib', 'provider_health': SNAPSHOT}
    ]


def test_initial_numbering_report_matches_cli_bulk_and_web(monkeypatch, tmp_path):
    from backend import cli, refchecker_wrapper as wrapper
    from refchecker.core import retraction
    from refchecker.utils import cache_utils

    text = (
        'The first study [1] proposed the original method. Another team [2] '
        'tested it under different conditions, while [4] and [5] extended the result. '
        'Our approach follows [1] and [2] with the same comparison used in [4].'
    )
    refs = [
        {'title': f'Reference {number}', 'entry_number': number, 'type': 'non-arxiv'}
        for number in range(1, 6)
    ]
    refs.append(dict(refs[1]))
    verified = {'externalIds': {'DOI': '10.1000/retracted'}}
    monkeypatch.setattr(retraction, '_default_fetch', lambda dois: {doi: {'is_retracted': True} for doi in dois})
    monkeypatch.setattr(provider_health, 'check_providers', lambda checker: [])
    monkeypatch.setattr(refchecker, 'resolve_input_spec', lambda spec: (None, 'fixture.pdf'))
    legacy = _checker(tmp_path / 'report.json')

    def extract(*args, **kwargs):
        legacy.last_paper_text = text
        return refs

    legacy.extract_bibliography = extract

    def verify_legacy(paper, bibliography, errors, counts, unverified, debug_mode):
        for ref in bibliography:
            data = verified if ref['entry_number'] == 1 else None
            legacy._process_reference_result(paper, ref, None, None, errors, unverified, debug_mode, verified_data=data)

    legacy._verify_references_sequential = verify_legacy
    legacy.run(input_specs=['fixture.pdf'])
    payload = json.loads((tmp_path / 'report.json').read_text(encoding='utf-8'))
    legacy_report = payload['citation_order']
    assert legacy_report['has_text']
    assert any(issue['ref_index'] == 3 and issue['type'] == 'gap' for issue in legacy_report['issues'])
    assert any(issue['ref_index'] == 2 and issue['type'] == 'duplicate' for issue in legacy_report['issues'])
    assert legacy.total_references_processed == 5
    assert payload['retractions']['retracted'] == 1

    worker = _checker()
    worker.last_paper_text = 'Text left over from an earlier bulk job.'
    worker.download_pdf = Mock(return_value=b'fixture PDF')
    worker.extract_text_from_pdf = Mock(return_value=text)
    worker.verify_reference = lambda paper, ref: (None, None, verified if ref['entry_number'] == 1 else None)
    monkeypatch.setattr(cache_utils, 'cached_bibliography', lambda *args: refs)
    monkeypatch.setattr(bulk_pipeline, '_batch_prefetch_ss_metadata', Mock())
    bulk = bulk_pipeline._process_bulk_paper_job(
        checker=worker, job=bulk_pipeline.BulkPaperJob(0, 'fixture.pdf'),
        debug_mode=False, extraction_batcher=None, verification_cache=None,
    )
    assert bulk.citation_order == legacy_report
    assert bulk.references_processed == 5
    assert bulk.retractions == payload['retractions']
    worker.download_pdf.assert_called_once()

    web = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    web.check_id = None
    web.llm = None
    web.extraction_mode = 'cascade'
    web.cache_dir = None
    web.emit_progress = AsyncMock()
    web._check_cancelled = AsyncMock()
    web._bibliography_cache_identity = lambda: 'test'
    verified_refs = [dict(refs[0], verified_doi='10.1000/retracted'), *refs[1:]]
    web._check_references_parallel = AsyncMock(return_value=(verified_refs, 0, 0, 0, 0, len(refs), 0, 0, 0, len(refs)))
    monkeypatch.setattr(wrapper, '_make_cli_checker', lambda *args: SimpleNamespace(
        parse_references=lambda text: [], incomplete_extraction=None))
    monkeypatch.setattr(wrapper, 'cached_bibliography', lambda *args: refs)
    assert asyncio.run(web.check_paper(text, 'text'))['citation_order'] == legacy_report
    extracted = next(call.args[1] for call in web.emit_progress.await_args_list
                     if call.args[0] == 'references_extracted')
    assert [(ref['index'], ref['entry_number']) for ref in extracted['references']] == [
        (1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (6, 2),
    ]
    monkeypatch.setattr(cli, '_infer_source_type', lambda paper: ('text', text))
    monkeypatch.setattr(cli, '_build_checker', lambda args: web)
    args = cli.parse_args(['check', '--paper', 'fixture.pdf', '--no-enrich'])
    cli_report = asyncio.run(cli._analyze_paper(args))
    assert cli_report['citation_order'] == legacy_report
    assert cli_report['retractions']['results'][0] == payload['retractions']['results'][0]
