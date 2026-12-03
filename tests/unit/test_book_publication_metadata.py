"""Provider adapters preserve explicit edition publication metadata."""

from xml.etree import ElementTree
from unittest.mock import Mock

import pytest

from refchecker.checkers.dnb_sru import DnbSruReferenceChecker
from refchecker.checkers.google_books import GoogleBooksReferenceChecker
from refchecker.checkers.open_library import OpenLibraryReferenceChecker


@pytest.mark.parametrize('publishers,expected', [
    ('Example Press', ['Example Press']),
    ([' Example Press ', 'Partner Press', 'Example Press'], ['Example Press', 'Partner Press']),
])
def test_open_library_edition_preserves_all_publishers(publishers, expected):
    data = OpenLibraryReferenceChecker._normalise_edition(
        {'title': 'Example Book'}, {'publishers': publishers, 'edition_name': 'Second edition'},
    )
    assert data['publisher_values'] == expected
    assert data['publisher'] == expected[0]
    assert data['edition'] == 'Second edition'


@pytest.mark.parametrize('series,expected', [
    ('Research Monographs', ['Research Monographs']),
    (['Research Monographs', 'Second Series', 'Research Monographs'], ['Research Monographs', 'Second Series']),
    (None, []),
])
def test_open_library_edition_uses_only_explicit_series(series, expected):
    data = OpenLibraryReferenceChecker._normalise_edition(
        {'title': 'Research Monographs'}, {'title': 'Research Monographs', 'series': series},
    )
    assert data['series_values'] == expected
    assert data['series'] == (expected[0] if expected else None)


def test_open_library_work_aggregates_do_not_supply_manifestation_fields():
    data = OpenLibraryReferenceChecker._normalise_result({
        'title': 'Example Book', 'first_publish_year': 1950,
        'edition': 'Second edition', 'edition_name': 'Second edition', 'volume': '2',
        'publisher': 'A Publisher', 'publisher_values': ['A Publisher'],
        'series': 'Some Series', 'series_values': ['Some Series'],
        'isbn': ['9780261102217'], 'isbn_values': ['9780261102217'],
    })
    assert data['_book_work_level'] is True
    assert data['year'] == 1950
    assert all(field not in data for field in (
        'edition', 'edition_name', 'volume', 'publisher', 'publisher_values',
        'series', 'series_values', 'isbn', 'isbn_values',
    ))


@pytest.mark.parametrize('metadata,names,identifiers', [
    ({'seriesInfo': {'title': 'Research Monographs', 'bookSeries': [{'seriesId': 'abc'}]}}, ['Research Monographs'], ['abc']),
    ({'bookSeries': [{'name': 'Series One'}, {'title': 'Series Two'}]}, ['Series One', 'Series Two'], []),
    ({'seriesInfo': {'bookSeries': [{'seriesId': 'opaque-123'}]}}, [], ['opaque-123']),
    ({}, [], []),
])
def test_google_books_preserves_names_and_opaque_ids_separately(metadata, names, identifiers):
    data = GoogleBooksReferenceChecker._normalise_result({
        'id': 'volume-id', 'volumeInfo': {'title': 'Example Book', 'printType': 'BOOK', **metadata},
    })
    assert data['series_values'] == names
    assert data['series'] == (names[0] if names else None)
    assert data['series_ids'] == identifiers


def test_google_books_retains_multiple_explicit_publishers():
    data = GoogleBooksReferenceChecker._normalise_result({
        'volumeInfo': {'title': 'Example', 'publisher': ['First Press', 'Second Press']},
    })
    assert data['publisher_values'] == ['First Press', 'Second Press']
    assert data['publisher'] == 'First Press'


def test_google_books_search_requests_full_bibliographic_metadata(monkeypatch):
    checker = GoogleBooksReferenceChecker(api_key='test-key')
    monkeypatch.setattr(checker, '_wait_for_slot', lambda: None)
    response = Mock(status_code=200)
    response.json.return_value = {'items': [{
        'id': 'book-id', 'volumeInfo': {
            'title': 'Example Book', 'printType': 'BOOK', 'publisher': 'Example Press',
            'seriesInfo': {'title': 'Research Series'},
        },
    }]}
    request = Mock(return_value=response)
    monkeypatch.setattr('refchecker.checkers.google_books.requests.get', request)

    results = checker.search_volumes('Example Book')
    data = checker._normalise_result(results[0])

    assert request.call_args.kwargs['params']['projection'] == 'full'
    assert data['publisher'] == 'Example Press'
    assert data['series'] == 'Research Series'
    assert checker.search_volumes('Example Book') == results
    request.assert_called_once()


def test_shared_marc_adapter_preserves_publisher_and_series_alternatives():
    xml = '''<record xmlns="http://www.loc.gov/MARC21/slim">
      <datafield tag="245"><subfield code="a">Example Book</subfield><subfield code="n">Vol. II</subfield></datafield>
      <datafield tag="250"><subfield code="a">Second edition</subfield></datafield>
      <datafield tag="264" ind2="1"><subfield code="b">First Press.</subfield><subfield code="b">Second Press</subfield></datafield>
      <datafield tag="260"><subfield code="b">First Press</subfield></datafield>
      <datafield tag="490"><subfield code="a">Research Monographs ;</subfield></datafield>
      <datafield tag="830"><subfield code="a">Research Monographs</subfield></datafield>
      <datafield tag="830"><subfield code="a">Another Series.</subfield></datafield>
    </record>'''
    data = DnbSruReferenceChecker._parse_record(ElementTree.fromstring(xml))
    assert data['publisher_values'] == ['First Press', 'Second Press']
    assert data['series_values'] == ['Research Monographs', 'Another Series']
    assert data['publisher'] == 'First Press'
    assert data['series'] == 'Research Monographs'
    assert data['edition'] == 'Second edition'
    assert data['volume'] == 'Vol. II'


def test_marc_distribution_and_manufacture_statements_are_kept_out_of_publishers():
    xml = '''<record xmlns="http://www.loc.gov/MARC21/slim">
      <datafield tag="245"><subfield code="a">Example Book</subfield></datafield>
      <datafield tag="264" ind2="2"><subfield code="b">A Distributor</subfield></datafield>
      <datafield tag="264" ind2="3"><subfield code="b">A Printer</subfield></datafield>
      <datafield tag="264" ind2="1"><subfield code="b">Actual Press</subfield></datafield>
    </record>'''
    data = DnbSruReferenceChecker._parse_record(ElementTree.fromstring(xml))
    assert data['publisher_values'] == ['Actual Press']
    assert not data.get('series_values')


def test_sru_normalized_metadata_cache_uses_the_new_schema_version(monkeypatch):
    old_cache = [{'title': 'Old normalized result with incomplete publication fields'}]
    read_cache = Mock(side_effect=lambda *_args: old_cache if _args[-1].startswith('v2|') else None)
    write_cache = Mock()
    monkeypatch.setattr('refchecker.utils.cache_utils.cached_api_response', read_cache)
    monkeypatch.setattr('refchecker.utils.cache_utils.cache_api_response', write_cache)
    checker = DnbSruReferenceChecker()
    monkeypatch.setattr(checker, '_wait_for_slot', lambda: None)
    response = Mock(status_code=200)
    response.content = b'''<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
      <records><record><recordData><record xmlns="http://www.loc.gov/MARC21/slim">
        <datafield tag="245"><subfield code="a">Current Book</subfield></datafield>
        <datafield tag="490"><subfield code="a">Current Series</subfield></datafield>
      </record></recordData></record></records></searchRetrieveResponse>'''
    request = Mock(return_value=response)
    monkeypatch.setattr('refchecker.checkers.dnb_sru.requests.get', request)

    result = checker.search('title query', 5)

    assert result[0]['series'] == 'Current Series'
    assert read_cache.call_args.args[-1] == 'v4|dnb|title query|5'
    assert write_cache.call_args.args[-2] == 'v4|dnb|title query|5'
    request.assert_called_once()
