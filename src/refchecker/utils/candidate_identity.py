"""Structured identity safeguards shared by candidate admission and attribution."""

import re
from urllib.parse import urlparse

from refchecker.utils.venue_utils import resolve_publication_type


def assess_identifier_consistency(cited, actual):
    """Keep every shared identifier visible, including mixed agreement/conflict."""
    def values(value):
        sequence = value if isinstance(value, (list, tuple, set)) else [value]
        return {item for item in sequence if item}

    left = {key: values(value) for key, value in cited.items()}
    right = {key: values(value) for key, value in actual.items()}
    shared = {key for key in set(left) & set(right) if left[key] and right[key]}
    internal = {key for key in set(left) | set(right) if key in {'doi', 'arxiv', 'pmid'}
                and (len(left.get(key, ())) > 1 or len(right.get(key, ())) > 1)}
    matching = sorted(key for key in shared if left[key] & right[key])
    cross_record = {key for key in shared if not left[key] & right[key]}
    conflicting = sorted(cross_record | internal)
    authoritative_conflicts = [key for key in conflicting if key in {'doi', 'arxiv', 'pmid'}]
    status = ('conflict' if authoritative_conflicts else 'different_manifestation' if conflicting
              else 'consistent' if matching else 'unavailable')
    return {
        'status': status,
        'matching': matching,
        'conflicting': conflicting,
        'authoritative_conflicts': authoritative_conflicts,
        'cross_record_conflicts': sorted(cross_record),
        'internal_conflicts': sorted(internal),
        'identifiers': [
            {'kind': key, 'cited': _display_identifier_values(left.get(key, set())),
             'actual': _display_identifier_values(right.get(key, set())),
             'status': 'different' if key in conflicting else 'confirmed'}
            for key in sorted(shared | internal)
        ],
    }


def _display_identifier_values(values):
    ordered = sorted(values)
    return ordered[0] if len(ordered) == 1 else ordered or None


_PUBLISHER_ONLY = re.compile(
    r"""^(?:[A-Z][\w.\- ]{2,25}:\s*)?          # optional place of publication
    (?:
        (?:John\s+)?Wiley(?:[-\s]VCH)?(?:\s*(?:&|and)\s*Sons)?(?:\s+Online\s+Library)?
      | Springer(?:[-\s](?:Verlag|Spektrum|Vieweg|Nature))? | Elsevier | Prentice[-\s]Hall | McGraw[-\s]?Hill
      | Addison[-\s]Wesley | Pearson | Routledge | De\s+Gruyter | IGI\s+Global | Noyes | Interscience
      | Kluwer | Pergamon | North[-\s]Holland | Teubner | Hanser | Vieweg | Dover | Oldenbourg | Birkh(?:ä|ae)user
      | World\s+Scientific | Taylor\s*(?:&|and)\s*Francis | Artech\s+House | Cengage | Butterworth[-\s]Heinemann
      | Morgan\s+Kaufmann | ASM\s+International | Royal\s+Society\s+of\s+Chemistry
      | .{2,60}?\b(?:Press|Verlag|Publishers?|Publishing|Publications|Books)
    )
    (?:,?\s+(?:Inc|Ltd|LLC|GmbH|Co|Company|Group|International)\.?)*\s*$""",
    re.I | re.X,
)
_JOURNAL_LOCATOR_FIELDS = ('pages', 'issue', 'number', 'page')


def looks_like_publisher(value) -> bool:
    """True when a venue string names only a publishing house, not a journal."""
    text = ' '.join(str(value or '').split()).strip(' .,;')
    return bool(text) and bool(_PUBLISHER_ONLY.match(text))


def cited_as_whole_book(reference) -> bool:
    """A citation of a book as a whole, even when no type was stated.

    References read from a PDF carry no type, and their publisher usually lands
    in the journal field ("Principles of Wave Scattering. Prentice Hall, 2001").
    Such an entry names a publishing house where a journal would stand and has
    no pages or issue.
    """
    if not isinstance(reference, dict):
        return False
    kind = resolve_publication_type(reference).publication_type
    if kind == 'whole-book':
        return True
    if kind != 'unknown' or any(reference.get(field) for field in _JOURNAL_LOCATOR_FIELDS):
        return False
    if reference.get('booktitle') or reference.get('container_title'):
        return False
    venues = [reference.get(field) for field in ('journal', 'venue', 'publisher') if reference.get(field)]
    return bool(venues) and all(looks_like_publisher(venue) for venue in venues)


def cites_web_page_of_organization(reference) -> bool:
    """Only organizations and a link are cited: no journal, publisher, identifier, pages or PDF."""
    from refchecker.checkers.webpage_checker import WebPageChecker
    from refchecker.utils.contributors import author_names
    from refchecker.utils.corporate_authorship import is_corporate_author
    from refchecker.utils.text_utils import is_no_date_placeholder

    if resolve_publication_type(reference).publication_type != 'unknown' or any(
            reference.get(field) and not is_no_date_placeholder(reference[field]) for field in (
                'venue', 'journal', 'booktitle', 'container_title', 'publisher', 'volume',
                *_JOURNAL_LOCATOR_FIELDS, 'doi', 'DOI', 'arxiv_id', 'pmid')):
        return False
    names, checker = author_names(reference), WebPageChecker()
    return (bool(names) and all(is_corporate_author(name) for name in names)
            and checker.is_explicit_web_reference(reference)
            and not urlparse(checker.reference_url(reference)).path.lower().endswith('.pdf'))


def _candidate_journal_name(candidate) -> str:
    journal = candidate.get('journal')
    names = [
        journal.get('name') if isinstance(journal, dict) else journal,
        candidate.get('venue'), candidate.get('container-title'), candidate.get('container_title'),
    ]
    source = ((candidate.get('primary_location') or {}).get('source') or {}) if isinstance(
        candidate.get('primary_location'), dict) else {}
    if str(source.get('type') or '').casefold() == 'journal':
        names.append(source.get('display_name'))
    for name in names:
        if isinstance(name, (list, tuple)):
            name = name[0] if name else ''
        text = ' '.join(str(name or '').split())
        if text:
            return text
    return ''


def candidate_is_journal_item(candidate, resolved_type='unknown') -> bool:
    """A record of something published in a journal: an article or a review."""
    if not isinstance(candidate, dict):
        return False
    if resolved_type == 'journal-article':
        return True
    if resolved_type != 'unknown':
        return False
    name = _candidate_journal_name(candidate)
    if not name or looks_like_publisher(name):
        return False
    title = ' '.join(str(candidate.get('title') or '').split()).casefold()
    return name.casefold() != title


def assess_document_type_compatibility(reference, candidate):
    """Compare explicit work types while preserving scholarly version families."""
    cited = resolve_publication_type(reference)
    actual_data = dict(candidate)
    if not actual_data.get('type'):
        actual_data['type'] = (candidate.get('publication_type') or candidate.get('media_type')
                               or candidate.get('bibtex_type'))
    actual = resolve_publication_type({}, actual_data)
    explicit_citation = cited.source in {
        'citation.bibtex_type', 'citation.type', 'citation.publication_type', 'citation.media_type',
    }
    left, right = cited.publication_type, actual.publication_type
    scholarly_versions = {'journal-article', 'conference-paper', 'preprint'}
    if not explicit_citation or 'unknown' in (left, right):
        status = 'unknown'
    elif left == right:
        status = 'compatible'
    elif {left, right} <= scholarly_versions:
        status = 'related_version'
    else:
        status = 'incompatible'
    # A book cited without a stated type is still a book: a journal article or
    # a review carrying the same title is a different work.
    if status == 'unknown' and cited_as_whole_book(reference) and candidate_is_journal_item(candidate, right):
        status, left = 'incompatible', 'whole-book'
        right = right if right != 'unknown' else 'journal-article'
    return {
        'status': status, 'cited': left, 'actual': right,
        'cited_source': cited.source, 'actual_source': actual.source,
    }


def candidate_identity_findings(identity):
    """Create review findings for anchored candidates with contested identity."""
    findings = []
    identifiers = identity.get('identifier_assessment') or {}
    if identifiers.get('authoritative_conflicts') and identity.get('status') != 'wrong_match':
        conflicts = [item for item in identifiers['identifiers'] if item['status'] == 'different'
                     and item['kind'] in identifiers['authoritative_conflicts']]
        details = '; '.join(f"{item['kind'].upper()}: cited {item['cited']}, retrieved {item['actual']}"
                            for item in conflicts)
        findings.append({
            'warning_type': 'identifier_conflict',
            'warning_details': f'Conflicting reference identifiers require review. {details}',
            'metadata_classification': 'identifier_conflict',
            'identifier_assessment': identifiers,
            'correction_supported': False,
            'requires_user_confirmation': True,
        })
    types = identity.get('type_assessment') or {}
    if types.get('status') == 'incompatible' and identity.get('status') != 'wrong_match':
        findings.append({
            'warning_type': 'publication_type',
            'warning_details': f"Publication type requires review: cited {types['cited']}, retrieved {types['actual']}.",
            'metadata_classification': 'publication_type_conflict',
            'type_assessment': types,
            'correction_supported': False,
            'requires_user_confirmation': True,
        })
    return findings
