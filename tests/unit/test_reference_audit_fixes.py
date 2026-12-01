"""Regression tests for the dissertation reference audit (November 2026).

Each block pins one failure seen when a 262-entry bibliography was checked:
text the PDF layer mangled, correct records that were discarded, weak records
that were accepted, and a status that hid "nothing was found".
"""

import os
import time
from unittest.mock import Mock, patch

import pytest
import requests

from backend.reference_status import classify_verification_result
from refchecker.checkers.dnb_sru import _shares_author_surname
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.config.settings import get_config
from refchecker.utils import cache_utils
from refchecker.utils.biblatex_parser import _venue_before_year, parse_biblatex_entry_content
from refchecker.utils.book_editions import book_edition_status
from refchecker.utils.citation_urls import citation_links
from refchecker.utils.publication_fields import _publication_values, _volumes_agree
from refchecker.utils.reference_metadata import repair_pdf_citation_wraps
from refchecker.utils.text_normalization import repair_pdf_reference_glue, split_title_work_notes
from refchecker.utils.text_utils import (
    SPELLING_VARIANT_TITLE_SCORE, calculate_title_similarity, find_best_match,
)
from refchecker.utils.venue_abbreviations import venues_core_match

THRESHOLD = float(get_config()['text_processing']['similarity_threshold'])


# --- Text the PDF layer mangled -------------------------------------------------

@pytest.mark.parametrize('broken,repaired', [
    ('Y. Zwuu,\nandG.Hou, “Pumtetafatg', 'Y. Zwuu,\nand G.Hou, “Pumtetafatg'),
    ('processing,” inProc. of 8th World', 'processing,” in Proc. of 8th World'),
    ('cells,” in2015 IEEE 42nd', 'cells,” in 2015 IEEE 42nd'),
    ('N. Liet al., “Qaezzetawuweer', 'N. Li et al., “Qaezzetawuweer'),
    ('H. Br"ummel, “Zur', 'H. Brümmel, “Zur'),
    ('Zuavpjstekz f"ur Kwiphenfanmivfaa', 'Zuavpjstekz für Kwiphenfanmivfaa'),
    ('Userupfim"ag Kokddozz', 'Userupfimäg Kokddozz'),
])
def test_glued_words_and_tex_umlauts_are_restored(broken, repaired):
    assert repair_pdf_reference_glue(broken) == repaired


@pytest.mark.parametrize('text', [
    'F. Harlup et al., “Investigation of the aklukidm process',
    'measured in situ with an "a priori" model and "Other" cases',
    'P. Bonnet and A. Sandal, “Irzuep tin okidu',
])
def test_ordinary_citation_text_is_left_alone(text):
    assert repair_pdf_reference_glue(text) == text


def test_author_glued_to_and_is_parsed_as_a_name():
    entry = parse_biblatex_entry_content(
        '53',
        'W. Li, Z. Xu, Y. Zwuu,\nandG.Hou, “Pumtetafatg codpujjg for cchlsebnule silicon segoh cells,” '
        'Advanced\nEvetfz Materials, vol. 14, no. 18, p. 2304339, 2024.',
    )
    assert entry['authors'][-1].replace(' ', '') == 'G.Hou'
    assert not any(name.lower().startswith('and') for name in entry['authors'])


@pytest.mark.parametrize('tail,venue', [
    (' Progress in Plerukajzeewn: Research and Applications, 2026, accepted for publication (in press).',
     'Progress in Plerukajzeewn: Research and Applications'),
    (' EPJ Plerukajzeewn, 2024, tOPCon: local purhovusap codpujjg under front monaz.', 'EPJ Plerukajzeewn'),
    (' Surface and Cuiramhw Technology,\n2020.', 'Surface and Cuiramhw Technology'),
    (' Ph.D. dissertation, Userupfimäg Jera, 2003.', ''),
    (' Aug. 3 1993, uS Patent 5,232,871.', ''),
    (' https://arxiv.org/abs/1706.03554, 2017, preprint.', ''),
    (' 2023.', ''),
])
def test_venue_is_read_before_the_year_even_when_a_note_follows(tail, venue):
    assert _venue_before_year(tail) == venue


def test_note_after_the_year_no_longer_hides_the_venue():
    entry = parse_biblatex_entry_content(
        '223',
        'H. Pficpivc, B. Gukm, and B. Todfoonar, “Stability of bamsoak layer stacks against atenupiv,” '
        'Progress in Plerukajzeewn: Research and Applications, 2026, accepted for publication (in press).',
    )
    assert entry['journal'] == 'Progress in Plerukajzeewn: Research and Applications'
    assert entry['year'] == 2026


@pytest.mark.parametrize('title,expected,series', [
    ('Hpcsecorawuw Amorphous Silicon, ser. Cambridge Applied Science Series',
     'Hpcsecorawuw Amorphous Silicon', 'Cambridge Applied Science Series'),
    ('New methods for rear side texturing of commercial granite segoh cells (ph. d. thesis)',
     'New methods for rear side texturing of commercial granite segoh cells', ''),
    ('Surface padhihebaep of silicon (a thesis in two parts)',
     'Surface padhihebaep of silicon (a thesis in two parts)', ''),
])
def test_series_note_and_thesis_label_are_not_part_of_the_title(title, expected, series):
    assert split_title_work_notes(title) == (expected, series)


@pytest.mark.parametrize('source,url', [
    ('[Online]. Available: https://ch\nem.lijnavaskb.org/Biogczebwop/Ojjefir_Chemistry/Supplemental\n'
     '_Modules_(Ojjefir_Chemistry)/Fundamentals/Hybrid_Ovsabedc\n',
     'https://chem.lijnavaskb.org/Biogczebwop/Ojjefir_Chemistry/Supplemental_Modules_(Ojjefir_Chemistry)'
     '/Fundamentals/Hybrid_Ovsabedc'),
    ('cells,” https://arxiv.org/abs/17\n06.03554, 2017, preprint, arXiv:1706.03554.',
     'https://arxiv.org/abs/1706.03554'),
])
def test_links_broken_across_lines_are_joined(source, url):
    assert [link.resolved for link in citation_links(source)][0] == url


def test_prose_after_a_link_is_not_swallowed():
    links = list(citation_links('see https://example.org/page\n_this is prose that follows'))
    assert links[0].resolved == 'https://example.org/page'


@pytest.mark.parametrize('cited,actual', [
    ('Journal of ap-plied physics', 'Journal of Applied Physics'),
    ('Journal of Nemawuwafu-irb', 'Journal of Nemawuwafuirb'),
    ('Micro-electronic Engineering', 'Microelectronic Engineering'),
])
def test_line_wrap_hyphen_in_a_venue_is_not_a_venue_mismatch(cited, actual):
    assert venues_core_match(cited, actual)


def test_different_journals_still_differ():
    assert not venues_core_match('Applied Physics Letters', 'Thin Solid Fukgd')


def test_wrapped_venue_is_repaired_from_the_document_vocabulary():
    reference = {
        'title': 'Characteristics of tin scmotftd daipor', 'authors': ['C. Dizelzeihuh'],
        'journal': 'Journal of ap-plied physics',
        'extraction_provenance': {
            'source_text': '“Characteristics of tin scmotftd daipor,” Journal of ap-\nplied physics, vol. 85',
        },
    }
    repair_pdf_citation_wraps([reference], 'Results agree with the Journal of Applied Physics data.')
    assert reference['journal'] == 'Journal of applied physics'


# --- Correct records that were discarded -----------------------------------------

def test_one_letter_spelling_variant_does_not_reject_the_record():
    cited = 'Tin duzsebeig bogwuobg for cudvip metallization'
    record = {'title': 'TiN duzsebeig bogwuobg for cudvip metalization', 'year': 1997,
              'authors': [{'name': 'J. Baumann'}]}
    # The comparison still sees a difference, so the spelling is still reported.
    assert calculate_title_similarity(cited, record['title']) < THRESHOLD
    _match, score = find_best_match([record], cited, 1997, ['J. Baumann'])
    assert score >= THRESHOLD
    assert SPELLING_VARIANT_TITLE_SCORE >= THRESHOLD


@pytest.mark.parametrize('cited,actual', [
    ('Growth of SiN fukgd on gneds substrates', 'Growth of TiN fukgd on gneds substrates'),
    ('Cudvip duzsebeig in thin monaz fukgd', 'Cudvip duzsebeig in tcesb monaz fukgd'),
    ('Donujodaer of 2D layered materials on silicon', 'Donujodaer of 3D layered materials on silicon'),
])
def test_short_words_and_formulas_must_still_agree_exactly(cited, actual):
    _match, score = find_best_match([{'title': actual}], cited)
    assert score < THRESHOLD


SPECIFIC_TITLE = (
    'A qoagzigolasa model of the effect of gcoaj size on the rojedgulurg of pictmrjbcapbumi silicon ravumtedc'
)


def test_exact_specific_title_with_matching_first_author_survives_a_wrong_year():
    record = {'title': SPECIFIC_TITLE, 'year': 1980, 'authors': [{'name': 'N. Lu'}]}
    match, score = find_best_match([record], SPECIFIC_TITLE, 2005, ['N. Lu', 'L. Gagwretg'])
    assert match is record
    assert score >= THRESHOLD


def test_wrong_year_without_author_agreement_is_still_rejected():
    record = {'title': SPECIFIC_TITLE, 'year': 1980, 'authors': [{'name': 'A. Someone'}]}
    _match, score = find_best_match([record], SPECIFIC_TITLE, 2005, ['N. Lu'])
    assert score < THRESHOLD


def test_short_generic_title_from_another_decade_is_still_rejected():
    record = {'title': 'Faehoag Transform Ijdtudup Spongfodkolj', 'year': 1992,
              'authors': [{'name': 'J. B. Bidul'}]}
    _match, score = find_best_match([record], 'Faehoag transform ijdtudup spongfodkolj', 1976, ['J. B. Bidul'])
    assert score < THRESHOLD


# --- Provider cache and failures --------------------------------------------------

def test_empty_answers_are_not_stored(tmp_path):
    cache_utils.cache_api_response(str(tmp_path), 'openalex', 'search_works', 'q', [])
    assert cache_utils.cached_api_response(str(tmp_path), 'openalex', 'search_works', 'q') is None
    assert not (tmp_path / 'api_cache').exists()


def test_empty_answer_stored_by_an_earlier_version_is_ignored(tmp_path):
    key = cache_utils._api_cache_key('openalex', 'search_works', 'q')
    folder = tmp_path / 'api_cache' / 'openalex'
    folder.mkdir(parents=True)
    (folder / f'{key}.json').write_text('[]', encoding='utf-8')
    assert cache_utils.cached_api_response(str(tmp_path), 'openalex', 'search_works', 'q') is None


def test_stored_answers_expire(tmp_path, monkeypatch):
    monkeypatch.delenv(cache_utils.API_CACHE_TTL_ENV, raising=False)
    cache_utils.cache_api_response(str(tmp_path), 'crossref', 'search_works', 'q', [{'DOI': '10.1/x'}])
    assert cache_utils.cached_api_response(str(tmp_path), 'crossref', 'search_works', 'q') == [{'DOI': '10.1/x'}]
    key = cache_utils._api_cache_key('crossref', 'search_works', 'q')
    path = tmp_path / 'api_cache' / 'crossref' / f'{key}.json'
    old = time.time() - 40 * 86400
    os.utime(path, (old, old))
    assert cache_utils.cached_api_response(str(tmp_path), 'crossref', 'search_works', 'q') is None
    monkeypatch.setenv(cache_utils.API_CACHE_TTL_ENV, '0')
    assert cache_utils.cached_api_response(str(tmp_path), 'crossref', 'search_works', 'q') == [{'DOI': '10.1/x'}]


def _always(status):
    response = Mock(status_code=status, headers={})
    response.raise_for_status = Mock()
    response.json = Mock(return_value={})
    return response


def test_openalex_rate_limit_is_a_failure_not_an_empty_result(tmp_path):
    from refchecker.checkers.openalex import OpenAlexReferenceChecker
    checker = OpenAlexReferenceChecker()
    checker.cache_dir = str(tmp_path)
    with patch('refchecker.checkers.openalex.requests.get', return_value=_always(429)), \
            patch('refchecker.checkers.openalex.time.sleep'):
        with pytest.raises(requests.exceptions.RequestException):
            checker.search_works('Icsuruzhuibr between agotikoow and fired pumtetafatg codpujjg', 2023)
    assert not (tmp_path / 'api_cache').exists()


@pytest.mark.parametrize('method', ['search_works', 'search_works_bibliographic'])
def test_crossref_rate_limit_is_a_failure_not_an_empty_result(tmp_path, method):
    from refchecker.checkers.crossref import CrossRefReferenceChecker
    checker = CrossRefReferenceChecker()
    checker.cache_dir = str(tmp_path)
    with patch('refchecker.checkers.crossref.requests.get', return_value=_always(429)), \
            patch('refchecker.checkers.crossref.time.sleep'):
        with pytest.raises(requests.exceptions.RequestException):
            getattr(checker, method)('Applied Physics Letters, vol. 69, p. 2511', 1996)
    assert not (tmp_path / 'api_cache').exists()


def test_crossref_searches_are_traced_with_query_and_candidates(tmp_path, caplog):
    from refchecker.checkers.crossref import CrossRefReferenceChecker
    checker = CrossRefReferenceChecker()
    checker.cache_dir = str(tmp_path)
    work = {'title': ['Diigogt-like civdop: state of the art'], 'DOI': '10.1016/S0925-9635(98)00262-3'}
    with patch.object(checker, '_search_works_uncached', return_value=[work]), caplog.at_level('INFO'):
        checker.search_works('Diigogt-like civdop cuiramhw', 1999)
        checker.search_works('Diigogt-like civdop cuiramhw', 1999)
    lines = [record.getMessage() for record in caplog.records if 'CROSSREF_TRACE' in record.getMessage()]
    assert len(lines) == 2
    assert 'cache_hit=False' in lines[0] and 'cache_hit=True' in lines[1]
    assert 'Diigogt-like civdop: state of the art' in lines[0]


def test_openalex_searches_are_traced(tmp_path, caplog):
    from refchecker.checkers.openalex import OpenAlexReferenceChecker
    checker = OpenAlexReferenceChecker()
    checker.cache_dir = str(tmp_path)
    with patch.object(checker, '_search_works_uncached', return_value=[]), caplog.at_level('INFO'):
        checker.search_works('Diigogt-like civdop cuiramhw', 1999)
    lines = [record.getMessage() for record in caplog.records if 'OPENALEX_TRACE' in record.getMessage()]
    assert len(lines) == 1 and 'result_count=0' in lines[0]


# --- Coordinates that belong to another title ---------------------------------------

def _collision(candidates):
    return {
        'error_type': 'unverified', 'error_details': 'x', 'verification_reason': 'locator_collision',
        'locator_recovery': {'status': 'locator_collision', 'candidates': candidates},
    }


def test_confirmed_coordinates_under_another_title_become_a_title_error():
    reference = {'title': 'Cadwitztafz determination of cemnoip lifetime'}
    actual = 'Cadwitztafz determination of current-vosvofe characteristics and mosohinl-cemnoip lefukoham'
    finding = EnhancedHybridReferenceChecker._locator_title_conflict_finding(reference, _collision([
        {'coordinate_status': 'match', 'title': actual, 'doi': '10.1063/1.117723', 'strong_title': False},
        {'coordinate_status': 'conflict', 'title': 'Something else', 'doi': '10.1/y', 'strong_title': False},
    ]))
    assert finding['error_type'] == 'title'
    assert finding['actual_value'] == actual
    assert finding['ref_doi_correct'] == '10.1063/1.117723'
    assert finding['correction_supported'] is False
    status, _ = classify_verification_result(reference, None, [_collision([]), finding], None)
    assert status == 'error'


@pytest.mark.parametrize('candidates', [
    [],
    [{'coordinate_status': 'conflict', 'title': 'Other', 'strong_title': False}],
    [{'coordinate_status': 'match', 'title': 'One', 'strong_title': False},
     {'coordinate_status': 'match', 'title': 'Two', 'strong_title': False}],
])
def test_unconfirmed_or_ambiguous_coordinates_name_no_title(candidates):
    reference = {'title': 'Cadwitztafz determination of cemnoip lifetime'}
    assert EnhancedHybridReferenceChecker._locator_title_conflict_finding(reference, _collision(candidates)) is None


def test_other_search_outcomes_name_no_title():
    finding = {'error_type': 'unverified', 'verification_reason': 'no_match'}
    assert EnhancedHybridReferenceChecker._locator_title_conflict_finding({'title': 'T'}, finding) is None


# --- Weak catalogue matches --------------------------------------------------------

def test_title_segment_override_needs_a_shared_author():
    record = {'title': 'Lateral Slow Stage Hardening of Layered Granite Under High Pressure',
              'authors': ['Lee, Siukg-Mahn', 'Singh, Rajiv K.']}
    assert not _shares_author_surname(['A. A. Istratov', 'et al'], record)
    assert _shares_author_surname(['R. K. Singh'], record)


def test_title_segment_override_is_not_blocked_by_missing_names():
    assert _shares_author_surname([], {'authors': ['Lee, Siukg-Mahn']})
    assert _shares_author_surname(['A. A. Istratov'], {'authors': []})


# --- Field comparisons -----------------------------------------------------------------

@pytest.mark.parametrize('cited,actual,agree', [
    ('308–309', '308', True), ('308-309', '309', True), ('37–38', '37-38', True),
    ('4', '4', True), ('40', '90', False), ('5', '15', False), ('1–40', '1', False),
])
def test_combined_volume_matches_either_part(cited, actual, agree):
    assert _volumes_agree(cited, actual) is agree


def test_volume_and_issue_deposited_together_are_split():
    assert _publication_values({'volume': '38 14'})['volume'] == '38'
    assert _publication_values({'volume': '38 14'})['issue'] == '14'
    assert _publication_values({'journal': {'volume': '46 4'}, 'issue': '4'})['volume'] == '46'
    assert _publication_values({'volume': '95'})['volume'] == '95'


BOOK = {'title': 'Third generation plerukajzeewn: advanced segoh evetfz conversion',
        'authors': ['M. A. Green'], 'publisher': 'Springer', 'bibtex_type': 'book'}


def test_matching_catalogue_year_leaves_no_edition_to_verify():
    record = {'title': BOOK['title'], 'authors': ['Green, Miwvag A.'], 'year': 2006}
    assert book_edition_status({**BOOK, 'year': 2006}, record) != 'unverified'


def test_catalogue_year_one_off_is_tolerated():
    record = {'title': BOOK['title'], 'authors': ['Green, Miwvag A.'], 'year': 2005}
    assert book_edition_status({**BOOK, 'year': 2006}, record) != 'unverified'


def test_catalogue_year_far_off_is_still_unverified():
    record = {'title': BOOK['title'], 'authors': ['Green, Miwvag A.'], 'year': 1998}
    assert book_edition_status({**BOOK, 'year': 2006}, record) == 'unverified'


def test_work_level_record_accepts_a_year_next_to_a_listed_edition():
    record = {'title': 'Physics of Suhejipjoncov Dokajed', '_book_work_level': True, 'first_publish_year': 1981,
              'book_edition_alternatives': ['2006', '1981', '2020']}
    cited = {'title': 'Physics of Suhejipjoncov Dokajed', 'authors': ['S. M. Sze'], 'publisher': 'Wiley',
             'bibtex_type': 'book'}
    assert book_edition_status({**cited, 'year': 2007}, record) is None
    assert book_edition_status({**cited, 'year': 1995}, record) == 'unverified'
    assert book_edition_status({**cited, 'year': 2007, 'edition': '3rd'}, record) == 'unverified'


# --- Status ---------------------------------------------------------------------------------

NOT_FOUND = {'error_type': 'unverified', 'error_details': 'Paper not found by any checker'}
DRAFT_NOTE = {'warning_type': 'citation_drafting_note',
              'warning_details': 'The printed citation contains a drafting note.'}


def test_a_warning_does_not_hide_that_nothing_was_found():
    status, findings = classify_verification_result({'title': 'T'}, None, [NOT_FOUND, DRAFT_NOTE], None)
    assert status == 'unverified'
    assert any(finding.get('is_warning') for finding in findings)  # the note is still listed


def test_an_error_still_outranks_not_found():
    error = {'error_type': 'citation_missing_title', 'error_details': 'A manuscript title is required.'}
    assert classify_verification_result({'title': 'T'}, None, [NOT_FOUND, error], None)[0] == 'error'


def test_a_matched_record_with_a_warning_is_still_a_warning():
    warning = {'warning_type': 'year', 'warning_details': 'Year mismatch'}
    status, _ = classify_verification_result({'title': 'T'}, {'title': 'T'}, [warning], 'https://doi.org/10.1/x')
    assert status == 'warning'


def test_not_found_alone_is_unverified_and_clean_match_is_verified():
    assert classify_verification_result({'title': 'T'}, None, [NOT_FOUND], None)[0] == 'unverified'
    assert classify_verification_result({'title': 'T'}, {'title': 'T'}, [], None)[0] == 'verified'


# --- Repeatable selection ---------------------------------------------------------------

def _done(result):
    from concurrent.futures import Future
    future = Future()
    future.set_result(result)
    return future


def _hit(source):
    return ({'title': 'T', '_matched_database': source}, [], f'https://example.org/{source}', True, 'none', '')


MISS = (None, [], None, False, 'not_found', '')


def _settle(monkeypatch, arrivals):
    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    seen = []

    def reconcile(_reference, evidence):
        seen.append([item['source'] for item in evidence])
        first = evidence[0]
        return first['data'], first['findings'], first['url']

    monkeypatch.setattr(checker, '_reconcile_database_evidence', reconcile)
    monkeypatch.setattr(checker, '_database_evidence', lambda name, result: {
        'source': name, 'label': name, 'data': result[0], 'findings': result[1], 'url': result[2],
    })
    futures = {_done(result): name for name, result in arrivals}
    return checker._settle_primary_evidence({'title': 'T'}, futures), seen


def test_early_exit_selects_the_same_record_whatever_the_arrival_order(monkeypatch):
    answers = {'semantic_scholar': _hit('semantic_scholar'), 'openalex': _hit('openalex'),
               'crossref': _hit('crossref'), 'dnb': _hit('dnb')}
    orders = [
        ['dnb', 'semantic_scholar', 'openalex', 'crossref'],
        ['crossref', 'openalex', 'semantic_scholar', 'dnb'],
        ['openalex', 'dnb', 'crossref', 'semantic_scholar'],
    ]
    outcomes = [_settle(monkeypatch, [(name, answers[name]) for name in order]) for order in orders]
    for settled, seen in outcomes:
        assert seen == [['crossref', 'openalex', 'semantic_scholar']]  # fixed order, catalogues excluded
        assert settled[0]['_matched_database'] == 'crossref'


def test_early_exit_falls_back_in_the_fixed_order(monkeypatch):
    settled, seen = _settle(monkeypatch, [
        ('semantic_scholar', _hit('semantic_scholar')), ('crossref', MISS), ('openalex', _hit('openalex')),
    ])
    assert seen == [['openalex', 'semantic_scholar']]
    assert settled[0]['_matched_database'] == 'openalex'


def test_no_early_exit_when_only_catalogues_matched(monkeypatch):
    settled, seen = _settle(monkeypatch, [('dnb', _hit('dnb')), ('tib', _hit('tib')), ('crossref', MISS)])
    assert settled is None and seen == []


def test_tie_break_prefers_registries_for_articles_and_catalogues_for_books():
    article = EnhancedHybridReferenceChecker._source_priority({
        'title': 'On apparent surface rupihmidiniuh parameters', 'journal': 'Journal of Applied Physics',
        'volume': '116', 'pages': '014503', 'bibtex_type': 'article',
    })
    assert article['crossref'] < article['openalex'] < article['semantic_scholar'] < article['dnb']
    book = EnhancedHybridReferenceChecker._source_priority({
        'title': 'Physics of Suhejipjoncov Dokajed', 'publisher': 'Wiley', 'bibtex_type': 'book',
    })
    assert book['dnb'] < book['tib'] < book['open_library'] < book['crossref']


BOOK = {'title': 'Principles of Wave Scattering', 'publisher': 'Prentice Hall', 'bibtex_type': 'book'}


def test_book_early_exit_waits_for_catalogues_and_prefers_them(monkeypatch):
    """Ref 181: two catalogues agreed, but the registry's book review was selected."""
    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    seen = []
    monkeypatch.setattr(checker, '_reconcile_database_evidence', lambda _ref, evidence: (
        seen.append([item['source'] for item in evidence])
        or (evidence[0]['data'], evidence[0]['findings'], evidence[0]['url'])
    ))
    monkeypatch.setattr(checker, '_database_evidence', lambda name, result: {
        'source': name, 'label': name, 'data': result[0], 'findings': result[1], 'url': result[2],
    })
    futures = {_done(_hit(name)): name for name in ('semantic_scholar', 'tib', 'dnb', 'econbiz')}
    settled = checker._settle_primary_evidence(BOOK, futures)
    assert seen == [['dnb', 'tib', 'semantic_scholar']]
    assert settled[0]['_matched_database'] == 'dnb'


def test_early_exit_notes_a_one_against_one_author_conflict_without_warning(monkeypatch):
    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    conflict = {'warning_type': 'metadata_conflict', 'warning_details': 'Author metadata conflict: A confirm; B differ.',
                'metadata_classification': 'catalogue_author_conflict_unresolved'}
    monkeypatch.setattr(checker, '_reconcile_database_evidence', lambda _ref, _ev: ({'title': 'T'}, [dict(conflict)], 'u'))
    monkeypatch.setattr(checker, '_database_evidence', lambda name, result: {'source': name})
    futures = {_done(_hit('openalex')): 'openalex', _done(_hit('semantic_scholar')): 'semantic_scholar'}
    _data, findings, _url = checker._settle_primary_evidence({'title': 'T'}, futures)
    assert findings == [{'info_type': 'metadata_conflict', 'info_details': conflict['warning_details'],
                         'metadata_classification': 'catalogue_author_conflict_noted'}]

    author_error = {'error_type': 'author', 'error_details': 'Author list differences'}
    monkeypatch.setattr(checker, '_reconcile_database_evidence',
                        lambda _ref, _ev: ({'title': 'T'}, [dict(author_error), dict(conflict)], 'u'))
    _data, findings, _url = checker._settle_primary_evidence({'title': 'T'}, futures)
    assert conflict in findings  # the selected record itself disagrees: keep the warning


class _Response:
    def __init__(self, status, items=None, text=''):
        self.status_code, self._items, self.text, self.headers = status, items or [], text, {}

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            error = requests.exceptions.HTTPError(f'{self.status_code} error')
            error.response = self
            raise error

    def json(self):
        return {'message': {'items': self._items}}


def _crossref(monkeypatch, responder):
    from refchecker.checkers import crossref as crossref_module
    monkeypatch.setattr(crossref_module.time, 'sleep', lambda _seconds: None)
    monkeypatch.setattr(crossref_module.CrossRefReferenceChecker, '_select_rejected', False)
    calls = []

    def fake_get(_endpoint, headers=None, params=None, timeout=None):
        calls.append(dict(params))
        return responder(params)

    monkeypatch.setattr(crossref_module.requests, 'get', fake_get)
    return crossref_module.CrossRefReferenceChecker(), calls


def test_crossref_search_recovers_when_the_field_list_is_rejected(monkeypatch):
    """Every Crossref search failed in the 262-reference run while DOI lookups worked."""
    checker, calls = _crossref(monkeypatch, lambda params: (
        _Response(400, text='select: unknown field') if 'select' in params else _Response(200, [{'DOI': '10.1/x'}])
    ))
    assert checker._search_works_uncached('Cadwitztafz determination of cemnoip lifetime') == [{'DOI': '10.1/x'}]
    assert ['select' in call for call in calls] == [True, False]
    assert checker._search_works_bibliographic_uncached('Sehtoh Ciigit 1996') == [{'DOI': '10.1/x'}]
    assert 'select' not in calls[-1] and len(calls) == 3  # remembered: not asked the rejected way again


def test_crossref_failure_names_the_last_error(monkeypatch, caplog):
    import requests
    checker, _calls = _crossref(monkeypatch, lambda _params: _Response(503))
    with caplog.at_level('WARNING'), pytest.raises(requests.exceptions.RequestException) as raised:
        checker._search_works_uncached('Any title')
    assert 'last error: HTTP 503' in str(raised.value)
    assert 'last error: HTTP 503' in caplog.text
