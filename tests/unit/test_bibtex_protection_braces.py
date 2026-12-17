"""B18: BibTeX case-protection braces do not reach displayed fields."""

import pytest

from refchecker.utils.bibtex_latex import strip_case_protection
from refchecker.utils.bibtex_parser import parse_bibtex_references
from refchecker.utils.citation_structure import validate_citation_structure


BIB = r"""@article{Synth2024,
  author  = {Doe, Jane and {Synthetic Consortium}},
  title   = {{SynthAI}: A {BERT}-based {RAG}-{QA} study with {{LLMs}}},
  journal = {{IEEE} Fixtures},
  year    = {2024}
}
@book{Synth2007,
  title = {Guidelines for synthetic reviews in software engineering. {EBSE} Technical Report {EBSE}-2007-01},
  author = {Roe, Barbara},
  publisher = {EBSE},
  year = {2007}
}
@article{Synth2019,
  title={A Robustly Optimized {BERT} Synthetic Approach},
  author={Poe, Yin},
  journal={arXiv preprint arXiv:1907.11692},
  year={2019}
}
"""


def _refs():
    return parse_bibtex_references(BIB)


def test_protection_braces_removed_from_titles_and_venue():
    first, second, third = _refs()
    assert first["title"] == "SynthAI: A BERT-based RAG-QA study with LLMs"
    assert first["journal"] == "IEEE Fixtures"
    assert second["title"] == ("Guidelines for synthetic reviews in software engineering. "
                               "EBSE Technical Report EBSE-2007-01")
    assert third["title"] == "A Robustly Optimized BERT Synthetic Approach"
    for ref in (first, second, third):
        assert "{" not in ref["title"] and "}" not in ref["title"]


def test_command_arguments_and_math_braces_are_kept():
    bib = "@article{K, title = {Sums over $x_{i}$ in \\\\emph{Fixture} sets}, author = {Doe, J}, year = {2020}}"
    title = parse_bibtex_references(bib)[0]["title"]
    assert "x_{i}" in title


def test_bibtex_arxiv_field_has_no_orphan_brace_identifier_warning():
    third = _refs()[2]
    findings = validate_citation_structure(third)
    assert not [f for f in findings if f.get("structure_issue") == "citation_incomplete_identifier"], findings


def test_malformed_arxiv_identifier_in_bibtex_still_flagged():
    bib = "@article{K, title={Synthetic}, author={Doe, J}, journal={arXiv preprint arXiv:19xx.11}, year={2019}}"
    ref = parse_bibtex_references(bib)[0]
    findings = validate_citation_structure(ref)
    flagged = [f for f in findings if f.get("structure_issue") == "citation_incomplete_identifier"]
    assert flagged and "}" not in flagged[0]["cited_value"]


def test_qualified_titles_and_venues_keep_their_punctuation():
    bib = ('@article{K, title={{Questions, answers? (An example) with {BERT}}}, '
           'journal={{IEEE/CVF (Fixtures)}}, author={Doe, J}, year={2020}}')
    ref, = parse_bibtex_references(bib)
    assert ref["title"] == "Questions, answers? (An example) with BERT"
    assert ref["journal"] == "IEEE/CVF (Fixtures)"


def test_protection_around_escaped_text_but_not_command_arguments():
    bib = r'@article{K, title={{Q\&A} with \emph {Fixtures} and $x_{i}$}, author={Doe, J}, year={2020}}'
    ref, = parse_bibtex_references(bib)
    assert ref["title"] == r"Q&A with \emph {Fixtures} and $x_{i}$"


def test_protected_arxiv_value_does_not_trigger_structure_warning():
    bib = "@article{K, title={Synthetic}, author={Doe, J}, journal={arXiv preprint arXiv:{1907.11692}}, year={2019}}"
    ref, = parse_bibtex_references(bib)
    assert not validate_citation_structure(ref)


def test_malformed_protected_arxiv_value_keeps_exact_source_span():
    bib = "@article{K, title={Synthetic}, author={Doe, J}, journal={arXiv:{19xx.11}}, year={2019}}"
    ref, = parse_bibtex_references(bib)
    warning, = validate_citation_structure(ref)
    assert warning["structure_issue"] == "citation_incomplete_identifier"
    assert warning["cited_value"] == "arXiv:19xx.11"
    span = warning["source_span"]
    assert bib[span["start"]:span["end"]] == span["text"] == "arXiv:{19xx.11}"


@pytest.mark.parametrize('note, printed', [
    ('doi:{10.1234/abc}', 'doi:10.1234/abc'),
    ('ISBN: {9780262035613}', 'ISBN: 9780262035613'),
])
def test_protected_doi_and_isbn_values_do_not_trigger_structure_warning(note, printed):
    bib = "@article{K, title={Synthetic}, author={Doe, J}, journal={Fixtures}, note={" + note + "}, year={2019}}"
    ref, = parse_bibtex_references(bib)
    assert not [f for f in validate_citation_structure(ref)
                if f.get("structure_issue") == "citation_incomplete_identifier"]


@pytest.mark.parametrize('note, printed', [
    ('doi:{10.1234}', 'doi:10.1234'),
    ('ISBN: {978-1-23}', 'ISBN: 978-1-23'),
])
def test_malformed_protected_doi_and_isbn_keep_exact_source_span(note, printed):
    bib = "@article{K, title={Synthetic}, author={Doe, J}, journal={Fixtures}, note={" + note + "}, year={2019}}"
    ref, = parse_bibtex_references(bib)
    flagged = [f for f in validate_citation_structure(ref)
               if f.get("structure_issue") == "citation_incomplete_identifier"]
    assert len(flagged) == 1, flagged
    assert flagged[0]["cited_value"] == printed
    span = flagged[0]["source_span"]
    assert bib[span["start"]:span["end"]] == span["text"] == note


@pytest.mark.parametrize('text, expected', [
    (r'$\frac{a}{b}$', r'$\frac{a}{b}$'),
    (r'\href{http://x.org}{site}', r'\href{http://x.org}{site}'),
    (r'\textbf{A}{B} fixture', r'\textbf{A}{B} fixture'),
    (r'{$k$}', r'{$k$}'),
    (r'$x_{i}$', r'$x_{i}$'),
    (r'\emph{Fixture}', r'\emph{Fixture}'),
    ('{BERT}', 'BERT'),
    ('{BERT}{RAG} pipeline', 'BERTRAG pipeline'),
    ('{{LLMs}} and {RAG}-{QA}', 'LLMs and RAG-QA'),
])
def test_groups_following_a_closed_argument_stay_arguments(text, expected):
    assert strip_case_protection(text) == expected


def _identifier_findings(bib):
    ref, = parse_bibtex_references(bib)
    return [f for f in validate_citation_structure(ref)
            if f.get("structure_issue") == "citation_incomplete_identifier"]


@pytest.mark.parametrize('field', [
    'isbn={978-3-16-148410-0}',
    'isbn = {978-3-16-148410-0}',
    'isbn = "978-3-16-148410-0"',
    'note={DOI: {10.1000/x}.}',
    'note={doi:{10.1000/x}; see also}',
])
def test_bibtex_field_assignments_and_punctuated_groups_are_not_flagged(field):
    bib = "@book{K, title={Synthetic}, author={Doe, J}, publisher={Fixtures}, " + field + ", year={2019}}"
    assert _identifier_findings(bib) == []


def test_malformed_isbn_field_assignment_is_still_flagged():
    bib = "@book{K, title={Synthetic}, author={Doe, J}, publisher={Fixtures}, isbn = {978-1-23}, year={2019}}"
    flagged = _identifier_findings(bib)
    assert len(flagged) == 1, flagged
    assert "978-1-23" in flagged[0]["cited_value"]
