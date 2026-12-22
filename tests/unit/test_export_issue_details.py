"""Reports include all references, their findings, and the check summary."""

import io
import re
import unicodedata
import zipfile

import pytest

from backend import export

AUTHOR_ERROR = 'Cited authors do not match: expected K. He et al.'
DOI_WARNING = 'DOI 10.1/xyz does not resolve'
# Detail-less warning: only a type, which must still be reported.
HUMANIZED = 'URL could not be reached'

CHECK = {
    'paper_title': "Fool's Gold",
    'timestamp': '2026-08-13',
    'references': [
        {'title': 'Deep Residual Learning', 'authors': ['K. He'], 'year': 2016,
         'venue': 'CVPR', 'index': 1,
         'errors': [{'error_type': 'author', 'error_details': AUTHOR_ERROR}]},
        {'title': 'Attention Is All You Need', 'authors': ['A. Vaswani'], 'year': 2017,
         'venue': 'NeurIPS', 'index': 2,
         'warnings': [{'warning_type': 'doi', 'warning_details': DOI_WARNING}]},
        {'title': 'Warning With No Details', 'authors': ['Q. Anon'], 'year': 2020,
         'index': 3,
         'warnings': [{'warning_type': 'url_inaccessible'}]},
        {'title': 'Clean Reference', 'authors': ['A. Ok'], 'year': 2021,
         'venue': 'ICLR', 'index': 4},
    ],
}

ALL_DETAILS = [AUTHOR_ERROR, DOI_WARNING, HUMANIZED]


def _text(body, fmt):
    """Readable text for a rendered report, whatever the container format."""
    if fmt == 'docx':
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            xml = z.read('word/document.xml').decode('utf8')
        return re.sub(r'<[^>]+>', ' ', xml)
    if fmt == 'pdf':
        fitz = pytest.importorskip('fitz')
        with fitz.open(stream=body, filetype='pdf') as doc:
            return ' '.join(page.get_text() for page in doc)
    return body if isinstance(body, str) else body.decode('utf8', 'ignore')


@pytest.mark.parametrize('fmt', ['html', 'md', 'pdf', 'docx'])
@pytest.mark.parametrize('batch', [False, True])
def test_complete_report_includes_summary_and_all_reference_details(fmt, batch):
    if batch:
        body, _, _ = export.render_batch_export([CHECK], fmt)
    else:
        body, _, _ = export.render_export(CHECK, fmt)
    text = ' '.join(unicodedata.normalize('NFKC', _text(body, fmt)).split())
    verdict, _ = export._verdict({'total': 4, 'error': 1, 'warning': 2, 'warning_major': 2})
    assert verdict in text
    assert 'unverified' in text.lower()
    assert 'Clean Reference' in text
    assert 'Issues to address' not in text
    for detail in ALL_DETAILS:
        assert detail in text


@pytest.mark.parametrize('fmt', ['html', 'md'])
@pytest.mark.parametrize('with_summary', [False, True])
def test_verdict_counts_the_warning_references_the_summary_counts(fmt, with_summary):
    """A reference with only a minor warning is still one of the warnings."""
    check = {
        'references': [
            {'title': 'First warning', 'warnings': [{'warning_type': 'doi'}]},
            {'title': 'Second warning', 'warnings': [{'warning_type': 'url'}]},
            {'title': 'Minor warning', 'warnings': [{'warning_type': 'year'}]},
            {'title': 'Verified reference', 'status': 'verified'},
        ],
    }
    # With and without the summary the web UI passes along (R48).
    summary = {
        'totalRefs': 4,
        'references': {'verified': 1, 'warnings': 3},
    } if with_summary else None
    body, _, _ = export.render_export(check, fmt, summary=summary)

    report = _text(body, fmt)
    assert '3 of 4 references have warnings to review; 1 verified.' in report
    if fmt == 'md':
        assert '| Warnings | 3 |' in report
    else:
        assert '<div class="num">3</div><div class="lbl">warnings</div>' in report


def test_verdict_names_minor_warnings_only_when_all_are_minor():
    stats = {'total': 4, 'verified': 1, 'warning': 3}
    assert export._verdict({**stats, 'warning_major': 0}) == (
        '3 of 4 references have only minor warnings; 1 verified.', 'low')
    assert export._verdict({**stats, 'warning_major': 1}) == (
        '3 of 4 references have warnings to review; 1 verified.', 'medium')


@pytest.mark.parametrize('fmt', ['html', 'md', 'pdf', 'docx'])
@pytest.mark.parametrize('batch', [False, True])
def test_report_distinguishes_unavailable_sources_from_an_answered_no_match(fmt, batch):
    detail = 'Paper not found by any checker'
    check = {'references': [
        {'title': title, 'index': index, 'status': 'unverified', 'errors': [
            {'error_type': 'unverified', 'error_details': detail, 'verification_reason': reason},
        ]}
        for index, (title, reason) in enumerate([
            ('Provider failure', 'provider_failure'), ('Time expired', 'timeout'), ('No match', 'no_match'),
        ], start=1)
    ]}
    render = export.render_batch_export if batch else export.render_export
    body, _, _ = render([check] if batch else check, fmt)
    report = ' '.join(unicodedata.normalize('NFKC', _text(body, fmt)).split())
    assert report.count('Source unavailable') == 2
    assert report.count(detail) == 1
    assert 'Provisional' not in report


class TestFindingsAreNeverSilentlyDropped:
    def test_warning_without_details_is_reported_by_type(self):
        errors, major, minor = export._issues_for(
            {'warnings': [{'warning_type': 'url_inaccessible'}]})
        assert errors == []
        assert major == [HUMANIZED]
        assert minor == []

    def test_error_without_details_is_reported_by_type(self):
        errors, _, _ = export._issues_for({'errors': [{'error_type': 'title'}]})
        assert errors == ['Title mismatch']

    def test_unknown_type_falls_back_to_readable_text(self):
        errors, _, _ = export._issues_for({'errors': [{'error_type': 'some_new_check'}]})
        assert errors == ['Some new check']

    def test_typeless_finding_still_surfaces(self):
        errors, major, _ = export._issues_for(
            {'errors': [{}], 'warnings': [{}]})
        assert errors == ['Unspecified error']
        assert major == ['Unspecified warning']

    def test_listed_findings_account_for_every_counted_warning(self):
        """The report must not claim more warnings than it lists."""
        for ref in CHECK['references']:
            counted = len(ref.get('warnings') or []) + len(ref.get('errors') or [])
            errors, major, minor = export._issues_for(ref)
            assert len(errors) + len(major) + len(minor) == counted


class TestReferenceNumbering:
    """An un-numbered reference must not render as a stray ". Title"."""

    def test_numbered_reference_keeps_its_number(self):
        assert export._numbered({'num': '12', 'title': 'A Paper'}) == '12. A Paper'

    def test_unnumbered_reference_has_no_leading_dot(self):
        assert export._numbered({'num': '', 'title': 'A Paper'}) == 'A Paper'

    @pytest.mark.parametrize('fmt', ['html', 'md', 'docx'])
    def test_no_stray_leading_dot_in_any_format(self, fmt):
        unnumbered = {
            'paper_title': 'No Numbers',
            'references': [{'title': 'Unnumbered Reference', 'authors': ['A. Ok'],
                            'year': 2020,
                            'errors': [{'error_type': 'title',
                                        'error_details': 'Title mismatch found'}]}],
        }
        body, _, _ = export.render_export(unnumbered, fmt)
        text = _text(body, fmt)
        assert '. Unnumbered Reference' not in text
        assert 'Unnumbered Reference' in text
