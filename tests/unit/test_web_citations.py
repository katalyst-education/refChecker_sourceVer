"""Cited web pages keep the author, title and year printed before their URL (B44)."""

import asyncio
import json
import sqlite3
from unittest.mock import Mock

import pytest

from backend.database import Database
from backend.export import serialize_check_to_markdown
from backend.reference_result import citation_verification_input, project_verification_result
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.checkers.webpage_checker import WebPageChecker
from refchecker.core.refchecker import ArxivReferenceChecker
from refchecker.utils.reference_metadata import normalize_reference_fields
from refchecker.utils.text_utils import format_authors_for_display
from refchecker.utils.web_citations import read_web_citation, without_access_note

TEAM = ['Example Project Team']
PAGE = 'https://example.org/notes/page.html'


@pytest.mark.parametrize('entry, authors, title, year', [
    (f'Example Project Team. Release notes. 2022. {PAGE}', TEAM, 'Release notes', 2022),
    (f'[3] Example Project Team. Release notes. 2022. {PAGE}.', TEAM, 'Release notes', 2022),
    (f'Example Project Team. Release notes. {PAGE}', TEAM, 'Release notes', None),
    (f'Example Project Team (2022). Release notes. {PAGE}', TEAM, 'Release notes', 2022),
    (f'Example Project Team. (2022, May 3). Release notes. {PAGE}', TEAM, 'Release notes', 2022),
    (f'Example Project Team. (n.d.). Release notes. {PAGE}', TEAM, 'Release notes', None),
    (f'Example Project Team. Release notes, 2022. {PAGE}', TEAM, 'Release notes', 2022),
    (f'Example Project Team. Release notes. {PAGE}, 2022.', TEAM, 'Release notes', 2022),
    (f'Example Project Team. What is new? 2022. {PAGE}', TEAM, 'What is new?', 2022),
    (f'Example Project Team. Version 2.0 released. 2022. {PAGE}', TEAM, 'Version 2.0 released', 2022),
    # The day of the visit is not the year of publication.
    (f'Example Project Team. Release notes. {PAGE}. Accessed: 2024-05-03', TEAM, 'Release notes', None),
    (f'Example Project Team. Release notes. 2022. {PAGE} (accessed May 3, 2024)', TEAM, 'Release notes', 2022),
    (f'Example Project Team. Release notes. 2022. Retrieved May 3, 2024, from {PAGE}', TEAM, 'Release notes', 2022),
    (f'Example Project Team. Release notes. 2022. [Online]. Available: {PAGE}', TEAM, 'Release notes', 2022),
    (f'Statistisches Bundesamt. Beispiele in Zahlen. 2023. {PAGE}. Abgerufen am 3. Mai 2024.',
     ['Statistisches Bundesamt'], 'Beispiele in Zahlen', 2023),
    (f'Statistisches Bundesamt (2023): Beispiele in Zahlen. Abgerufen am 3. Mai 2024 von {PAGE}',
     ['Statistisches Bundesamt'], 'Beispiele in Zahlen', 2023),
    ('Department of Health and Social Care. Winter plan. 2022. https://example.org/a',
     ['Department of Health and Social Care'], 'Winter plan', 2022),
    ('Zabble Labs. Tool overview. 2023. https://zabble-labs.example/overview',
     ['Zabble Labs'], 'Tool overview', 2023),
    # Persons need an initial, or a date right after the name.
    (f'A. Quill, B. Vemble, and Cy D. Zorn. Lunar pebbles. 2020. {PAGE}',
     ['A. Quill', 'B. Vemble', 'Cy D. Zorn'], 'Lunar pebbles', 2020),
    (f'A. Quill et al. Lunar pebbles. 2020. {PAGE}', ['A. Quill', 'et al'], 'Lunar pebbles', 2020),
    (f'Ada Quill and Bo Vemble. 2020. Lunar pebbles. {PAGE}', ['Ada Quill', 'Bo Vemble'], 'Lunar pebbles', 2020),
    ('A. Quill. Lunar pebbles. 2020. https://doi.org/10.5555/pebbles', ['A. Quill'], 'Lunar pebbles', 2020),
    ('A. Quill. Lunar pebbles. 2020. https://github.com/quill/pebbles', ['A. Quill'], 'Lunar pebbles', 2020),
    ('A. Quill. Lunar pebbles. 2020. https://arxiv.org/abs/2001.01234', ['A. Quill'], 'Lunar pebbles', 2020),
])
def test_a_clearly_printed_citation_is_read(entry, authors, title, year):
    assert read_web_citation(entry) == (authors, title, year)


@pytest.mark.parametrize('entry', [
    PAGE,
    f'{PAGE}. Accessed 3 May 2024.',
    f'Release notes of the tool. {PAGE}',
    # A title and a subtitle look like a byline and a title.
    f'Climate Change. Key facts. 2021. {PAGE}',
    f'Climate Change (2021). Key facts. {PAGE}',
    f'Climate Change and Public Health. Key facts. 2021. {PAGE}',
    f'Machine Learning, Deep Learning, and Computer Vision. A primer. 2020. {PAGE}',
    f'Group Theory. An introduction. 2019. {PAGE}',
    f'Team Building. Ten exercises. 2020. {PAGE}',
    f'University admissions. A guide for applicants. 2021. {PAGE}',
    f'Ada Quill. Lunar pebbles. 2020. {PAGE}',
    # More is printed than author, title and date.
    f'Example Project Team. Release notes. Example Press. 2022. {PAGE}',
    f'Example Project Team. What is new? A guide. 2022. {PAGE}',
    f'A. Quill. Lunar pebbles, Example Site, 2022. {PAGE}',
    f'A. Quill. Lunar pebbles, {PAGE}, in Proceedings of the Pebble Conference, 2020.',
    f'A. Quill, "Lunar pebbles," Example Site, 2020. {PAGE}',
    f'Example Project Team. Release notes. 2020. {PAGE}, 2021.',
    f'Example Project Team. Release notes. {PAGE}. Mirror: https://example.net/notes',
    'Example Project Team. Release notes. 2022.',
])
def test_every_other_shape_is_left_alone(entry):
    assert read_web_citation(entry) is None


def test_only_the_note_beside_the_url_is_an_access_date():
    assert without_access_note('The most viewed 2019 pages') == 'The most viewed 2019 pages'
    assert '2019' in without_access_note(f'The most viewed 2019 pages. {PAGE}. Accessed 3 May 2024.')
    assert '2024' not in without_access_note(f'The most viewed 2019 pages. {PAGE}. Accessed 3 May 2024.')


def _parse(text):
    checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    checker.debug_mode = checker.fatal_error = False
    return checker._parse_references_regex(text)


def test_a_web_page_among_inverted_bylines_keeps_its_fields():
    """Numbered lists with 'Surname, I.' bylines are read by the generic patterns."""
    checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    checker.debug_mode = checker.fatal_error = False
    checker.extraction_mode, checker.llm_extractor = 'cascade', None
    rows = checker.parse_references(
        '[1] Quill, A., Vemble, B., and Dorn, G. Lunar pebbles. Tests 521, 436–444 (2015). doi:10.5555/pebbles.\n'
        '[2] Zabble, C., et al. Lunar ice. Tests 2021;372:n71. doi:10.5555/ice\n'
        f'[3] Zabble Project Team. Unreadable project page for the tests. 2024. {PAGE}')
    assert [(row['authors'], row['title'], row['year'], row['url']) for row in rows[2:]] == [
        (['Zabble Project Team'], 'Unreadable project page for the tests', 2024, PAGE)]


def test_the_year_is_neither_an_access_date_nor_part_of_the_url():
    [row] = _parse('Example Project Team. Release notes. 2021. https://example.org/2019/05/notes')
    assert row['year'] == 2021
    [row] = _parse(f'Quill, A. Lunar pebbles. 2020. {PAGE}. Accessed 3 May 2024.')
    assert (row['authors'], row['title'], row['year']) == (['Quill, A.'], 'Lunar pebbles', 2020)


class _Page:
    status_code, headers, history, url = 200, {'content-type': 'text/html'}, [], PAGE

    def __init__(self, title):
        self.text = f'<html><head><title>{title}</title></head><body><h1>{title}</h1><p>Words.</p></body></html>'
        self.content = self.text.encode()


def _check(entry, hybrid):
    checker = ArxivReferenceChecker.__new__(ArxivReferenceChecker)
    checker.non_arxiv_checker = hybrid
    checker.github_checker = Mock(is_github_url=Mock(return_value=False))
    [reference] = _parse(entry)
    findings, url, data = checker.verify_reference_standard(None, reference)
    return project_verification_result(reference, data, findings, url, index=1, enrich_enabled=False)


@pytest.mark.parametrize('page_title, status', [('Release notes', 'verified'), ('Cooking pasta', 'warning')])
def test_the_page_is_compared_with_the_cited_title(monkeypatch, page_title, status):
    monkeypatch.setattr(WebPageChecker, '_request_page', lambda self, url: (_Page(page_title), None))
    row = _check(f'Example Project Team. Release notes. 2022. {PAGE}', Mock(_raise_if_cancelled=None))
    assert (row['status'], row['title'], row['authors']) == (status, 'Release notes', TEAM)


def test_a_cited_doi_link_is_looked_up_instead_of_passed():
    not_found = [{'error_type': 'unverified', 'error_details': 'not found', 'verification_reason': 'no_match'}]
    hybrid = Mock(verify_reference=Mock(return_value=(None, not_found, None)))
    row = _check('A. Quill. Lunar pebbles. 2020. https://doi.org/10.5555/pebbles', hybrid)
    assert row['status'] == 'unverified'
    assert hybrid.verify_reference.call_args.args[0]['authors'] == ['A. Quill']


def _bare_url_row():
    [reference] = _parse(PAGE)
    return project_verification_result(
        normalize_reference_fields(reference), None, [], PAGE, index=1, enrich_enabled=False)


def test_a_bare_url_stays_a_url_without_an_author():
    row = _bare_url_row()
    assert (row['title'], row['authors'], row['cited_metadata']['authors']) == (PAGE, [], [])
    assert 'URL Reference' not in json.dumps(row)
    report = serialize_check_to_markdown({'results': [row], 'paper_title': 'Synthetic paper'})
    assert PAGE in report and 'URL Reference' not in report


def test_a_saved_bare_url_is_still_not_searched_as_a_paper():
    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    # Any database lookup would fail on this half-built checker.
    cited = citation_verification_input(_bare_url_row())
    assert checker._verify_reference_core(cited) == (None, [], PAGE)


def test_the_command_line_does_not_print_the_stand_in():
    assert format_authors_for_display(['URL Reference']) == ''


def test_rows_saved_by_older_versions_lose_the_stand_in_on_reading(tmp_path):
    database = Database(str(tmp_path / 'library.db'))
    row = {'title': PAGE, 'authors': ['URL Reference'], 'year': 2022, 'cited_url': PAGE, 'status': 'unverified',
           'cited_metadata': {'title': PAGE, 'authors': ['URL Reference'], 'url': PAGE}}

    async def run():
        await database.init_db()
        check_id = await database.save_check('Synthetic paper', 'synthetic.txt', 'file', 1, 0, 0, 0, 1, 0, 0, 0, [row])
        await database.upsert_verified_reference(row, check_id=check_id)
        return await database.get_check_by_id(check_id), await database.list_verified_references()

    check, library = asyncio.run(run())
    with sqlite3.connect(database.db_path) as con:
        assert 'URL Reference' in con.execute('SELECT results_json FROM check_history').fetchone()[0]
    [saved] = check['results']
    assert (saved['authors'], saved['cited_metadata']['authors']) == ([], [])
    assert [item['authors'] for item in library] == ['[]']
