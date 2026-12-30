"""A citation at the start of a line of the body is not an entry of the reference list (QA B98, B99)."""
import subprocess
import sys

import pytest

from backend.refchecker_wrapper import _make_cli_checker

BODY = ("In biomedical retrieval, specialised frameworks were evaluated by Smith and Miller. The results of Table 2 "
        "show a clear effect [3, 5]. However, Jones et al. report otherwise. ")
LIST = [
    "[1] A. Asai and B. Berg. 2024. First synthetic title about retrieval. Journal of Tests 1, 2 (2024), 3-9.",
    "[2] C. Clark and D. Dorn. 2023. Second synthetic title about citations. Journal of Tests 2, 1 (2023), 10-19.",
    "[3] E. Ebert and F. Frank. 2022. Third synthetic title about language. Journal of Tests 3, 4 (2022), 20-29.",
]


def _entries(text):
    return _make_cli_checker(None, "cascade")._split_numbered_reference_entries(text, allow_partial=True)


@pytest.mark.parametrize("before", ["[3]\n. " + BODY * 3, "[1] " + BODY + "\n[3] " + BODY, "[2] " + BODY,
                                    "[2] and more recent work.\n[3]\n. " + BODY * 3])
def test_citations_of_the_body_are_no_entries(before):
    assert _entries("Title\n" + before + "\nReferences\n" + "\n".join(LIST)) == LIST


def test_an_entry_printed_before_the_first_one_is_kept():
    assert _entries("\n".join(LIST[2:] + LIST[:2])) == LIST[2:] + LIST[:2]


def test_two_numbered_lists_are_both_kept():
    assert _entries("\n".join(LIST) + "\n" + "\n".join(LIST)) == LIST + LIST


def test_a_list_without_its_first_entry_is_kept_before_another_list():
    assert _entries("\n".join(LIST[1:] + LIST)) == LIST[1:] + LIST


def test_a_list_without_its_first_entry_is_kept():
    text = "\n".join(line.replace(f"[{number}]", f"[{number + 1}]") for number, line in enumerate(LIST, 1))
    assert _entries(text) == text.split("\n")


def test_a_long_text_does_not_block_the_parser():
    code = (
        "from backend.refchecker_wrapper import _make_cli_checker\n"
        f"_make_cli_checker(None, 'cascade').extract_authors_title_from_academic_format('[8]\\n. ' + {BODY!r} * 60)\n"
    )
    subprocess.run([sys.executable, "-c", code], timeout=20, check=True, capture_output=True)
