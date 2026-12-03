"""Whole-verdict caches follow the citation and its extraction evidence."""

import asyncio
from copy import deepcopy

import pytest

from backend.database import Database
from refchecker.core.bulk_pipeline import BulkVerificationCache
from refchecker.utils.verification_cache import build_verification_cache_key, cached_verification_matches


BASE = {'title': 'A detailed investigation of teromoir namrivi fukgd',
        'authors': ['Jane Smith', 'Alex Doe'], 'year': 2021}


@pytest.mark.parametrize('field,before,after', [
    ('doi', '10.1000/first', '10.1000/second'),
    ('arxiv_id', '2101.01234', '2101.05678'),
    ('arxiv_id', '2101.01234v1', '2101.01234v2'),
    ('eprint', '2101.01234v1', '2101.01234v2'),
    ('pmid', '12345678', '87654321'),
    ('isbn', '9780471971443', '9781119033769'),
    ('issn', '1234-5678', '8765-4321'),
    ('url', 'https://example.org/first', 'https://example.org/second'),
    ('cited_url', 'https://example.org/first', 'https://example.org/second'),
    ('type', 'book', 'book-chapter'),
    ('bibtex_type', 'article', 'incollection'),
    ('publication_type', 'journal-article', 'preprint'),
    ('media_type', 'book', 'article'),
    ('edition', '2nd ed.', '3rd ed.'),
    ('publisher', 'Wiley', 'Springer'),
    ('series', 'First Series', 'Second Series'),
    ('volume', '1', '2'),
    ('issue', '1', '2'),
    ('pages', '82-128', '82-129'),
    ('article_number', '012345', '012346'),
    ('booktitle', 'First Handbook', 'Second Handbook'),
    ('version', 'v1', 'v2'),
    ('urn', 'urn:nbn:de:abc-1', 'urn:nbn:de:abc-2'),
    ('patent_number', 'US5232871A', 'US5232872A'),
    ('externalIds', {'DOI': '10.1000/first'}, {'DOI': '10.1000/second'}),
    ('publisher_values', ['First Press'], ['Second Press']),
    ('publishers', ['First Press'], ['Second Press']),
    ('series_values', ['First Series'], ['Second Series']),
    ('series_title', 'First Series', 'Second Series'),
    ('series-title', 'First Series', 'Second Series'),
    ('articleNumber', '012345', '012346'),
    ('first_page', '82', '83'), ('last_page', '128', '129'),
    ('biblio', {'volume': '12', 'pages': '82–128'}, {'volume': '13', 'pages': '82–129'}),
    ('authors', ['Jane Smith', 'Alex Doe'], ['Jane Smith', 'Alex Roe']),
    ('authors', ['Jane Smith', 'Alex Doe'], ['Alex Doe', 'Jane Smith']),
    ('authors', ['Jane Smith', 'Alex Doe'], ['Jane Smith', 'Alex Doe', 'et al.']),
])
def test_changed_citation_invalidates_bulk_and_web_verification_cache(field, before, after, tmp_path):
    cited = {**BASE, field: before}
    changed = {**BASE, field: after}
    cache = BulkVerificationCache()
    cache.put(cited, ('findings', 'url', 'metadata'))
    assert cache.get(changed) is None
    database = Database(str(tmp_path / 'cache.db'))
    assert database._compute_reference_cache_key(cited) != database._compute_reference_cache_key(changed)


@pytest.mark.parametrize('field', ['authors', 'title', 'doi', 'arxiv_id', 'venue', 'pages', 'edition'])
def test_each_extraction_review_changes_judgment_fingerprint(field):
    changed = deepcopy(BASE)
    changed['extraction_provenance'] = {'review': {field: {'source': 'Source value', 'parsed': 'Parsed value'}}}
    assert build_verification_cache_key(BASE) != build_verification_cache_key(changed)
    cache = BulkVerificationCache()
    cache.put(BASE, ('findings', 'url', 'metadata'))
    assert cache.get(changed) is None


@pytest.mark.parametrize('source_field', ['url', 'cited_url', 'raw_text'])
def test_arxiv_versions_in_cited_links_and_source_are_separate(source_field):
    before = {**BASE, source_field: 'https://arxiv.org/abs/2101.01234v1'}
    after = {**BASE, source_field: 'https://arxiv.org/abs/2101.01234v2'}
    assert build_verification_cache_key(before) != build_verification_cache_key(after)


def test_old_arxiv_versions_in_source_are_separate():
    before = {**BASE, 'raw_text': 'arXiv:cond-mat/9901001v1'}
    after = {**BASE, 'raw_text': 'arXiv:cond-mat/9901001v2'}
    assert build_verification_cache_key(before) != build_verification_cache_key(after)


def test_cache_key_retains_identifiers_without_journal_coordinates():
    cache = BulkVerificationCache()
    cache.put({**BASE, 'doi': '10.1000/first'}, ('findings', 'url', 'metadata'))
    assert cache.get({**BASE, 'doi': '10.1000/second'}) is None


def test_whitespace_venue_url_and_identifier_aliases_reuse_the_same_fingerprint():
    cited = {**BASE, 'year': '2021', 'venue': 'Test Journal', 'doi': '10.1000/first',
             'url': 'https://example.org/article', 'pages': '10-12'}
    aliases = {**BASE, 'title': '  a detailed investigation of teromoir namrivi fukgd  ',
               'journal': 'Test Journal', 'DOI': 'https://doi.org/10.1000/FIRST',
               'cited_url': 'https://example.org/article', 'page': '10–12'}
    assert build_verification_cache_key(cited) == build_verification_cache_key(aliases)


def test_structured_author_names_reuse_string_names():
    structured = {**BASE, 'authors': [{'given': 'Jane', 'family': 'Smith'}, {'name': 'Alex Doe'}]}
    assert build_verification_cache_key(BASE) == build_verification_cache_key(structured)


def test_external_identifier_aliases_share_the_same_key():
    external = {**BASE, 'externalIds': {'DOI': '10.1000/FIRST', 'ArXiv': '2101.01234v2'}}
    aliases = {**BASE, 'ids': {'doi': 'https://doi.org/10.1000/first', 'arxiv': '2101.01234v2'}}
    typed = {**BASE, 'doi': '10.1000/first', 'arxiv_id': '2101.01234v2'}
    assert build_verification_cache_key(external) == build_verification_cache_key(aliases)
    assert build_verification_cache_key(external) == build_verification_cache_key(typed)


def test_all_explicit_identifier_values_survive_the_snapshot():
    cited = {**BASE, 'isbn': ['9780471971443', '9781119033769']}
    changed = {**BASE, 'isbn': ['9780471971443', '9781441916389']}
    assert build_verification_cache_key(cited) != build_verification_cache_key(changed)


def test_projected_rows_use_source_citation_and_its_grounding_review():
    cited = {**BASE, 'doi': '10.1000/cited', 'extraction_provenance': {
        'review': {'authors': {'source': 'Original', 'parsed': 'Parsed'}}}}
    projected = {'title': 'Enriched title', 'authors': ['Different author'],
                 'doi': '10.1000/retrieved', 'verified_doi': '10.1000/retrieved',
                 'cited_metadata': {key: value for key, value in cited.items() if key != 'extraction_provenance'},
                 'extraction_provenance': deepcopy(cited['extraction_provenance'])}
    assert build_verification_cache_key(projected) == build_verification_cache_key(cited)


def test_parser_location_and_display_bookkeeping_keep_valid_reuse():
    changed = {**BASE, 'index': 82, 'entry_number': 83, 'ref_uid': 'different-row',
               'status': 'warning', 'verified_doi': '10.1000/enriched',
               'extraction_provenance': {'parser': 'llm', 'pdf_page': 182,
                                         'source_spans': {'title': {'start': 10, 'end': 50}}}}
    assert build_verification_cache_key(BASE) == build_verification_cache_key(changed)


@pytest.mark.parametrize('before,after', [
    ('The Materials Handbook, 3rd ed. Academic Press, 2020', 'The Materials Ejlfdmecokee, 3rd ed. Academic Press, 2020'),
    ('The Materials Handbook, 3rd ed. Academic Press, 2020', 'The Materials Handbook, 2nd ed. Academic Press, 2020'),
    ('The Materials Handbook, 3rd ed. Academic Press, 2020', 'The Materials Handbook, 3rd ed. Academic Press, 2019'),
])
def test_printed_host_changes_invalidate_replayed_judgments(before, after):
    cited = {**BASE, 'raw_text': f'J. Smith and A. Doe, “{BASE["title"]},” in {before}, pp. 10–20.'}
    changed = {**cited, 'raw_text': cited['raw_text'].replace(before, after)}
    cache = BulkVerificationCache()
    cache.put(cited, ('findings', 'url', 'metadata'))
    assert cache.get(changed) is None


def test_component_normalization_preserves_the_lookup_fingerprint_and_source_input():
    from refchecker.utils.reference_metadata import normalize_reference_components

    cited = {**BASE, 'type': 'book-chapter', 'booktitle': 'The Materials Handbook', 'book_year': 2020}
    before = deepcopy(cited)
    normalized = normalize_reference_components(deepcopy(cited))
    assert build_verification_cache_key(cited) == build_verification_cache_key(normalized)
    assert cited == before
    assert build_verification_cache_key(cited) != build_verification_cache_key({**cited, 'book_year': 2019})


@pytest.mark.parametrize('provenance', [None, {}])
def test_new_host_source_reviews_survive_empty_or_absent_provenance(provenance):
    from refchecker.utils.reference_metadata import normalize_reference_components

    cited = {**BASE, 'type': 'book-chapter', 'host_book': {'title': 'The First Handbook'},
             'raw_text': f'J. Smith and A. Doe, “{BASE["title"]},” in The First Handbook, 2020.'}
    if provenance is not None:
        cited['extraction_provenance'] = provenance
    changed = {**deepcopy(cited), 'raw_text': cited['raw_text'].replace('The First Handbook', 'The Second Handbook')}
    assert build_verification_cache_key(cited) != build_verification_cache_key(changed)
    normalized = normalize_reference_components(deepcopy(changed))
    assert normalized['extraction_provenance']['review']['host_book.title']['source'] == 'The Second Handbook'
    assert build_verification_cache_key(changed) == build_verification_cache_key(normalized)


def test_review_mapping_order_is_stable_and_input_is_unchanged():
    before = {**BASE, 'DOI': '10.1000/FIRST', 'authors': [{'given': 'Jane', 'family': 'Smith'}],
              'extraction_provenance': {'review': {'title': {'source': 'Source', 'parsed': 'Parsed'},
                                                  'authors': {'source': ['Jane'], 'parsed': ['J. Smith']}}}}
    original = deepcopy(before)
    after = deepcopy(before)
    after['extraction_provenance']['review'] = dict(reversed(list(before['extraction_provenance']['review'].items())))
    assert build_verification_cache_key(before) == build_verification_cache_key(after)
    assert before == original


def test_fingerprint_changes_with_verification_logic_version(monkeypatch):
    from refchecker.core import verification_logic_version
    before = build_verification_cache_key(BASE)
    monkeypatch.setattr(verification_logic_version, 'VERIFICATION_LOGIC_VERSION',
                        verification_logic_version.VERIFICATION_LOGIC_VERSION + 1)
    assert build_verification_cache_key(BASE) != before


def test_web_and_bulk_use_the_shared_fingerprint(tmp_path):
    from refchecker.core.bulk_pipeline import _normalize_cache_key
    database = Database(str(tmp_path / 'cache.db'))
    assert _normalize_cache_key(BASE) == database._compute_reference_cache_key(BASE) == build_verification_cache_key(BASE)


def test_cache_replay_requires_a_matching_fingerprint_or_explicit_cited_snapshot():
    assert cached_verification_matches(BASE, {'verification_cache_key': build_verification_cache_key(BASE)})
    assert cached_verification_matches(BASE, {'cited_metadata': deepcopy(BASE)})
    assert not cached_verification_matches(BASE, deepcopy(BASE))
    assert not cached_verification_matches(BASE, None)
    assert not cached_verification_matches(BASE, {'cited_metadata': {**BASE, 'doi': '10.1000/other'}})


def test_saved_fingerprint_retains_review_evidence_when_library_omits_source_text():
    reviewed = {**BASE, 'extraction_provenance': {'review': {'title': {'source': 'Original', 'parsed': 'Parsed'}}}}
    saved = {'cited_metadata': deepcopy(BASE), 'verification_cache_key': build_verification_cache_key(reviewed)}
    assert cached_verification_matches(reviewed, saved)
    assert not cached_verification_matches(BASE, saved)


def test_mismatched_saved_fingerprint_prevents_fallback_to_a_matching_snapshot():
    cached = {'cited_metadata': deepcopy(BASE),
              'verification_cache_key': build_verification_cache_key({**BASE, 'doi': '10.1000/other'})}
    assert not cached_verification_matches(BASE, cached)


def test_database_roundtrip_rejects_changed_identifier_or_grounding_review(tmp_path):
    database = Database(str(tmp_path / 'cache.db'))
    cited = {**BASE, 'doi': '10.1000/first'}

    async def run():
        await database.init_db()
        assert await database.store_cached_verification(cited, {'status': 'verified', 'errors': []})
        assert await database.get_cached_verification(cited) == {'status': 'verified', 'errors': []}
        assert await database.get_cached_verification({**cited, 'doi': '10.1000/second'}) is None
        reviewed = {**cited, 'extraction_provenance': {'review': {'doi': {'source': 'first', 'parsed': 'second'}}}}
        assert await database.get_cached_verification(reviewed) is None

    asyncio.run(run())
