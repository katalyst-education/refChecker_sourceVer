"""A long bibliography is read in LLM chunks; a lost chunk must not go unnoticed."""

import json
import logging
import threading
from types import SimpleNamespace

import httpx
import openai
import pytest

from refchecker.config import settings
from refchecker.core import bulk_pipeline
from refchecker.core import refchecker as core
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.llm.base import LLMProvider, ReferenceExtractor
from refchecker.llm.providers import GoogleProvider, LLMProviderMixin

COUNT = 100
SURNAMES = ['Adler', 'Baker', 'Chen', 'Dumont', 'Eriksen', 'Fischer', 'Garcia', 'Huang']


def _entry(number, topic='graph retrieval'):
    author = f'{SURNAMES[number % len(SURNAMES)]}'
    title = f'Synthetic {topic} study number {number:03d} on robust evidence ranking'
    return SimpleNamespace(
        title=title,
        printed=(f'A. {author}, and B. Novak. "{title}." Journal of Invented Systems, '
                 f'vol. {number}, no. 2, pp. {100 + number}-{110 + number}, {2000 + number % 20}.'),
        row=f'A. {author}*B. Novak#{title}#Journal of Invented Systems#{2000 + number % 20}#',
    )


class FakeProvider(LLMProviderMixin, LLMProvider):
    """Answers with the entries printed in the prompt, or raises for chosen chunks."""

    def __init__(self, entries, fail_when=lambda prompt, attempt: None):
        super().__init__({'model': 'fake', 'max_tokens': 4000})
        self.entries = entries
        self.fail_when = fail_when
        self.prompts = []
        self._lock = threading.Lock()

    def is_available(self):
        return True

    def extract_references(self, bibliography_text):
        return self.extract_references_with_chunking(bibliography_text)

    def _call_llm(self, prompt):
        with self._lock:
            self.prompts.append(prompt)
            attempt = self.prompts.count(prompt)
        error = self.fail_when(prompt, attempt)
        if error:
            raise error
        return '\n'.join(entry.row for entry in self.entries if entry.printed in prompt)


def _checker(provider, extraction_mode='cascade', cache_dir=None):
    checker = ArxivReferenceChecker(extraction_mode=extraction_mode, cache_dir=cache_dir)
    checker.llm_extractor = ReferenceExtractor(provider)
    return checker


def _titles(references):
    return {reference['title'] for reference in references}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    attempts = []

    def blocked(*args, **kwargs):
        attempts.append(args)
        raise OSError('network blocked in test')

    monkeypatch.setattr('socket.getaddrinfo', blocked)
    monkeypatch.setattr('socket.socket.connect', blocked)
    yield
    assert attempts == []


@pytest.fixture
def entries():
    return [_entry(number) for number in range(1, COUNT + 1)]


@pytest.fixture
def text(entries):
    return '\n\n'.join(entry.printed for entry in entries)


@pytest.fixture(params=['parallel', 'sequential'])
def chunk_mode(request, monkeypatch):
    llm_config = dict(settings.get_config().get('llm', {}), parallel_chunks=request.param == 'parallel')
    monkeypatch.setitem(settings.DEFAULT_CONFIG, 'llm', llm_config)


def _failing(marker, error=None, attempts=99):
    """Fail the chunk that prints 'marker' for the first 'attempts' calls."""
    error = error or RuntimeError('malformed answer')
    return lambda prompt, attempt: error if marker in prompt and attempt <= attempts else None


def test_lost_chunk_is_reported_and_the_other_chunks_are_kept(chunk_mode, entries, text):
    provider = FakeProvider(entries, _failing(entries[49].title))
    checker = _checker(provider)

    references = checker.parse_references(text)

    lost = [prompt for prompt in provider.prompts if entries[49].title in prompt]
    answered = {entry.title for entry in entries
                if any(entry.printed in prompt for prompt in provider.prompts if prompt not in lost)}
    assert _titles(references) == answered
    assert 0 < len(answered) < COUNT
    assert checker.incomplete_extraction == {'failed_chunks': 1, 'total_chunks': 3}
    assert len(lost) == 2  # one repeat, no loop


def test_chunk_that_fails_once_is_read_again(chunk_mode, entries, text):
    checker = _checker(FakeProvider(entries, _failing(entries[49].title, attempts=1)))

    assert _titles(checker.parse_references(text)) == {entry.title for entry in entries}
    assert checker.incomplete_extraction is None


def test_errors_the_provider_client_already_handled_are_not_repeated(entries, text):
    error = openai.APIConnectionError(request=httpx.Request('POST', 'http://llm.invalid'))
    provider = FakeProvider(entries, _failing(entries[49].title, error))
    checker = _checker(provider)

    assert checker.parse_references(text)
    assert sum(entries[49].title in prompt for prompt in provider.prompts) == 1
    assert checker.incomplete_extraction == {'failed_chunks': 1, 'total_chunks': 3}


def test_google_errors_after_its_own_backoff_are_not_repeated(entries, text):
    class FakeGoogle(FakeProvider, GoogleProvider):
        def is_available(self):
            return True

    provider = FakeGoogle(entries, _failing(entries[49].title, TimeoutError('read timeout')))
    checker = _checker(provider)

    assert checker.parse_references(text)
    assert sum(entries[49].title in prompt for prompt in provider.prompts) == 1
    assert checker.incomplete_extraction == {'failed_chunks': 1, 'total_chunks': 3}


def test_all_chunks_lost_yields_no_references_as_before(chunk_mode, entries, text):
    checker = _checker(FakeProvider(entries, lambda prompt, attempt: RuntimeError('outage')))

    assert checker.parse_references(text) == []
    assert checker.incomplete_extraction is None


def test_empty_answer_is_a_valid_answer(entries, text):
    # The prompt asks for an empty answer when a chunk prints no reference.
    silent = [entry for entry in entries if entry is not entries[-1]]
    appendix = '\n\n'.join('Appendix table row without any citation at all.' for _ in range(300))
    checker = _checker(FakeProvider(silent))

    assert checker.parse_references(text + '\n\n' + appendix)
    assert checker.incomplete_extraction is None


def test_report_belongs_to_one_document_when_a_provider_is_shared(entries, text):
    other = [_entry(number, topic='language alignment') for number in range(1, COUNT + 1)]
    provider = FakeProvider(entries + other, _failing(entries[49].title))
    checkers = [_checker(provider), _checker(provider)]
    texts = [text, '\n\n'.join(entry.printed for entry in other)]
    results = [None, None]

    def parse(index):
        results[index] = checkers[index].parse_references(texts[index])

    threads = [threading.Thread(target=parse, args=(index,)) for index in (0, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert checkers[0].incomplete_extraction == {'failed_chunks': 1, 'total_chunks': 3}
    assert checkers[1].incomplete_extraction is None
    assert _titles(results[1]) == {entry.title for entry in other}


def test_report_is_cleared_by_the_next_document(entries, text):
    checker = _checker(FakeProvider(entries, _failing(entries[49].title)))
    checker.parse_references(text)
    assert checker.incomplete_extraction

    checker.parse_references('\n\n'.join(entry.printed for entry in entries[:5]))
    assert checker.incomplete_extraction is None


def test_numbered_llm_only_list_completed_by_small_chunks_is_not_reported(entries):
    numbered = '\n'.join(f'[{number}] {entry.printed}' for number, entry in enumerate(entries, 1))
    # Only the large chunks fail; the existing small-chunk pass recovers them.
    provider = FakeProvider(entries, lambda prompt, attempt: (
        RuntimeError('malformed answer') if entries[49].title in prompt and entries[35].title in prompt else None))
    checker = _checker(provider, extraction_mode='llm-only')

    assert _titles(checker.parse_references(numbered)) == {entry.title for entry in entries}
    assert checker.incomplete_extraction is None


def _run_cli(checker, path, monkeypatch):
    monkeypatch.setattr(checker, 'collect_provider_health', lambda: [])
    monkeypatch.setattr(checker, 'batch_prefetch_arxiv_references', lambda refs: None)
    monkeypatch.setattr(checker, '_verify_references_parallel', lambda *args, **kwargs: None)
    monkeypatch.setattr(core, 'check_retractions', lambda refs: None)
    monkeypatch.setattr(core, 'retraction_summary', lambda result: '')
    monkeypatch.setattr(core.time, 'sleep', lambda seconds: None)
    checker.run(input_specs=[str(path)])


def _run_bulk(checker, path, monkeypatch):
    monkeypatch.setattr(checker, 'collect_provider_health', lambda: [])
    monkeypatch.setattr(checker, 'batch_prefetch_arxiv_references', lambda refs: None)
    monkeypatch.setattr(bulk_pipeline, '_batch_prefetch_ss_metadata', lambda *args: None)
    monkeypatch.setattr(bulk_pipeline, '_verify_bibliography_silent', lambda *args, **kwargs: [])
    batcher = bulk_pipeline.BulkLLMExtractionBatcher(enabled=False)
    bulk_pipeline._process_bulk_paper_job(
        checker=checker, job=bulk_pipeline.BulkPaperJob(index=0, input_spec=str(path)), debug_mode=False,
        extraction_batcher=batcher, verification_cache=bulk_pipeline.BulkVerificationCache(),
    )


@pytest.mark.parametrize('run', [_run_cli, _run_bulk])
@pytest.mark.parametrize('lost', [True, False])
def test_only_a_complete_list_is_cached(run, lost, entries, text, tmp_path, monkeypatch):
    path = tmp_path / 'references.txt'
    path.write_text(text, encoding='utf-8')
    cache = tmp_path / 'cache'
    provider = FakeProvider(entries, _failing(entries[49].title) if lost else lambda prompt, attempt: None)
    checker = _checker(provider, cache_dir=str(cache))

    run(checker, path, monkeypatch)

    assert provider.prompts
    assert bool(list(cache.rglob('bibliography_*.json'))) is not lost


def test_cli_prints_the_lost_chunks(entries, text, tmp_path, monkeypatch, capsys):
    path = tmp_path / 'references.txt'
    path.write_text(text, encoding='utf-8')

    _run_cli(_checker(FakeProvider(entries, _failing(entries[49].title))), path, monkeypatch)

    assert '1 of 3' in capsys.readouterr().out


def test_bulk_run_tells_which_paper_lost_chunks(entries, text, tmp_path, monkeypatch, capsys):
    other = [_entry(number, topic='language alignment') for number in range(1, COUNT + 1)]
    lossy, complete, report = tmp_path / 'lossy.txt', tmp_path / 'complete.txt', tmp_path / 'report.json'
    lossy.write_text(text, encoding='utf-8')
    complete.write_text('\n\n'.join(entry.printed for entry in other), encoding='utf-8')
    provider = FakeProvider(entries + other, _failing(entries[49].title))
    root = _checker(provider)
    root.report_file = root.report_builder.report_file = str(report)

    def worker(_config):
        checker = _checker(provider)
        checker.batch_prefetch_arxiv_references = lambda refs: None
        return checker

    monkeypatch.setattr(bulk_pipeline._BulkCheckerConfig, 'create_worker_checker', worker)
    monkeypatch.setattr(ArxivReferenceChecker, 'collect_provider_health', lambda self: [])
    monkeypatch.setattr(bulk_pipeline, '_batch_prefetch_ss_metadata', lambda *args: None)
    monkeypatch.setattr(bulk_pipeline, '_verify_bibliography_silent', lambda *args, **kwargs: [])
    monkeypatch.setattr(bulk_pipeline, 'check_retractions', lambda refs: None)
    level = logging.getLogger().level
    try:
        bulk_pipeline.run_bulk_paper_check(root, [str(lossy), str(complete)])
    finally:
        logging.getLogger().setLevel(level)

    out = capsys.readouterr().out
    papers = {name: block for block in out.split('\n📄 ') for name in ('lossy.txt', 'complete.txt') if name in block.splitlines()[0]}
    assert '1 of 3 LLM blocks' in papers['lossy.txt'] and 'LLM blocks' not in papers['complete.txt'].split('FINAL SUMMARY')[0]
    assert 'Papers with an incomplete reference list: 1' in out
    root.write_structured_report()
    noted = json.loads(report.read_text(encoding='utf-8'))['paper_incomplete_extraction']
    assert [(item['source_url'], item['incomplete_extraction']) for item in noted] == [
        (lossy.as_uri(), {'failed_chunks': 1, 'total_chunks': 3})]
