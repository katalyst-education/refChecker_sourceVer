"""The extraction probe reports parsed and grounded fields per bibliography entry."""

import importlib.util
import json
import socket
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'extraction_probe.py'
spec = importlib.util.spec_from_file_location('extraction_probe', SCRIPT)
extraction_probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extraction_probe)

ENTRIES = [
    '[1] A. Bertow and C. Dunsel, “Quiet lattice relaxation in layered foams,” '
    'Journal of Synthetic Matter, vol. 12, no. 4, pp. 101–109, 2015.',
    '[2] E. Fanwick, “Slow drift of porous glass sheets,” '
    'Journal of Synthetic Matter, vol. 13, no. 1, pp. 5–9, 2016.',
    '[3] G. Hollin, “Thermal memory of coated grains,” '
    'Journal of Synthetic Matter, vol. 14, no. 2, pp. 33–40, 2017.',
]
TEXT = 'Intro text cites [1] and [2].\n\fReferences\n' + '\n'.join(ENTRIES) + '\n'
ARXIV_ENTRY = '[8] E. Fanwick, "Slow drift of porous glass sheets," arXiv:1911.12345, 1911.'


@pytest.fixture
def make_pdf(tmp_path):
    def write_pdf(*lines):
        path = tmp_path / 'paper.pdf'
        writer = PdfWriter()
        writer.add_metadata({'/Title': 'Synthetic bibliography probe'})
        page = writer.add_blank_page(width=800, height=800)
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                                 NameObject('/Subtype'): NameObject('/Type1'),
                                 NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): font}),
        })
        content = DecodedStreamObject()
        content.set_data(('BT /F1 10 Tf 14 TL 40 750 Td ' + ' '.join(
            f'({line}) Tj T*' for line in lines
        ) + ' ET').encode('ascii'))
        page[NameObject('/Contents')] = content
        writer.write(path)
        return path

    return write_pdf


@pytest.fixture
def no_network(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail('unexpected network or arXiv lookup')

    from refchecker.utils import arxiv_utils

    monkeypatch.setattr(arxiv_utils, 'get_arxiv_paper_by_id', fail)
    monkeypatch.setattr(socket, 'getaddrinfo', fail)
    monkeypatch.setattr(socket.socket, 'connect', fail)


def test_probe_reports_selected_entries_through_the_production_parser():
    result = extraction_probe.probe_text(extraction_probe.make_checker(), TEXT, numbers=[2])
    rows = result['references']

    assert len(rows) == 1
    row = rows[0]
    assert row['entry_number'] == 2
    assert row['pdf_page'] == 2
    assert row['source_text'] == ENTRIES[1]
    assert row['raw_text']
    assert result['bibliography_found'] is True
    assert result['missing_refs'] == []
    assert row['fields']['title'] == 'Slow drift of porous glass sheets'
    assert row['fields']['year'] == 2016
    assert row['provenance']['parser']
    assert isinstance(row['provenance']['changes'], list)


def test_probe_parses_every_entry_separately_and_grounds_them_together(monkeypatch):
    from refchecker.utils import extraction_quality

    grounded = []
    monkeypatch.setattr(extraction_quality, 'ground_pdf_references',
                        lambda references, text, **options: grounded.append((references, options)))
    checker = Mock(extraction_mode='cascade')
    checker.find_bibliography_section.return_value = '\n'.join(ENTRIES)
    checker._split_numbered_reference_entries.return_value = ENTRIES
    checker.parse_references.side_effect = lambda entry: [{
        'title': entry.split('“')[1].split(',”')[0], 'raw_text': entry,
        'extraction_provenance': {'parser': 'regex', 'source_text': entry, 'pdf_page': 4},
    }]

    result = extraction_probe.probe_text(checker, TEXT, numbers=[3, 1, 23], pdf_path='paper.pdf')
    rows = result['references']

    checker._split_numbered_reference_entries.assert_called_once_with(
        '\n'.join(ENTRIES), include_invalid=True, allow_partial=True,
    )
    assert [call.args[0] for call in checker.parse_references.call_args_list] == [ENTRIES[0], ENTRIES[2]]
    references, options = grounded[0]
    assert [reference['entry_number'] for reference in references] == [1, 3]
    assert options['reference_numbers'] == [1, 3, 23]
    assert options['pdf_path'] == 'paper.pdf'
    assert options['bibliography_text'] == '\n'.join(ENTRIES)
    assert [row['entry_number'] for row in rows] == [1, 3]
    assert rows[1]['fields'] == {'title': 'Thermal memory of coated grains'}
    assert rows[1]['pdf_page'] == 4
    assert result['missing_refs'] == [23]


def test_probe_row_keeps_parser_and_layout_evidence_separate():
    row = extraction_probe.probe_row({
        'raw_text': 'normalized parser text',
        'extraction_provenance': {'layout_text': 'layout text', 'layout_recovered': True},
    })
    assert row['source_text'] is None
    assert row['raw_text'] == 'normalized parser text'
    assert row['layout_text'] == 'layout text'
    assert row['layout_recovered'] is True


def test_probe_row_reports_document_kind_details():
    row = extraction_probe.probe_row({
        'title': 'Quiet lattice relaxation', 'type': 'thesis', 'thesis_type': 'phd',
        'institution': 'Univ. of Nowhere', 'report_number': 'TR-12.34', 'patent_number': 'US 1,234,567',
    })
    assert row['fields']['thesis_type'] == 'phd'
    assert row['fields']['report_number'] == 'TR-12.34'
    assert row['fields']['patent_number'] == 'US 1,234,567'
    assert row['fields']['institution'] == 'Univ. of Nowhere'


def test_layout_repair_cannot_overwrite_reported_parser_text(monkeypatch):
    from refchecker.utils import extraction_quality

    def repair(references, *_args, **_kwargs):
        references[0]['raw_text'] = 'layout text'
        references[0]['extraction_provenance']['layout_text'] = 'layout text'

    monkeypatch.setattr(extraction_quality, 'ground_pdf_references', repair)
    checker = Mock(extraction_mode='cascade')
    checker.find_bibliography_section.return_value = ENTRIES[0]
    checker._split_numbered_reference_entries.return_value = [ENTRIES[0]]
    checker.parse_references.return_value = [{
        'raw_text': 'parser text', 'extraction_provenance': {'source_text': ENTRIES[0]},
    }]
    row, = extraction_probe.probe_text(checker, TEXT, numbers=[1])['references']
    assert row['source_text'] == ENTRIES[0]
    assert row['raw_text'] == 'parser text'
    assert row['layout_text'] == 'layout text'


def test_reference_numbers_are_read_from_a_comma_list():
    assert extraction_probe.parse_numbers('1, 19,43') == [1, 19, 43]
    assert extraction_probe.parse_numbers(None) is None


@pytest.mark.parametrize('bad_refs', ['', ' ', '1,,3', '1,', '0', '-1', '+2', '1,no', '10000'])
def test_invalid_reference_selection_is_a_cli_error(bad_refs, capsys):
    with pytest.raises(SystemExit) as exc:
        extraction_probe.main(['paper.pdf', '--refs', bad_refs])
    assert exc.value.code != 0
    output = capsys.readouterr()
    assert not output.out
    assert '--refs' in output.err


def test_cli_short_offset_pdf_offline_and_stdout_is_only_json(make_pdf, no_network, monkeypatch, capsys):
    from refchecker.services.pdf_processor import PDFProcessor

    extract_title = PDFProcessor.extract_title_from_pdf

    def noisy_title(processor, path):
        print('unexpected title extractor output')
        return extract_title(processor, path)

    monkeypatch.setattr(PDFProcessor, 'extract_title_from_pdf', noisy_title)
    line = '[7] E. Fanwick, "Slow drift of porous glass sheets," Journal of Synthetic Matter, 2016.'
    pdf = make_pdf('Intro cites [7].', 'References', line)
    extraction_probe.main([str(pdf), '--refs', '7,9'])
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert result['bibliography_found'] is True
    assert result['missing_refs'] == [9]
    assert len(result['references']) == 1
    assert result['references'][0]['entry_number'] == 7
    assert result['references'][0]['source_text'] == line
    assert 'unexpected title extractor output' in output.err


def test_cli_reports_missing_bibliography(make_pdf, capsys):
    pdf = make_pdf('There is no bibliography in this text.')
    extraction_probe.main([str(pdf), '--refs', '7,9'])
    result = json.loads(capsys.readouterr().out)
    assert result['bibliography_found'] is False
    assert result['references'] == []
    assert result['missing_refs'] == [7, 9]


def test_process_stdout_contains_only_json_and_out_writes_it(make_pdf, tmp_path):
    pdf = make_pdf('There is no bibliography in this text.')
    command = [sys.executable, str(SCRIPT), str(pdf), '--refs', '7']
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)['missing_refs'] == [7]
    assert 'Could not find bibliography' in result.stderr
    destination = tmp_path / 'result.json'
    written = subprocess.run([*command, '--out', str(destination)], capture_output=True, text=True, check=True)
    assert not written.stdout
    assert destination.read_text(encoding='utf-8') == result.stdout


@pytest.mark.parametrize('kind', ['missing', 'invalid', 'blank'])
def test_cli_rejects_bad_pdf(kind, make_pdf, tmp_path, capsys):
    pdf = make_pdf() if kind == 'blank' else tmp_path / 'input.pdf'
    if kind == 'invalid':
        pdf.write_bytes(b'Not a PDF.')
    with pytest.raises(SystemExit) as exc:
        extraction_probe.main([str(pdf)])
    assert exc.value.code != 0
    output = capsys.readouterr()
    assert not output.out
    assert str(pdf) in output.err
    if kind != 'missing':
        assert 'no text' in output.err.lower()


@pytest.mark.parametrize('target', ['same', 'hardlink', 'symlink', 'missing-parent'])
def test_cli_rejects_bad_output(target, make_pdf, tmp_path, capsys):
    pdf = make_pdf('Paper without bibliography.')
    original = pdf.read_bytes()
    out = {'same': pdf, 'missing-parent': tmp_path / 'absent' / 'result.json'}.get(
        target, tmp_path / 'alias.pdf',
    )
    if target == 'hardlink':
        out.hardlink_to(pdf)
    if target == 'symlink':
        out.symlink_to(pdf)
    with pytest.raises(SystemExit) as exc:
        extraction_probe.main([str(pdf), '--out', str(out)])
    assert exc.value.code != 0
    output = capsys.readouterr()
    assert not output.out
    assert str(out) in output.err
    assert pdf.read_bytes() == original


@pytest.mark.parametrize('joined', [False, True])
def test_cli_llm_only_receives_selected_entries(joined, make_pdf, no_network, monkeypatch, capsys):
    from refchecker.utils import arxiv_utils

    original_lookup = arxiv_utils.get_arxiv_paper_by_id
    provider = Mock(model='test-model')
    provider.is_available.return_value = True
    provider.extract_references.return_value = [
        'E. Fanwick # Slow drift of porous glass sheets # arXiv:1911.12345 # 1911',
    ]
    configure_provider = Mock(return_value=provider)
    monkeypatch.setattr(extraction_probe, 'configured_llm_provider', configure_provider)
    before = '[7] A. Bertow, "Quiet lattice relaxation," Journal, 2015.'
    after = '[9] G. Hollin, "Thermal memory of coated grains," Journal, 2017.'
    entries = [f'{before} {ARXIV_ENTRY} {after}'] if joined else [before, ARXIV_ENTRY, after]
    pdf = make_pdf('References', *entries)
    extraction_probe.main([str(pdf), '--refs', '8', '--llm', '--llm-config', '42'])
    configure_provider.assert_called_once_with(42)
    provider.extract_references.assert_called_once_with(ARXIV_ENTRY)
    assert arxiv_utils.get_arxiv_paper_by_id is original_lookup
    result = json.loads(capsys.readouterr().out)
    assert result['references'][0]['provenance']['parser'] == 'llm'


def test_ambiguous_inline_label_is_not_sent_to_the_parser():
    checker = Mock(extraction_mode='cascade')
    joined = ENTRIES[0].removesuffix('2015.') + ' ' + ENTRIES[1]
    checker.find_bibliography_section.return_value = joined
    checker._split_numbered_reference_entries.return_value = [joined]
    checker.parse_references.return_value = []
    result = extraction_probe.probe_text(checker, TEXT, numbers=[1])
    checker.parse_references.assert_not_called()
    assert result['missing_refs'] == [1]


def test_ambiguous_defaults_require_explicit_llm_config_id(monkeypatch):
    from backend.database import db
    from refchecker.llm import base

    get_configs = AsyncMock(return_value=[{'id': 42, 'is_default': 1}, {'id': 43, 'is_default': 1}])
    get_by_id = AsyncMock(return_value={'provider': 'openai', 'model': 'test-model'})
    create_provider = Mock()
    monkeypatch.setattr(db, 'get_llm_configs', get_configs)
    monkeypatch.setattr(db, 'get_llm_config_by_id', get_by_id)
    monkeypatch.setattr(base, 'create_llm_provider', create_provider)
    with pytest.raises(ValueError, match='--llm-config'):
        extraction_probe.configured_llm_provider()
    get_by_id.assert_not_called()
    create_provider.assert_not_called()
    assert extraction_probe.configured_llm_provider(43) is create_provider.return_value
    get_by_id.assert_awaited_once_with(43)
    create_provider.assert_called_once_with('openai', {'model': 'test-model'})
