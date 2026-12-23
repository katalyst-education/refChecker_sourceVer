"""Compare cited metadata with retrieved evidence using shared matching rules."""

from refchecker.checkers.enhanced_hybrid_checker import EnhancedHybridReferenceChecker
from refchecker.utils.publication_fields import compare_publication_fields
from refchecker.utils.venue_abbreviations import matches_cited_venue
from refchecker.utils.venue_utils import crossref_container_titles
from refchecker.utils.contributors import normalize_contributors
from refchecker.utils.author_lists import author_list_findings, diff_author_lists
from refchecker.utils.candidate_identity import assess_identifier_consistency, candidate_identity_findings
from refchecker.utils.text_utils import (
    are_venues_substantially_different, compare_authors,
    titles_align_with_subtitle_tolerance,
)


def _venue(data):
    value = data.get('venue') or data.get('journal') or data.get('booktitle') or data.get('publicationVenue')
    if isinstance(value, dict):
        return value.get('name') or value.get('display_name')
    return value


def compare_reference_evidence(reference, evidence):
    """Return field findings for the original citation, never the LLM's claims.

    Missing fields are unknown, not matches. Web fallback values may have been
    copied from the request, so those cannot establish bibliographic agreement.
    This helper is shared by callers; no UI-specific matching rules live here.
    """
    evidence = evidence or {}
    fields = []
    findings = []
    copied_web_metadata = bool(evidence.get('web_metadata'))

    def compare(field, cited, actual, matches):
        if cited in (None, '', []):
            status = 'not_cited'
        elif copied_web_metadata or actual in (None, '', []):
            status = 'unknown'
        else:
            status = 'confirmed' if matches(cited, actual) else 'different'
        fields.append({'field': field, 'cited': cited, 'actual': actual, 'status': status})
        if status == 'different':
            findings.append({
                'warning_type': field,
                'warning_details': f'Cited {field} differs from the retrieved source.',
                'cited_value': cited, 'actual_value': actual,
            })
        elif status == 'unknown':
            findings.append({'error_type': 'unverified', 'error_details': f'The retrieved source does not independently confirm the cited {field}.'})

    compare('title', reference.get('title'), evidence.get('title') or evidence.get('display_name'), titles_align_with_subtitle_tolerance)
    contributors = normalize_contributors(evidence)
    cited_contributors = normalize_contributors(reference)
    author_roles_uncertain = any(item['assessment']['role_evidence'] and item['assessment']['status'] != 'resolved'
                                 for item in (contributors, cited_contributors))
    author_diff = diff_author_lists(reference, evidence)
    names_no_authors = author_roles_uncertain or author_diff['reason'] == 'repository_account'
    compare('author', EnhancedHybridReferenceChecker._candidate_author_names(reference),
            None if names_no_authors else EnhancedHybridReferenceChecker._candidate_author_names(evidence),
            lambda a, b: author_diff['status'] == 'confirmed')
    author_field = next(field for field in fields if field['field'] == 'author')
    if not copied_web_metadata and author_diff['status'] == 'uncertain' and author_field['status'] == 'different':
        author_field['status'] = 'unknown'
    if not copied_web_metadata and author_field['status'] in {'different', 'unknown'}:
        detailed = author_list_findings(author_diff)
        if detailed:
            findings = [item for item in findings if item.get('warning_type') != 'author'] + detailed
    compare('year', reference.get('year'), evidence.get('publication_year') or evidence.get('year'), lambda a, b: str(a) == str(b))
    deposited_venues = crossref_container_titles(evidence, include_short=True)
    venue = _venue(evidence) or (deposited_venues[0] if deposited_venues else None)
    compare('venue', _venue(reference), venue, lambda a, b: (
        matches_cited_venue(a, deposited_venues) if len(deposited_venues) > 1 else
        not are_venues_substantially_different(
            a, b, citation_style=reference.get('citation_style'), paper_title=reference.get('title'))
    ))
    cited_ids = EnhancedHybridReferenceChecker._candidate_identifier_values(reference)
    actual_ids = EnhancedHybridReferenceChecker._candidate_identifier_values(evidence)
    identifiers = assess_identifier_consistency(cited_ids, actual_ids)
    for kind in sorted(set(cited_ids) | set(identifiers['authoritative_conflicts'])):
        left, right = cited_ids.get(kind, []), actual_ids.get(kind, [])
        compare(kind, left[0] if len(left) == 1 else left,
                right[0] if len(right) == 1 else right,
                lambda _a, _b: bool(set(left) & set(right)) and kind not in identifiers['conflicting'])
        if kind in identifiers['authoritative_conflicts'] and fields[-1]['status'] == 'not_cited':
            fields[-1]['status'] = 'unknown'
    if identifiers['authoritative_conflicts']:
        findings.extend(candidate_identity_findings({
            'status': 'same_work_identifier_conflict', 'identifier_assessment': identifiers,
        }))
    publication = compare_publication_fields(reference, evidence)
    fields.extend(publication['fields'])
    findings.extend(publication['findings'])
    checked = [field for field in fields if field['status'] != 'not_cited']
    confirmed = bool(reference.get('title')) and bool(checked) and all(field['status'] == 'confirmed' for field in checked)
    return {'confirmed': confirmed, 'fields': fields, 'findings': findings, 'author_list_diff': author_diff}
