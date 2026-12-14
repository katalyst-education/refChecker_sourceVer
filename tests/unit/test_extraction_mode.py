from unittest.mock import Mock, patch
from xml.sax.saxutils import escape
from zipfile import ZipFile

import pytest

from backend.pdf_convert import docx_to_text

from backend.refchecker_wrapper import _make_cli_checker
from refchecker.core.bulk_pipeline import parse_references_bulk
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.cache_utils import llm_cache_identity_from_extractor


GOOD_REFERENCE = {
    'title': 'A sufficiently descriptive paper title',
    'authors': ['Ada Author'],
    'year': 2024,
}
NUMBERED_ENTRIES = [
    '[1] Ada Author. A sufficiently descriptive paper title. Journal 1, 2024.',
    '[2] Bea Author. A second sufficiently descriptive title. Journal 2, 2023.',
    '[3] Cy Author. A third sufficiently descriptive title. Journal 3, 2022.',
]


def _checker(mode='cascade'):
    return ArxivReferenceChecker(
        llm_config={'disabled': True},
        extraction_mode=mode,
    )


def test_shared_parser_cascade_falls_back_to_valid_deterministic_output_without_llm_rows():
    checker = _checker('cascade')
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = []
    expected = [dict(GOOD_REFERENCE) for _ in NUMBERED_ENTRIES]
    checker._split_numbered_reference_entries = Mock(return_value=NUMBERED_ENTRIES)
    checker._parse_references_regex = Mock(return_value=expected)
    bibliography = '[1] Ada Author. A paper title. 2024.'

    references = checker.parse_references(bibliography)

    assert references == expected
    # Numbered text is LLM-first; one chunk of the three entries follows.
    assert [call.args[0] for call in checker.llm_extractor.extract_references.call_args_list] == [
        bibliography, '\n'.join(NUMBERED_ENTRIES),
    ]
    assert checker.last_reference_parser_method == 'regex'


def test_numbered_docx_plain_text_survives_biblatex_rejection_in_source_order(tmp_path):
    links = ['', ' https://arxiv.org/abs/2401.01234', ' https://example.org/study.']
    entries = [
        f'[{n}] Ada Author, Measurement methods for sample {n}. Journal of Tests, 2024.{links[(n - 1) % 3]}'
        for n in range(1, 37)
    ]
    docx = tmp_path / 'synthetic.docx'
    paragraphs = ''.join(f'<w:p><w:r><w:t>{escape(entry)}</w:t></w:r></w:p>' for entry in entries)
    with ZipFile(docx, 'w') as archive:
        archive.writestr('word/document.xml',
                         '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         f'<w:body>{paragraphs}</w:body></w:document>')
    bibliography = docx_to_text(str(docx))
    checker = _checker()
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.side_effect = RuntimeError('synthetic provider outage')

    assert checker._parse_biblatex_references(bibliography) == []
    references = checker.parse_references(bibliography)
    offline = _checker().parse_references(bibliography)

    assert [ref['entry_number'] for ref in references] == list(range(1, 37))
    assert [ref['extraction_provenance']['source_text'] for ref in references] == entries
    assert {ref['type'] for ref in references} == {'arxiv', 'non-arxiv', 'other'}
    assert checker.last_reference_parser_method == 'regex'
    # A failing provider (one whole call, five chunks) leaves the offline result.
    assert references == offline
    assert checker.llm_extractor.extract_references.call_count == 6
    assert not checker.fatal_error


@pytest.mark.parametrize('labels', [(1,), (1, 2), (36, 37, 38)])
def test_cascade_supports_short_or_offset_numbered_bibliographies(labels):
    bibliography = '\n'.join(
        f'[{label}] Ada Author, Measurement methods for sample {label}. Journal of Tests, 2024.'
        for label in labels
    )
    checker = _checker()

    references = checker.parse_references(bibliography)

    assert [ref['entry_number'] for ref in references] == list(labels)
    assert checker.last_reference_parser_method == 'regex'
    assert not checker.fatal_error


def test_short_numbered_snippet_after_body_prose_does_not_trigger_regex():
    checker = _checker()
    text = 'Results from the second experiment.\n[36] Ada Author, Measurement methods. Journal of Tests, 2024.'

    assert checker.parse_references(text) == []
    assert checker.last_reference_parser_method is None


def test_generic_regex_keeps_duplicate_source_numbers_in_source_order():
    bibliography = '\n'.join([
        '[8] Ada Author, Methods for observations, Journal of Tests, 2024.',
        '[2] Bea Author, Methods for comparison, Journal of Tests, 2023. https://arxiv.org/abs/2301.01234',
        '[8] Cy Author, Methods for inference, Journal of Tests, 2022. https://example.org/study',
    ])
    references = _checker()._parse_references_regex(bibliography)

    assert [ref['entry_number'] for ref in references] == [8, 2, 8]
    assert [ref['extraction_provenance']['source_text'] for ref in references] == bibliography.splitlines()


def test_accepted_biblatex_still_uses_specialized_parser(monkeypatch):
    bibliography = '\n'.join([
        '[1] Ada Author. "Methods for observations". In: Journal of Tests. 2024.',
        '[2] Bea Author. "Methods for comparison". In: Journal of Tests. 2023.',
        '[3] Cy Author. "Methods for inference". In: Journal of Tests. 2022.',
    ])
    checker = _checker()
    parser = Mock(wraps=checker._parse_biblatex_references)
    monkeypatch.setattr(checker, '_parse_biblatex_references', parser)

    references = checker.parse_references(bibliography)

    parser.assert_called_once()
    assert [ref['title'] for ref in references] == [
        'Methods for observations', 'Methods for comparison', 'Methods for inference',
    ]


def test_biblatex_slices_entries_in_source_order_even_with_repeated_numbers():
    bibliography = '\n'.join([
        '% biblatex auxiliary file',
        '[8] Ada Author. "Methods for observations". In: Journal of Tests. 2024.',
        '[2] Bea Author. "Methods for comparison". In: Journal of Tests. 2023.',
        '[8] Cy Author. "Methods for inference". In: Journal of Tests. 2022.',
    ])
    references = _checker()._parse_references_regex(bibliography)

    assert [(ref['entry_number'], ref['title']) for ref in references] == [
        (8, 'Methods for observations'), (2, 'Methods for comparison'), (8, 'Methods for inference'),
    ]


def test_shared_parser_llm_only_bypasses_deterministic_output():
    checker = _checker('llm-only')
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = ['raw reference']
    checker._split_numbered_reference_entries = Mock(return_value=NUMBERED_ENTRIES)
    checker._parse_references_regex = Mock(return_value=[dict(GOOD_REFERENCE) for _ in NUMBERED_ENTRIES])
    checker._process_llm_extracted_references = Mock(return_value=[{'title': 'LLM result'}])

    references = checker.parse_references('[1] Ada Author. A paper title. 2024.')

    assert len(references) == 1
    assert references[0]['title'] == 'LLM result'
    assert references[0]['extraction_provenance']['parsed_fields'] == {'title': 'LLM result'}
    checker._parse_references_regex.assert_not_called()
    assert checker.llm_extractor.extract_references.call_count >= 1
    assert checker.last_reference_parser_method == 'llm'


def test_web_lightweight_checker_uses_the_same_mode_policy():
    checker = _make_cli_checker(None, 'llm-only')
    assert checker.extraction_mode == 'llm-only'


def test_bulk_cascade_uses_shared_deterministic_parser_before_batch_llm():
    checker = _checker('cascade')
    original_llm = Mock()
    checker.llm_extractor = original_llm
    expected = [dict(GOOD_REFERENCE) for _ in NUMBERED_ENTRIES]
    checker._split_numbered_reference_entries = Mock(return_value=NUMBERED_ENTRIES)
    checker._parse_references_regex = Mock(return_value=expected)
    batcher = Mock()

    references = parse_references_bulk(
        checker,
        '[1] Ada Author. A paper title. 2024.',
        batcher,
    )

    assert references == expected
    batcher.extract_references.assert_not_called()
    assert checker.llm_extractor is original_llm


def test_bibliography_cache_identity_separates_extraction_modes():
    cascade = llm_cache_identity_from_extractor(None, 'cascade')
    llm_only = llm_cache_identity_from_extractor(None, 'llm-only')

    assert cascade != llm_only
    assert cascade.endswith(':mode=cascade')
    assert llm_only.endswith(':mode=llm-only')
