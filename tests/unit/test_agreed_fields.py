"""The saved result names the cited fields its database record really confirms."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest

from backend import database
from backend.reference_editing import apply_manual_reference_edit
from refchecker.utils.venue_utils import record_confirms_venue
from backend.reference_result import (
    agreed_reference_fields, mark_reference_unverified, merge_fresh_verification, project_verification_result,
)
from backend.refchecker_wrapper import ProgressRefChecker
from backend.user_verdict import apply_user_verdict, revert_user_verdict


ALL = ['title', 'authors', 'year', 'venue']
TITLE = 'Synthetic feedback loops in managed forest soils'
NAMES = ['Tilda Okafor', 'Sven Lindqvist', 'Rosa Marchetti']
CITED = {'title': TITLE, 'authors': NAMES, 'year': 2015, 'venue': 'Journal of Fluid Mechanics'}
RECORD = {'title': TITLE, 'authors': [{'name': name} for name in NAMES], 'year': 2015,
          'venue': 'Journal of Fluid Mechanics', '_matched_database': 'Semantic Scholar'}
OPENALEX = {'title': TITLE, 'display_name': TITLE, 'publication_year': 2015,
            'authorships': [{'author': {'display_name': name}} for name in NAMES],
            'primary_location': {'source': {'display_name': 'Journal of Fluid Mechanics', 'type': 'journal'}},
            '_matched_database': 'OpenAlex'}
CROSSREF = {'title': TITLE, 'type': 'journal-article', 'authors': [{'name': name} for name in NAMES], 'year': 2015,
            'container-title': 'Journal of Fluid Mechanics', 'short-container-title': 'J. Fluid Mech.',
            '_matched_database': 'CrossRef'}


def _project(record, findings=(), **cited):
    return project_verification_result({**CITED, **cited}, deepcopy(record), list(findings),
                                       'https://example.org/work', enrich_enabled=False)


def _agreed(record, findings=(), **cited):
    return _project(record, findings, **cited)['agreed_fields']


def _without(record, *fields, **changes):
    return {**{key: value for key, value in record.items() if key not in fields}, **changes}


@pytest.mark.parametrize('record, cited', [
    (RECORD, {}),
    (CROSSREF, {}),
    (CROSSREF, {'venue': 'J. Fluid Mech.'}),
    (CROSSREF, {'venue': None, 'journal': 'Journal of Fluid Mechanics'}),
    (OPENALEX, {}),
    (_without(OPENALEX, 'primary_location', host_venue={'display_name': 'Journal of Fluid Mechanics'}), {}),
    (_without(RECORD, 'venue', journal={'name': 'Journal of Fluid Mechanics', 'volume': '1'}), {}),
    (_without(RECORD, venue='Conference on Empirical Methods in Natural Language Processing', publicationVenue={
        'name': 'Conference on Empirical Methods in Natural Language Processing',
        'alternate_names': ['Empir Method Nat Lang Process', 'EMNLP']}), {'venue': 'EMNLP'}),
    (_without(RECORD, venue='Neural Information Processing Systems'),
     {'venue': 'Advances in Neural Information Processing Systems 30'}),
    (_without(RECORD, venue=['J. Fluid Mech.', 'CoRR'], _matched_database='DBLP'), {}),
    (_without(OPENALEX, primary_location={'source': {'display_name': 'arXiv (Cornell University)'}}),
     {'venue': 'arXiv preprint arXiv:1501.01234'}),
    (_without(CROSSREF, 'container-title', 'short-container-title', type='posted-content',
              institution=[{'name': 'bioRxiv'}]), {'venue': 'bioRxiv'}),
    (_without(CROSSREF, 'short-container-title', type='book', publisher='Cambridge University Press',
              **{'container-title': 'Cambridge Soil Series'}), {'venue': 'Cambridge University Press'}),
    (_without(RECORD, 'venue', type='book', publisher_values=['Springer-Verlag', 'Birkhäuser']),
     {'venue': 'Springer-Verlag'}),
], ids=['venue', 'crossref', 'crossref-short', 'cited-journal', 'openalex', 'openalex-host', 's2-journal', 's2-alternate',
        's2-neurips', 'dblp-list', 'arxiv', 'posted-content', 'crossref-book', 'catalogue-book'])
def test_a_complete_record_confirms_every_cited_field(record, cited):
    row = _project(record, **cited)
    assert (row['status'], row['agreed_fields']) == ('verified', ALL)


@pytest.mark.parametrize('record, cited, missing', [
    (_without(CROSSREF, 'year'), {}, 'year'),
    (_without(OPENALEX, publication_year=2016), {}, 'year'),
    (_without(CROSSREF, 'container-title', 'short-container-title'), {}, 'venue'),
    (_without(OPENALEX, primary_location={'source': None}), {}, 'venue'),
    (_without(RECORD, venue='Nature Communications'), {'venue': 'Nature'}, 'venue'),
    (_without(RECORD, venue='arXiv.org'), {}, 'venue'),
    (_without(RECORD, venue='Cancer Research'), {'venue': 'Advances in Cancer Research'}, 'venue'),
    (_without(CROSSREF, 'container-title', 'short-container-title', publisher='Journal of Fluid Mechanics'), {}, 'venue'),
    (_without(OPENALEX, authorships=[]), {}, 'authors'),
    (_without(RECORD, _contributor_assessment={'status': 'uncertain'}), {}, 'authors'),
    (_without(RECORD, _author_list_diff={'status': 'uncertain'}), {}, 'authors'),
    (_without(RECORD, _author_list_diff={'status': 'different'}), {}, 'authors'),
    (_without(RECORD, 'title'), {}, 'title'),
], ids=['no-year', 'year-off-by-one', 'crossref-no-venue', 'openalex-no-venue', 'other-journal', 'preprint',
        'similar-journal', 'article-publisher', 'no-authors', 'uncertain-roles', 'uncertain-list', 'different-list', 'no-title'])
def test_a_field_the_record_does_not_confirm_is_left_out(record, cited, missing):
    row = _project(record, **cited)
    assert (row['status'], row['agreed_fields']) == ('verified', [field for field in ALL if field != missing])


@pytest.mark.parametrize('cited, deposited', [
    ('Cell Reports', 'Cell Reports Medicine'), ('Physics Letters', 'Physics Letters B'), ('Nature Reviews', 'Nature Reviews Genetics'),
    ('J. Phys. Chem.', 'The Journal of Physical Chemistry B'), ('JAMA Network Open', 'JAMA Network'),
    ('CVPR', 'IEEE Conference on Computer Vision and Pattern Recognition Workshops'), ('bioRxiv', 'medRxiv'),
    ('Radiology', 'Radiology: Artificial Intelligence'), ('Circulation: Heart Failure', 'Circulation'),
    ('Journal of Physics', 'Journal of Physics: Conference Series'), ('Journal of Computational Physics', 'Journal of Computational Physics: X'),
    ('Findings of the Association for Computational Linguistics: ACL 2023',
     'Findings of the Association for Computational Linguistics: EMNLP 2020'),
])
def test_a_longer_or_shorter_journal_title_is_another_venue(cited, deposited):
    assert 'venue' not in _agreed({**RECORD, 'venue': deposited}, venue=cited)


@pytest.mark.parametrize('cited, deposited', [
    ('The Lancet Oncology', 'The Lancet. Oncology'), ('Nature 521', 'Nature'), ('Brain', 'Brain : a journal of neurology'),
    ('Nat. Rev. Genet.', 'Nature Reviews Genetics'),
    ('Journal of Physics A', 'Journal of Physics A: Mathematical and General'),
    ('J. Phys. A: Math. Gen.', 'Journal of Physics A: Mathematical and General'),
    ('IEEE Transactions on Circuits and Systems II', 'IEEE Transactions on Circuits and Systems II: Express Briefs'),
    ('European spine journal', 'European spine journal : official publication of the European Spine Society'),
    ('Journal of the American Medical Informatics Association', 'Journal of the American Medical Informatics Association : JAMIA'),
    ('European Economic Review', 'European economic review : EER. - Amsterdam : Elsevier, ISSN 0014-2921. - Vol. 45.2001'),
    ('Journal of Banking & Finance', 'Journal of Banking and Finance'), ('AJNR Am J Neuroradiol', 'American Journal of Neuroradiology'),
    ('NeurIPS', 'Advances in Neural Information Processing Systems'), ('ICML', 'International Conference on Machine Learning'),
    ('CVPR', '2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR)'),
    ('Proceedings of the IEEE Conference on Computer Vision and Pattern Recognition', 'Computer Vision and Pattern Recognition'),
    ('ICLR', 'ICLR 2024 oral'), ('International Conference on Learning Representations', 'ICLR 2024 poster'),
    ('bioRxiv', 'bioRxiv (Cold Spring Harbor Laboratory)'), ('CoRR', 'arXiv.org'),
])
def test_usual_ways_to_write_one_venue_confirm_it(cited, deposited):
    assert 'venue' in _agreed({**RECORD, 'venue': deposited}, venue=cited)


@pytest.mark.parametrize('deposited, confirmed', [
    (TITLE.upper() + '.', True), (TITLE + ': a review', True), ('<i>Synthetic</i> feedback loops in managed forest soils', True),
    ('Synthetic Feedback-Loops in Managed Forest Soils', True),
    ('Feedback loops in managed forest soils', False), ('Synthetic feedback loops in managed soils', False),
])
def test_a_merely_similar_title_is_not_confirmed(deposited, confirmed):
    assert ('title' in _agreed({**RECORD, 'title': deposited})) is confirmed


def test_titles_are_compared_in_any_script_and_with_a_separate_subtitle():
    assert _agreed({**RECORD, 'title': 'Лесные почвы'}, title='Лесные почвы') == ALL
    book = {**RECORD, 'title': 'Forest soils', 'subtitle': 'theory and practice for managers'}
    assert _agreed(book, title='Forest soils theory and practice for managers') == ALL


def test_only_cited_fields_are_named():
    assert _agreed(RECORD, authors=[], year=None, venue='') == ['title']
    assert _agreed(RECORD, url_reference=True) == ['year', 'venue']


@pytest.mark.parametrize('kind, field', [('title', 'title'), ('author', 'authors'), ('year', 'year'), ('venue', 'venue')])
def test_a_field_with_a_finding_is_not_confirmed(kind, field):
    assert _agreed(RECORD, [{'warning_type': kind, 'warning_details': 'differs'}]) == [name for name in ALL if name != field]


def test_any_publication_date_deposited_with_crossref_confirms_the_year():
    dates = {'published-online': {'date-parts': [[2014, 12, 1]]}, 'published-print': {'date-parts': [[2015]]}}
    assert _agreed({**CROSSREF, **dates}, year=2014) == ALL
    assert 'year' not in _agreed({**CROSSREF, **dates}, year=2013)
    assert _agreed({**CROSSREF, 'published': {'date-parts': [[None]]}}) == ALL


@pytest.mark.parametrize('classification, supported', [
    ('metadata_discrepancy', True), ('verified', True), ('likely_citation_error', False)])
def test_another_database_can_support_the_cited_year(classification, supported):
    record = {**OPENALEX, 'publication_year': 2016,
              '_publication_year_assessment': {'classification': classification, 'cited_year': 2015}}
    assert ('year' in _agreed(record)) is supported
    assert 'year' not in _agreed(record, year=2014)


def test_databases_that_confirm_the_cited_authors_count_for_the_selected_record():
    record = {**RECORD, '_author_list_diff': {'status': 'different'},
              '_evidence_reconciliation': {'decision': 'accept_cited_authors'}}
    assert _agreed(record) == ALL
    record['_author_list_diff'] = {'status': 'uncertain'}
    assert 'authors' not in _agreed(record)


@pytest.mark.parametrize('copied', [
    {'web_metadata': {'status_code': 403}}, {'pdf_metadata': {'pdf_pages': 3}},
    {'_verification_basis': 'econbiz_fulltext_evidence'}, {'_verification_basis': 'arxiv_preprint_fallback'},
])
def test_values_copied_from_the_citation_confirm_nothing(copied):
    assert _agreed({**RECORD, **copied}) == []


def test_openreview_values_filled_from_the_citation_confirm_nothing():
    record = {**RECORD, '_matched_database': 'OpenReview',
              'openreview_metadata': {'title': TITLE, 'authors': NAMES, 'venue': None}}
    assert _agreed(record) == ['title', 'authors']


def test_values_added_for_display_do_not_count(monkeypatch):
    from refchecker.utils import enrichment
    monkeypatch.setattr(enrichment, 'backfill_enrichment',
                        lambda data, _reference: data.update(venue='Journal of Fluid Mechanics', year=2015))
    row = project_verification_result(CITED, _without(CROSSREF, 'year', 'container-title', 'short-container-title'),
                                      [], None, enrich_enabled=True)
    assert row['agreed_fields'] == ['title', 'authors']


def test_new_results_and_edits_never_keep_an_older_value():
    row = {**_project(RECORD), 'id': 1, 'index': 1}
    assert mark_reference_unverified(row)['agreed_fields'] == []
    projection = _project(_without(CROSSREF, 'year'))
    assert merge_fresh_verification(row, projection)['agreed_fields'] == ['title', 'authors', 'venue']
    projection.pop('agreed_fields')
    assert 'agreed_fields' not in merge_fresh_verification(row, projection)
    apply_manual_reference_edit(row, {'year': 2016})
    assert 'agreed_fields' not in row


def test_user_verdict_and_undo_keep_the_checker_result():
    row = _project(_without(CROSSREF, 'year'))
    judged = apply_user_verdict(row, 'unverified')
    assert judged['agreed_fields'] == ['title', 'authors', 'venue']
    assert revert_user_verdict(judged) == row


def _replay(monkeypatch, cited, saved):
    cached = {**CITED, 'authors': ', '.join(NAMES), 'result': deepcopy(saved), '_fuzzy_match_score': 0.95}
    mock_db = Mock(lookup_verified_reference=AsyncMock(return_value=None),
                   find_verified_by_fuzzy=AsyncMock(return_value=cached))
    monkeypatch.setattr(database, 'db', mock_db)
    monkeypatch.setattr('backend.refchecker_wrapper.cached_verification_matches', lambda *_: True)
    checker = ProgressRefChecker.__new__(ProgressRefChecker)
    checker._check_cancelled = AsyncMock()
    checker.emit_progress = AsyncMock()
    checker._add_citation_comparisons = AsyncMock(side_effect=lambda _reference, result: result)
    checker._check_reference_sync = Mock(side_effect=AssertionError('fresh check'))

    async def run():
        return await checker._check_single_reference_with_limit(
            cited, 0, 1, asyncio.get_running_loop(), limiter=asyncio.Semaphore(1))
    return asyncio.run(run())


def test_a_similar_cached_citation_confirms_only_what_both_checks_support(monkeypatch):
    saved = _project(_without(CROSSREF, 'year'))
    same = _replay(monkeypatch, dict(CITED), saved)
    assert (same['from_fuzzy_cache'], same['agreed_fields']) == (True, ['title', 'authors', 'venue'])
    other = _replay(monkeypatch, {**CITED, 'venue': 'Physical Review Letters'}, saved)
    assert (other['status'], other['agreed_fields']) == ('warning', ['title', 'authors'])
    short = _replay(monkeypatch, {**CITED, 'venue': 'J. Fluid Mech.'}, saved)
    assert (short['status'], short['agreed_fields']) == ('verified', ['title', 'authors', 'venue'])


def test_an_older_cached_result_stays_without_the_field(monkeypatch):
    saved = _project(CROSSREF)
    saved.pop('agreed_fields')
    for venue in ('Journal of Fluid Mechanics', 'J. Fluid Mech.'):
        result = _replay(monkeypatch, {**CITED, 'venue': venue}, saved)
        assert result['from_cache'] is True
        assert 'agreed_fields' not in result


@pytest.mark.parametrize("cited, found, agrees", [
    # One letter at the end names a section, it does not abbreviate a word.
    ("Physical Review A", "Physical Review Applied", False),
    ("Phys. Rev. A", "Physical Review A", True),
    ("Proc. Natl. Acad. Sci. U.S.A.", "Proceedings of the National Academy of Sciences of the United States of America", True),
    # A place in brackets tells journals apart, an acronym does not.
    ("Biochemistry", "Biochemistry (Moscow)", False),
    ("Proceedings of the National Academy of Sciences", "Proceedings of the National Academy of Sciences (PNAS)", True),
    ("Nano Letters", "Nano letters (Print)", True),
    ("JAMA", "JAMA: The Journal of the American Medical Association", True),
    ("Circulation", "Circulation: Journal of the American Heart Association", True),
    ("Circulation", "Circulation: Heart Failure", False),
    ("Radiology", "Radiology: Artificial Intelligence", False),
    ("ICLR 2022", "ICLR 2024 poster", False),
    ("ICLR 2024", "ICLR 2024 poster", True),
    ("NeurIPS 2021", "Neural Information Processing Systems", True),
])
def test_the_venue_agrees_only_with_the_same_journal_or_meeting(cited, found, agrees):
    assert record_confirms_venue(cited, {"venue": found}) is agrees


@pytest.mark.parametrize("cited, publisher, agrees", [
    ("Springer", "Springer Berlin Heidelberg", True), ("Wiley", "John Wiley & Sons, Inc.", True),
    ("Springer", "Elsevier", False), ("MIT Press", "Cambridge University Press", False),
])
def test_a_book_agrees_with_a_longer_name_of_its_publisher(cited, publisher, agrees):
    assert record_confirms_venue(cited, {"type": "book", "title": "Pebbles", "publisher": publisher}) is agrees


@pytest.mark.parametrize("dates", [[2015], [None], "2015", [[]], {}, [["2015"]]])
def test_a_malformed_date_does_not_stop_the_check(dates):
    record = {"title": "Pebbles", "issued": {"date-parts": dates}}
    assert "title" in agreed_reference_fields({"title": "Pebbles", "year": 2015}, record, [])
