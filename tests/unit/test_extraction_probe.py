"""The extraction probe reports parsed and grounded fields per bibliography entry."""

import importlib.util
from pathlib import Path
from unittest.mock import Mock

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


def test_probe_reports_selected_entries_through_the_production_parser():
    rows = extraction_probe.probe_text(extraction_probe.make_checker(), TEXT, numbers=[2])

    assert len(rows) == 1
    row = rows[0]
    assert row['entry_number'] == 2
    assert row['pdf_page'] == 2
    assert row['source_text'] == ENTRIES[1]
    assert row['fields']['title'] == 'Slow drift of porous glass sheets'
    assert row['fields']['year'] == 2016
    assert row['provenance']['parser']
    assert isinstance(row['provenance']['changes'], list)


def test_probe_parses_every_entry_separately_and_grounds_them_together(monkeypatch):
    grounded = []
    monkeypatch.setattr(extraction_probe, 'ground_pdf_references',
                        lambda references, text, **options: grounded.append((references, options)))
    checker = Mock(extraction_mode='cascade')
    checker.find_bibliography_section.return_value = '\n'.join(ENTRIES)
    checker._split_numbered_reference_entries.return_value = ENTRIES
    checker.parse_references.side_effect = lambda entry: [{
        'title': entry.split('“')[1].split(',”')[0], 'raw_text': entry,
        'extraction_provenance': {'parser': 'regex', 'source_text': entry, 'pdf_page': 4},
    }]

    rows = extraction_probe.probe_text(checker, TEXT, numbers=[3, 1], pdf_path='paper.pdf')

    assert [call.args[0] for call in checker.parse_references.call_args_list] == [ENTRIES[0], ENTRIES[2]]
    references, options = grounded[0]
    assert [reference['entry_number'] for reference in references] == [1, 3]
    assert options['reference_numbers'] == [1, 3]
    assert options['pdf_path'] == 'paper.pdf'
    assert options['bibliography_text'] == '\n'.join(ENTRIES)
    assert [row['entry_number'] for row in rows] == [1, 3]
    assert rows[1]['fields'] == {'title': 'Thermal memory of coated grains'}
    assert rows[1]['pdf_page'] == 4


def test_reference_numbers_are_read_from_a_comma_list():
    assert extraction_probe.parse_numbers('1, 19,43') == [1, 19, 43]
    assert extraction_probe.parse_numbers(None) is None
