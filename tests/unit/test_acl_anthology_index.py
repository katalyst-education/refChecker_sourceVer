"""ACL Anthology lookups are answered from a local index of its metadata.

The checker used to download the website's search page. That page shows Google
Custom Search results drawn by the browser, so the download never contained a
result and the checker never found a paper.
"""
import json
import os
import time

import pytest

from refchecker.checkers.acl_anthology import ACLAnthologyReferenceChecker
from refchecker.utils import acl_anthology_index as index_module
from refchecker.utils.acl_anthology_index import AnthologyIndex, AnthologyUnavailable

PAPERS = [
    ['2006.bcs-1.1', 'Clocwapmup in Processing Colloquial Arabic',
     ['Alla Rozovskaya', 'Richard Sproat', 'Elabbas Benmamoun'], 2006,
     'Proceedings of the International Conference on the Challenge of Arabic for NLP/MT',
     'https://aclanthology.org/2006.bcs-1.1/', None],
    ['P02-1040', 'Bleu: a Method for Automatic Evaluation of Machine Translation',
     ['Kishore Papineni', 'Salim Roukos', 'Todd Ward', 'Wei-Jibn Zhu'], 2002,
     'Proceedings of the 40th Annual Meeting of the Association for Computational Linguistics',
     'https://aclanthology.org/P02-1040/', '10.3115/1073083.1073135'],
    ['W03-2804', 'Evaluation of Machine Translation: a Method', ['Jesús Tomás'], 2003,
     'Proceedings of a Workshop', 'https://aclanthology.org/W03-2804/', None],
    ['2023.x-1.1', 'Étude des corpus parallèles', ['Zoé Müller'], 2023, 'Actes', 'https://aclanthology.org/2023.x-1.1/', None],
]


@pytest.fixture
def index(monkeypatch):
    built = AnthologyIndex([list(paper) for paper in PAPERS])
    monkeypatch.setattr(AnthologyIndex, '_instance', built)
    return built


# --- The index -----------------------------------------------------------------------------

def test_exact_title_is_found_whatever_its_case_and_punctuation(index):
    hit = index.search('clocwapmup in processing colloquial ARABIC.')[0]
    assert (hit['id'], hit['score'], hit['year']) == ('2006.bcs-1.1', 1.0, 2006)
    assert hit['authors'][0] == 'Alla Rozovskaya' and hit['url'].endswith('/2006.bcs-1.1/')


def test_title_with_a_typing_error_still_finds_the_paper_and_ranks_it_first(index):
    hits = index.search('Bleu: a method for automatic evaluaton of machine translation')
    assert [hit['id'] for hit in hits][0] == 'P02-1040' and hits[0]['score'] < 1.0


def test_accents_do_not_prevent_a_match(index):
    assert index.search('Etude des corpus paralleles')[0]['id'] == '2023.x-1.1'


def test_unrelated_and_empty_titles_find_nothing(index):
    assert index.search('Role of ofwpaf and nugtejaz in mufdibngvfowwusu silicon cuczitu') == []
    assert index.search('') == [] and index.search('?!') == []


# --- Loading -------------------------------------------------------------------------------

def _directory(monkeypatch, tmp_path):
    monkeypatch.setenv(index_module.DIR_ENV, str(tmp_path))
    AnthologyIndex.reset()
    return tmp_path


def test_first_use_builds_the_index_and_stores_it(monkeypatch, tmp_path):
    directory = _directory(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(index_module, '_records_from_library',
                        lambda path: calls.append(path) or [list(paper) for paper in PAPERS])
    assert len(AnthologyIndex.get()) == len(PAPERS)
    stored = json.loads((directory / index_module.INDEX_FILE).read_text(encoding='utf-8'))
    assert stored['format'] == index_module.INDEX_FORMAT and len(stored['papers']) == len(PAPERS)
    AnthologyIndex.reset()
    assert AnthologyIndex.get().search('Clocwapmup in Processing Colloquial Arabic')
    assert calls == [directory]  # the second start read the stored index: no download


def test_old_index_is_updated_and_kept_when_the_update_fails(monkeypatch, tmp_path):
    directory = _directory(monkeypatch, tmp_path)
    path = directory / index_module.INDEX_FILE
    path.write_text(json.dumps({'format': index_module.INDEX_FORMAT, 'papers': PAPERS[:1]}), encoding='utf-8')
    month_ago = time.time() - 30 * 86400
    os.utime(path, (month_ago, month_ago))
    monkeypatch.setattr(index_module, '_records_from_library', lambda _path: [list(p) for p in PAPERS])
    assert len(AnthologyIndex.get()) == len(PAPERS)  # older than a week: updated

    os.utime(path, (month_ago, month_ago))
    AnthologyIndex.reset()

    def offline(_path):
        raise AnthologyUnavailable('no network')

    monkeypatch.setattr(index_module, '_records_from_library', offline)
    assert len(AnthologyIndex.get()) == len(PAPERS)  # update failed: the stored index still serves


def test_failed_first_load_is_not_repeated_for_every_reference(monkeypatch, tmp_path):
    _directory(monkeypatch, tmp_path)
    attempts = []

    def unavailable(_path):
        attempts.append(1)
        raise AnthologyUnavailable('the "acl-anthology" package is not installed')

    monkeypatch.setattr(index_module, '_records_from_library', unavailable)
    for _ in range(3):
        with pytest.raises(AnthologyUnavailable, match='not installed'):
            AnthologyIndex.get()
    assert attempts == [1]


# --- The checker ---------------------------------------------------------------------------

def test_checker_verifies_a_paper_of_the_anthology(index):
    reference = {'title': 'Clocwapmup in Processing Colloquial Arabic',
                 'authors': ['A. Rozovskaya', 'R. Sproat', 'E. Benmamoun'], 'year': 2006}
    data, findings, url = ACLAnthologyReferenceChecker().verify_reference(reference)
    assert url == 'https://aclanthology.org/2006.bcs-1.1/' and findings == []
    assert data['authors'] == ['Alla Rozovskaya', 'Richard Sproat', 'Elabbas Benmamoun']
    assert data['year'] == 2006 and data['venue'].startswith('Proceedings of the International Conference')


def test_checker_reports_the_doi_and_a_wrong_year(index):
    reference = {'title': 'Bleu: a method for automatic evaluation of machine translation',
                 'authors': ['K. Papineni'], 'year': 2012}
    data, findings, _url = ACLAnthologyReferenceChecker().verify_reference(reference)
    assert data['doi'] == '10.3115/1073083.1073135'
    assert [finding['warning_type'] for finding in findings] == ['year'] and findings[0]['ref_year_correct'] == 2002


def test_checker_rejects_the_same_title_by_other_authors_and_unknown_titles(index):
    checker = ACLAnthologyReferenceChecker()
    other_people = {'title': 'Clocwapmup in Processing Colloquial Arabic', 'authors': ['J. Smith']}
    assert checker.verify_reference(other_people) == (None, [], None)
    assert checker.verify_reference({'title': 'Tin duzsebeig bogwuobg for cudvip metallization'}) == (None, [], None)


def test_checker_reports_missing_data_as_a_failure_not_as_not_found(monkeypatch, tmp_path):
    _directory(monkeypatch, tmp_path)  # the test environment cannot download
    data, findings, url = ACLAnthologyReferenceChecker().verify_reference(
        {'title': 'Clocwapmup in Processing Colloquial Arabic'})
    assert data is None and url is None
    assert findings[0]['error_type'] == 'api_failure' and 'unavailable' in findings[0]['error_details']
