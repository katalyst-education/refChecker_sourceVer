"""Findings an older arXiv version could have cleared if arXiv had answered."""
import re

from bs4 import BeautifulSoup

UNCHECKED_NOTE = 'older arXiv versions could not be checked'


def submission_years(overview):
    """Return the years of dated entries in the submission history of an abstract page."""
    history = BeautifulSoup(overview or '', 'html.parser').select_one('.submission-history')
    if history is None:
        return set()

    # Match the timestamp, not unrelated four-digit numbers such as file sizes.
    years = re.findall(
        r'\[v\d+\]\s+[A-Za-z]{3},\s+\d{1,2}\s+[A-Za-z]{3}\s+'
        r'((?:19|20)\d{2})\s+\d{2}:\d{2}:\d{2}',
        history.get_text(' ', strip=True),
    )
    return {int(year) for year in years}


def _first_possible_year(arxiv_id):
    """Return the year of an identifier (YYMM); one of January may be submitted in December."""
    yymm = re.search(r'(?:^|/)(\d\d)(\d\d)', arxiv_id)
    return (1900 if yymm[1] > '90' else 2000) + int(yymm[1]) - (yymm[2] == '01') if yymm else 0


def note_unchecked_versions(reference, arxiv_ids, findings, pages, year_depends_on_arxiv):
    """Say in the text of a finding that an unanswered version page could have cleared it.

    ``pages`` are those of ``track_arxiv_pages``. Type, severity and all other
    fields stay. ``year_depends_on_arxiv`` says whether the history of arXiv
    decides about the year. Findings already explained by a version (``title (v1 vs v2
    update)``) and findings no version can explain keep their text.
    """
    cleared_by_version = set()
    for arxiv_id in arxiv_ids:
        asked = {}
        for url, texts in dict(pages).items():
            page = re.search(rf'/(abs|bibtex)/{re.escape(arxiv_id)}(v\d+)?$', url, re.I)
            if page:
                asked.setdefault(page[2] or page[1], []).extend(texts)
        answers = {page: next((text for text in texts if text is not None), None) for page, texts in asked.items()}
        missing = {page for page, text in answers.items() if text is None}
        overview = answers.get('abs')
        cited_year = re.search(r'\d{4}', str(reference.get('year') or ''))
        # A failed request counts even if the page was answered later: the year
        # finding rests on the first attempt.
        if year_depends_on_arxiv and cited_year and any(None in texts for texts in asked.values()) and (
                int(cited_year[0]) >= _first_possible_year(arxiv_id) if overview is None
                else int(cited_year[0]) in submission_years(overview)):
            cleared_by_version |= {'year', 'publication_year'}
        # The versions are looked up after the BibTeX record. If that is all
        # that is missing, another checker has compared the versions.
        if not missing or (missing == {'bibtex'} and overview is not None):
            continue
        cleared_by_version |= {'title', 'author', 'authors', 'url'}

    result = []
    for finding in findings or []:
        key = 'error_details' if finding.get('error_type') else 'warning_details'
        kind, details = finding.get('error_type') or finding.get('warning_type'), str(finding.get(key) or '')
        # Of the URL findings only this one rests on the title of the latest version.
        if kind in cleared_by_version and (kind != 'url' or (
                'does not reference this paper' in details and any(arxiv_id in details for arxiv_id in arxiv_ids))):
            heading, newline, values = details.partition('\n')
            colon = ':' if heading.endswith(':') else ''
            note = f' Note: {UNCHECKED_NOTE}.' if heading.endswith('.') else f' ({UNCHECKED_NOTE}){colon}'
            finding = {**finding, key: heading.removesuffix(':') + note + newline + values}
        result.append(finding)
    return result


def has_unchecked_versions(findings):
    """Whether a result must be checked again instead of being reused."""
    return any(UNCHECKED_NOTE in str(finding.get('error_details') or finding.get('warning_details') or '')
               for finding in findings or [] if isinstance(finding, dict))
