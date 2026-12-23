"""The rows a running scan saves hold each reference once, also after it was checked again."""

from backend import main


def test_a_result_checked_again_replaces_the_earlier_one_in_place():
    first = {'ref_uid': 'a', 'status': 'unverified'}
    saved = [first, {'ref_uid': 'b', 'status': 'verified'}]

    main._keep_scan_result(saved, {'ref_uid': 'a', 'status': 'verified'})
    main._keep_scan_result(saved, {'ref_uid': 'c', 'status': 'error'})

    assert saved == [{'ref_uid': 'a', 'status': 'verified'}, {'ref_uid': 'b', 'status': 'verified'},
                     {'ref_uid': 'c', 'status': 'error'}]
