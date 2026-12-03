"""ICDTE false positives: venue dressing and a volume fragment read as title.

Values mirror the cited strings and the Crossref container titles of the
reported references; no network access.
"""
from unittest.mock import Mock

import pytest

from backend.refchecker_wrapper import _diff_cited_vs_truth
from refchecker.checkers.crossref import CrossRefReferenceChecker
from refchecker.utils.chapter_components import compare_host_book_fields
from refchecker.utils.citation_boundaries import parse_citation_boundaries
from refchecker.utils.reference_metadata import reconcile_reference_source, record_extraction_source
from refchecker.utils.text_utils import are_venues_substantially_different
from refchecker.utils.venue_abbreviations import container_title_candidate, venues_core_match


def _records(cited, actual, **extra):
    common = dict(title='A study of reference verification', authors=['Alice Smith'], year=2024,
                  doi='10.1234/example', **extra)
    truth = dict(common, venue=actual, **{
        'container-title': actual, 'DOI': common['doi'],
        'author': [{'given': 'Alice', 'family': 'Smith'}],
    })
    return dict(common, venue=cited), truth


def _venue_findings(cited, actual, **extra):
    """Venue findings of the fresh Crossref check and of the cached replay."""
    reference, truth = _records(cited, actual, **extra)
    checker = CrossRefReferenceChecker.__new__(CrossRefReferenceChecker)
    checker.get_work_by_doi = Mock(return_value=truth)
    _, fresh, _ = checker.verify_reference(dict(reference))
    errors, warnings = _diff_cited_vs_truth(dict(reference), truth)
    kind = lambda finding: finding.get('warning_type') or finding.get('error_type')
    return ([f for f in fresh if kind(f) == 'venue'],
            [f for f in errors + warnings if kind(f) == 'venue'])


def _assert_no_venue_finding(cited, actual, **extra):
    fresh, replay = _venue_findings(cited, actual, **extra)
    assert not fresh, fresh
    assert not replay, replay
    # A publisher-only venue is skipped by the callers, not declared equal
    # to every container (venue resolution relies on that distinction).
    if container_title_candidate(cited):
        assert not are_venues_substantially_different(cited, actual)
    else:
        assert are_venues_substantially_different(cited, actual)


@pytest.mark.parametrize('cited,actual', [
    ('Nature 650', 'Nature'),
    ('Social Science Information 22, 2', 'Social Science Information'),
    ('European Journal of Cancer 233', 'European Journal of Cancer'),
    ('Miscellanea Geographica 28, 1', 'Miscellanea Geographica'),
    ('Health Information Science and Systems 14, 1', 'Health Information Science and Systems'),
    ('Proceedings of the National Academy of Sciences of the United States of America 121, 35',
     'Proceedings of the National Academy of Sciences'),
])
def test_class_a_volume_issue_tail_is_not_a_venue_mismatch(cited, actual):
    _assert_no_venue_finding(cited, actual)


@pytest.mark.parametrize('cited,actual', [
    ('Vol. 2694 CCIS. Springer Science and Business Media Deutschland GmbH',
     'Communications in Computer and Information Science'),
    ('Springer Science and Business Media Deutschland GmbH', 'Lecture Notes in Computer Science'),
    ('Lecture Notes in Computer Science (including subseries Lecture Notes in Artificial '
     'Intelligence and Lecture Notes in Bioinformatics)', 'Lecture Notes in Computer Science'),
    ('Springer International Publishing, Cham', 'Measuring Scholarly Impact'),
])
def test_class_b_series_label_or_publisher_is_not_a_container_mismatch(cited, actual):
    _assert_no_venue_finding(cited, actual, type='book-chapter')
    reference, truth = _records(cited, actual, type='book-chapter')
    findings = compare_host_book_fields(reference, truth)['findings']
    assert not [f for f in findings if f.get('warning_type') == 'host_book_title'], findings


@pytest.mark.parametrize('cited,actual', [
    ('Proceedings of the 2024 International Conference on AI x Data and Knowledge Engineering (AIxDKE)',
     '2024 International Conference on AI x Data and Knowledge Engineering (AIxDKE)'),
    ('In Proceedings of the 18th Conference of the European Chapter of the Association for '
     'Computational Linguistics (2024), Vol. 1',
     'Proceedings of the 18th Conference of the European Chapter of the Association for '
     'Computational Linguistics (Volume 1: Long Papers)'),
])
def test_class_c_proceedings_dressing_is_not_a_venue_mismatch(cited, actual):
    _assert_no_venue_finding(cited, actual)


TITLE = ('Ask, Assess, and Refine: Rectifying Factual Consistency and Hallucination in LLMs '
         'with Metric-Guided Feedback Learning')
EACL = ('[19] D. Lee, E. Park, H. Lee, and H. Lim. 2024. ' + TITLE + '. In Proceedings of the 18th '
        'Conference of the European Chapter of the Association for Computational Linguistics (2024), '
        'Vol.\u00a01. Association for Computational Linguistics (ACL), 2422\u20132433. '
        'doi:10.18653/v1/2024.eacl-long.149')


def test_class_d_volume_fragment_does_not_replace_extracted_title():
    # The organisation word in the venue made the whole prefix up to
    # '(2024)' look like a corporate byline, so 'Vol. 1' became the title span.
    assert parse_citation_boundaries(EACL).title is None
    reference = {'title': TITLE, 'authors': ['D. Lee', 'E. Park', 'H. Lee', 'H. Lim'], 'year': 2024}
    record_extraction_source(reference, 'llm', source_text=EACL)
    reconcile_reference_source(reference)
    assert reference['title'] == TITLE


EMNLP = 'Proceedings of the {} Conference on Empirical Methods in Natural Language Processing'
EACL_VENUE = ('Proceedings of the {} Conference of the European Chapter of the Association for '
              'Computational Linguistics')

REAL_VENUE_MISMATCHES = [
    ('Nature 650', 'Science'),
    ('Nature', 'Nature Communications'),
    ('Journal Series 1', 'Journal Series 2'),
    ('Journal Part 1', 'Journal Part 2'),
    ('Physical Review 12', 'Physical Review A'),
    ('Computers 12', 'Computers & Security'),
    ('3D Research', '2D Research'),
    ('Vol. 2694 CCIS. Springer', 'Lecture Notes in Computer Science'),
    ('Communications in Computer and Information Science', 'Lecture Notes in Computer Science'),
    # Hidden by a lenient cache replay (review F1).
    ('Proceedings of the Royal Society A', 'Proceedings of the Royal Society B'),
    ('Cell 12', 'Cell Reports'),
    ('Water 12', 'Water Research'),
    ('IEEE', 'IEEE Access'),
    ('arXiv preprint', 'Nature'),
    ('Annals of Mathematics, Second Series', 'Annals of Mathematics'),
    # Journals whose name contains a publisher word (review F2).
    ('Learned Publishing', 'Scientometrics'),
    ('Journal of Scholarly Publishing', 'Scientometrics'),
    ('Journal of Electronic Publishing', 'Scientometrics'),
    ('The New York Review of Books', 'Scientometrics'),
    # Different edition year/ordinal or acronym on both sides (review F3).
    (EMNLP.format(2023), EMNLP.format(2022)),
    (EACL_VENUE.format('17th'), EACL_VENUE.format('18th')),
    ('Proceedings of the 2019 ICRA', 'Proceedings of the 2020 ICRA'),
    ('International Conference on Robotics (ICRA)', 'International Conference on Robotics (IROS)'),
    ('Neural Information Processing (2019)', 'Neural Information Processing (2020)'),
    # LNAI and LNBI are LNCS subseries, not each other (review F4).
    ('Lecture Notes in Artificial Intelligence', 'Lecture Notes in Bioinformatics'),
]


@pytest.mark.parametrize('cited,actual', REAL_VENUE_MISMATCHES)
def test_real_venue_mismatches_are_still_reported_by_crossref(cited, actual):
    fresh, _ = _venue_findings(cited, actual)
    assert fresh


@pytest.mark.parametrize('cited,actual', REAL_VENUE_MISMATCHES)
def test_real_venue_mismatches_are_still_reported_on_cache_replay(cited, actual):
    _, replay = _venue_findings(cited, actual)
    assert replay


@pytest.mark.parametrize('venue', [
    'Learned Publishing', 'Journal of Scholarly Publishing', 'Journal of Electronic Publishing',
    'The New York Review of Books', 'IEEE', 'ACM', 'Springer Proceedings in Physics',
    'Wiley Interdisciplinary Reviews: Computational Statistics', 'Elsevier Oceanography Series',
    'Cambridge Law Journal', 'springer international publishing, cham',
])
def test_journal_or_series_is_not_read_as_publisher_only(venue):
    assert container_title_candidate(venue)


@pytest.mark.parametrize('venue', [
    'Springer International Publishing, Cham', 'Cham: Springer', 'Springer-Verlag, Berlin, Heidelberg',
    'Springer Science and Business Media Deutschland GmbH', 'Elsevier', 'John Wiley & Sons, Inc.',
    'IEEE Inc.', 'Association for Computing Machinery, New York', 'Springer Nature Switzerland',
])
def test_named_publishing_house_names_no_container(venue):
    assert container_title_candidate(venue) == ''


@pytest.mark.parametrize('left,right', [
    (EMNLP.format(2023), EMNLP.format(2022)),
    (EACL_VENUE.format('17th'), EACL_VENUE.format('18th')),
    ('1st Workshop on X', '2nd Workshop on X'),
    ('Workshop on Language (ACL)', 'Workshop on Language (NAACL)'),
])
def test_edition_and_acronym_are_dropped_only_one_sidedly(left, right):
    assert not venues_core_match(left, right)
    assert not venues_core_match(right, left)


def test_edition_ordinal_still_separates_venues_for_non_crossref_callers():
    # are_venues_substantially_different (used by the other checkers and
    # source reconciliation) consults venues_core_match first.
    assert are_venues_substantially_different('1st Workshop on X', '2nd Workshop on X')


@pytest.mark.parametrize('left,right', [
    (EACL_VENUE.format('18th'), '18th Conference of the European Chapter of the Association for '
                                'Computational Linguistics (EACL)'),
    (EMNLP.format(2023) + ' (2023)', EMNLP.format(2023)),
    ('Conference on AI (AIC)', 'Conference on AI'),
])
def test_one_sided_edition_or_acronym_still_matches(left, right):
    assert venues_core_match(left, right)
    assert venues_core_match(right, left)


@pytest.mark.parametrize('cited', ['Vol. 13 LNAI', 'Vol. 8 LNBI',
                                   'Lecture Notes in Artificial Intelligence'])
def test_lncs_subseries_label_is_not_a_venue_mismatch(cited):
    _assert_no_venue_finding(cited, 'Lecture Notes in Computer Science', type='book-chapter')


def test_author_year_byline_still_parses_unquoted_corporate_book():
    parts = parse_citation_boundaries(
        'World Health Organization, Global report on diabetes. Geneva: WHO Press, 2016.')
    assert parts.title and parts.title.text == 'Global report on diabetes'
