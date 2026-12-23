#!/usr/bin/env python3
"""Unit tests for PDF processing helpers."""

import unittest

from refchecker.services.pdf_processor import PDFProcessor


class TestPDFProcessor(unittest.TestCase):
    def setUp(self):
        self.processor = PDFProcessor()

    def test_extract_title_skips_usenix_cover_page_boilerplate(self):
        first_page_text = """
This paper is included in the Proceedings of the
30th USENIX Security Symposium.
August 11-13, 2021
978-1-9391 33-24-3
Open access to the Proceedings of the
30th USENIX Security Symposium
is sponsored by USENIX.
Android SmartTVs Vulnerability Discovery via
Log-Guided Fuzzing
Yousra Aafer, University of Waterloo; Wei You, Renmin University of China;
Yi Sun, Yu Shi, and Xiangyu Zhang, Purdue University; Heng Yin, UC Riverside
https://www.usenix.org/conference/usenixsecurity21/presentation/aafer
"""

        title = self.processor._extract_title_from_text(first_page_text)

        self.assertEqual(
            title,
            "Android SmartTVs Vulnerability Discovery via Log-Guided Fuzzing",
        )

    def test_extract_title_continues_wrapped_line_ending_in_against(self):
        # Regression: titles wrapping after a preposition like "Against" were
        # truncated because "against" (and several other common prepositions)
        # were missing from the continuation-word allowlist, so the second
        # physical line of the title was dropped.
        first_page_text = """
Fool's Gold: Defensive Deception Against
Coordinated Cyber-Physical Attacks

Jane Doe, Some University
"""

        title = self.processor._extract_title_from_text(first_page_text)

        self.assertEqual(
            title,
            "Fool's Gold: Defensive Deception Against Coordinated Cyber-Physical Attacks",
        )



# --- Title from the largest font block on the first page -------------------

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest


def _line(text, top, size):
    return {'text': text, 'top': top, 'bottom': top + size, 'x0': 72, 'x1': 500,
            'chars': [{'text': character, 'size': size} for character in text]}


class _FakePage:
    height = 792

    def __init__(self, lines, error=None):
        self._lines, self._error = lines, error

    def extract_text_lines(self, **_):
        if self._error:
            raise self._error
        return self._lines

    def extract_text(self):
        return '\n'.join(line['text'] for line in self._lines)


@contextmanager
def _pdf(tmp_path, lines, *, metadata_title=None, error=None, plain_text=None):
    path = tmp_path / 'paper.pdf'
    path.write_bytes(b'%PDF-1.4')
    plumber = MagicMock()
    plumber.__enter__.return_value.pages = [_FakePage(lines, error)]
    reader = MagicMock()
    reader.metadata = {'/Title': metadata_title} if metadata_title else {}
    reader.pages = [MagicMock(extract_text=MagicMock(
        return_value=plain_text if plain_text is not None else '\n'.join(line['text'] for line in lines)))]
    with patch('pdfplumber.open', return_value=plumber), patch('pypdf.PdfReader', return_value=reader):
        yield str(path)


TITLE_LINES = [
    _line('Thin Porous Coatings for', 120, 24),
    _line('Quiet Lattice Relaxation in', 149, 24),
    _line('Layered Synthetic Foams', 178, 24),
]


def test_three_line_title_stops_at_a_smaller_thesis_line(tmp_path):
    lines = TITLE_LINES + [_line('Dissertation submitted for the degree of Doctor of Science', 240, 14)]
    with _pdf(tmp_path, lines) as path:
        title = PDFProcessor().extract_title_from_pdf(path)
    assert title == 'Thin Porous Coatings for Quiet Lattice Relaxation in Layered Synthetic Foams'


def test_smaller_subtitle_is_not_part_of_the_title(tmp_path):
    lines = [_line('Slow Drift of Porous Glass Sheets', 150, 20),
             _line('A Study of Annealed Microstructures', 178, 14)]
    with _pdf(tmp_path, lines) as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Slow Drift of Porous Glass Sheets'


def test_author_line_directly_below_is_excluded(tmp_path):
    lines = [_line('Thermal Memory of Coated Grains', 150, 18),
             _line('Ada Bertow and Carl Dunsel', 172, 12)]
    with _pdf(tmp_path, lines) as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Thermal Memory of Coated Grains'


def test_larger_journal_header_is_skipped_for_the_next_block(tmp_path):
    lines = [_line('Journal of Synthetic Matter', 40, 28),
             _line('Thermal Memory of Coated Grains', 150, 18),
             _line('Ada Bertow and Carl Dunsel', 172, 12)]
    with _pdf(tmp_path, lines) as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Thermal Memory of Coated Grains'


@pytest.mark.parametrize('metadata_title', [None, 'Thermal Memory'])
@pytest.mark.parametrize('boundary', [
    'Authors: Ada Bertow, Carl Dunsel, and Eve Fanwick',
    'Authors: Ada M. Bertow',
    'A. Bertow and C. Dunsel',
    'Department of Synthetic Materials',
    'Ada Bertow, Northbridge University',
])
def test_same_size_byline_or_affiliation_ends_title(tmp_path, metadata_title, boundary):
    lines = [_line('Thermal Memory', 100, 18),
             _line('of Coated Grains', 122, 18),
             _line(boundary, 144, 18)]
    with _pdf(tmp_path, lines, metadata_title=metadata_title, plain_text='') as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Thermal Memory of Coated Grains'


@pytest.mark.parametrize('continuation', [
    'Heat Flow and Mass Transfer',
    'Heat Flow, Mass Transfer, and Phase Change',
])
def test_title_case_list_is_not_enough_to_detect_a_byline(tmp_path, continuation):
    lines = [_line('Experiments on', 100, 18), _line(continuation, 122, 18)]
    with _pdf(tmp_path, lines, plain_text='') as path:
        assert PDFProcessor().extract_title_from_pdf(path) == f'Experiments on {continuation}'


def test_same_size_journal_header_separates_title_blocks(tmp_path):
    lines = [_line('Notes on Granular Media', 78, 18),
             _line('Journal of Synthetic Matter', 100, 18),
             _line('Thermal Memory of Coated Grains', 122, 18)]
    with _pdf(tmp_path, lines[1:], plain_text='') as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Thermal Memory of Coated Grains'
    with _pdf(tmp_path, lines, plain_text='') as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Notes on Granular Media'


@pytest.mark.parametrize('title', ['Numbering Schemes for Porous Lattices', 'Volume Effects in Porous Lattices'])
def test_title_words_do_not_trigger_header_rules(tmp_path, title):
    with _pdf(tmp_path, [_line(title, 100, 18)]) as path:
        assert PDFProcessor().extract_title_from_pdf(path) == title
    assert PDFProcessor()._extract_title_from_text(title) == title


def test_block_in_the_lower_half_or_too_long_is_not_a_title(tmp_path):
    lines = [_line('Thermal Memory of Coated Grains', 150, 18),
             _line('A large figure caption far down', 600, 30)]
    with _pdf(tmp_path, lines) as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Thermal Memory of Coated Grains'


def test_plausible_metadata_title_has_precedence(tmp_path):
    with _pdf(tmp_path, TITLE_LINES, metadata_title='Porous Coatings and Relaxation in Foams') as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Porous Coatings and Relaxation in Foams'


def test_metadata_title_that_is_a_prefix_of_the_font_block_yields_the_block(tmp_path):
    with _pdf(tmp_path, TITLE_LINES, metadata_title='Thin Porous Coatings for Quiet') as path:
        title = PDFProcessor().extract_title_from_pdf(path)
    assert title == 'Thin Porous Coatings for Quiet Lattice Relaxation in Layered Synthetic Foams'


@pytest.mark.parametrize('layout_title, expected', [
    ('Graph Modeling with Porous Lattices', 'Graph Model'),
    ('Graph Model: Porous Lattices', 'Graph Model: Porous Lattices'),
])
def test_metadata_prefix_must_end_at_a_word_boundary(tmp_path, layout_title, expected):
    with _pdf(tmp_path, [_line(layout_title, 100, 18)], metadata_title='Graph Model') as path:
        assert PDFProcessor().extract_title_from_pdf(path) == expected


@pytest.mark.parametrize('lines, error', [
    ([], None),
    (TITLE_LINES, RuntimeError('broken font')),
    (None, None),
    ([{**TITLE_LINES[0], 'top': None}], None),
])
@pytest.mark.parametrize('metadata_title', [None, 'A Valid Metadata Title'])
def test_unavailable_layout_preserves_metadata_or_plain_text(tmp_path, lines, error, metadata_title):
    text = 'Slow Drift of Porous Glass Sheets\nAda Bertow, Carl Dunsel and Eve Fanwick'
    with _pdf(tmp_path, lines, error=error, plain_text=text, metadata_title=metadata_title) as path:
        assert PDFProcessor().extract_title_from_pdf(path) == (metadata_title or 'Slow Drift of Porous Glass Sheets')

def test_widely_spaced_title_lines_stay_together_but_distant_lines_do_not(tmp_path):
    spaced = [_line('Thin Porous Coatings for', 60, 25), _line('Quiet Lattice Relaxation', 98, 25)]
    distant = [_line('Thermal Memory of Coated Grains', 60, 18), _line('Index of Symbols Used Here', 130, 18)]
    with _pdf(tmp_path, spaced) as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Thin Porous Coatings for Quiet Lattice Relaxation'
    with _pdf(tmp_path, distant) as path:
        assert PDFProcessor().extract_title_from_pdf(path) == 'Thermal Memory of Coated Grains'


if __name__ == '__main__':
    unittest.main()
