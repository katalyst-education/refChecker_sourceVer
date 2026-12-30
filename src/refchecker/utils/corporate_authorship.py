"""Institutional report citations grounded in the report's own citation credit."""

from copy import deepcopy
import re
import threading
import time
from urllib.parse import urlparse

_RECOMMENDED = re.compile(
    r'(?:this\s+(?:publication|report|document)\s+should\s+be\s+cited\s+as'
    r'|recommended\s+citation|suggested\s+citation|please\s+cite\s+(?:this\s+(?:report|publication)\s+)?as)\s*:', re.I)
_YEAR = re.compile(r'\(?\b((?:1|2)\d{3})\b\)?\s*[,.:]')
_REPORT = re.compile(r'\b(?:tech(?:nical)?\.?\s+rep(?:ort)?\.?|research\s+report|working\s+paper)\b', re.I)
_CACHE = {}
_LOCK = threading.Lock()


def is_corporate_author(value):
    """Preserve explicit organization records and recognizable corporate names."""
    from refchecker.utils.contributors import contributor_name
    from refchecker.utils.unquoted_books import is_corporate_byline
    if isinstance(value, dict):
        kind = str(value.get('kind') or value.get('nameType') or value.get('type') or '').casefold()
        if kind in {'organization', 'organisation', 'organizational', 'corporate', 'corporatebody'} or value.get('literal'):
            return True
        if kind in {'person', 'personal'} or any(value.get(field) for field in ('given', 'family', 'givenName', 'familyName')):
            return False
    return is_corporate_byline(contributor_name(value))


def institutional_report(reference, record, cited_names, actual_names):
    """Identify a report whose institutional and individual credit need reconciliation."""
    if not cited_names or not actual_names or not all(is_corporate_author(name) for name in cited_names):
        return False
    types = {str(data.get(field) or '').casefold() for data in (reference, record)
             for field in ('type', 'publication_type', 'bibtex_type')}
    raw = reference.get('raw_text') or (reference.get('extraction_provenance') or {}).get('source_text') or ''
    return bool(types & {'report', 'techreport', 'technical-report', 'technical report', 'working-paper'} or _REPORT.search(raw))


def _key(text):
    import unicodedata
    return ''.join(char for char in unicodedata.normalize('NFKC', str(text or '')).casefold() if char.isalnum())


def _byline_key(names):
    return _key(re.sub(r'\b(and|und|et)\b|&', '', ' '.join(names), flags=re.I))


def recommended_citation_evidence(reference, record, text, source_url):
    """Read an explicit self-citation with matching title, year and corporate credit."""
    from refchecker.utils.contributors import author_names
    title = record.get('title') or reference.get('title') or ''
    year = record.get('publication_year') or record.get('year') or reference.get('year')
    cited = author_names(reference)
    if len(_key(title)) < 15 or not cited or not all(is_corporate_author(name) for name in cited):
        return None
    if urlparse(str(source_url)).scheme not in {'http', 'https'}:
        return None
    for marker in _RECOMMENDED.finditer(text or ''):
        excerpt = text[marker.end():marker.end() + 850]
        date = _YEAR.search(excerpt[:350])
        if not date or year and str(year) != date[1]:
            continue
        byline = ' '.join(excerpt[:date.start()].split()).strip(' ,;.')
        if _byline_key([byline]) != _byline_key(cited):
            continue
        if _key(title) not in _key(excerpt[date.end():date.end() + 400]):
            continue
        return {'source_url': source_url, 'source_excerpt': text[marker.start():marker.end() + 850],
                'title': title, 'year': int(date[1]), 'byline': byline,
                'kind': 'recommended_citation'}
    return None


def supported_institutional_citation(reference, record):
    evidence = record.get('_institutional_author_evidence')
    if not isinstance(evidence, dict):
        return None
    # Revalidate the retained source excerpt against every current citation.
    return recommended_citation_evidence(reference, record, evidence.get('source_excerpt') or '',
                                         evidence.get('source_url') or '')


def _frontmatter(url):
    from refchecker.utils import pdfium

    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(url)
        if cached and now - cached[0] < (43200 if cached[1] else 60):
            return cached[1]
    text = None
    try:
        from refchecker.utils.url_utils import download_pdf_bytes
        data = download_pdf_bytes(url, timeout=8, max_retry_seconds=0)
        text = pdfium.extract_text(data, stop=4)[:32000]
    except pdfium.PdfiumUnavailable:
        raise  # The worker may be available on the next try.
    except Exception:
        pass
    with _LOCK:
        if len(_CACHE) >= 128:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[url] = (now, text)
    return text


def resolve_institutional_authorship(reference, record):
    """Inspect a matched report's deposited OA PDF for its institutional self-citation."""
    from refchecker.utils import pdfium

    if not isinstance(record, dict):
        return record
    diff = record.get('_author_list_diff') or {}
    if diff.get('reason') != 'institutional_authorship_unverified':
        return record
    identity = record.get('_candidate_identity_assessment') or {}
    if identity.get('status') not in {'same_work', 'same_work_different_version'}:
        return record
    urls = []
    for data in (record, record.get('enrichment') or {}):
        if not isinstance(data, dict):
            continue
        oa = data.get('openAccessPdf') or {}
        urls.extend([data.get('oa_pdf_url'), oa.get('url') if isinstance(oa, dict) else None])
        for field in ('best_oa_location', 'primary_location'):
            location = data.get(field) or {}
            if isinstance(location, dict):
                urls.append(location.get('pdf_url'))
    unavailable = False
    for url in dict.fromkeys(value for value in urls if isinstance(value, str) and value):
        try:
            text = _frontmatter(url)
        except pdfium.PdfiumUnavailable as error:
            unavailable = True
            text = error.text[:32000]
        evidence = recommended_citation_evidence(reference, record, text, url) if text else None
        if evidence:
            return {**record, '_institutional_author_evidence': deepcopy(evidence)}
    return {**record, '_institutional_pdf_unavailable': True} if unavailable else record
