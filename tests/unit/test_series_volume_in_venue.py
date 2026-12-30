"""A volume of a book series that was read into the venue is no other venue."""
import pytest

from refchecker.utils.text_utils import are_venues_substantially_different
from refchecker.utils.venue_abbreviations import container_title_candidate

LNCS = "Lecture Notes in Computer Science"
LNCS_LONG = LNCS + " (including subseries Lecture Notes in Artificial Intelligence and Lecture Notes in Bioinformatics)"
CCIS = "Communications in Computer and Information Science"
SPRINGER = "Springer Science and Business Media Deutschland GmbH"


@pytest.mark.parametrize("cited, record", [
    (f"2694 CCIS, {SPRINGER}", CCIS),
    (f"16483 LNCS, {SPRINGER}", LNCS),
    (f"{LNCS_LONG}, Vol. 13974 LNAI", LNCS),
    (f"{LNCS}, 13974 LNAI", LNCS),
    (f"{CCIS}, Volume 2694 CCIS", CCIS),
])
def test_the_volume_of_a_series_is_no_mismatch(cited, record):
    assert not are_venues_substantially_different(cited, record)


@pytest.mark.parametrize("cited, record", [
    (f"2694 CCIS, {SPRINGER}", LNCS),
    (f"{CCIS}, Vol. 13974 LNAI", LNCS),
    (f"{LNCS_LONG}, Vol. 13974 LNAI", CCIS),
    ("Journal of Synthetic Tests, Vol. 12 LNCS", LNCS),
])
def test_another_series_or_journal_stays_a_mismatch(cited, record):
    assert are_venues_substantially_different(cited, record)


@pytest.mark.parametrize("venue", ["2024 IEEE Conference on Tests", "12 Angry Men Review", "12 CCIS Workshop on Security", f"{CCIS}, Vol. 12 LNCS"])
def test_other_numbers_and_conflicting_labels_are_kept(venue):
    assert container_title_candidate(venue) == venue
