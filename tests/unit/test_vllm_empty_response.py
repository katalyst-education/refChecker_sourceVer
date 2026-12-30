"""Empty vLLM final answers are safe and remain eligible for extraction fallback."""

import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from refchecker.llm.base import CutAnswer, PartialReferences, ReferenceExtractor
from refchecker.llm.providers import vLLMProvider


@pytest.mark.parametrize('content', [None, ''])
def test_empty_final_content_is_safe_and_logs_finish_reason(content, caplog):
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    response = SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content=content, reasoning='internal reasoning'),
            finish_reason='length',
        )],
        usage=None,
    )
    provider.client = Mock()
    provider.client.chat.completions.create.return_value = response

    with caplog.at_level(logging.WARNING):
        assert provider._call_llm('Extract a citation') == ''

    assert 'finish_reason=length' in caplog.text
    assert 'max_tokens=4000' in caplog.text
    assert 'API call failed' not in caplog.text
    assert 'internal reasoning' not in caplog.text


def test_empty_vllm_response_is_not_cached_or_replaced_with_reasoning(tmp_path):
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    provider.cache_dir = str(tmp_path)
    provider.is_available = lambda: True
    provider.client = Mock()
    provider.client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(
                content=None, reasoning_content='Wrong Author#Invented article#Journal#2020#',
            ),
            finish_reason='length',
        )],
        usage=None,
    )

    for _ in range(2):
        assert provider.extract_references('[1] A. Author, "A solar cell article," Journal, 2020.') == []

    # Asked again each time, and once more with a higher limit.
    assert provider.client.chat.completions.create.call_count == 4


def test_error_of_the_server_is_logged_without_its_text(tmp_path, caplog):
    class BadRequestError(Exception):
        status_code = 400

    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    provider.cache_dir = str(tmp_path)
    provider.is_available = lambda: True
    provider.client = Mock()
    provider.client.chat.completions.create.side_effect = BadRequestError('cannot answer "Private title"')

    with caplog.at_level(logging.INFO):
        ReferenceExtractor(provider).extract_references('[1] A. Author, "Private title," Journal, 2020.')

    assert 'BadRequestError (HTTP 400)' in caplog.text
    assert 'Private' not in caplog.text


def test_vllm_final_answer_is_preserved():
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    provider.client = Mock()
    provider.client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content='A. Author#A solar cell article#Journal#2020#'),
            finish_reason='stop',
        )],
        usage=None,
    )

    assert provider._call_llm('Extract a citation') == 'A. Author#A solar cell article#Journal#2020#'


@pytest.mark.parametrize('endpoint', ['http://gpu:8001', 'http://gpu:8001/', 'http://gpu:8001/v1', 'http://gpu:8001/v1/'])
def test_the_endpoint_can_be_given_with_or_without_v1(endpoint):
    pytest.importorskip('openai')
    provider = vLLMProvider({'model': 'ds41', 'endpoint': endpoint})
    assert provider.server_url == 'http://gpu:8001'
    assert str(provider.client.base_url).rstrip('/') == 'http://gpu:8001/v1'


def answer(content, finish_reason):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish_reason)], usage=None)


@pytest.mark.parametrize('cut', ['', 'A#First'])
def test_an_answer_cut_off_at_the_limit_is_asked_for_again_without_reasoning(cut):
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    provider.client = Mock()
    provider.client.chat.completions.create.side_effect = [answer(cut, 'length'), answer('A#First\nB#Second', 'stop')]

    assert provider._call_llm('Extract') == 'A#First\nB#Second'
    first, second = [call.kwargs for call in provider.client.chat.completions.create.call_args_list]
    assert (first['max_tokens'], second['max_tokens']) == (4000, 16000)
    # A model can go on reasoning at any length, so the second time it answers directly.
    assert 'extra_body' not in first
    assert second['extra_body'] == {'chat_template_kwargs': {'thinking': False, 'enable_thinking': False}}


@pytest.mark.parametrize('second', [answer('', 'length'), RuntimeError('context length exceeded')])
def test_the_first_answer_stays_if_asking_again_does_not_help(second):
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    provider.client = Mock()
    provider.client.chat.completions.create.side_effect = [answer('A#First', 'length'), second]

    assert provider._call_llm('Extract') == 'A#First'
    assert provider.client.chat.completions.create.call_count == 2


ENTRY = 'A. Author#A solar cell article#Journal#2020#'


@pytest.mark.parametrize('second', [answer(ENTRY, 'length'), answer('', 'length'), RuntimeError('not supported')])
def test_an_incomplete_answer_is_not_cached(tmp_path, second):
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    provider.cache_dir = str(tmp_path)
    provider.is_available = lambda: True
    provider.client = Mock()
    provider.client.chat.completions.create.side_effect = [answer(ENTRY, 'length'), second, answer(ENTRY + '\nB. Writer#Another article#Journal#2021#', 'stop')]
    bibliography = '[1] A. Author, "A solar cell article," Journal, 2020.\n[2] B. Writer, "Another article," Journal, 2021.'

    assert len(provider.extract_references(bibliography)) == 1
    assert len(provider.extract_references(bibliography)) == 2
    assert len(provider.extract_references(bibliography)) == 2  # Now from the cache.
    assert provider.client.chat.completions.create.call_count == 3


OTHER = 'B. Writer#Another article#Journal#2021#'


@pytest.mark.parametrize('again, kept, complete', [
    (answer(f'{ENTRY}\n{OTHER}', 'stop'), 2, True),
    (answer(ENTRY, 'stop'), 2, False),  # Fewer than before: something is missing now.
    (answer(f'{ENTRY}\n{ENTRY}\n{ENTRY}', 'stop'), 2, False),  # A repeated entry is not another one.
    (answer(f'{ENTRY}\n{ENTRY.replace("#", " # ")}\n{ENTRY.upper()}', 'stop'), 2, False),  # Nor in another spelling.
    (answer(f'{ENTRY}\n{OTHER}\nC. Third#Third article#Journal#2022#', 'length'), 3, False),
    (answer(f'{ENTRY}\n{OTHER}\nC. Third#Third article#Journal#2022#', 'content_filter'), 3, False),
])
@pytest.mark.parametrize('chunks', [1, 2])
def test_the_fuller_answer_is_kept_and_an_incomplete_list_is_marked(tmp_path, monkeypatch, again, kept, complete, chunks):
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    provider.cache_dir = str(tmp_path)
    provider.is_available = lambda: True
    provider.client = Mock()
    provider.client.chat.completions.create.side_effect = [answer(f'{ENTRY}\n{OTHER}', 'length'), again] * chunks
    bibliography = '[1] A. Author, "A solar cell article," Journal, 2020.\n'
    if chunks > 1:
        monkeypatch.setattr(provider, '_chunk_bibliography', lambda *_: [bibliography] * chunks)
        monkeypatch.setattr(provider, '_process_chunks_parallel', lambda parts: [provider._extract_chunk(part, 1, chunks) for part in parts])
        bibliography *= 400
        provider.cache_dir = None

    references = provider.extract_references(bibliography)

    assert len(references) == kept
    assert isinstance(references, PartialReferences) is not complete


@pytest.mark.parametrize('titles, count', [
    (['Programming in C', 'Programming in C++'], 2),
    (['Reading \u0915\u093f', 'Reading \u0915\u0940'], 2),  # Two vowel signs.
    (['Caf\u00e9 culture', 'Cafe\u0301  Culture.'], 1),
    (['Ef\ufb01cient cells', 'Efficient cells'], 1),
])
def test_entries_are_told_apart_by_letters_marks_digits_and_symbols(titles, count):
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})

    assert provider._count_entries('\n'.join(f'A. Author#{title}#Journal of Tests#2020#' for title in titles)) == count


def test_entries_of_nothing_but_punctuation_are_told_apart(monkeypatch):
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    monkeypatch.setattr(provider, '_parse_llm_response', lambda answer: answer.splitlines())

    assert provider._count_entries('#...#\n#!?#\n#!?#') == 2


@pytest.mark.parametrize('second, complete', [(answer('', 'stop'), True), (answer('', 'length'), False)])
def test_a_part_without_references_is_complete_when_the_direct_answer_is_empty(second, complete):
    provider = vLLMProvider({'model': 'ds41', 'skip_initialization': True, 'auto_start_server': False})
    provider.client = Mock()
    provider.client.chat.completions.create.side_effect = [answer('', 'length'), second]

    text = provider._call_llm('Extract')

    assert text == ''
    assert isinstance(text, CutAnswer) is not complete
