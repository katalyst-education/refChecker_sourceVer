"""LaTeX text escapes in a .bib file are literal characters, not markup."""

import pytest

from refchecker.utils.bibtex_parser import parse_bibtex_references

# A synthetic file in the shape reference managers export.
REPRESENTATIVE = r'''
@article{hulm2025,
  author  = {Hulm, Gesa and M{\"u}ller, Jan},
  title   = {Learning blips \& bleeps: a 50\% faster {Zorp} method for snake\_case data},
  journal = {Journal of Zorp \& Quill Studies},
  volume  = {12},
  number  = {3},
  pages   = {1--20},
  year    = {2025},
}

@techreport{bexter2003,
  author      = {Bexter, A.},
  title       = {Costs below \$5 per unit},
  institution = {Research \& Development, Institute \{North\}},
  number      = {TR\_31\#2},
  year        = {2003},
}

@inproceedings{open2024,
  author    = "Quill, Edm",
  title     = "An open brace \{ in a quoted title",
  booktitle = {Proceedings of the Zorp Conference \textbackslash{} Workshop},
  year      = 2024,
}

@phdthesis{north1999,
  author = {North, I.},
  title  = {Sets written as \{a, b},
  school = {Institute \{North},
  year   = {1999},
}

@article{after2020,
  author = {Doe, Jane},
  title  = {A Synthetic Sentinel},
  journal = {Zorp Letters},
  year   = {2020},
}
'''


def _rows():
    return {row['title']: row for row in parse_bibtex_references(REPRESENTATIVE)}


def test_every_entry_of_a_representative_file_is_imported():
    assert len(parse_bibtex_references(REPRESENTATIVE)) == 5


def test_text_escapes_are_decoded_in_titles_and_containers():
    rows = _rows()

    article = rows['Learning blips & bleeps: a 50% faster Zorp method for snake_case data']
    assert article['journal'] == 'Journal of Zorp & Quill Studies'
    assert article['authors'] == ['Hulm, Gesa', 'Müller, Jan']
    assert 'Costs below $5 per unit' in rows
    assert rows['An open brace { in a quoted title']['journal'] == 'Proceedings of the Zorp Conference \\ Workshop'


def test_report_details_keep_their_literal_characters():
    report = _rows()['Costs below $5 per unit']

    assert report['institution'] == 'Research & Development, Institute {North}'
    assert report['report_number'] == 'TR_31#2'


def test_an_escaped_unbalanced_brace_neither_drops_the_entry_nor_the_next_one():
    rows = _rows()

    assert rows['Sets written as {a, b']['institution'] == 'Institute {North'
    assert rows['A Synthetic Sentinel']['year'] == 2020


def test_source_text_stays_as_typed():
    report = _rows()['Costs below $5 per unit']

    assert r'number      = {TR\_31\#2}' in report['raw_text']


@pytest.mark.parametrize('typed, read', [
    (r'A line\\& a break', r'A line\\& a break'),
    (r'Energy $E_0$ of a blip', 'Energy $E_0$ of a blip'),
    (r'The \textbf{bold} blip', r'The \textbf{bold} blip'),
    (r'Tilde \textasciitilde{} and caret \textasciicircum{}', 'Tilde ~ and caret ^'),
])
def test_other_latex_is_left_as_typed(typed, read):
    [row] = parse_bibtex_references('@article{k, author={Doe, Jane}, journal={' + typed + '}, title={T}, year={2020}}')

    assert row['journal'] == read


# BibTeX itself counts braces without regard to backslashes, so such entries are balanced.
@pytest.mark.parametrize('first', [
    r'@misc{a, title={First}, note={Stored at C:\docs\}, year={2020}}',
    r'@misc{a, title={First {\} x}, year={2020}}',
    r'@article{a, title={First}, file={:C\:/lib/\}, year={2020}}',
])
def test_backslash_before_a_closing_brace_keeps_the_entry_and_the_next_one(first):
    rows = parse_bibtex_references(first + '\n@misc{b, title={Second}, year={2021}}')

    assert [(row['title'].split()[0], row['year']) for row in rows] == [('First', 2020), ('Second', 2021)]
