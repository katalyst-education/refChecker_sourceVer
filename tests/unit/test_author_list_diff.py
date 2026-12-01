"""Complete author evidence is compared beyond the first differing name."""

from copy import deepcopy

import pytest

from refchecker.utils.author_lists import diff_author_lists


MEEVI_CITED = ['H. Meevi', 'I. Kodgi', 'H. Mosnutate', 'H. Onefni', 'T. Hehvuji']
MEEVI_ACTUAL = ['Hevoi Meevi', 'Hiduzaca Olmu', 'Nuviafe Osanafi', 'Toco Kino']
AHMAD_ACTUAL = ['Sibaz Medcdof Ahmad', 'Cbeez Siu Luarh', 'K. Sapuej', 'Sazeud H. Zuedo']
FULL = ['Ada Alpha', 'Ben Bravo', 'Cara Charlie', 'Dan Delta',
        'Eva Echo', 'Finn Foxtrot', 'Gina Golf', 'Hugo Hotel']


def _names(entries):
    return [item['name'] for item in entries]


def test_reference_176_reports_every_wrong_and_missing_identity():
    result = diff_author_lists(MEEVI_CITED, MEEVI_ACTUAL)

    assert result['status'] == 'different'
    assert result['matched'] == [{'cited': 'H. Meevi', 'cited_position': 1,
                                  'actual': 'Hevoi Meevi', 'actual_position': 1}]
    assert result['missing'] == [{'name': name, 'position': position}
                                 for position, name in enumerate(MEEVI_ACTUAL[1:], 2)]
    assert result['extra'] == [{'name': name, 'position': position}
                               for position, name in enumerate(MEEVI_CITED[1:], 2)]
    # Unequal list lengths establish membership differences; they leave the
    # individual replacement positions open for source review.
    assert result['substitutions'] == []


def test_reference_261_names_all_three_omitted_authors():
    result = diff_author_lists(['S. Ahmad'], AHMAD_ACTUAL)

    assert result['status'] == 'different'
    assert _names(result['missing']) == AHMAD_ACTUAL[1:]
    assert [item['position'] for item in result['missing']] == [2, 3, 4]
    assert result['extra'] == []
    assert result['cited_truncated'] is False


def test_same_count_sosjweguzeaz_after_the_fifth_author_is_reported():
    cited = [*FULL[:6], 'Grace Wrong', FULL[7]]
    result = diff_author_lists(cited, FULL)

    assert result['status'] == 'different'
    assert result['substitutions'] == [{'cited': 'Grace Wrong', 'cited_position': 7,
                                        'actual': 'Gina Golf', 'actual_position': 7}]
    assert result['missing'] == [{'name': 'Gina Golf', 'position': 7}]
    assert result['extra'] == [{'name': 'Grace Wrong', 'position': 7}]


def test_every_same_count_sosjweguzeaz_is_retained():
    cited = deepcopy(FULL)
    cited[1], cited[4], cited[7] = 'Iris Incorrect', 'Oscar Other', 'Wendy Wrong'
    result = diff_author_lists(cited, FULL)

    assert result['status'] == 'different'
    assert [item['cited_position'] for item in result['substitutions']] == [2, 5, 8]
    assert [item['actual_position'] for item in result['substitutions']] == [2, 5, 8]
    assert len(result['missing']) == len(result['extra']) == 3


@pytest.mark.parametrize('cited', [
    [FULL[1], FULL[0], *FULL[2:]],
    [FULL[0], FULL[2], FULL[1], *FULL[3:]],
    list(reversed(FULL)),
])
def test_supported_order_variants_keep_the_same_identities(cited):
    result = diff_author_lists(cited, FULL)

    assert result['status'] == 'confirmed'
    assert result['missing'] == result['extra'] == result['substitutions'] == []
    assert result['order_changes']
    assert all(item['cited_position'] != item['actual_position'] for item in result['order_changes'])


def test_one_to_one_assignment_can_move_an_ambiguous_initial_to_the_other_person():
    result = diff_author_lists(['J. Smith', 'John Smith'], ['John Smith', 'Jane Smith'])

    assert result['status'] == 'confirmed'
    assert len({item['actual_position'] for item in result['matched']}) == 2
    assert result['missing'] == result['extra'] == []


def test_a_repeated_cited_name_never_covers_two_author_identities():
    result = diff_author_lists(['John Smith', 'John Smith'], ['John Smith', 'Jane Smith'])

    assert result['status'] == 'different'
    assert result['cited_authors'] == ['John Smith', 'John Smith']
    assert len(result['matched']) == 1
    assert _names(result['missing']) == ['Jane Smith']
    assert _names(result['extra']) == ['John Smith']


@pytest.mark.parametrize('cited,actual', [('John Smith', 'Jane Smith'), ('Michael Brown', 'Miwvag Brown')])
def test_conflicting_full_given_names_are_reported_with_the_same_surname(cited, actual):
    result = diff_author_lists([cited], [actual])

    assert result['status'] == 'different'
    assert _names(result['missing']) == [actual]
    assert _names(result['extra']) == [cited]


@pytest.mark.parametrize('cited', [
    ['Ada Alpha', 'et al.'], ['Ada Alpha et al.'], ['Ada Alpha', 'and others'],
    ['Ada Alpha', '…'], ['Ada Alpha …'], ['Ada Alpha', '… Hugo Hotel'],
])
def test_explicit_truncation_checks_the_named_authors(cited):
    result = diff_author_lists(cited, FULL)

    assert result['status'] == 'confirmed'
    assert result['cited_truncated'] is True
    assert result['missing'] == result['extra'] == []


def test_truncation_retains_all_explicitly_wrong_names():
    result = diff_author_lists(['Ada Alpha', 'Iris Incorrect', 'Wendy Wrong', 'et al.'], FULL)

    assert result['status'] == 'different'
    assert _names(result['extra']) == ['Iris Incorrect', 'Wendy Wrong']
    assert result['missing'] == []


def test_an_abbreviated_database_list_withholds_extra_author_claims():
    result = diff_author_lists(FULL, ['Ada Alpha', 'et al.'])

    assert result['actual_truncated'] is True
    assert result['extra'] == []
    assert result['missing'] == []
    assert result['status'] in {'confirmed', 'uncertain'}


def test_two_abbreviated_lists_keep_unproven_differences_uncertain():
    result = diff_author_lists(['Ada Alpha', 'Iris Incorrect', 'et al.'],
                               ['Ada Alpha', 'Ben Bravo', 'et al.'])

    assert result['status'] == 'uncertain'
    assert result['missing'] == result['extra'] == []


def test_supported_collective_authorship_shorthand_keeps_the_remaining_members_implicit():
    result = diff_author_lists(['Gemini Team'], ['Gemini Team', *FULL])

    assert result['status'] == 'confirmed'
    assert result['missing'] == result['extra'] == []


def test_initials_and_diacritic_variants_keep_the_same_identity():
    result = diff_author_lists(['M. Cupcuni', 'M. Wisfenem'], ['M. Cupcuñi', 'M. Wisfenem'])

    assert result['status'] == 'confirmed'
    assert result['missing'] == result['extra'] == result['substitutions'] == []


def test_a_shorter_database_subset_remains_explicitly_uncertain():
    result = diff_author_lists(FULL, FULL[:3])

    assert result['status'] == 'uncertain'
    assert result['reason'] == 'actual_list_may_be_incomplete'
    assert result['extra'] == []


def test_complete_authoritative_list_supports_extra_author_findings():
    result = diff_author_lists({'authors': FULL}, {'authors': FULL[:3], 'author_list_complete': True})

    assert result['status'] == 'different'
    assert _names(result['extra']) == FULL[3:]
    assert [item['position'] for item in result['extra']] == list(range(4, 9))


def test_a_single_omission_is_reported_in_a_longer_citation():
    result = diff_author_lists(FULL[:-1], FULL)

    assert result['status'] == 'different'
    assert result['missing'] == [{'name': 'Hugo Hotel', 'position': 8}]
    assert result['extra'] == []


def test_role_aware_input_keeps_confirmed_supervisors_out_of_the_diff():
    result = diff_author_lists({'authors': ['S. E. Gioßujcödjil']}, {'authors': [
        {'name': 'Gioßujcödjil, Stefan Ewald', 'role': 'aut', 'marc_tag': '100'},
        {'name': 'Agert, Carsten', 'role': 'ths', 'marc_tag': '700'},
        {'name': 'Parisi, Jüpfol', 'role': 'ths', 'marc_tag': '700'},
    ]})

    assert result['status'] == 'confirmed'
    assert result['actual_authors'] == ['Gioßujcödjil, Stefan Ewald']
    assert result['missing'] == result['extra'] == []


def test_unknown_catalogue_roles_keep_the_author_comparison_uncertain():
    result = diff_author_lists(['Ada Alpha'], {'authors': [
        {'name': 'Ada Alpha', 'role': 'aut', 'marc_tag': '100'},
        {'name': 'Ben Bravo', 'marc_tag': '700'},
    ]})

    assert result['status'] == 'uncertain'
    assert result['missing'] == result['extra'] == []


@pytest.mark.parametrize('cited,actual,status', [
    ([], FULL, 'not_cited'), (FULL, [], 'uncertain'),
])
def test_absent_author_metadata_is_represented_explicitly(cited, actual, status):
    assert diff_author_lists(cited, actual)['status'] == status


def test_inputs_are_preserved_and_results_are_repeatable():
    cited = {'authors': [{'name': 'Ada Alpha', 'role': 'aut'}, {'name': 'Wrong Person', 'role': 'aut'}]}
    actual = {'authors': [{'name': 'Ada Alpha', 'role': 'aut'}, {'name': 'Ben Bravo', 'role': 'aut'}]}
    before_cited, before_actual = deepcopy(cited), deepcopy(actual)

    first = diff_author_lists(cited, actual)
    assert first == diff_author_lists(cited, actual)
    assert cited == before_cited
    assert actual == before_actual
