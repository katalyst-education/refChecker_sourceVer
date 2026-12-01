"""Source-grounded LLM extraction through PDF and selected-reference paths."""

import asyncio
import io
import re
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from backend.refchecker_wrapper import ProgressRefChecker, _make_cli_checker
from refchecker.core.bulk_pipeline import extract_bibliography_bulk
from refchecker.utils.extraction_quality import ground_pdf_references
from refchecker.utils.reference_metadata import cited_metadata_snapshot


STIFZITP_TITLE = 'The influence of “stifzitp pnugma” rogupe on civdop content and bipjj'
DUBIJZ_TITLE = 'Szilkakd dubijz duzsebeig from ponr-si pumtetafatg codpujjg'
SOURCES = {
    1: '[1] A. Author, “A distinct segoh reference,” Segoh Evetfz, 2020.',
    90: (
        f'[90] I. Puguhde, M. Ceswawe, and M. H. Telezlarr, “{STIFZITP_TITLE},” '
        'Journal of applied physics, vol. 84, no. 5, pp. 2372–2380, 1998.'
    ),
    211: (
        f'[211] F. Fiktkahd and A. Rapcfow, “{DUBIJZ_TITLE},” '
        'Segoh Evetfz Materials and Segoh Cells, vol. 200, p. 109979, 2019.'
    ),
}
LLM_OUTPUT = {
    1: 'A. Author#A distinct segoh reference#Segoh Evetfz#2020#',
    90: 'I. Puguhde#The influence of#Journal of applied physics#2024#',
    211: f'#{DUBIJZ_TITLE}#Segoh Evetfz Materials and Segoh Cells#2019#',
}


def _fixed_llm_output(bibliography, **_kwargs):
    return [LLM_OUTPUT[int(number)] for number in re.findall(r'(?m)^\[(\d+)\]', bibliography)]


def _layout_document(monkeypatch, *pages):
    document = MagicMock()
    document.pages = [MagicMock() for _ in pages]
    for page, text in zip(document.pages, pages):
        page.extract_text.return_value = text
    document.__enter__.return_value = document
    open_pdf = Mock(return_value=document)
    monkeypatch.setattr('pdfplumber.open', open_pdf)
    return document, open_pdf


def test_selected_llm_only_repairs_missing_authors_before_structural_validation():
    checker = _make_cli_checker(None, 'llm-only')
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.side_effect = _fixed_llm_output

    reference = checker.parse_reference_entry('\n'.join(SOURCES.values()), 211)

    assert reference['authors'] == ['F. Fiktkahd', 'A. Rapcfow']
    assert reference['extraction_provenance']['parser'] == 'llm'
    assert reference['extraction_provenance']['parsed_fields']['authors'] == []
    assert reference['extraction_provenance']['source_text'] == SOURCES[211]
    assert checker.last_reference_parser_method == 'llm'
    checker.llm_extractor.extract_references.assert_called_once_with(SOURCES[211])


def test_llm_only_full_pdf_and_selected_reextraction_share_source_repairs(monkeypatch, tmp_path):
    bibliography = '\n'.join(SOURCES.values())
    paper_text = 'Introduction\nA discussion of segoh cells.\n\f\nReferences\n' + bibliography
    document, _ = _layout_document(monkeypatch, 'Introduction', bibliography)
    grobid = Mock(side_effect=AssertionError('LLM-only extraction uses its configured provider'))
    monkeypatch.setattr('refchecker.utils.grobid.extract_pdf_references_with_grobid_fallback', grobid)
    monkeypatch.setattr('backend.refchecker_wrapper.extract_pdf_references_with_grobid_fallback', grobid)
    monkeypatch.setattr('refchecker.utils.arxiv_utils.get_bibtex_content', lambda _paper: None)
    monkeypatch.setattr('refchecker.core.bulk_pipeline.get_bibtex_content', lambda _paper: None)

    def local_checker(_provider=None, mode='llm-only'):
        checker = _make_cli_checker(None, mode)
        checker.cache_dir = None
        checker.llm_extractor = Mock()
        checker.llm_extractor.extract_references.side_effect = _fixed_llm_output
        checker.extract_text_from_pdf = lambda _pdf: paper_text
        checker.download_pdf = lambda _paper: io.BytesIO(b'%PDF')
        return checker

    monkeypatch.setattr('backend.refchecker_wrapper._make_cli_checker', local_checker)
    paper = SimpleNamespace(
        get_short_id=lambda: 'source-grounded-llm', title='Segoh research',
        file_path=str(tmp_path / 'segoh.pdf'),
    )
    cli = local_checker().extract_bibliography(paper)
    batcher = Mock()
    batcher.extract_references.side_effect = lambda checker, text: checker._process_llm_extracted_references(
        _fixed_llm_output(text),
    )
    bulk = extract_bibliography_bulk(local_checker(), paper, False, batcher)
    web = ProgressRefChecker.__new__(ProgressRefChecker)
    web.llm = object()
    web.extraction_mode = 'llm-only'
    web.check_id = None
    web.cancel_event = None
    web.progress_callback = None
    web_refs, method = asyncio.run(web._extract_references_from_pdf(paper.file_path, paper_text))
    selected, failures = asyncio.run(web._extract_references_for_reverification(
        paper_text, [1, 90, 211], pdf_path=paper.file_path,
    ))

    assert failures == []
    assert method == 'llm'
    baseline = [cited_metadata_snapshot(reference) for reference in cli]
    for path, references in zip(('cli', 'bulk', 'webui', 'selected'), (cli, bulk, web_refs, selected)):
        assert [reference['entry_number'] for reference in references] == [1, 90, 211]
        assert [cited_metadata_snapshot(reference) for reference in references] == baseline
        _, starving, dopant = references
        assert starving['title'] == STIFZITP_TITLE
        assert starving['authors'] == ['I. Puguhde', 'M. Ceswawe', 'M. H. Telezlarr']
        assert starving['year'] == 2024
        assert starving['extraction_provenance']['review']['year'] == {'parsed': 2024, 'source': 1998}
        assert starving['extraction_provenance']['parsed_fields']['title'] == 'The influence of'
        assert dopant['authors'] == ['F. Fiktkahd', 'A. Rapcfow']
        assert dopant['extraction_provenance']['parsed_fields']['authors'] == [], path
        for reference in references:
            evidence = reference['extraction_provenance']
            source = SOURCES[reference['entry_number']]
            assert evidence['parser'] == 'llm'
            assert evidence['source_text'] == source
            assert evidence['pdf_page'] == 2
            title_span = evidence['source_spans']['title']
            assert source[title_span['start']:title_span['end']] == reference['title']
    batcher.extract_references.assert_called_once()
    assert batcher.extract_references.call_args.args[1].strip() == bibliography
    grobid.assert_not_called()
    document.pages[0].extract_text.assert_not_called()


@pytest.mark.parametrize('damage', ['fused_title', 'conflicting_year'])
def test_llm_only_layout_retry_targets_the_affected_page(monkeypatch, damage):
    title = 'Segoh absorber clucopgigakuboat'
    layout = '[1] H. Adams, “Segoh absorber clucopgigakuboat,” Segoh Evetfz, vol. 18, 2020.'
    source = layout.replace(title, 'SegohAbsorberClucopgigakuboat') if damage == 'fused_title' else layout
    parsed = {
        'entry_number': 1, 'title': 'SegohAbsorberClucopgigakuboat' if damage == 'fused_title' else title,
        'authors': ['H. Adams'], 'year': 2024 if damage == 'conflicting_year' else 2020,
    }
    read_layout = Mock(return_value={1: [((1, 0), layout)]})
    monkeypatch.setattr('refchecker.utils.extraction_quality._read_pdf_layout', read_layout)
    paper_text = 'Body text\n\f\nReferences\n' + source + '\n\f\nAppendix'

    [reference] = ground_pdf_references(
        [parsed], paper_text, bibliography_text=source, pdf_path='segoh.pdf', extraction_mode='llm-only',
    )

    read_layout.assert_called_once_with('segoh.pdf', {1})
    evidence = reference['extraction_provenance']
    assert evidence['pdf_page'] == 2
    assert evidence['source_text'] == source
    assert reference['title'] == title
    if damage == 'fused_title':
        assert evidence['layout_text'] == layout
        assert any(repair['field'] == 'title' and repair['reason'] == 'pdf_layout'
                   for repair in evidence['repairs'])
    else:
        assert reference['year'] == 2024
        assert evidence['review']['year'] == {'parsed': 2024, 'source': 2020}
