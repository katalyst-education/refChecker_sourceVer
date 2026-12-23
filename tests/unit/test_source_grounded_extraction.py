"""Source evidence constrains extracted metadata in every extraction mode."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from refchecker.utils.extraction_quality import ground_pdf_references
from refchecker.utils.reference_metadata import attach_bibliography_sources, cited_metadata_snapshot


TITLE = 'The influence of “stifzitp pnugma” rogupe on civdop content and bipjj'
AUTHORS = ['I. Puguhde', 'M. Ceswawe', 'M. H. Telezlarr']
SOURCE = (
    f'[90] I. Puguhde, M. Ceswawe, and M. H. Telezlarr, “{TITLE},” '
    'Journal of applied physics, vol. 84, no. 5, pp. 2372–2380, 1998. '
    '[Online]. Available: https://doi.org/10.1000/segoh.'
)


def reference(**fields):
    return {'title': TITLE, 'authors': list(AUTHORS), **fields}


def attach(parsed, source=SOURCE):
    return attach_bibliography_sources([parsed], source, 'llm')[0]


@pytest.mark.parametrize('numbered', [True, False])
def test_truncated_model_title_is_restored_from_uniquely_anchored_entry(numbered):
    parsed = reference(title='The influence of')
    if numbered:
        parsed['entry_number'] = 90

    result = attach(parsed)

    assert result['title'] == TITLE
    assert result['entry_number'] == 90
    evidence = result['extraction_provenance']
    assert evidence['source_text'] == SOURCE
    assert evidence['parsed_fields']['title'] == 'The influence of'
    assert any(repair['field'] == 'title' for repair in evidence['repairs'])


def test_number_and_author_anchor_restore_a_missing_title():
    result = attach(reference(entry_number=90, title=''))

    assert result['title'] == TITLE
    assert result['extraction_provenance']['parsed_fields']['title'] == ''


def test_author_fragment_used_as_title_is_restored_from_independent_anchor():
    title = 'Szilkakd dubijz duzsebeig from ponr-si pumtetafatg codpujjg'
    source = (
        '[211] F. Fiktkahd, W. M"uhleisen, A. Rapcfow, and B. Bl"asi, '
        f'“{title},” Segoh Evetfz Materials and Segoh Cells, 2019.'
    )
    parsed = {'entry_number': 211, 'title': 'uhleisen, A. Rapcfow, and B. Bl',
              'authors': ['F. Fiktkahd']}

    result = attach(parsed, source)

    assert result['title'] == title
    assert result['extraction_provenance']['source_text'] == source
    assert result['extraction_provenance']['parsed_fields']['title'] == 'uhleisen, A. Rapcfow, and B. Bl'


def test_generated_label_without_an_independent_cue_stays_ungrounded():
    parsed = {'title': 'A completely different study', 'raw_text': '[90] An invented reference.'}

    result = attach(parsed)

    assert result['title'] == 'A completely different study'
    assert 'source_text' not in result['extraction_provenance']
    assert 'entry_number' not in result
    assert result['extraction_provenance']['review']['source']['source'] is None


def test_string_entry_number_uses_the_same_corroborated_source_match():
    result = attach(reference(entry_number='90', title='The influence of'))

    assert result['entry_number'] == 90
    assert result['title'] == TITLE


def test_author_substring_supplies_no_anchor_for_a_truncated_title():
    source = (
        '[90] C. A. Smithson, “The influence of sunlight on crop yields,” '
        'Journal of Research, 1998.'
    )
    parsed = {'entry_number': 90, 'title': 'The influence of', 'authors': ['A. Smith']}

    result = attach(parsed, source)

    assert result['title'] == 'The influence of'
    assert 'source_text' not in result['extraction_provenance']


def test_unknown_parser_receives_conservative_source_matching_in_cascade_mode():
    rows = [{'entry_number': 90, 'title': 'A completely different article title',
             'authors': ['A. Wrong']}]

    ground_pdf_references(rows, '', bibliography_text=SOURCE, extraction_mode='cascade')

    assert 'source_text' not in rows[0]['extraction_provenance']
    assert 'year' not in rows[0]
    assert rows[0]['title'] == 'A completely different article title'


def test_complete_title_conflict_preserves_other_source_reviews():
    parsed = reference(entry_number=90, title='A different complete article title', year=2024,
                       authors=['I. Puguhde', 'B. Different'], venue='Another research journal',
                       doi='10.1000/segoh')

    result = attach(parsed)

    assert result['title'] == 'A different complete article title'
    review = result['extraction_provenance']['review']
    assert review['title']['source'] == TITLE
    assert review['year'] == {'parsed': 2024, 'source': 1998}
    assert review['authors']['source'] == AUTHORS
    assert review['venue']['source'] == 'Journal of applied physics'


@pytest.mark.parametrize('year', [None, 2024])
def test_explicit_cited_year_is_filled_or_preserved_with_a_review(year):
    result = attach(reference(year=year))

    if year is None:
        assert result['year'] == 1998
        assert any(item['field'] == 'year' for item in result['extraction_provenance']['repairs'])
    else:
        assert result['year'] == year
        assert result['extraction_provenance']['review']['year'] == {'parsed': year, 'source': 1998}


@pytest.mark.parametrize('year', [None, 2024])
def test_competing_printed_years_preserve_the_extracted_value_for_review(year):
    source = SOURCE.replace('2372–2380, 1998.', '2372–2380, 1998, 2001.')

    result = attach(reference(year=year), source)

    assert result.get('year') == year
    assert result['extraction_provenance']['review']['year'] == {
        'parsed': year, 'source': [1998, 2001],
    }


def test_four_digit_locators_are_kept_separate_from_the_cited_year():
    source = SOURCE.replace('vol. 84, no. 5, pp. 2372–2380, 1998.',
                            'vol. 1998, pp. 2023–2024, 2020.')

    result = attach(reference(year=None), source)

    assert result['year'] == 2020
    assert 'year' not in result['extraction_provenance'].get('review', {})


@pytest.mark.parametrize('authors', [['Unknown Author'], ['I. Puguhde']])
def test_missing_or_truncated_initialled_author_lists_are_restored(authors):
    result = attach(reference(authors=authors))

    assert result['authors'] == AUTHORS
    assert result['extraction_provenance']['parsed_fields']['authors'] == authors
    assert any(item['field'] == 'authors' for item in result['extraction_provenance']['repairs'])


def test_competing_author_names_remain_available_for_review():
    competing = ['I. Puguhde', 'B. Different']

    result = attach(reference(authors=competing))

    assert result['authors'] == competing
    assert result['extraction_provenance']['review']['authors'] == {
        'parsed': competing, 'source': AUTHORS,
    }


@pytest.mark.parametrize('venue', [None, 'Another Journal'])
def test_source_container_and_year_are_checked_without_volume_or_pages(venue):
    source = SOURCE.replace('Journal of applied physics, vol. 84, no. 5, pp. 2372–2380', 'Nature')

    result = attach(reference(venue=venue), source)

    if venue is None:
        assert result['venue'] == 'Nature'
    else:
        assert result['venue'] == venue
        assert result['extraction_provenance']['review']['venue'] == {
            'parsed': venue, 'source': 'Nature',
        }


def test_conflicting_journal_alias_is_checked_alongside_the_venue():
    result = attach(reference(venue='Journal of applied physics', journal='Another Journal'))

    assert result['extraction_provenance']['review']['journal'] == {
        'parsed': 'Another Journal', 'source': 'Journal of applied physics',
    }


@pytest.mark.parametrize('authors,printed', [
    (['Alice Smith', 'Bob Jones'], 'Alice Smith and Bob Jones'),
    (['IBULU', 'IEA-PVPS'], 'IBULU and IEA-PVPS'),
])
def test_matching_full_names_and_organizations_have_no_author_review(authors, printed):
    source = f'[1] {printed}, “A complete article title,” Journal of Research, 2020.'

    result = attach({'title': 'A complete article title', 'authors': list(authors)}, source)

    assert result['authors'] == authors
    assert 'authors' not in result['extraction_provenance'].get('review', {})


@pytest.mark.parametrize('field,value,source_value', [
    ('doi', '10.1000/another', '10.1000/segoh'),
    ('url', 'https://example.org/another', 'https://doi.org/10.1000/segoh'),
])
def test_conflicting_cited_identifiers_and_urls_are_reviewed(field, value, source_value):
    result = attach(reference(**{field: value}))

    assert result[field] == value
    assert result['extraction_provenance']['review'][field] == {
        'parsed': value, 'source': source_value,
    }


@pytest.mark.parametrize('field,value', [('doi', '10.1000/invented'), ('arxiv_id', '2401.12345')])
def test_identifier_added_to_a_complete_citation_is_flagged_when_unsupported(field, value):
    source = SOURCE.partition(' [Online]')[0]

    result = attach(reference(**{field: value}), source)

    assert result[field] == value
    assert result['extraction_provenance']['review'][field] == {'parsed': value, 'source': None}


def test_field_spans_slice_the_original_multiline_bibliography_entry():
    source = SOURCE.replace('M. Ceswawe,', 'M. Ceswawe,\n').replace('rogupe on', 'rogupe\n  on')
    result = attach(reference(), source)
    evidence = result['extraction_provenance']

    assert evidence['source_text'] == source
    spans = evidence['source_spans']
    for field in ('authors', 'title', 'publication_tail'):
        span = spans[field]
        assert 0 <= span['start'] < span['end'] <= len(source)
    assert source[spans['title']['start']:spans['title']['end']] == TITLE.replace('rogupe on', 'rogupe\n  on')
    assert source[spans['authors']['start']:spans['authors']['end']].startswith('I. Puguhde')
    assert source[spans['publication_tail']['start']:].startswith(' Journal of applied physics')


def test_duplicate_source_matches_keep_source_assignment_ambiguous():
    result = attach(reference(entry_number=90), SOURCE + '\n' + SOURCE)

    evidence = result['extraction_provenance']
    assert 'source_text' not in evidence
    assert 'source' in evidence['review']


def test_repeated_source_grounding_preserves_original_values_and_repair_history():
    result = attach(reference(entry_number=90, title='The influence of', authors=['I. Puguhde']))
    once = deepcopy(result)

    attach_bibliography_sources([result], SOURCE, 'llm')
    ground_pdf_references([result], SOURCE, bibliography_text=SOURCE, extraction_mode='llm-only')
    grounded = deepcopy(result)
    ground_pdf_references([result], SOURCE, bibliography_text=SOURCE, extraction_mode='llm-only')

    assert result == grounded
    assert result['extraction_provenance']['parsed_fields'] == once['extraction_provenance']['parsed_fields']
    assert result['extraction_provenance']['repairs'] == once['extraction_provenance']['repairs']


def test_identifier_lifted_from_model_text_is_reviewed_on_the_first_grounding():
    source = SOURCE.partition(' [Online]')[0]
    rows = [reference(raw_text='Generated https://doi.org/10.1000/invented')]

    ground_pdf_references(rows, '', bibliography_text=source, extraction_mode='llm-only')

    assert rows[0]['doi'] == '10.1000/invented'
    assert rows[0]['extraction_provenance']['review']['doi'] == {
        'parsed': '10.1000/invented', 'source': None,
    }
    once = deepcopy(rows)
    ground_pdf_references(rows, '', bibliography_text=source, extraction_mode='llm-only')
    assert rows == once


@pytest.mark.parametrize('mode', ['cascade', 'llm-only'])
def test_source_checks_run_without_pdf_bytes_or_paper_text(mode):
    rows = [reference(entry_number=90, title='The influence of')]

    result = ground_pdf_references(rows, '', bibliography_text=SOURCE, extraction_mode=mode)

    assert result[0]['title'] == TITLE
    assert result[0]['extraction_provenance']['source_text'] == SOURCE


def test_empty_llm_only_extraction_keeps_an_empty_result(monkeypatch):
    read_layout = Mock(side_effect=AssertionError('An empty result has no row to ground'))
    monkeypatch.setattr('refchecker.utils.extraction_quality._read_pdf_layout', read_layout)

    result = ground_pdf_references([], SOURCE, bibliography_text=SOURCE,
                                   extraction_mode='llm-only', pdf_path='sample.pdf')

    assert result == []
    read_layout.assert_not_called()


@pytest.mark.parametrize('path', ['cli', 'webui', 'bulk'])
def test_llm_source_repairs_have_execution_path_parity(path):
    from backend.refchecker_wrapper import _make_cli_checker
    from refchecker.core.bulk_pipeline import parse_references_bulk
    from refchecker.core.refchecker import ArxivReferenceChecker

    parsed = reference(entry_number=90, title='The influence of', authors=['I. Puguhde'])
    checker = (_make_cli_checker(None, 'llm-only') if path == 'webui'
               else ArxivReferenceChecker(llm_config={'disabled': True}, extraction_mode='llm-only'))
    checker.llm_extractor = Mock()
    checker.llm_extractor.extract_references.return_value = [deepcopy(parsed)]
    checker._process_llm_extracted_references = lambda _values: [deepcopy(parsed)]
    if path == 'bulk':
        batcher = Mock()
        batcher.extract_references.return_value = [deepcopy(parsed)]
        rows = parse_references_bulk(checker, SOURCE, batcher)
    else:
        rows = checker.parse_references(SOURCE)

    assert len(rows) == 1
    assert rows[0]['title'] == TITLE
    assert rows[0]['authors'] == AUTHORS
    assert rows[0]['year'] == 1998
    assert cited_metadata_snapshot(rows[0])['title'] == TITLE
    assert rows[0]['extraction_provenance']['parsed_fields']['title'] == parsed['title']
    assert rows[0]['extraction_provenance']['source_text'] == SOURCE


@pytest.fixture(params=['regex', 'llm'], ids=['regex-row', 'mock-model-row'])
def ground_synthetic(request):
    from refchecker.utils.biblatex_parser import parse_biblatex_entry_content
    from refchecker.utils.reference_metadata import record_extraction_source

    def ground(source, title, *, shared=None, **llm_fields):
        parser = request.param
        raw = source if parser == 'regex' else 'Model transcription of the entry'
        if parser == 'regex':
            row = parse_biblatex_entry_content('1', source.partition(']')[2].strip())
            assert row
        else:
            row = {'title': title, 'authors': ['A. Rivers'], **llm_fields}
        row.update(raw_text=raw, **(shared or {}))
        record_extraction_source(row, parser, source_text=source, entry_number=1)
        result = ground_pdf_references([row], '', bibliography_text=source,
                                       extraction_mode='llm-only' if parser == 'llm' else 'cascade')[0]
        assert result['raw_text'] == raw
        assert result['extraction_provenance']['source_text'] == source
        return result
    return ground


@pytest.mark.parametrize('date,year', [
    ('Aug 2022', 2022), ('August 2022', 2022), ('Aug. 3 1993', 1993),
    ('3 Aug 2022', 2022), ('Okt. 2021', 2021), ('März 2021', 2021),
])
def test_grounding_recovers_year_after_a_printed_month(ground_synthetic, date, year):
    title = 'Reading the city archive'
    source = (f'[1] A. Rivers, “{title},” Journal Name, vol. 9, no. 3, {date}. '
              '[Online]. Available: http://dx.doi.org/10.1/x')
    result = ground_synthetic(source, title, shared={'year': None}, venue='Journal Name')

    assert result['year'] == year
    assert any(item['field'] == 'year' for item in result['extraction_provenance']['repairs'])


@pytest.mark.parametrize('tail', [
    ', Journal Name, no. 2022.', ', Journal Name, pp. 2021–2030.',
    ', Tech. Rep. 2022.', ', U.S. Patent 2022 458 789.',
])
def test_locators_and_document_numbers_are_not_years(tail):
    from refchecker.utils.publication_fields import parse_publication_tail

    assert 'year' not in parse_publication_tail(tail)[0]


def test_competing_year_after_month_is_reported_as_ambiguous():
    from refchecker.utils.publication_fields import parse_publication_tail

    fields, ambiguous = parse_publication_tail(', Journal Name, no. 2020, August 2022, 2023.')
    assert 'year' not in fields
    assert ambiguous['year'] == [2022, 2023]


@pytest.mark.parametrize('locator, date, expected', [
    ('pp. 12–15', 'August 2022', {'pages': '12–15'}),
    ('p. 12', 'Aug. 3, 2022', {'pages': '12'}),
    ('pp. 12–15', '3 Aug 2022', {'pages': '12–15'}),
    ('vol. 9, no. 22', 'Okt. 2022', {'volume': '9', 'issue': '22'}),
    ('9(2):12–15', 'August 2022', {'volume': '9', 'issue': '2', 'pages': '12–15'}),
    ('art. 2020', 'August 2022', {'article_number': '2020'}),
])
def test_locator_before_month_is_not_part_of_the_date(locator, date, expected):
    from refchecker.utils.publication_fields import parse_publication_tail

    fields, ambiguous = parse_publication_tail(f', Journal Name, {locator} {date}.', quoted=True)

    assert fields == {'venue': 'Journal Name', 'year': 2022, **expected}
    assert not ambiguous


def test_grounding_normalizes_display_fields_and_records_each_change(ground_synthetic):
    title = 'Reading the city archive'
    source = f'[1] A. Rivers, “{title},” Proc. of O’Neill Society, 2022.'
    dirty = {'title': ' Reading  the\ncity archive ', 'publisher': ' North\tPress ',
             'venue': ' in  Proc.\nof O’Neill Society ', 'journal': 'in Proc.  of O’Neill Society'}
    result = ground_synthetic(source, title, shared=dirty)
    expected = {'title': title, 'publisher': 'North Press',
                'venue': 'Proc. of O’Neill Society', 'journal': 'Proc. of O’Neill Society'}
    assert {field: result[field] for field in expected} == expected
    assert {item['field'] for item in result['extraction_provenance']['repairs']} >= expected.keys()


@pytest.mark.parametrize('tail,venue', [
    ('in Proc. of O’Neill Society, Cedar Falls, IA, Aug. 2022.', 'Proc. of O’Neill Society'),
    ('in Proc. of O’Neill Society, Cedar Falls, IA, Aug. 2022, pp. 3–4.', 'Proc. of O’Neill Society'),
    ('in Proc. of O’Neill Society, Cedar Falls, IA, Aug. 2022, 2023.', ''),
])
def test_grounding_replaces_or_clears_venue_containing_quoted_title(ground_synthetic, tail, venue):
    title = 'Axioms'
    source = f'[1] A. Rivers, “{title},” {tail}'
    dirty = f'Rivers, “{title},” {tail}'
    result = ground_synthetic(source, title, shared={'venue': dirty, 'journal': dirty})

    for field in ('venue', 'journal'):
        assert result[field] == venue
        assert any(item['field'] == field and item['before'] == dirty
                   for item in result['extraction_provenance']['repairs'])
        if not venue:
            assert result['extraction_provenance']['review'][field]['parsed'] == dirty


@pytest.mark.parametrize('spill', [False, True])
def test_grounding_respects_venue_with_its_own_quoted_title(ground_synthetic, spill):
    from refchecker.utils.reference_fixups import fixup_reference_fields

    venue = 'Workshop on “Axioms”'
    source = '[1] A. Rivers, “Axioms,” Workshop on “Axioms,” 2022.'
    parsed = f'Rivers, “Axioms,” {venue}' if spill else venue
    result = ground_synthetic(source, 'Axioms', shared={'venue': parsed, 'journal': parsed})

    assert result['venue'] == result['journal'] == venue
    fixup_reference_fields(result)
    assert result['venue'] == result['journal'] == venue
    provenance = result['extraction_provenance']
    assert not {'venue', 'journal'} & provenance.get('review', {}).keys()
    assert len([item for item in provenance.get('repairs', []) if item['field'] in {'venue', 'journal'}]) == 2 * spill


def test_grounding_uses_host_title_as_chapter_venue(ground_synthetic):
    title = 'A walk along a river'
    source = f'[1] A. Rivers, “{title},” in Maps and Trails, 2nd ed., North Press, pp. 3–4, 2021.'
    host = {'title': 'Maps and Trails', 'publisher': 'North Press', 'edition': '2nd ed.'}
    result = ground_synthetic(source, title, shared={
        'type': 'book-chapter', 'host_book': host, 'venue': 'North Press', 'journal': 'North Press',
    })

    assert result['venue'] == result['journal'] == host['title']
    assert result['host_book']['publisher'] == host['publisher']
    assert result['host_book']['edition'] == host['edition']
    assert {'venue', 'journal'} <= {item['field'] for item in result['extraction_provenance']['repairs']}
    assert not {'venue', 'journal'} & result['extraction_provenance'].get('review', {}).keys()


@pytest.mark.parametrize('before,after', [
    (['A. Rivers et al.'], ['A. Rivers', 'et al']),
    (['A. Rivers', 'B. Park et.  al'], ['A. Rivers', 'B. Park', 'et al']),
    (['A. Rivers ET. AL.', 'et al.'], ['A. Rivers', 'et al.']),
    (['Metal', 'Etal', 'A. Rivers e. a.'], ['Metal', 'Etal', 'A. Rivers e. a.']),
])
def test_grounding_splits_attached_et_al_from_author_lists(before, after):
    row = {'authors': before}
    ground_pdf_references([row], '', extraction_mode='llm-only')

    assert row['authors'] == after
    repairs = row['extraction_provenance'].get('repairs', [])
    assert len(repairs) == int(before != after)
    if repairs:
        assert repairs[0]['field'] == 'authors' and repairs[0]['before'] == before


def test_printed_et_al_does_not_create_spurious_author_review(ground_synthetic):
    title = 'Reading the city archive'
    source = f'[1] A. Rivers, B. Park et al., “{title},” Journal Name, 2022.'
    result = ground_synthetic(source, title, authors=['A. Rivers', 'B. Park et al.'])

    assert result['authors'] == ['A. Rivers', 'B. Park', 'et al']
    assert 'authors' not in result['extraction_provenance'].get('review', {})


@pytest.mark.parametrize('left,right', [('R2', 'mapped'), ('(R)', 'mapped'), ('b', 'mapped2'), ('phase', 'x')])
def test_hard_wraps_keep_the_hyphen_even_when_a_join_is_suggested(left, right):
    from refchecker.utils.text_normalization import normalize_wrapped_hyphens

    assert normalize_wrapped_hyphens(f'{left}-\n{right}', join=lambda *_: True) == f'{left}-{right}'


@pytest.mark.parametrize('left,right', [('R2', 'mapped'), ('(R)', 'mapped'), ('b', 'mapped2')])
def test_grounding_restores_hard_wraps_in_flattened_fields(ground_synthetic, left, right):
    title = f'Notes on {left}-{right} archives'
    source = f'[1] A. Rivers, “Notes on {left}-\n{right} archives,” Local History, 2022.'
    flattened = f'Notes on {left}- {right} archives'
    result = ground_synthetic(source, title, shared={'title': flattened})

    assert result['title'] == title
    assert any(item['field'] == 'title' and item['before'] == flattened
               for item in result['extraction_provenance']['repairs'])


@pytest.mark.parametrize('left,right', [('b', 'mapped'), ('phase', 'x')])
def test_vocabulary_cannot_remove_a_source_backed_hard_hyphen(left, right):
    from refchecker.utils.reference_metadata import repair_pdf_citation_wraps

    source = f'Records on {left}-\n{right} cities'
    flattened = f'Records on {left}- {right} cities'
    expected = f'Records on {left}-{right} cities'
    row = {'title': flattened, 'raw_text': source, 'extraction_provenance': {'source_text': source}}
    repair_pdf_citation_wraps([row], f'Preliminary lists of {left}{right} cities.')
    assert row['title'] == expected
    assert row['raw_text'] == row['extraction_provenance']['source_text'] == source
    assert row['extraction_provenance']['repairs'] == [
        {'field': 'title', 'before': flattened, 'after': expected, 'reason': 'pdf_layout'},
    ]


def test_grounding_preserves_the_printed_hyphen_in_wrapped_surnames(ground_synthetic):
    title = 'Notes from the archive'
    source = f'[1] J. M. Garcia-\nLopez and A. Rivers, “{title},” Research Journal, 2022.'
    result = ground_synthetic(source, title, shared={'authors': ['J. M. Garcia- Lopez', 'A. Rivers']})

    assert result['authors'] == ['J. M. Garcia-Lopez', 'A. Rivers']
    assert 'authors' not in result['extraction_provenance'].get('review', {})
    assert any(item['field'] == 'authors' for item in result['extraction_provenance']['repairs'])


def test_grounding_does_not_tighten_a_hyphen_without_a_printed_wrap(ground_synthetic):
    title = 'Notes on b- mapped archives'
    source = f'[1] A. Rivers, “{title},” Local History, 2022.'

    assert ground_synthetic(source, title, shared={'title': title})['title'] == title


def test_author_comparison_understands_attached_marker_before_grounding():
    title = 'Notes from the archive'
    source = f'[1] A. Rivers, B. Park et al., “{title},” Research Journal, 2022.'
    row = {'title': title, 'authors': ['A. Rivers', 'B. Park et al'], 'raw_text': source}
    attach_bibliography_sources([row], source, 'regex')
    ground_pdf_references([row], '', bibliography_text=source)

    assert row['authors'] == ['A. Rivers', 'B. Park', 'et al']
    assert 'authors' not in row['extraction_provenance'].get('review', {})


def test_grounding_uses_existing_source_without_a_separate_bibliography():
    title = 'Notes on b- mapped archives'
    source = '[1] A. Rivers, “Notes on b-\nmapped archives,” Research Journal, Aug 2022.'
    row = {'title': title, 'authors': ['A. Rivers'],
           'extraction_provenance': {'parser': 'llm', 'source_text': source}}
    ground_pdf_references([row], '', extraction_mode='llm-only')

    assert row['year'] == 2022
    assert row['title'] == 'Notes on b-mapped archives'
    assert row['extraction_provenance']['source_text'] == source


def test_quoted_book_retains_explicit_place_and_publisher_parsing():
    from refchecker.utils.publication_fields import parse_publication_tail

    fields, _ = parse_publication_tail('. Cedar Falls: North Press, 2022.', quoted=True)
    assert fields['publisher'] == 'North Press'
    assert 'venue' not in fields


@pytest.mark.parametrize('suffix', [', 2022, pp. 1–5.', ', Cedar Falls, IA, 2022.'])
def test_genuine_venue_may_share_the_work_title(ground_synthetic, suffix):
    title = 'Learning from city maps'
    venue = 'Workshop on Learning from City Maps'
    source = f'[1] A. Rivers, “{title},” {venue}{suffix}'
    result = ground_synthetic(source, title, shared={'venue': venue, 'journal': venue})

    assert result['venue'] == result['journal'] == venue


def test_quoted_venue_before_doi_without_colon_is_recovered():
    title = 'Reading the city archive'
    row = {'title': title, 'authors': ['A. Rivers']}
    source = f'[1] A. Rivers, “{title},” Journal Name, 2022. doi 10.1/x'
    ground_pdf_references([row], '', bibliography_text=source, extraction_mode='llm-only')

    assert row['venue'] == 'Journal Name'


def test_wrap_evidence_does_not_insert_hyphens_in_intact_field_values():
    from refchecker.utils.reference_metadata import repair_pdf_citation_wraps

    row = {'title': 'Notes on e- mail', 'venue': 'Email Research Journal',
           'authors': ['A. McDonald'], 'extraction_provenance': {
               'source_text': '[1] A. Mc-\nDonald, “Notes on e-\nmail,” Email Research Journal, 2022.',
           }}
    repair_pdf_citation_wraps([row], '')

    assert row['title'] == 'Notes on e-mail'
    assert row['venue'] == 'Email Research Journal'
    assert row['authors'] == ['A. McDonald']
