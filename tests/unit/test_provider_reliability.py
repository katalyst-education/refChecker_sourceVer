"""Provider diagnostics, health check, request savings, type gate, author notes.

Follow-up to the 262-reference dissertation runs of 2026-11-30: every Crossref
search failed without a logged reason, books were matched to journal reviews,
and two references were flagged for a database's own spelling of an author.
"""

import json
import re
import types
import logging
import os
import time
from pathlib import Path

import pytest

from backend.reference_status import classify_verification_result
from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.utils import cache_utils, provider_diagnostics, provider_health
from refchecker.utils.candidate_identity import (
    assess_document_type_compatibility, cited_as_whole_book, looks_like_publisher,
)



class _Response:
    def __init__(self, status, text='', headers=None, url='https://api.example.org/works?query=x'):
        self.status_code, self.text, self.headers, self.url = status, text, headers or {}, url


# --- Items 1 and 8: why a request failed ------------------------------------------------

def test_a_failed_request_is_logged_with_status_limits_and_body(caplog):
    provider_diagnostics.reset()
    response = _Response(
        429, text='{"message": "Too many concurrent requests"}',
        headers={'X-Rate-Limit-Limit': '5', 'x-concurrency-limit': '1', 'Retry-After': '2', 'Server': 'nginx'},
        url='https://api.crossref.org/works?query=x&mailto=someone@example.org&api_key=SECRET',
    )
    with caplog.at_level(logging.WARNING, logger='refchecker.utils.provider_diagnostics'):
        provider_diagnostics.note_response('crossref', 'search', response)
    line = caplog.text
    assert '[PROVIDER_FAILURE] provider=crossref stage=search http_status=429' in line
    assert 'x-concurrency-limit' in line and 'Retry-After' in line and 'Server' not in line
    assert 'Too many concurrent requests' in line
    assert 'SECRET' not in line and 'someone@example.org' not in line


def test_repeated_failures_are_counted_but_not_logged_forever(caplog):
    provider_diagnostics.reset()
    with caplog.at_level(logging.WARNING, logger='refchecker.utils.provider_diagnostics'):
        for _ in range(20):
            provider_diagnostics.note_response('openalex', 'title_search', _Response(429))
        provider_diagnostics.note_response('openalex', 'title_search', _Response(200))
        provider_diagnostics.note_exception('openalex', 'title_search', TimeoutError('read timed out'))
        provider_diagnostics.note_cache_hit('openalex')
    assert caplog.text.count('http_status=429') == 5
    assert provider_diagnostics.summary()['openalex'] == {
        'http_429': 20, 'ok': 1, 'error_TimeoutError': 1, 'cache_hit': 1,
    }


def test_run_summary_has_one_line_per_database(caplog):
    provider_diagnostics.reset()
    provider_diagnostics.note_response('crossref', 'search', _Response(200))
    provider_diagnostics.note_response('crossref', 'search', _Response(400))
    with caplog.at_level(logging.INFO, logger='refchecker.utils.provider_diagnostics'):
        provider_diagnostics.log_summary()
    assert "[PROVIDER_SUMMARY] provider=crossref ok=1 cache_hits=0 failed=1 failures={'http_400': 1}" in caplog.text


def test_crossref_searches_run_one_at_a_time_without_a_contact_email(monkeypatch):
    """Without an e-mail Crossref serves one search at a time; the tool sent three."""
    import threading
    from refchecker.checkers import crossref as module
    monkeypatch.setattr(module.CrossRefReferenceChecker, '_select_rejected', False)
    # The checker reads the address from the environment; a developer's .env must not count.
    monkeypatch.delenv('REFCHECKER_CONTACT_EMAIL', raising=False)
    running, peak, lock = [0], [0], threading.Lock()

    class Ok:
        status_code, headers, text, url = 200, {}, '', ''

        def raise_for_status(self):
            pass

        def json(self):
            return {'message': {'items': [{'DOI': '10.1/x'}]}}

    def fake_get(*_args, **_kwargs):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.02)
        with lock:
            running[0] -= 1
        return Ok()

    monkeypatch.setattr(module.requests, 'get', fake_get)
    checker = module.CrossRefReferenceChecker()
    checker.request_delay = 0
    threads = [threading.Thread(target=checker._search_works_uncached, args=(f'title {n}',)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak[0] == 1
    assert 'mailto:' in module.CrossRefReferenceChecker(email='a@b.org').headers['User-Agent']


# --- Item 2: health check ---------------------------------------------------------------

class _Provider:
    cache_dir = '/some/cache'

    def __init__(self, behaviour):
        self.behaviour = behaviour

    def verify_reference(self, _reference):
        assert self.cache_dir is None  # a cached answer says nothing about today
        if self.behaviour == 'ok':
            return {'title': 'Deep learning'}, [], 'https://example.org'
        if self.behaviour == 'no_match':
            return None, [], None
        if self.behaviour == 'api_failure':
            return None, [{'error_type': 'api_failure', 'error_details': 'Provider request failed', 'http_status': 429}], None
        if self.behaviour == 'slow':
            time.sleep(1.0)
            return {'title': 'x'}, [], None
        raise RuntimeError('boom')


def test_health_check_reports_each_database(caplog):
    hybrid = type('Hybrid', (), {})()
    hybrid.crossref, hybrid.openalex = _Provider('api_failure'), _Provider('ok')
    hybrid.semantic_scholar, hybrid.dnb, hybrid.tib = _Provider('no_match'), _Provider('raises'), _Provider('slow')
    with caplog.at_level(logging.INFO, logger='refchecker.utils.provider_health'):
        results = {row['provider']: row for row in provider_health.check_providers(hybrid, timeout=0.3)}
    assert results['openalex']['status'] == 'ok'
    assert results['crossref']['status'] == 'failed' and 'HTTP 429' in results['crossref']['detail']
    assert results['semantic_scholar']['status'] == 'no_match'
    assert results['dnb']['status'] == 'failed' and 'RuntimeError: boom' in results['dnb']['detail']
    assert results['tib']['status'] == 'timeout'
    assert 'dblp' not in results  # not configured: not probed
    assert hybrid.crossref.cache_dir == '/some/cache'  # the real instance is untouched
    assert '[PROVIDER_HEALTH] provider=crossref status=failed' in caplog.text
    message = provider_health.health_message(list(results.values()))
    assert message.startswith('Database check: ') and 'CrossRef (Provider request failed (HTTP 429))' in message
    assert 'OpenAlex' not in message
    assert provider_health.health_message([results['openalex']]) is None


# --- Item 4: fewer requests -------------------------------------------------------------

def test_confirmed_nothing_found_is_cached_for_a_day_only(tmp_path, monkeypatch):
    cache = str(tmp_path)
    cache_utils.cache_api_response(cache, 'crossref', 'search_works', 'q', [])
    assert cache_utils.cached_api_response(cache, 'crossref', 'search_works', 'q') is None  # not vouched for
    cache_utils.cache_api_response(cache, 'crossref', 'search_works', 'q', [], confirmed_empty=True)
    assert cache_utils.cached_api_response(cache, 'crossref', 'search_works', 'q') == []
    path = next(Path(cache).rglob('*.json'))
    two_days_ago = time.time() - 2 * 86400
    os.utime(path, (two_days_ago, two_days_ago))
    assert cache_utils.cached_api_response(cache, 'crossref', 'search_works', 'q') is None
    cache_utils.cache_api_response(cache, 'crossref', 'search_works', 'found', [{'DOI': '10.1/x'}])
    path = next(p for p in Path(cache).rglob('*.json') if '10.1/x' in p.read_text(encoding='utf-8'))
    os.utime(path, (two_days_ago, two_days_ago))
    assert cache_utils.cached_api_response(cache, 'crossref', 'search_works', 'found') == [{'DOI': '10.1/x'}]


@pytest.mark.parametrize('reference, expected', [
    ({'title': 'On apparent surface rupihmidiniuh parameters', 'journal': 'Journal of Applied Physics'},
     {'dblp': False, 'acl_anthology': False, 'econbiz': False}),
    ({'title': 'Cemnoip-seleftuke codpujjg in silicon segoh cells',
      'venue': '2015 IEEE 42nd psomobojrook specialist conference (PVSC)'},
     {'dblp': True, 'acl_anthology': False, 'econbiz': False}),
    ({'title': 'Neural machine translation by jointly learning to align and translate'},
     {'dblp': True, 'acl_anthology': True, 'econbiz': False}),
    ({'title': 'Learning cezdah and the economics of plerukajzeewn', 'journal': 'Evetfz Economics'},
     {'dblp': False, 'acl_anthology': False, 'econbiz': True}),
])
def test_subject_databases_are_deferred_unless_the_citation_fits(reference, expected):
    relevant = EnhancedHybridReferenceChecker._niche_provider_relevant
    assert {name: relevant(name, reference) for name in expected} == expected
    assert relevant('crossref', reference) is True


def _hinted(monkeypatch, doi, confirmed=True):
    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    monkeypatch.setattr(EnhancedHybridReferenceChecker, 'DOI_HINT_WAIT_SECONDS', 0.05)
    asked = []

    def try_api(name, _instance, reference):
        asked.append(reference.get('doi'))
        if reference.get('doi') and not confirmed:
            return None, [], None, False, 'not_found', ''
        return {'title': 'T'}, [], 'u', True, 'none', ''

    monkeypatch.setattr(checker, '_try_api', try_api)
    import threading
    hint = {'event': threading.Event(), 'doi': doi, 'pending': 0}
    if doi:
        hint['event'].set()
    return checker._try_crossref_with_doi_hint(object(), {'title': 'T'}, hint), asked


def test_crossref_is_asked_by_doi_once_another_registry_identified_the_work(monkeypatch):
    result, asked = _hinted(monkeypatch, '10.1063/1.4886595')
    assert asked == ['10.1063/1.4886595'] and result[0]['_doi_followup'] is True


def test_crossref_searches_as_before_without_a_hint_or_when_the_doi_is_not_confirmed(monkeypatch):
    _result, asked = _hinted(monkeypatch, None)
    assert asked == [None]
    result, asked = _hinted(monkeypatch, '10.1/wrong', confirmed=False)
    assert asked == ['10.1/wrong', None] and result[3] is True


# --- Item 5: a book is not a journal review ---------------------------------------------

BOOK_181 = {'title': 'Principles of Wave Scattering', 'authors': ['B. D. Cenkowj', 'S. R. Srihg'],
            'journal': 'Prentice Hall', 'year': 2001, 'bibtex_type': 'biblatex', 'type': 'other'}
REVIEW_181 = {'title': 'Principles of wave scattering', 'authors': [{'name': 'B. Cenkowj'}, {'name': 'J. Weymouth'}],
              'year': 1957, 'venue': 'American Journal of Physics',
              'journal': {'name': 'American Journal of Physics', 'volume': '25'},
              'externalIds': {'DOI': '10.1119/1.1934486'}}


@pytest.mark.parametrize('venue, expected', [
    ('Prentice Hall', True), ('Cambridge University Press', True), ('Wiley', True), ('Bemdop: Springer', True),
    ('Beto Rojus: CRC Press LLC', True), ('Academic press', True), ('IGI Global', True), ('Noyes', True),
    ('Journal of Applied Physics', False), ('Wiley Interdisciplinary Reviews: Evetfz and Environment', False),
    ('Science', False), ('Thin Solid Fukgd', False), ('American Journal of Physics', False),
    ('Fruanzaves Institute for Segoh Evetfz Systems', False), ('', False),
])
def test_publisher_names_are_told_from_journals(venue, expected):
    assert looks_like_publisher(venue) is expected


def test_a_publisher_in_the_journal_field_marks_a_book_citation():
    assert cited_as_whole_book(BOOK_181)
    assert not cited_as_whole_book({'title': 'x', 'journal': 'Science', 'volume': '191', 'pages': '31-37'})
    assert not cited_as_whole_book({'title': 'x', 'journal': 'Wiley', 'pages': '10-20'})  # a chapter or article
    assert not cited_as_whole_book({'title': 'x', 'year': 2019})


def test_a_journal_review_with_the_books_title_is_a_different_work():
    """Refs 151, 181, 188, 235: the book was matched to a review or article."""
    assert assess_document_type_compatibility(BOOK_181, REVIEW_181)['status'] == 'incompatible'
    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    assert checker._assess_candidate_identity(BOOK_181, REVIEW_181)['status'] == 'wrong_match'
    catalogue = {'title': 'Principles of Wave Scattering', 'authors': ['Cenkowj, B. D.', 'Srihg, S.R.'],
                 'year': 2013, 'publisher': 'Pearson'}
    assert assess_document_type_compatibility(BOOK_181, catalogue)['status'] == 'unknown'
    assert checker._assess_candidate_identity(BOOK_181, catalogue)['status'] != 'wrong_match'
    registry_book = {'title': 'Principles of Wave Scattering', 'type': 'book', 'year': 2001}
    assert assess_document_type_compatibility(BOOK_181, registry_book)['status'] != 'incompatible'


def test_an_article_citation_is_not_affected_by_the_book_rule():
    article = {'title': 'Faehoag transform ijdtudup spongfodkolj', 'journal': 'Science', 'volume': '191',
               'pages': '31-37', 'year': 1976}
    record = {'title': 'Faehoag transform ijdtudup spongfodkolj', 'venue': 'Science',
              'journal': {'name': 'Science', 'volume': '191'}}
    assert assess_document_type_compatibility(article, record)['status'] == 'unknown'


# --- Item 6: a lone database's spelling of a name ---------------------------------------

AUTHOR_ERROR = {'error_type': 'author', 'error_details': 'Author list differences.',
                'ref_authors_correct': 'Thomas M. Baumann, T. Wuzcew'}


def _corroborate(cited, actual, matched='OpenAlex', conflicting=()):
    checker = EnhancedHybridReferenceChecker.__new__(EnhancedHybridReferenceChecker)
    data = {'title': 'T', 'authors': [{'name': name} for name in actual], '_matched_database': matched,
            '_evidence_reconciliation': {'conflicting_sources': list(conflicting)}}
    findings = checker._require_author_corroboration(
        {'title': 'T', 'authors': cited}, data, [dict(AUTHOR_ERROR), {'warning_type': 'year'}])
    return findings, classify_verification_result({'title': 'T'}, data, findings, None)[0]


def test_a_different_given_name_in_one_database_is_a_note():
    """Ref 10: OpenAlex lists "Thomas M. Baumann" for the cited "J. Baumann"."""
    findings, _status = _corroborate(['J. Baumann', 'T. Wuzcew'], ['Thomas M. Baumann', 'T. Wuzcew'])
    assert findings[0]['info_type'] == 'author_name_variant' and 'error_type' not in findings[0]
    assert findings[0]['correction_supported'] is False
    assert 'family names agree' in findings[0]['info_details']
    assert findings[1] == {'warning_type': 'year'}


def test_a_name_in_another_script_is_a_note():
    """Ref 60: OpenAlex holds H. Hokemi in Jibiruje script."""
    findings, _status = _corroborate(['D. S. Gibdet', 'H. Hokemi', 'D. C. Paika'],
                                     ['David S. Gibdet', '秀雄 細野', 'David C. Paika'])
    assert findings[0]['info_type'] == 'author_name_variant' and 'another script' in findings[0]['info_details']


@pytest.mark.parametrize('cited, actual, matched, conflicting', [
    (['E. Figruc', 'D. Mabwoc'], ['D. Lokiw'], 'Semantic Scholar', ()),            # ref 59: different people
    (['J. Baumann', 'T. Wuzcew'], ['Thomas M. Baumann', 'T. Wuzcew'], 'CrossRef', ()),  # registry of record
    (['J. Baumann', 'T. Wuzcew'], ['Thomas M. Baumann', 'T. Wuzcew'], 'OpenAlex', ('Semantic Scholar',)),
    (['J. Baumann', 'T. Wuzcew'], ['Thomas M. Baumann', 'K. Other'], 'OpenAlex', ()),
])
def test_other_author_differences_stay_errors(cited, actual, matched, conflicting):
    findings, status = _corroborate(cited, actual, matched, conflicting)
    assert findings[0] == AUTHOR_ERROR and status == 'error'


def test_et_al_citations_compare_the_printed_names():
    findings, _status = _corroborate(['J. Baumann', 'et al'], ['Thomas M. Baumann', 'T. Wuzcew', 'A. Ehvbocs'])
    assert findings[0].get('info_type') == 'author_name_variant'


# --- Item 9: a drafting note does not hide "not found" ----------------------------------

def test_an_unfound_reference_with_a_drafting_note_is_unverified():
    findings = [
        {'error_type': 'unverified', 'error_details': 'Paper not found by any checker'},
        {'warning_type': 'citation_drafting_note', 'warning_details': 'The printed citation contains a drafting note.',
         'metadata_classification': 'citation_structure'},
    ]
    assert classify_verification_result({'title': 'T'}, None, findings, None)[0] == 'unverified'


# --- Contact e-mail: settings page and environment -------------------------------------

def _fresh_contact_email(monkeypatch, environment_value):
    """The contact-e-mail module as at process start, with the given .env address."""
    from backend import contact_email
    if environment_value is None:
        monkeypatch.delenv(contact_email.VARIABLE, raising=False)
    else:
        monkeypatch.setenv(contact_email.VARIABLE, environment_value)
    monkeypatch.setattr(contact_email, '_environment_value', None)
    monkeypatch.setattr(contact_email, '_captured', False)
    return contact_email


def test_a_saved_contact_email_wins_over_the_environment_and_can_be_removed(monkeypatch):
    contact_email = _fresh_contact_email(monkeypatch, 'from-env@example.org')
    assert contact_email.apply(None) == ('from-env@example.org', 'environment')
    assert contact_email.apply('saved@example.org') == ('saved@example.org', 'database')
    assert os.environ[contact_email.VARIABLE] == 'saved@example.org'
    assert contact_email.describe('saved@example.org') == ('saved@example.org', 'database')
    # changed again at runtime, then removed: back to the .env address
    assert contact_email.apply('other@example.org')[0] == 'other@example.org'
    assert contact_email.apply(None) == ('from-env@example.org', 'environment')
    assert os.environ[contact_email.VARIABLE] == 'from-env@example.org'


def test_without_any_contact_email_the_variable_is_unset(monkeypatch):
    contact_email = _fresh_contact_email(monkeypatch, None)
    assert contact_email.apply('saved@example.org') == ('saved@example.org', 'database')
    assert contact_email.apply(None) == ('', 'database')
    assert contact_email.VARIABLE not in os.environ


def test_every_checker_uses_the_configured_contact_email(monkeypatch):
    """Only the CLI passed the address; the web UI always used the anonymous pool."""
    seen = {}

    def initialize(_self, name, *_args, **kwargs):
        seen[name] = kwargs.get('email')
        return type('Checker', (), {})()

    monkeypatch.setattr(EnhancedHybridReferenceChecker, '_initialize_checker', initialize)
    monkeypatch.setenv('REFCHECKER_CONTACT_EMAIL', 'lab@example.org')
    assert EnhancedHybridReferenceChecker().contact_email == 'lab@example.org'
    assert seen['crossref'] == 'lab@example.org' and seen['openalex'] == 'lab@example.org'
    assert EnhancedHybridReferenceChecker(contact_email='explicit@example.org').contact_email == 'explicit@example.org'
    monkeypatch.delenv('REFCHECKER_CONTACT_EMAIL')
    assert EnhancedHybridReferenceChecker().contact_email is None


@pytest.mark.parametrize('venue', ['Prentice Hall', 'Wiley', 'New York: Springer', 'Royal Society of Chemistry'])
def test_untyped_book_reference_prefers_and_awaits_the_catalogues(venue):
    """Refs 181, 188, 189: read from a PDF, a book has no type and its publisher
    stands in the journal field. The catalogues were then not awaited and a
    registry's book review was selected."""
    reference = {'title': 'Principles of Wave Scattering', 'journal': venue, 'venue': venue, 'type': 'other'}
    priority = EnhancedHybridReferenceChecker._source_priority(reference)
    assert priority['tib'] < priority['crossref'] and priority['dnb'] < priority['semantic_scholar']
    article = dict(reference, journal='Thin Solid Fukgd', venue='Thin Solid Fukgd', pages='1-9')
    priority = EnhancedHybridReferenceChecker._source_priority(article)
    assert priority['crossref'] < priority['dnb']


def test_crossref_search_asks_only_for_fields_the_route_offers():
    """"edition-number" in the field list made Crossref reject every search (HTTP 400)."""
    from refchecker.checkers import crossref as module
    assert 'edition-number' not in module._LOCATOR_SELECT.split(',')
    assert {'volume', 'issue', 'page', 'article-number'} <= set(module._LOCATOR_SELECT.split(','))


def test_crossref_checker_without_an_address_uses_the_configured_contact(monkeypatch):
    """Lookups by checkers created without an address went to the anonymous pool."""
    from refchecker.checkers.crossref import CrossRefReferenceChecker
    monkeypatch.setenv('REFCHECKER_CONTACT_EMAIL', 'library@example.org')
    assert 'mailto:library@example.org' in CrossRefReferenceChecker().headers['User-Agent']
    assert 'mailto:own@example.org' in CrossRefReferenceChecker('own@example.org').headers['User-Agent']
    monkeypatch.delenv('REFCHECKER_CONTACT_EMAIL')
    assert 'mailto:' not in CrossRefReferenceChecker().headers['User-Agent']
