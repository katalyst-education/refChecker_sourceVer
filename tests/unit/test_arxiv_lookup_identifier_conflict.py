"""An arXiv link that contradicts the printed identifier must not steer a lookup (L4)."""

from unittest.mock import Mock

import pytest

from refchecker.utils.extraction_quality import ground_pdf_references
from refchecker.utils.url_utils import extract_arxiv_id_from_url

PRINTED = 'G. Hulm, “Learning blips,” arXiv preprint arXiv:2501.01234, 2025.'
FOREIGN = 'https://arxiv.org/abs/2502.05678'


def _llm_row(content, **fields):
    row = {'entry_number': 4, 'authors': ['G. Hulm'], 'title': 'Learning blips', 'venue': 'arXiv preprint',
           'year': 2025, **fields}
    ground_pdf_references([row], '', bibliography_text=f'[4] {content}', extraction_mode='llm-only')
    return row


@pytest.mark.parametrize('parsed_type', ['other', 'arxiv'])
def test_lookup_reads_the_printed_identifier_not_the_contradicting_link(parsed_type):
    row = _llm_row(PRINTED, type=parsed_type, url=FOREIGN)

    assert extract_arxiv_id_from_url(row['url']) == '2501.01234'
    assert row['arxiv_id'] == '2501.01234'
    provenance = row['extraction_provenance']
    assert provenance['review']['url'] == {'parsed': FOREIGN, 'source': ['2501.01234']}
    assert provenance['source_text'] == f'[4] {PRINTED}'
    assert [(repair['before'], repair['after']) for repair in provenance['repairs'] if repair['field'] == 'url'] == [
        (FOREIGN, 'https://arxiv.org/abs/2501.01234')]


def test_identifier_lifted_from_the_contradicting_link_is_replaced():
    row = _llm_row(PRINTED, type='arxiv', url=FOREIGN, arxiv_id='2502.05678')

    assert row['arxiv_id'] == '2501.01234'
    assert row['extraction_provenance']['review']['arxiv_id'] == {'parsed': '2502.05678', 'source': '2501.01234'}


def test_database_lookup_of_a_contradicting_row_uses_the_printed_identifier():
    from refchecker.core.refchecker import ArxivReferenceChecker

    checker = ArxivReferenceChecker(llm_config={'disabled': True})
    checker.non_arxiv_checker = object()
    db = Mock()
    db.cursor.return_value.fetchone.return_value = None
    db.cursor.return_value.fetchall.return_value = []
    row = _llm_row(PRINTED, type='arxiv', url=FOREIGN)

    checker.verify_db_reference(None, row, db)

    queried = [call.args[1] for call in db.cursor.return_value.execute.call_args_list if len(call.args) > 1]
    assert ['2501.01234'] in queried
    assert ['2502.05678'] not in queried


def test_link_is_withheld_when_several_printed_identifiers_leave_no_single_target():
    content = 'G. Hulm, “Learning blips,” arXiv:2501.01234, see also arXiv:2503.04321, 2025.'
    row = _llm_row(content, type='arxiv', url=FOREIGN)

    assert not row['url']
    assert row['extraction_provenance']['review']['url'] == {'parsed': FOREIGN, 'source': ['2501.01234', '2503.04321']}


@pytest.mark.parametrize('content, url', [
    (PRINTED, 'https://arxiv.org/abs/2501.01234v2'),
    (PRINTED, 'https://arxiv.org/pdf/2501.01234.pdf'),
    (PRINTED + ' https://arxiv.org/abs/2502.05678', FOREIGN),
    (PRINTED + ' https://example.org/blips', 'https://example.org/blips'),
    ('G. Hulm, “Learning blips,” Journal of Zorp Studies, 2025. https://arxiv.org/abs/2502.05678', FOREIGN),
])
def test_consistent_or_non_arxiv_links_stay_as_cited(content, url):
    row = _llm_row(content, type='other', url=url)

    assert row['url'] == url


def _url_repairs(row):
    return [repair for repair in row['extraction_provenance'].get('repairs', []) if repair['field'] == 'url']


@pytest.mark.parametrize('printed', [
    'arXiv:2501.0123\n4', 'arXiv:2501.0123 4', 'arxiv.org/abs/2501.0123\n4',
])
def test_identifier_broken_by_a_line_wrap_does_not_contradict_the_complete_link(printed):
    row = _llm_row(f'G. Hulm, “Learning blips,” arXiv preprint {printed}, 2025.', type='arxiv',
                   url='https://arxiv.org/abs/2501.01234')

    assert row['url'] == 'https://arxiv.org/abs/2501.01234'
    assert not _url_repairs(row)


@pytest.mark.parametrize('printed, url', [
    ('arXiv:math.GT/0309136', 'https://arxiv.org/abs/math/0309136'),
    ('arXiv:math/0309136', 'https://arxiv.org/abs/math.GT/0309136v2'),
])
def test_subject_class_of_an_old_identifier_is_not_a_contradiction(printed, url):
    row = _llm_row(f'G. Hulm, “Learning blips,” {printed}, 2003.', type='arxiv', url=url, year=2003)

    assert row['url'] == url
    assert not _url_repairs(row)


def test_html_rendering_link_of_another_work_is_replaced_too():
    row = _llm_row(PRINTED, type='arxiv', url='https://arxiv.org/html/2502.05678v1')

    assert row['url'] == 'https://arxiv.org/abs/2501.01234'


def test_identifier_of_a_withheld_link_is_withheld_with_it():
    content = 'G. Hulm, “Learning blips,” arXiv:2501.01234, see also arXiv:2503.04321, 2025.'
    row = _llm_row(content, type='arxiv', url=FOREIGN, arxiv_id='2502.05678')

    assert not row['url']
    assert row.get('arxiv_id') != '2502.05678'
