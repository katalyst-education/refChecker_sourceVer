import pytest

from refchecker.utils.reference_metadata import attach_bibliography_sources, cited_metadata_changed


@pytest.mark.parametrize('field,value', [
    ('title', 'Changed title'), ('authors', ['Other Author']), ('year', 2021),
    ('venue', 'Other Journal'), ('doi', '10.1000/new'), ('arxiv_id', '2601.00001'),
    ('pmid', '1234'), ('url', 'https://example.org/new'), ('volume', '2'),
    ('issue', '3'), ('pages', '5–8'), ('publisher', 'Other Press'),
    ('article_number', 'e123456'), ('series', 'Research Reports'),
    ('isbn', '9780000000000'), ('issn', '1234-5678'), ('edition', 'Second'),
    ('type', 'book'), ('bibtex_type', 'incollection'), ('booktitle', 'Collected studies'),
    ('version', 'v2'), ('externalIds', {'DOI': '10.1234/changed'}), ('urn', 'urn:example:changed'),
])
def test_each_cited_field_change_requires_verification(field, value):
    before = {'title': 'Original title', 'authors': ['A. Author'], 'year': 2020}
    after = {**before, field: value}
    assert cited_metadata_changed(before, after)


def test_equivalent_parser_representations_keep_existing_verification():
    before = {
        'title': 'Article title', 'authors': ['A. Author'], 'year': 2020,
        'venue': 'Segoh evetfz', 'cited_url': 'https://example.org/paper', 'doi': None,
    }
    after = {
        'title': 'Article title', 'authors': [{'name': 'A. Author'}], 'year': '2020',
        'journal': 'Segoh evetfz', 'url': 'https://example.org/paper', 'doi': '',
        'raw_text': '[1] A. Author. Article title. Segoh evetfz, 2020.', 'type': 'other',
    }
    assert not cited_metadata_changed(before, after)


def test_verification_results_and_parser_bookkeeping_preserve_citation_identity():
    before = {
        'title': 'Article title', 'authors': ['A. Author'], 'year': 2020,
        'ref_uid': 'row-1', 'index': 1, 'status': 'error', 'errors': [{'error_type': 'author'}],
        'verified_authors': ['Other Author'], 'verified_url': 'https://doi.org/10.1000/example',
        'enrichment': {'cited_by_count': 100},
    }
    after = {'title': 'Article title', 'authors': ['A. Author'], 'year': 2020, 'entry_number': 1}
    assert not cited_metadata_changed(before, after)


def test_author_order_change_requires_verification():
    assert cited_metadata_changed({'authors': ['A. Author', 'B. Author']}, {'authors': ['B. Author', 'A. Author']})


@pytest.mark.parametrize('before,after', [
    ({'venue': 'Journal', 'journal': 'Journal'}, {'venue': 'Journal', 'journal': 'Changed journal'}),
    ({'cited_url': 'https://a.test', 'url': 'https://a.test'}, {'cited_url': 'https://a.test', 'url': 'https://b.test'}),
])
def test_changes_to_distinct_alias_values_require_verification(before, after):
    assert cited_metadata_changed(before, after)


def test_initial_spacing_is_equivalent_but_a_fused_surname_changes_the_citation():
    source = {'authors': ['R. A. Mamvoik Lopeaholdoh']}
    assert not cited_metadata_changed(source, {'authors': ['R.A.Mamvoik Lopeaholdoh']})
    assert cited_metadata_changed(source, {'authors': ['R.A.MamvoikLopeaholdoh']})


def test_equal_citation_typography_does_not_require_database_search():
    before = {'title': 'Classiﬁcation of thin-\nfilm', 'authors': ['S .Ru\u0308nda']}
    after = {'title': 'Classification of thin-film', 'authors': ['S. Ründa']}
    assert not cited_metadata_changed(before, after)

    assert cited_metadata_changed(after, {**after, 'title': 'Classification of thinfilm'})
    assert cited_metadata_changed(after, {**after, 'authors': ['S. Ruhle']})


def test_numbered_entry_restores_missing_author_and_records_original_values():
    raw = '[21] S. Ründa, “A psomobojrook study,”Segoh Evetfz, vol. 130, 2016.'
    parsed = {'entry_number': 21, 'title': 'A psomobojrook study', 'authors': ['Unknown Author']}

    [reference] = attach_bibliography_sources([parsed], raw, 'regex')

    assert reference['authors'] == ['S. Ründa']
    assert reference['venue'] == 'Segoh Evetfz'
    evidence = reference['extraction_provenance']
    assert evidence['source_text'] == raw
    assert evidence['parsed_fields']['authors'] == ['Unknown Author']
    assert evidence['repairs'][0] == {
        'field': 'authors', 'before': ['Unknown Author'], 'after': ['S. Ründa'],
        'reason': 'bibliography_authors',
    }


def test_competing_authors_are_flagged_and_retained_for_review():
    raw = '[12] S. Ründa, “A psomobojrook study,” Segoh Evetfz, 2016.'
    parsed = {'title': 'A psomobojrook study', 'authors': ['T. Sbhvacs']}

    [reference] = attach_bibliography_sources([parsed], raw, 'llm')

    assert reference['authors'] == ['T. Sbhvacs']
    assert reference['extraction_provenance']['review']['authors'] == {
        'parsed': ['T. Sbhvacs'], 'source': ['S. Ründa'],
    }


def test_unmatched_model_output_is_not_used_as_source_evidence():
    raw = '[12] S. Ründa, “A psomobojrook study,” Segoh Evetfz, 2016.'
    parsed = {'title': 'Different study', 'raw_text': '[12] S. Ründa. Different study.'}

    [reference] = attach_bibliography_sources([parsed], raw, 'llm')

    assert 'source_text' not in reference['extraction_provenance']
    assert 'entry_number' not in reference
