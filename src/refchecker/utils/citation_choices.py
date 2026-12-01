"""User citation choices shared by history transports and cache comparisons.

Choices resolve the history comparison only. Independent verification findings
retain their meaning. CLI and bulk checks have no account-scoped Seen Refs
history; their verification pipeline remains shared with the WebUI.
"""
import hashlib
import html
import json

FIELDS = ('title', 'authors', 'year', 'venue', 'doi', 'arxiv_id')


def citation_snapshot(ref):
    def clean(value):
        if isinstance(value, (list, tuple)):
            return [clean(item) for item in value]
        return html.unescape(str(value)).strip() if value is not None else ''
    return {key: clean(ref.get(key)) for key in FIELDS}


def citation_signature(ref):
    snapshot = citation_snapshot(ref)
    text = json.dumps(snapshot, sort_keys=True, ensure_ascii=False).casefold()
    return hashlib.sha256(text.encode()).hexdigest()


def choice_key(current, previous):
    pair = sorted([citation_signature(current), citation_signature(previous)])
    return 'citation_choice:' + hashlib.sha256(':'.join(pair).encode()).hexdigest()


def resolve_citation_warning(reference, warning, decision):
    if decision not in ('current', 'previous', 'both'):
        raise ValueError('Choose current, previous, or both')
    current = warning['current_citation']
    previous = warning['previous_citation']
    accepted = [current, previous] if decision == 'both' else [current if decision == 'current' else previous]
    updated = dict(reference)
    updated['warnings'] = [w for w in reference.get('warnings', [])
                           if not ((w.get('warning_type') or w.get('error_type')) == 'cache_inconsistency'
                                   and w.get('cached_identity') == warning.get('cached_identity'))]
    updated['citation_choices'] = [*reference.get('citation_choices', []), {
        **warning, 'decision': decision, 'accepted_citations': accepted,
    }]
    # Keep the source citation intact for document corrections and traceability.
    updated['preferred_citation'] = accepted[0] if decision != 'both' else None
    if updated.get('errors'):
        updated['status'] = 'error'
    elif updated['warnings']:
        updated['status'] = 'warning'
    elif reference.get('status') == 'warning':
        updated['status'] = 'suggestion' if updated.get('suggestions') else 'verified'
    return updated, {'accepted': [citation_signature(c) for c in accepted], 'citations': accepted}
