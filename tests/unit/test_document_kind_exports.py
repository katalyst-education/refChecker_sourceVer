"""Exports keep the details a thesis, report or patent citation names outside its venue."""

import pytest

from backend import export
from refchecker.utils.bibtex_parser import parse_bibtex_references

THESIS = {'title': 'Quiet flows in lunar dust', 'authors': ['A. Bexter'], 'year': 2003, 'venue': '',
          'type': 'thesis', 'thesis_type': 'phd', 'institution': 'Univ. of Nordstadt'}
MASTER = {**THESIS, 'title': 'Stille Strömungen im Mondstaub', 'year': 2019, 'thesis_type': 'master',
          'institution': 'Hochschule Südfeld'}
DIPLOMA = {**MASTER, 'thesis_type': 'diploma'}
REPORT = {'title': 'Tables of zorp constants', 'authors': ['C. Dorn'], 'year': 1970, 'venue': '',
          'type': 'report', 'institution': 'National Office of Zorps (U.S.)', 'report_number': '31'}
PATENT = {'title': 'A spinning gadget', 'authors': ['E. Fanz'], 'year': 1993, 'venue': '',
          'type': 'patent', 'patent_number': 'US 5,232,871'}


@pytest.mark.parametrize('style', ['plaintext', 'apa', 'mla', 'chicago', 'ieee', 'vancouver'])
@pytest.mark.parametrize('row, detail', [
    (THESIS, 'Ph.D. thesis, Univ. of Nordstadt'),
    (MASTER, "Master's thesis, Hochschule Südfeld"),
    (DIPLOMA, 'Diploma thesis, Hochschule Südfeld'),
    (REPORT, 'National Office of Zorps (U.S.), Tech. Rep. 31'),
    (PATENT, 'Patent US 5,232,871'),
])
def test_text_styles_name_the_document_kind_details(row, detail, style):
    assert detail in export.serialize_reference_as_style(row, style)


def test_cited_line_names_the_document_kind_details():
    assert 'Tech. Rep. 31' in export._citation_data_str(export._cited_ref_data(REPORT))


@pytest.mark.parametrize('row, entry, fields', [
    (THESIS, '@phdthesis', ['school = {Univ. of Nordstadt}']),
    (MASTER, '@mastersthesis', ['school = {Hochschule Südfeld}']),
    (DIPLOMA, '@mastersthesis', ['school = {Hochschule Südfeld}', 'type = {Diploma thesis}']),
    (REPORT, '@techreport', ['institution = {National Office of Zorps (U.S.)}', 'number = {31}']),
    (PATENT, '@misc', ['note = {Patent US 5,232,871}']),
])
def test_bibtex_uses_the_document_kind_entry(row, entry, fields):
    text = export.serialize_reference_as_style(row, 'bibtex')

    assert text.startswith(entry + '{')
    for field in fields:
        assert field in text


def test_identifiers_without_a_document_type_do_not_change_exports():
    row = {**REPORT, 'type': 'other', 'venue': 'Zorp Letters'}

    for style in ('plaintext', 'ieee', 'bibtex'):
        text = export.serialize_reference_as_style(row, style)
        assert 'Tech. Rep.' not in text and 'number = {31}' not in text
    assert export.serialize_reference_as_style(row, 'bibtex').startswith('@article{')


def test_report_number_is_exported_once():
    row = {**REPORT, 'issue': '31'}

    bibtex = export.serialize_reference_as_style(row, 'bibtex')
    assert bibtex.count('number = {31}') == 1
    assert 'no. 31' not in export.serialize_reference_as_style(REPORT, 'ieee')


def test_report_with_its_own_issue_has_one_number_field():
    bibtex = export.serialize_reference_as_style({**REPORT, 'issue': '4'}, 'bibtex')

    assert bibtex.count('number = ') == 1
    assert 'number = {31}' in bibtex


def test_report_issue_without_report_number_stays_an_issue_in_bibtex():
    row = {**REPORT, 'report_number': None, 'issue': '31'}
    rendered = export.serialize_reference_as_style(row, 'bibtex')
    [parsed] = parse_bibtex_references(rendered)

    assert 'number = ' not in rendered
    assert parsed['issue'] == '31' and not parsed.get('report_number')


def test_printed_bibtex_thesis_type_wins_over_the_default():
    row = {**THESIS, 'thesis_type': None, 'bibtex_type': 'phdthesis'}

    assert export.serialize_reference_as_style(row, 'bibtex').startswith('@phdthesis{')


# The extraction keeps a specific parsed type; exports read its general kind.
SPECIFIC = [
    ({**THESIS, 'type': 'phdthesis'}, 'Ph.D. thesis, Univ. of Nordstadt', '@phdthesis', 'school = {Univ. of Nordstadt}'),
    ({**THESIS, 'type': 'PhDThesis', 'thesis_type': None}, 'Ph.D. thesis, Univ. of Nordstadt', '@phdthesis',
     'school = {Univ. of Nordstadt}'),
    ({**MASTER, 'type': 'mastersthesis', 'thesis_type': None}, "Master's thesis, Hochschule Südfeld",
     '@mastersthesis', 'school = {Hochschule Südfeld}'),
    ({**DIPLOMA, 'type': 'mastersthesis'}, 'Diploma thesis, Hochschule Südfeld', '@mastersthesis',
     'type = {Diploma thesis}'),
    ({**THESIS, 'type': 'dissertation', 'thesis_type': None}, 'Thesis, Univ. of Nordstadt', '@mastersthesis',
     'school = {Univ. of Nordstadt}'),
    ({**REPORT, 'type': 'techreport'}, 'National Office of Zorps (U.S.), Tech. Rep. 31', '@techreport',
     'number = {31}'),
]


@pytest.mark.parametrize('row, detail, entry, field', SPECIFIC)
def test_specific_types_keep_the_document_kind_details(row, detail, entry, field):
    for style in ('plaintext', 'apa', 'ieee'):
        assert detail in export.serialize_reference_as_style(row, style)
    assert detail.split(', ')[-1] in export._citation_data_str(export._cited_ref_data(row))
    bibtex = export.serialize_reference_as_style(row, 'bibtex')
    assert bibtex.startswith(entry + '{') and field in bibtex


@pytest.mark.parametrize('kind', ['report', 'techreport'])
@pytest.mark.parametrize('issue', ['31', '4'])
def test_report_text_exports_each_issue_even_when_it_equals_the_report_number(kind, issue):
    row = {**REPORT, 'type': kind, 'issue': issue}

    assert export.serialize_reference_as_style(row, 'bibtex').count('number = {31}') == 1
    for style in ('plaintext', 'ieee'):
        assert f'Tech. Rep. 31, no. {issue}' in export.serialize_reference_as_style(row, style)
    assert f'Tech. Rep. 31, no. {issue}' in export._citation_data_str(export._cited_ref_data(row))


@pytest.mark.parametrize('row, field', [
    ({**THESIS, 'institution': 'Institute of Zorps & Blips'}, r'school = {Institute of Zorps \& Blips}'),
    ({**REPORT, 'institution': 'Office of Zorps & Blips (50% U.S.)'},
     r'institution = {Office of Zorps \& Blips (50\% U.S.)}'),
    ({**REPORT, 'report_number': 'TR_17#2'}, r'number = {TR\_17\#2}'),
    ({**PATENT, 'patent_number': 'US 5,232,871 {B2}'}, r'note = {Patent US 5,232,871 \{B2\}}'),
])
def test_bibtex_escapes_the_document_kind_fields_like_the_web_ui(row, field):
    assert field in export.serialize_reference_as_style(row, 'bibtex')
    # Text styles print the value as cited.
    assert '\\' not in export.serialize_reference_as_style(row, 'ieee')


@pytest.mark.parametrize('snapshots, detail, bibtex_type', [
    ({'cited_metadata': {'type': 'thesis'}}, 'Thesis', 'mastersthesis'),
    ({'cited_metadata': {'type': 'thesis', 'thesis_type': None, 'institution': None}}, 'Thesis', 'mastersthesis'),
    ({'cited_metadata': {}, 'original_reference': THESIS}, None, 'article'),
    ({'cited_metadata': {'type': None}, 'original_reference': THESIS}, None, 'article'),
    ({'original_reference': {'type': 'mastersthesis'}}, "Master's thesis", 'mastersthesis'),
    ({'cited_metadata': None, 'original_reference': {'type': 'mastersthesis'}}, "Master's thesis", 'mastersthesis'),
    ({'cited_metadata': [], 'original_reference': {'type': 'mastersthesis'}}, "Master's thesis", 'mastersthesis'),
    ({'original_reference': {}, 'cited_metadata': None}, None, 'article'),
    ({}, 'Ph.D. thesis, Univ. of Nordstadt', 'phdthesis'),
    ({'cited_metadata': {'type': 'thesis', 'bibtex_type': 'mastersthesis'}}, 'Thesis', 'mastersthesis'),
])
def test_backend_type_fields_use_a_single_cited_snapshot(snapshots, detail, bibtex_type):
    row = {**THESIS, 'bibtex_type': 'phdthesis', **snapshots}
    assert export._document_kind_detail(export._cited_ref_data(row)) == (detail or '')
    assert export.serialize_reference_as_style(row, 'bibtex').startswith(f'@{bibtex_type}{{')


@pytest.mark.parametrize('entry, fields, expected, exported_type', [
    ('techreport', 'institution={Zorp Research Lab}, number={TR-31}',
     {'type': 'techreport', 'institution': 'Zorp Research Lab', 'report_number': 'TR-31'}, 'techreport'),
    ('phdthesis', 'school={Example University}',
     {'type': 'phdthesis', 'institution': 'Example University', 'thesis_type': 'phd'}, 'phdthesis'),
    ('mastersthesis', 'school={Example University}',
     {'type': 'mastersthesis', 'institution': 'Example University', 'thesis_type': 'master'}, 'mastersthesis'),
    ('mastersthesis', 'school={Example University}, type={Diploma thesis}',
     {'type': 'mastersthesis', 'institution': 'Example University', 'thesis_type': 'diploma'}, 'mastersthesis'),
    ('masterthesis', "institution={Example University}, type={Bachelor's thesis}",
     {'type': 'mastersthesis', 'institution': 'Example University', 'thesis_type': 'bachelor'}, 'mastersthesis'),
    ('article', 'journal={Journal of Examples}, number={31}', {'issue': '31', 'number': '31'}, 'article'),
])
def test_bibtex_structured_type_details_survive_import_and_export(entry, fields, expected, exported_type):
    raw = f'@{entry}{{study, title={{A Synthetic Study}}, author={{Jane Doe}}, year={{2020}}, {fields}}}'
    [parsed] = parse_bibtex_references(raw)

    assert parsed['raw_text'] == parsed['extraction_provenance']['source_text'] == raw
    assert parsed['bibtex_type'] == entry
    assert {key: parsed.get(key) for key in expected} == expected
    if entry != 'article':
        assert not parsed.get('issue')
    rendered = export.serialize_reference_as_style(parsed, 'bibtex')
    assert rendered.startswith(f'@{exported_type}{{')
    if entry in {'article', 'techreport'}:
        assert rendered.count('number = ') == 1
    [roundtrip] = parse_bibtex_references(rendered)
    assert {key: roundtrip.get(key) for key in expected} == expected


@pytest.mark.parametrize('entry, fields, details', [
    ('techreport', 'institution={Zorp Research Lab}, number={TR-31}, url={https://arxiv.org/abs/2501.01234}',
     {'institution': 'Zorp Research Lab', 'report_number': 'TR-31'}),
    ('techreport', 'institution={Zorp Research Lab}, number={TR-31}, eprint={2501.01234}',
     {'institution': 'Zorp Research Lab', 'report_number': 'TR-31'}),
    ('phdthesis', 'school={Example University}, url={https://arxiv.org/abs/2501.01234}',
     {'institution': 'Example University', 'thesis_type': 'phd'}),
])
def test_bibtex_report_or_thesis_on_arxiv_keeps_its_lookup_type(entry, fields, details):
    raw = f'@{entry}{{study, title={{A Synthetic Study}}, author={{Jane Doe}}, year={{2020}}, {fields}}}'
    [parsed] = parse_bibtex_references(raw)

    # Verification reads the identifier of an 'arxiv' row from its URL.
    assert parsed['type'] == 'arxiv' and parsed['url'] == 'https://arxiv.org/abs/2501.01234'
    assert parsed['bibtex_type'] == entry
    assert {key: parsed.get(key) for key in details} == details
    expected_detail = 'Tech. Rep. TR-31' if entry == 'techreport' else 'Ph.D. thesis'
    assert expected_detail in export._citation_data_str(export._cited_ref_data(parsed))


# Open: the importer keeps LaTeX source in every field (titles and journals too), and a
# backslash-escaped brace is not balanced BibTeX. A fix belongs in a shared decoder for all fields.
@pytest.mark.xfail(strict=True, reason='BibTeX import does not decode LaTeX escapes')
@pytest.mark.parametrize('row, fields', [
    ({**REPORT, 'institution': 'Research & Development', 'report_number': 'TR_31#2'},
     ('institution', 'report_number')),
    ({**THESIS, 'institution': 'Institute {North'}, ('institution',)),
])
def test_bibtex_document_kind_literal_characters_roundtrip(row, fields):
    rendered = export.serialize_reference_as_style(row, 'bibtex')
    sentinel = '@article{after, title = {A Synthetic Sentinel}}'
    parsed, after = parse_bibtex_references(rendered + '\n' + sentinel)

    assert parsed['raw_text'] == parsed['extraction_provenance']['source_text'] == rendered
    assert after['raw_text'] == sentinel
    assert {field: parsed[field] for field in fields} == {field: row[field] for field in fields}
