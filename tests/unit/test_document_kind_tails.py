"""Thesis, report, patent and preprint markers in a citation tail describe the work."""

import pytest

from refchecker.utils.biblatex_parser import parse_biblatex_entry_content
from refchecker.utils.extraction_quality import ground_pdf_references
from refchecker.utils.text_normalization import split_title_work_notes, title_thesis_type


def _regex_row(number, content):
    row = parse_biblatex_entry_content(str(number), content)
    ground_pdf_references([row], '', bibliography_text=f'[{number}] {content}')
    return row


def _llm_row(number, content, **fields):
    row = {'entry_number': number, 'authors': ['A. Bexter'], **fields}
    ground_pdf_references([row], '', bibliography_text=f'[{number}] {content}', extraction_mode='llm-only')
    return row


def _repaired(row, field):
    return [repair for repair in row['extraction_provenance'].get('repairs', []) if repair['field'] == field]


THESES = [
    ('A. Bexter, “Quiet flows in lunar dust,” Ph.D. dissertation, Univ. of Nordstadt, Nordstadt, 2003.',
     'Quiet flows in lunar dust', 'phd', 'Univ. of Nordstadt', 'Ph.D. dissertation, Univ. of Nordstadt'),
    ('A. Bexter, “Stille Strömungen im Mondstaub,” Dissertation, Universität Nordstadt, 2003. '
     'https://example.org/diss/17', 'Stille Strömungen im Mondstaub', 'phd', 'Universität Nordstadt',
     'Dissertation, Universität Nordstadt'),
    ("A. Bexter, “Quiet flows in lunar dust,” Master's thesis, Quellbach Institute of Zorps, 2019, unpublished.",
     'Quiet flows in lunar dust', 'master', 'Quellbach Institute of Zorps', "Master's thesis, Quellbach Institute of Zorps"),
    ('A. Bexter, “Stille Strömungen im Mondstaub,” Masterarbeit, Hochschule Südfeld, Südfeld, 2019, unveröffentlicht.',
     'Stille Strömungen im Mondstaub', 'master', 'Hochschule Südfeld', 'Masterarbeit, Hochschule Südfeld'),
    ('A. Bexter, “Stille Strömungen im Mondstaub,” Diplomarbeit, Technische Hochschule Ostfeld, 1998.',
     'Stille Strömungen im Mondstaub', 'diploma', 'Technische Hochschule Ostfeld', 'Diplomarbeit'),
    ('A. Bexter, “Stille Strömungen im Mondstaub,” Bachelorarbeit, Hochschule Südfeld, 2021.',
     'Stille Strömungen im Mondstaub', 'bachelor', 'Hochschule Südfeld', 'Bachelorarbeit, Hochschule Südfeld'),
]


@pytest.mark.parametrize('content, title, thesis_type, institution, _', THESES)
def test_regex_thesis_tail_sets_type_and_institution(content, title, thesis_type, institution, _):
    row = _regex_row(1, content)

    assert row['title'] == title
    assert row['type'] == 'thesis'
    assert row['thesis_type'] == thesis_type
    assert row['institution'] == institution
    assert not row.get('venue') and not row.get('journal')
    assert row['year'] in (1998, 2003, 2019, 2021)
    assert row['raw_text'] == f'[1] {content}'
    assert row['extraction_provenance']['source_text'] == f'[1] {content}'
    assert _repaired(row, 'type') and _repaired(row, 'institution')


@pytest.mark.parametrize('content, title, thesis_type, institution, llm_venue', THESES)
def test_llm_thesis_venue_with_only_type_text_is_removed(content, title, thesis_type, institution, llm_venue):
    row = _llm_row(1, content, title=title, venue=llm_venue, journal=llm_venue, year=2003, type='other')

    assert row['type'] == 'thesis'
    assert row['thesis_type'] == thesis_type
    assert row['institution'] == institution
    assert row['venue'] == '' and row['journal'] == ''
    assert [repair['before'] for repair in _repaired(row, 'venue')] == [llm_venue]


REPORTS = [
    ('C. Dorn, “Tables of zorp constants,” National Office of Zorps (U.S.), Tech. Rep. 31, 1970.',
     'National Office of Zorps (U.S.)', '31', 'National Office of Zorps (U.S.), Tech. Rep. 31'),
    ('C. Dorn, “Tables of zorp constants,” Technical Report TR-2004-17, Quellbach Institute, 2004. '
     '[Online]. Available: https://example.org/tr17', 'Quellbach Institute', 'TR-2004-17', 'Technical Report TR-2004-17'),
    ('C. Dorn, “Tabellen der Zorpkonstanten,” Amt für Zorpwesen, Technischer Bericht Nr. 12, 1985.',
     'Amt für Zorpwesen', '12', 'Amt für Zorpwesen, Technischer Bericht Nr. 12'),
]


@pytest.mark.parametrize('content, institution, number, _', REPORTS)
def test_regex_report_tail_sets_type_institution_and_number(content, institution, number, _):
    row = _regex_row(2, content)

    assert row['type'] == 'report'
    assert row['institution'] == institution
    assert row['report_number'] == number
    assert not row.get('venue') and not row.get('journal')
    assert row['year'] in (1970, 1985, 2004)


@pytest.mark.parametrize('content, institution, number, llm_venue', REPORTS)
def test_llm_report_venue_with_only_type_text_is_removed(content, institution, number, llm_venue):
    title = content.split('“')[1].split(',”')[0]
    row = _llm_row(2, content, title=title, venue=llm_venue, year=1970)

    assert row['type'] == 'report'
    assert row['institution'] == institution
    assert row['report_number'] == number
    assert row['venue'] == ''


PATENTS = [
    ('E. Fanz, “A spinning gadget,” Aug. 3 1993, uS Patent 5,232,871.', 'US 5,232,871', 1993, 'US Patent 5,232,871'),
    ('E. Fanz, “Drehvorrichtung für Zorps,” DE Patent 10 2004 012 345 B4, 12. Mai 2005. https://example.org/p1',
     'DE 10 2004 012 345 B4', 2005, 'DE Patent 10 2004 012 345 B4'),
]


@pytest.mark.parametrize('content, number, year, _', PATENTS)
def test_regex_patent_tail_sets_type_and_number(content, number, year, _):
    row = _regex_row(3, content)

    assert row['type'] == 'patent'
    assert row['patent_number'] == number
    assert row['year'] == year
    assert not row.get('venue') and not row.get('journal')
    assert 'Patent' in row['raw_text']


@pytest.mark.parametrize('content, number, year, llm_venue', PATENTS)
def test_llm_patent_venue_with_only_type_text_is_removed(content, number, year, llm_venue):
    title = content.split('“')[1].split(',”')[0]
    row = _llm_row(3, content, title=title, venue=llm_venue, year=year, type='non-arxiv')

    assert row['type'] == 'patent'
    assert row['patent_number'] == number
    assert row['venue'] == ''


PREPRINT = ('G. Hulm, “Learning blips,” arXiv preprint, 2025. [Online]. Available: '
            'https://arxiv.org/abs/2501.01234')


def test_regex_arxiv_preprint_tail_uses_arxiv_venue():
    row = _regex_row(4, PREPRINT)

    assert row['venue'] == 'arXiv'
    assert row['type'] == 'arxiv'
    assert row['arxiv_id'] == '2501.01234'


def test_llm_arxiv_preprint_venue_is_normalized():
    row = _llm_row(4, PREPRINT, title='Learning blips', venue='arXiv preprint', year=2025, type='other',
                   url='https://arxiv.org/abs/2501.01234')

    assert row['venue'] == 'arXiv'
    assert row['type'] == 'arxiv'
    assert _repaired(row, 'venue')


def test_arxiv_type_is_only_set_with_an_arxiv_url():
    # Verification reads the arXiv identifier from reference['url'] for type 'arxiv'.
    row = _llm_row(4, PREPRINT, title='Learning blips', venue='arXiv preprint', year=2025, type='other',
                   arxiv_id='2501.01234')

    assert row['venue'] == 'arXiv'
    assert row['type'] == 'other' or 'arxiv.org/' in (row.get('url') or '')


def test_arxiv_preprint_without_identifier_keeps_printed_venue():
    content = 'G. Hulm, “Learning blips,” arXiv preprint, 2025.'
    row = _llm_row(4, content, title='Learning blips', venue='arXiv preprint', year=2025, type='other')

    assert row['venue'] == 'arXiv preprint'
    assert row['type'] == 'other'


def test_specific_parsed_type_is_never_overwritten():
    content = THESES[0][0]
    row = _llm_row(1, content, title='Quiet flows in lunar dust', venue='Zorp Letters', year=2003, type='article')

    assert row['type'] == 'article'
    assert row['venue'] == 'Zorp Letters'
    assert row['extraction_provenance']['review']['type'] == {'parsed': 'article', 'source': 'thesis'}


@pytest.mark.parametrize('content, venue', [
    ('H. Ivo, “A thesis on patent reports,” Journal of Zorp Studies, vol. 3, pp. 1–9, 2001.',
     'Journal of Zorp Studies'),
    ('H. Ivo, “Notes on zorps,” Journal of Patent Law, vol. 12, no. 2, pp. 5–9, 1999.', 'Journal of Patent Law'),
    ('H. Ivo, “Zorp tables,” Proceedings of the Quellbach Workshop, Technical Report Series 5, pp. 3–8, 2001.',
     'Proceedings of the Quellbach Workshop, Technical Report Series 5'),
    ('H. Ivo, “Zorp tables,” Proceedings of the Quellbach Workshop, Tech. Rep. 12, 2001.', None),
])
def test_journal_and_proceedings_tails_are_not_document_types(content, venue):
    row = _regex_row(5, content)

    assert row['type'] in ('other', 'non-arxiv')
    assert not {'thesis_type', 'institution', 'report_number', 'patent_number'} & row.keys()
    if venue is not None:
        assert (row.get('venue') or row.get('journal')) == venue


@pytest.mark.parametrize('title, thesis_type, bare', [
    ('Quiet flows in lunar dust (Ph.D. thesis)', 'phd', 'Quiet flows in lunar dust'),
    ('Quiet flows in lunar dust (doctoral dissertation)', 'phd', 'Quiet flows in lunar dust'),
    ("Quiet flows in lunar dust (Master's thesis)", 'master', 'Quiet flows in lunar dust'),
    ('Stille Strömungen im Mondstaub (Dissertation)', 'phd', 'Stille Strömungen im Mondstaub'),
    ('Stille Strömungen im Mondstaub (Masterarbeit)', 'master', 'Stille Strömungen im Mondstaub'),
    ('Stille Strömungen im Mondstaub (Diplomarbeit)', 'diploma', 'Stille Strömungen im Mondstaub'),
    ('Stille Strömungen im Mondstaub (Bachelorarbeit)', 'bachelor', 'Stille Strömungen im Mondstaub'),
    ('Surface studies of zorps (a thesis in two parts)', '', 'Surface studies of zorps (a thesis in two parts)'),
    ('A thesis on zorps', '', 'A thesis on zorps'),
])
def test_title_thesis_label_names_the_thesis_type(title, thesis_type, bare):
    assert title_thesis_type(title) == thesis_type
    assert split_title_work_notes(title) == (bare, '')


def test_regex_title_thesis_label_types_the_work():
    content = 'A. Bexter, “Quiet flows in lunar dust (Ph.D. thesis),” Univ. of Nordstadt, 2003.'
    row = _regex_row(6, content)

    assert row['title'] == 'Quiet flows in lunar dust'
    assert row['type'] == 'thesis'
    assert row['thesis_type'] == 'phd'
    assert row['raw_text'] == f'[6] {content}'


def test_llm_row_takes_thesis_type_from_the_printed_title_label():
    content = 'A. Bexter, “Stille Strömungen im Mondstaub (Masterarbeit),” Hochschule Südfeld, 2019.'
    row = _llm_row(6, content, title='Stille Strömungen im Mondstaub', year=2019, type='other')

    assert row['type'] == 'thesis'
    assert row['thesis_type'] == 'master'
    assert _repaired(row, 'type') and _repaired(row, 'thesis_type')


def test_title_thesis_label_keeps_a_specific_parsed_type():
    content = 'A. Bexter, “Quiet flows in lunar dust (Ph.D. thesis),” Univ. of Nordstadt, 2003.'
    row = _llm_row(6, content, title='Quiet flows in lunar dust', year=2003, type='book')

    assert row['type'] == 'book'
    assert 'thesis_type' not in row
    assert row['extraction_provenance']['review']['type'] == {'parsed': 'book', 'source': 'thesis'}


@pytest.mark.parametrize('candidate, status', [
    ({'type': 'dissertation'}, 'compatible'),
    ({'type': 'journal-article'}, 'incompatible'),
    ({}, 'unknown'),
])
def test_a_typed_thesis_is_compared_with_the_candidate_type(candidate, status):
    from refchecker.utils.candidate_identity import assess_document_type_compatibility

    row = _regex_row(1, THESES[0][0])
    assert assess_document_type_compatibility(row, candidate)['status'] == status


@pytest.mark.parametrize('kind', ['report', 'patent'])
def test_report_and_patent_types_leave_type_comparison_unknown(kind):
    from refchecker.utils.candidate_identity import assess_document_type_compatibility

    assert assess_document_type_compatibility({'type': kind}, {'type': 'journal-article'})['status'] == 'unknown'


def test_container_after_a_thesis_marker_is_not_a_place():
    from refchecker.utils.publication_fields import classify_document_tail

    printed = classify_document_tail(', Ph.D. thesis, Univ. of Nordstadt, Journal of Zorp Law, 2001.')

    assert printed.kind == 'thesis'
    assert printed.fields == {'thesis_type': 'phd', 'institution': 'Univ. of Nordstadt'}
    assert not printed.type_only


@pytest.mark.parametrize('tail', [
    ', Ph.D. thesis, Journal of Zorp Law, 2001.',
    ', Master\'s thesis, Proceedings of the Quellbach Workshop, 2001.',
])
def test_a_container_is_never_the_issuing_body(tail):
    from refchecker.utils.publication_fields import classify_document_tail

    printed = classify_document_tail(tail)

    assert 'institution' not in printed.fields
    assert not printed.type_only


def test_llm_thesis_venue_beside_a_printed_container_keeps_the_venue():
    content = 'H. Ivo, “Notes on zorps,” Ph.D. thesis, Univ. of Nordstadt, Journal of Zorp Law, 2001.'
    row = _llm_row(7, content, title='Notes on zorps', venue='Journal of Zorp Law', year=2001, type='other')

    assert row['venue'] == 'Journal of Zorp Law'
    assert not _repaired(row, 'venue')


def test_llm_type_fallback_is_blocked_by_a_printed_container():
    # The tail names a journal; an LLM venue that only names a thesis contradicts it.
    content = 'H. Ivo, “Notes on zorps,” Journal of Zorp Law, vol. 12, pp. 5–9, 1999.'
    row = _llm_row(7, content, title='Notes on zorps', venue='Ph.D. thesis', year=1999, type='other')

    assert row['type'] == 'other'
    assert 'thesis_type' not in row
    assert row['venue'] == 'Ph.D. thesis'


@pytest.mark.parametrize('tail, number', [
    (', Tech. Rep. No. 31, 1970.', '31'),
    (', Amt für Zorpwesen, Technischer Bericht Nr. 12, 1985.', '12'),
    (', Quellbach Lab, Technical Report Number 7, 1999.', '7'),
])
def test_report_number_is_not_an_issue(tail, number):
    from refchecker.utils.publication_fields import classify_document_tail, parse_publication_tail

    fields, ambiguous = parse_publication_tail(tail, quoted=True)

    assert 'issue' not in fields and 'issue' not in ambiguous
    assert classify_document_tail(tail).fields['report_number'] == number


def test_regex_report_with_number_label_has_no_issue():
    row = _regex_row(8, 'C. Dorn, “Tables of zorp constants,” Quellbach Lab, Tech. Rep. No. 31, 1970.')

    assert row['type'] == 'report'
    assert row['report_number'] == '31'
    assert not row.get('issue')


@pytest.mark.parametrize('marker, issue', [('Tech. Rep. No. 31', None), ('Tech. Rep. 31, no. 31', '31')])
def test_report_issue_requires_its_own_printed_locator(marker, issue):
    content = f'C. Dorn, “Tables of zorp constants,” Quellbach Lab, {marker}, 1970.'
    regex = _regex_row(8, content)
    llm = _llm_row(8, content, title='Tables of zorp constants', authors=['C. Dorn'], issue='31')

    for row in (regex, llm):
        assert row['type'] == 'report' and row['report_number'] == '31'
        assert (row.get('issue') or None) == issue
        assert row['extraction_provenance']['source_text'] == f'[8] {content}'


def test_parsed_issue_repeating_the_report_number_is_not_a_different_printed_issue():
    content = 'C. Dorn, “Tables of zorp constants,” Quellbach Lab, Tech. Rep. 31, no. 4, 1970.'
    llm = _llm_row(8, content, title='Tables of zorp constants', authors=['C. Dorn'], issue='31')

    # The source prints issue 4; the parsed 31 only repeats the report number.
    assert llm['report_number'] == '31' and not llm.get('issue')
    assert llm['extraction_provenance']['review']['issue'] == {'parsed': '31', 'source': '4'}
    assert _regex_row(8, content)['issue'] == '4'


@pytest.mark.parametrize('tail, number', [
    (', Technical Report TR-12.34, 2004.', 'TR-12.34'),
    (', Quellbach Lab, Tech. Rep. 2004/17.3, 2004.', '2004/17.3'),
    (', Quellbach Lab, Tech. Rep. 31.', '31'),
])
def test_report_number_is_read_as_a_whole_token(tail, number):
    from refchecker.utils.publication_fields import classify_document_tail

    assert classify_document_tail(tail).fields['report_number'] == number


@pytest.mark.parametrize('content, institution', [
    ('A. Bexter, “Quiet flows in lunar dust,” Ph.D. dissertation, Universit"at Nordstadt, 2003.',
     'Universität Nordstadt'),
    ('A. Bexter, “Quiet flows in lunar dust,” Ph.D. dissertation, Universit\\"at Nordstadt, 2003.',
     'Universität Nordstadt'),
    ('C. Dorn, “Tables of zorp constants,” Na-\ntional Office of Zorps, Tech. Rep. 31, 1970.',
     'National Office of Zorps'),
    ('C. Dorn, “Tables of zorp constants,” Quellbach-\nZorp Institute, Tech. Rep. 31, 1970.',
     'Quellbach-Zorp Institute'),
])
def test_institution_gets_the_venue_glue_and_wrap_normalization(content, institution):
    for row in (_regex_row(9, content),
                _llm_row(9, content, title=content.split('“')[1].split(',”')[0], year=1970, type='other')):
        assert row['institution'] == institution
        assert row['extraction_provenance']['source_text'] == f'[9] {content}'


@pytest.mark.parametrize('content', [
    'E. Fanz, “A spinning gadget,” Aug. 3 1993, uS Pat-\nent 5,232,871.',
    'E. Fanz, “A spinning gadget,” Aug. 3 1993, uS\nPatent 5,232,871.',
])
def test_wrapped_patent_marker_names_the_number(content):
    for row in (_regex_row(10, content),
                _llm_row(10, content, title='A spinning gadget', year=1993, type='patent')):
        assert row['type'] == 'patent'
        assert row['patent_number'] == 'US 5,232,871'


@pytest.mark.parametrize('content', [
    'A. Bexter, “Quiet flows in lunar dust (ph. d. thesis),” Quellbach Institute, 2007.',
    'A. Bexter, “Quiet flows in lunar dust (ph. d.\nthesis),” Quellbach Institute, 2007.',
    'A. Bexter, “Quiet flows in lunar dust (ph. d. the-\nsis),” Quellbach Institute, 2007.',
    'A. Bexter, “Quiet flows in lunar dust,” Ph. D. the-\nsis, Quellbach Institute, 2007.',
])
def test_spaced_and_wrapped_phd_labels_name_the_thesis_type(content):
    for row in (_regex_row(11, content),
                _llm_row(11, content, title='Quiet flows in lunar dust', year=2007, type='thesis')):
        assert row['type'] == 'thesis'
        assert row['thesis_type'] == 'phd'
        assert row['title'] == 'Quiet flows in lunar dust'


@pytest.mark.parametrize('llm_title', [
    'Quiet flows in lunar dust (ph. d. thesis)',
    'Quiet flows in lunar dust (Ph.D. thesis)',
])
def test_llm_title_drops_the_thesis_label_the_source_prints(llm_title):
    content = 'A. Bexter, “Quiet flows in lunar dust (ph. d. thesis),” Quellbach Institute, 2007.'
    row = _llm_row(13, content, title=llm_title, year=2007, type='other')

    assert row['title'] == 'Quiet flows in lunar dust'
    assert row['thesis_type'] == 'phd'
    assert [repair['before'] for repair in _repaired(row, 'title')] == [llm_title]
    assert 'title' not in row['extraction_provenance'].get('review', {})
    assert row['extraction_provenance']['source_text'] == f'[13] {content}'


def test_llm_title_keeps_a_label_the_source_does_not_print():
    content = 'A. Bexter, “Quiet flows in lunar dust,” Quellbach Institute, 2007.'
    row = _llm_row(14, content, title='Quiet flows in lunar dust (Ph.D. thesis)', year=2007, type='other')

    assert row['title'] == 'Quiet flows in lunar dust (Ph.D. thesis)'
    assert not _repaired(row, 'title')


def test_wrapped_title_label_is_split_from_the_title():
    assert title_thesis_type('Quiet flows (ph. d. the-\nsis)') == 'phd'
    assert split_title_work_notes('Quiet flows (ph. d. the-\nsis)') == ('Quiet flows', '')
    assert split_title_work_notes('Quiet flows (Ph.D. the- sis)') == ('Quiet flows', '')


@pytest.mark.parametrize('content, institution', [
    ('A. Bexter, “Quiet flows in lunar dust (Ph.D. thesis),” Univ. of Nordstadt, 2003.', 'Univ. of Nordstadt'),
    ('A. Bexter, “Quiet flows in lunar dust (ph. d. thesis),” Quellbach Institute, Nordstadt, 2007.',
     'Quellbach Institute'),
    ('A. Bexter, “Stille Strömungen im Mondstaub (Masterarbeit),” Hochschule Südfeld, 2019.', 'Hochschule Südfeld'),
])
def test_title_label_thesis_takes_the_institution_from_the_tail(content, institution):
    title = split_title_work_notes(content.split('“')[1].split(',”')[0])[0]
    llm = _llm_row(12, content, title=title, venue=institution, year=2003, type='other')
    for row in (_regex_row(12, content), llm):
        assert row['type'] == 'thesis'
        assert row['institution'] == institution
        assert not row.get('venue') and not row.get('journal')
    # The cleared venue is recorded.
    assert [repair['before'] for repair in _repaired(llm, 'venue')][-1:] == [institution]


@pytest.mark.parametrize('content, venue', [
    ('A. Bexter, “Quiet flows in lunar dust (Ph.D. thesis),” Journal of Zorp Studies, 2003.',
     'Journal of Zorp Studies'),
    ('A. Bexter, “Quiet flows in lunar dust (Ph.D. thesis),” Univ. of Nordstadt, Quellbach Institute, 2003.',
     'Univ. of Nordstadt, Quellbach Institute'),
    ('A. Bexter, “Quiet flows in lunar dust (Ph.D. thesis),” Zorp Press, 2003.', 'Zorp Press'),
])
def test_title_label_thesis_without_a_unique_institution_keeps_the_venue(content, venue):
    row = _llm_row(12, content, title='Quiet flows in lunar dust', venue=venue, year=2003, type='other')

    assert row['type'] == 'thesis'
    assert 'institution' not in row
    assert row['venue'] == venue


@pytest.mark.parametrize('url, kind', [
    ('https://arxiv.org/abs/2501.01234v2', 'arxiv'),
    ('https://export.arxiv.org/pdf/2501.01234', 'arxiv'),
    ('https://arxiv.org/list/cs.LG/recent', 'other'),
    ('https://mirror.example.org/view?src=arxiv.org/abs/2501.01234', 'other'),
    ('https://example.org/arxiv.org/abs/2501.01234', 'other'),
])
def test_arxiv_type_needs_an_arxiv_host_and_identifier(url, kind):
    row = _llm_row(4, PREPRINT, title='Learning blips', venue='arXiv preprint', year=2025, type='other', url=url)

    assert row['type'] == kind


def test_db_verification_of_an_arxiv_row_without_url():
    from unittest.mock import Mock

    from refchecker.core.refchecker import ArxivReferenceChecker

    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.non_arxiv_checker = object()  # the plain title normalization suffices here
    db = Mock()
    db.cursor.return_value.fetchone.return_value = None
    db.cursor.return_value.fetchall.return_value = []
    reference = {'type': 'arxiv', 'title': 'Learning blips', 'authors': ['G. Hulm'], 'year': 2025}

    errors = checker.verify_db_reference(None, reference, db)

    assert errors[0]['error_type'] == 'unverified'


def test_report_number_that_looks_like_a_year_is_not_a_year():
    from refchecker.utils.publication_fields import parse_publication_tail

    fields, ambiguous = parse_publication_tail(', Tech. Rep. No. 2004, 2023.', quoted=True)

    assert fields.get('year') == 2023
    assert 'year' not in ambiguous
    row = _regex_row(15, 'C. Dorn, “Tables of zorp constants,” Quellbach Lab, Tech. Rep. No. 2004, 2023.')
    assert row['year'] == 2023 and row['report_number'] == '2004'
    assert 'year' not in row['extraction_provenance'].get('review', {})


def test_unrecognized_patent_word_keeps_its_locator():
    from refchecker.utils.publication_fields import parse_publication_tail

    fields, ambiguous = parse_publication_tail(', Patent 31:88, 2020.', quoted=True)

    assert (fields.get('venue'), fields.get('volume'), fields.get('pages')) == ('Patent', '31', '88')
    assert not ambiguous


def test_wrapped_report_marker_number_is_not_an_issue():
    from refchecker.utils.publication_fields import parse_publication_tail

    fields, ambiguous = parse_publication_tail(', Techni-\ncal Report No. 31, 2020.', quoted=True)

    assert 'issue' not in fields and 'issue' not in ambiguous
    content = 'C. Dorn, “Tables of zorp constants,” Techni-\ncal Report No. 31, 2020.'
    for row in (_regex_row(16, content),
                _llm_row(16, content, title='Tables of zorp constants', year=2020, type='other')):
        assert row['type'] == 'report' and row['report_number'] == '31'
        assert not row.get('issue')
        assert not row.get('venue') and not row.get('journal')
        assert row['extraction_provenance']['source_text'] == f'[16] {content}'


@pytest.mark.parametrize('tail, source_kind', [
    ('Univ. of Nordstadt, Technical Report No. 7, 2003.', 'report'),
    ("Master's thesis, Hochschule Südfeld, 2003.", 'thesis'),
])
def test_conflicting_title_label_and_tail_marker_are_kept_for_review(tail, source_kind):
    content = f'A. Bexter, “Quiet flows in lunar dust (Ph.D. thesis),” {tail}'
    for row in (_regex_row(17, content),
                _llm_row(17, content, title='Quiet flows in lunar dust', year=2003, type='other')):
        review = row['extraction_provenance'].get('review', {})
        assert row['type'] == 'thesis' and row['thesis_type'] == 'phd'
        if source_kind == 'report':
            assert review['type'] == {'parsed': 'thesis', 'source': 'report'}
        else:
            assert review['thesis_type'] == {'parsed': 'phd', 'source': 'master'}
        assert row['extraction_provenance']['source_text'] == f'[17] {content}'


@pytest.mark.parametrize('content, venue', [
    ('A. Bexter, “Quiet flows in lunar dust (Ph.D. thesis),” University of Nordstadt Press, 2003.',
     'University of Nordstadt Press'),
    ('A. Bexter, “Quiet flows in lunar dust,” Ph.D. thesis, Zorpica, 2003.', 'Zorpica'),
    ('A. Bexter, “Quiet flows in lunar dust,” Ph.D. thesis, Quellbach Publishing, 2003.', 'Quellbach Publishing'),
    ('A. Bexter, “Stille Strömungen im Mondstaub,” Dissertation, Zorp-Verlag, 2003.', 'Zorp-Verlag'),
])
def test_thesis_publisher_or_unclear_segment_is_no_institution(content, venue):
    title = split_title_work_notes(content.split('“')[1].split(',”')[0])[0]
    llm = _llm_row(18, content, title=title, venue=venue, year=2003, type='other')
    for row in (_regex_row(18, content), llm):
        assert row['type'] == 'thesis' and row['thesis_type'] == 'phd'
        assert 'institution' not in row
        # The venue is never cleared for the type or the publisher.
        assert not [repair for field in ('venue', 'journal') for repair in _repaired(row, field) if not repair['after']]
    assert llm['venue'] == venue
    assert llm['extraction_provenance']['source_text'] == f'[18] {content}'


@pytest.mark.parametrize('tail, institution', [
    (', Technical Report 12, Zorp Survey Agency, 2001.', 'Zorp Survey Agency'),
    (', Tech. Rep. 12, Bureau of Zorps, 2001.', 'Bureau of Zorps'),
    (', Ph.D. thesis, Quellbach College, 2001.', 'Quellbach College'),
])
def test_issuing_body_needs_an_institution_word(tail, institution):
    from refchecker.utils.publication_fields import classify_document_tail

    assert classify_document_tail(tail).fields['institution'] == institution


@pytest.mark.parametrize('url, kind', [
    ('https://arxiv.org/help/arXiv:2501.01234', 'other'),
    ('https://arxiv.org/abs/2501.01234/extra', 'other'),
    ('https://arxiv.org/pdf/2501.01234v3.pdf', 'arxiv'),
    ('https://arxiv.org/abs/2501.01234', 'arxiv'),
])
def test_arxiv_type_needs_an_abs_or_pdf_document_path(url, kind):
    row = _llm_row(4, PREPRINT, title='Learning blips', venue='arXiv preprint', year=2025, type='other', url=url)

    assert row['type'] == kind


def test_arxiv_type_follows_the_printed_identifier_not_a_contradicting_url():
    content = 'G. Hulm, “Learning blips,” arXiv preprint arXiv:2501.01234, 2025.'
    row = _llm_row(4, content, title='Learning blips', venue='arXiv preprint', year=2025, type='other',
                   url='https://arxiv.org/abs/2502.05678')

    assert row['type'] == 'arxiv'
    assert row['url'] == 'https://arxiv.org/abs/2501.01234'
    assert row['extraction_provenance']['review']['url'] == {
        'parsed': 'https://arxiv.org/abs/2502.05678', 'source': ['2501.01234']}
    assert row['extraction_provenance']['source_text'] == f'[4] {content}'
    matching = _llm_row(4, content, title='Learning blips', venue='arXiv preprint', year=2025, type='other',
                        url='https://arxiv.org/abs/2501.01234v2')
    assert matching['type'] == 'arxiv'


@pytest.mark.parametrize('parsed_type, content, implied, printed', [
    ('mastersthesis', THESES[0][0], 'master', 'phd'),
    ('phdthesis', THESES[2][0], 'phd', 'master'),
    ('PhDThesis', THESES[5][0], 'phd', 'bachelor'),
])
def test_specific_thesis_type_conflicting_with_the_marker_is_kept_for_review(parsed_type, content, implied, printed):
    title = content.split('“')[1].split(',”')[0]
    row = _llm_row(18, content, title=title, year=2003, type=parsed_type)

    assert row['type'] == parsed_type
    assert not row.get('thesis_type') and not _repaired(row, 'thesis_type')
    assert row['extraction_provenance']['review']['thesis_type'] == {'parsed': implied, 'source': printed}
    assert row['extraction_provenance']['source_text'] == f'[18] {content}'


@pytest.mark.parametrize('parsed_type, thesis_type, thesis_index, conflict', [
    ('phdthesis', 'master', 2, {'parsed': 'phd', 'source': 'master'}),
    ('mastersthesis', 'phd', 0, {'parsed': 'master', 'source': 'phd'}),
    ('mastersthesis', 'phd', 4, {'parsed': 'phd', 'source': 'diploma'}),
    ('phdthesis', 'phd', 5, {'parsed': 'phd', 'source': 'bachelor'}),
    ('mastersthesis', 'diploma', 4, None),
    ('mastersthesis', 'bachelor', 5, None),
])
def test_specific_thesis_type_is_checked_even_when_a_degree_is_present(parsed_type, thesis_type, thesis_index, conflict):
    content, title, _, institution, _ = THESES[thesis_index]
    row = _llm_row(18, content, title=title, type=parsed_type, thesis_type=thesis_type)

    assert row['type'] == parsed_type and row['thesis_type'] == thesis_type
    assert row['institution'] == institution and not _repaired(row, 'thesis_type')
    assert row['extraction_provenance'].get('review', {}).get('thesis_type') == conflict
    assert row['extraction_provenance']['source_text'] == f'[18] {content}'


@pytest.mark.parametrize('parsed_type, content, thesis_type', [
    ('phdthesis', THESES[0][0], 'phd'),
    ('mastersthesis', THESES[2][0], 'master'),
    # BibTeX files a diploma thesis under "mastersthesis".
    ('mastersthesis', THESES[4][0], 'diploma'),
    ('dissertation', THESES[2][0], 'master'),
    ('thesis', THESES[4][0], 'diploma'),
])
def test_specific_thesis_type_agreeing_with_the_marker_takes_its_details(parsed_type, content, thesis_type):
    title = content.split('“')[1].split(',”')[0]
    row = _llm_row(18, content, title=title, year=2003, type=parsed_type)

    assert row['type'] == parsed_type
    assert row['thesis_type'] == thesis_type and row['institution']
    assert 'thesis_type' not in row['extraction_provenance'].get('review', {})


@pytest.mark.parametrize('org', [
    'Nordstadt University Press',  # a publisher
    'Quellbach Verlag',
    'Nordstadt',  # a place
    'Zorpica',  # unclear
])
def test_text_before_a_report_marker_is_the_issuing_body_only_with_an_institution_word(org):
    from refchecker.utils.publication_fields import classify_document_tail

    content = f'C. Dorn, “Tables of zorp constants,” {org}, Technical Report 31, 2003.'
    printed = classify_document_tail(f', {org}, Technical Report 31, 2003.')
    assert (printed.kind, printed.fields, printed.type_only) == ('report', {'report_number': '31'}, False)

    llm_venue = f'{org}, Technical Report 31'
    row = _llm_row(19, content, title='Tables of zorp constants', venue=llm_venue, year=2003, authors=['C. Dorn'])
    assert row['type'] == 'report' and row['report_number'] == '31'
    assert not row.get('institution')
    # The unclear segment may be a publisher or a place, so the venue keeps it.
    assert row['venue'] == llm_venue and not _repaired(row, 'venue')
    assert row['extraction_provenance']['source_text'] == f'[19] {content}'

    regex = _regex_row(19, content)
    assert regex['type'] == 'report' and regex['report_number'] == '31'
    assert not regex.get('institution')


@pytest.mark.parametrize('content, _, number, llm_venue', REPORTS)
def test_llm_issue_that_repeats_the_report_number_is_cleared(content, _, number, llm_venue):
    title = content.split('“')[1].split(',”')[0]
    row = _llm_row(20, content, title=title, venue=llm_venue, year=1970, issue=number)

    assert row['type'] == 'report' and row['report_number'] == number
    assert row['issue'] == ''
    assert [(repair['before'], repair['after']) for repair in _repaired(row, 'issue')] == [(number, '')]
    assert row['extraction_provenance']['source_text'] == f'[20] {content}'


def test_llm_issue_beside_a_report_number_is_kept():
    content, _, number, llm_venue = REPORTS[0]
    for issue in ('4', 31):
        row = _llm_row(20, content, title='Tables of zorp constants', venue=llm_venue, year=1970, issue=issue)
        assert row['report_number'] == number
        assert (row['issue'] == '') == (issue == 31)
    # Without a report type the number stays an issue.
    article = _llm_row(20, content, title='Tables of zorp constants', venue='Zorp Letters', year=1970, issue='31',
                       type='article')
    assert article['issue'] == '31' and not _repaired(article, 'issue')


@pytest.mark.parametrize('tail, paper_text, institution', [
    # The document prints the compound with its hyphen, so the hyphen is real.
    ('Ph.D. dissertation, Institute of Cost-\nbenefit Studies, Nordstadt, 2003.', 'The cost-benefit ratio.',
     'Institute of Cost-benefit Studies'),
    ('Institute of Cost-\nbenefit Studies, Tech. Rep. 31, 2003.', 'The cost-benefit ratio.',
     'Institute of Cost-benefit Studies'),
    # The document prints the word unbroken, so the wrap is a syllable break.
    ('Ph.D. dissertation, Hochschule für Daten-\nverarbeitung, Nordstadt, 2003.', 'Die Datenverarbeitung.',
     'Hochschule für Datenverarbeitung'),
])
def test_wrapped_institution_follows_the_document_vocabulary(tail, paper_text, institution):
    content = f'A. Bexter, “Quiet flows in lunar dust,” {tail}'
    regex = parse_biblatex_entry_content('21', content)
    ground_pdf_references([regex], paper_text, bibliography_text=f'[21] {content}')
    llm = {'entry_number': 21, 'authors': ['A. Bexter'], 'title': 'Quiet flows in lunar dust', 'year': 2003,
           'type': 'other'}
    ground_pdf_references([llm], paper_text, bibliography_text=f'[21] {content}', extraction_mode='llm-only')

    for row in (regex, llm):
        assert row['institution'] == institution
        assert _repaired(row, 'institution')[-1]['reason'] == 'pdf_layout'
        assert row['extraction_provenance']['source_text'] == f'[21] {content}'


@pytest.mark.parametrize('tail, year', [
    ('arXiv:2501.01234, 2025.', 2025),
    ('arXiv preprint arXiv:2501.01234, 2025.', 2025),
    ('arXiv:2501.01234 (2025).', 2025),
    ('arXiv:2501.01234v12(2025).', 2025),
    ('arXiv:2501.01234v12, 2025.', 2025),
    ('arXiv:2501.01234 2025.', 2025),
    ('arXiv:2501.01234v2 [cs.LG], Jan. 2025.', 2025),
    ('arXiv:zorp-th/9901001, 1999.', 1999),
    # Only a year that ends the entry directly after the identifier is read.
    ('arXiv:2501.01234.', None),
    ('arXiv:1401.2025.', None),
    ('arXiv:2501.01234v12025.', None),
    ('arXiv:2501.012342025.', None),
    ('arXiv:2501.012345, 2025.', None),
    ('arXiv:zorp-th/99010012000.', None),
    ('arXiv:2501.01234, 2025 revised draft.', None),
    ('arXiv:2501.01234, see also 2025.', None),
])
def test_year_after_an_arxiv_identifier_is_read(tail, year):
    from refchecker.utils.publication_fields import parse_publication_tail

    fields, ambiguous = parse_publication_tail(f', {tail}', quoted=True)
    assert fields.get('year') == year and 'year' not in ambiguous

    content = f'G. Hulm, “Learning blips,” {tail}'
    if year:
        # The regex row reads every year this rule reads; its fallback has its own cases below.
        assert _regex_row(22, content).get('year') == year
    row = _llm_row(22, content, title='Learning blips', authors=['G. Hulm'], type='other')
    assert row.get('year') == year
    assert bool(_repaired(row, 'year')) == bool(year)
    assert row['extraction_provenance']['source_text'] == f'[22] {content}'


@pytest.mark.parametrize('content, year', [
    # A year printed apart from the identifier dates the entry, wherever it stands.
    ('G. Hulm, “Learning blips,” arXiv:2501.01234, 2025.', 2025),
    ('G. Hulm (2025). Learning blips. arXiv:2501.01234.', 2025),
    ('G. Hulm, “Learning blips,” in Proceedings of the Zorp Conference 2024. arXiv:2501.01234.', 2024),
    ('G. Hulm, “Learning blips,” arXiv:2501.01234v2 [cs.LG] 12 Jan 2025.', 2025),
    ('G. Hulm, “Learning blips,” arXiv:2501.01234 [cs.LG], 2025. [Online]. Available: '
     'https://arxiv.org/abs/2501.01234', 2025),
    ('G. Hulm, “Learning blips,” arXiv:2501.01234, 2025. doi: 10.48550/arXiv.2501.01234.', 2025),
    ('G. Hulm, “Learning blips,” arXiv:2501.012345, 2025.', 2025),
    ('G. Hulm, “Learning blips,” arXiv:2501.01234, 2025 revised draft.', 2025),
    ('G. Hulm, “Learning blips,” arXiv:2501.01234(2025). [Online]. Available: '
     'https://arxiv.org/abs/2501.01234', 2025),
    ('G. Hulm, “Learning blips,” 2015. URL https://arxiv.org/abs/1412.1897.', 2015),
    # The digits of an identifier, and digits glued to it, do not.
    ('G. Hulm, “Learning blips,” arXiv:1706.03762.', None),
    ('G. Hulm, “Learning blips,” arXiv:1401.2025.', None),
    ('G. Hulm, “Learning blips,” arXiv:2501.01234v12025.', None),
    ('G. Hulm, “Learning blips,” arXiv:2501.012342025.', None),
    ('G. Hulm, “Learning blips,” arXiv:zorp-th/99010012000.', None),
    ('G. Hulm, “Learning blips,” arXiv:2001.01234. [Online]. Available: https://arxiv.org/abs/2001.01234', None),
    ('G. Hulm, “Learning blips,” arXiv:2001.01234. doi: 10.48550/arXiv.2001.01234.', None),
])
def test_regex_year_fallback_skips_only_the_arxiv_identifier(content, year):
    row = _regex_row(22, content)

    assert row.get('year') == year
    assert row['extraction_provenance']['source_text'] == f'[22] {content}'


def test_year_before_an_arxiv_identifier_stays_the_cited_year():
    from refchecker.utils.publication_fields import parse_publication_tail

    fields, ambiguous = parse_publication_tail(', Zorp Letters, 2024. arXiv:2501.01234, 2025.', quoted=True)

    assert fields['year'] == 2024 and fields['venue'] == 'Zorp Letters' and not ambiguous


def test_llm_year_that_differs_from_the_year_after_an_arxiv_identifier_is_kept_for_review():
    content = 'G. Hulm, “Learning blips,” arXiv:2501.01234, 2025.'
    row = _llm_row(22, content, title='Learning blips', authors=['G. Hulm'], type='other', year=2024)

    assert row['year'] == 2024
    assert row['extraction_provenance']['review']['year'] == {'parsed': 2024, 'source': 2025}
