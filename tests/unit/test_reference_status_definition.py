"""One effective status per saved reference for counters, reports and the web UI.

The web UI derives its title bar, grid, legend and history sums from the
reference rows (web-ui/src/utils/referenceStatus.js). The history counters and
the reports must classify the same rows the same way; the cases mirror
web-ui/src/utils/referenceStatus.test.js.
"""

import pytest

from backend import database, export
from backend.database import _compute_reference_buckets_from_results

NOT_FOUND = {'error_type': 'unverified', 'error_details': 'Paper not found by any checker'}
NOTE = {'error_type': 'citation_drafting_note', 'error_details': 'Drafting note left in the entry'}


def _unfound_with_note():
    return {'title': 'Found nowhere', 'status': 'unverified', 'errors': [dict(NOT_FOUND)], 'warnings': [dict(NOTE)]}


STATUS_CASES = [
    ('error', {'status': 'verified', 'errors': [{'error_type': 'title'}], 'warnings': []}),
    ('warning', {'status': 'verified', 'errors': [], 'warnings': [dict(NOTE)]}),
    ('suggestion', {'status': 'verified', 'errors': [], 'warnings': [], 'suggestions': [{'suggestion_type': 'arxiv'}]}),
    ('unverified', {'status': 'unverified', 'errors': [dict(NOT_FOUND)], 'warnings': []}),
    # Nothing was matched: a note on the entry does not turn it into "found, minor issue".
    ('unverified', _unfound_with_note()),
    ('unverified', {'status': 'unverified', 'errors': [dict(NOT_FOUND)], 'suggestions': [{'suggestion_type': 'arxiv'}]}),
    ('error', {'status': 'error', 'errors': [dict(NOT_FOUND), {'error_type': 'author'}], 'warnings': [dict(NOTE)]}),
    # A status whose findings are gone (dismissed or corrected).
    ('verified', {'status': 'warning', 'errors': [], 'warnings': []}),
]


def _history_status(reference):
    return database._get_effective_reference_status(reference, True)


@pytest.mark.parametrize('classify', [_history_status, export._effective_status], ids=['history', 'report'])
@pytest.mark.parametrize('expected, reference', STATUS_CASES)
def test_history_counters_and_reports_classify_a_reference_like_the_web_ui(classify, expected, reference):
    assert classify(reference) == expected


def test_a_reference_without_a_result_is_not_checked_yet():
    waiting = {'status': 'pending'}

    assert database._get_effective_reference_status(waiting, False) == 'pending'
    assert database._get_effective_reference_status({'status': 'in_progress'}, False) == 'checking'
    # The check ended before this reference was verified.
    assert database._get_effective_reference_status(waiting, True) == 'unchecked'
    assert export._effective_status(waiting) == 'unchecked'


def test_history_does_not_count_an_explicitly_unchecked_row_as_processed():
    rows = [{'status': 'verified', 'index': 1}, {'status': 'unchecked', 'index': 2}]
    counts = _compute_reference_buckets_from_results(rows, is_complete=True, stored_total_refs=2)
    assert (counts['processed_refs'], counts['total_refs'], counts['refs_verified']) == (1, 2, 1)


def _check_rows():
    return [
        _unfound_with_note(),
        {'title': 'Wrong DOI', 'status': 'warning', 'warnings': [{'error_type': 'doi', 'error_details': 'DOI differs'}]},
        {'title': 'Clean', 'status': 'verified'},
    ]


def test_history_counters_count_an_unfound_reference_once():
    buckets = _compute_reference_buckets_from_results(_check_rows(), is_complete=True)

    # computeReferenceStats on the same rows: verified 1, withWarnings 1, withUnverified 1.
    assert (buckets['refs_verified'], buckets['refs_with_warnings_only'], buckets['unverified_count']) == (1, 1, 1)
    assert buckets['refs_with_errors'] == 0
    # Issue totals stay inclusive: the note is still listed on its row.
    assert buckets['warnings_count'] == 2


def test_running_check_counts_an_unfound_reference_once():
    """The live summary is saved with the check and must match the recount on read."""
    from backend.refchecker_wrapper import ProgressRefChecker

    live = [ProgressRefChecker._compute_ref_stats(row) for row in _check_rows()]
    saved = _compute_reference_buckets_from_results(_check_rows(), is_complete=True)

    for counter in ('refs_verified', 'refs_with_errors', 'refs_with_warnings_only',
                    'refs_with_suggestions_only', 'unverified_count', 'warnings_count'):
        assert sum(row[counter] for row in live) == saved[counter], counter
    unfound_with_suggestion = {**_unfound_with_note(), 'warnings': [], 'suggestions': [{'suggestion_type': 'arxiv'}]}
    assert ProgressRefChecker._compute_ref_stats(unfound_with_suggestion)['refs_with_suggestions_only'] == 0


def test_report_summary_counts_an_unfound_reference_once():
    model = export._model({'references': _check_rows()}, corrections=False)

    stats = model['stats']
    assert (stats['verified'], stats['warning'], stats['unverified'], stats['error']) == (1, 1, 1, 0)
    assert model['headline'] == '1 of 3 references have warnings to review; 1 verified.'
    assert [row['status'] for row in model['rows']] == ['unverified', 'warning', 'verified']


def test_error_and_unverified_marker_count_in_only_the_error_bucket():
    from backend.refchecker_wrapper import ProgressRefChecker

    row = {'title': 'Mixed findings', 'status': 'error', 'errors': [dict(NOT_FOUND), {'error_type': 'doi'}],
           'warnings': [dict(NOTE)]}
    live = ProgressRefChecker._compute_ref_stats(row)
    history = _compute_reference_buckets_from_results([row], is_complete=True)
    report = export._model({'results': [row]}, corrections=False)['stats']

    assert (report['error'], report['unverified']) == (1, 0)
    assert [(counts['refs_with_errors'], counts['unverified_count']) for counts in (live, history)] == [(1, 0)] * 2
    for counts in (live, history):
        assert counts['errors_count'] == 1
        assert counts['warnings_count'] == 1
        assert counts['refs_with_warnings_only'] == 0
