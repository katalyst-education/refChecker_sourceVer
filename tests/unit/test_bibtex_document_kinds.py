import pytest

from refchecker.utils.bibtex_parser import parse_bibtex_references


@pytest.mark.parametrize(('eprint', 'expected_type', 'expected_url'), [
    ('', 'techreport', ''),
    ('eprint = {2401.01234v2},', 'arxiv', 'https://arxiv.org/abs/2401.01234'),
])
def test_report_keeps_type_details_alongside_normalized_bibtex(eprint, expected_type, expected_url):
    raw = r'''@techreport{fixture,
        author = "M\"uller, Kai",
        title = {{GPU} Caf{\'e} Study},
        institution = "Institut f{\"u}r Daten",
        number = {TR-007},
        ''' + eprint + '\n}'
    [reference] = parse_bibtex_references(raw)
    assert reference['type'] == expected_type
    assert reference['url'] == expected_url
    assert reference['bibtex_type'] == 'techreport'
    assert reference['report_number'] == 'TR-007'
    assert not reference.get('issue')
    assert reference['title'] == 'GPU Café Study'
    assert reference['authors'] == ['Müller, Kai']
    assert reference['institution'] == 'Institut für Daten'
    assert reference['raw_text'] == raw


def test_thesis_keeps_specific_label_and_normalized_school():
    [reference] = parse_bibtex_references(r'''@masterthesis{fixture,
        title = {Fixture},
        type = {Diplomarbeit},
        school = {Universit{\"a}t f{\"u}r Daten},
        institution = {Fallback institution},
    }''')
    assert reference['type'] == 'mastersthesis'
    assert reference['thesis_type'] == 'diploma'
    assert reference['institution'] == 'Universität für Daten'
