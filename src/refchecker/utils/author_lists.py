"""Compare every named author with distinct, source-supported identities."""

from collections import deque
import re

from refchecker.utils.contributors import contributor_name, normalize_contributors


_TRUNCATION = re.compile(
    r'(?:\bet\s*\.?\s*al\.?|\band\s+others?|\betc\.?|\.{3}|\u2026)\s*$', re.IGNORECASE)
_LEADING_ELLIPSIS = re.compile(r'^\s*(?:\u2026|\.{3})\s*')


def _record(value):
    return value if isinstance(value, dict) else {'authors': value or []}


def _name_key(name):
    from refchecker.utils.text_utils import format_author_for_display, normalize_diacritics
    name = normalize_diacritics(format_author_for_display(name)).casefold()
    return re.sub(r'[.\s]+', ' ', name).strip()


def _names(record, *, preserve_occurrences):
    normalized = normalize_contributors(record)
    names = [person['name'] for person in normalized['authors']]
    if preserve_occurrences:
        raw = record.get('authors') or record.get('author') or record.get('creators') or []
        raw = [raw] if isinstance(raw, (str, dict)) else raw
        allowed = {_name_key(name) for name in names}
        occurrences = [contributor_name(person) for person in raw
                       if _name_key(contributor_name(person)) in allowed
                       and normalize_contributors({'authors': [person]})['authors']]
        if occurrences:
            names = occurrences
    from refchecker.utils.text_utils import strip_latex_commands
    cleaned, truncated = [], False
    for name in names:
        name = strip_latex_commands(re.sub(r'^\s*\[\d+\]\s*', '', name)).strip()
        if _LEADING_ELLIPSIS.search(name):
            truncated = True
            name = _LEADING_ELLIPSIS.sub('', name).strip()
        marker = _TRUNCATION.search(name)
        if marker:
            truncated = True
            name = name[:marker.start()].strip()
        if name:
            cleaned.append(name)
    return cleaned, truncated, normalized['assessment']


def match_author_occurrences(cited, actual):
    """Find a maximum one-to-one assignment, preferring exact name variants."""
    from refchecker.utils.text_utils import enhanced_name_match
    actual_keys = [_name_key(name) for name in actual]
    if len(cited) == len(actual) and [_name_key(name) for name in cited] == actual_keys:
        return list(enumerate(range(len(actual))))
    edges = []
    for position, name in enumerate(cited):
        key = _name_key(name)
        def compatible(index, other):
            from refchecker.utils.text_utils import format_author_for_display
            left, right = key.split(), actual_keys[index].split()
            if len(left) >= 2 and len(right) >= 2 and left[-1] == right[-1]:
                first, second = left[0], right[0]
                raw_first = format_author_for_display(name).split()[0].replace('.', '')
                raw_second = format_author_for_display(other).split()[0].replace('.', '')
                initials = any(token.isupper() and len(token) <= 3 for token in (raw_first, raw_second))
                if (len(first) > 1 and len(second) > 1 and first != second
                        and not initials and sorted(left) != sorted(right)
                        and not first.startswith(second) and not second.startswith(first)):
                    # Fully written, conflicting given names require identity evidence.
                    return False
            return enhanced_name_match(name, other)
        options = [index for index, other in enumerate(actual) if compatible(index, other)]
        options.sort(key=lambda index: (actual_keys[index] != key, index != position, index))
        edges.append(options)
    by_actual, by_cited = {}, {}
    # Resolve specific names first; alternating paths handle ambiguous initials.
    for start in sorted(range(len(cited)), key=lambda index: (len(edges[index]), index)):
        queue, previous, visited = deque([start]), {}, {start}
        available = None
        while queue and available is None:
            current = queue.popleft()
            for index in edges[current]:
                if index in previous:
                    continue
                previous[index] = current
                if index not in by_actual:
                    available = index
                    break
                other = by_actual[index]
                if other not in visited:
                    visited.add(other)
                    queue.append(other)
        while available is not None:
            current = previous[available]
            old = by_cited.get(current)
            by_actual[available], by_cited[current] = current, available
            available = old
    return sorted(by_cited.items())


def diff_author_lists(cited, actual):
    """Describe all supported list differences with explicit metadata uncertainty.

    Positions are one-based. Accepted permutations retain their order changes.
    A shorter registry list requires complete-list evidence before establishing
    that an otherwise matching citation added authors.
    """
    from refchecker.utils.text_utils import (
        _is_collective_author_shorthand, _is_garbage_author_name, _is_group_author,
        _split_concatenated_team_first_author, enhanced_name_match,
    )
    cited_record, actual_record = _record(cited), _record(actual)
    cited_names, cited_truncated, cited_roles = _names(cited_record, preserve_occurrences=True)
    actual_names, actual_truncated, actual_roles = _names(actual_record, preserve_occurrences=False)
    clean_actual = [name for name in actual_names if not _is_garbage_author_name(name)]
    if clean_actual:
        actual_names = clean_actual
    actual_names = _split_concatenated_team_first_author(cited_names, actual_names)
    completeness = [actual_record.get('author_list_complete'), actual_record.get('authors_complete')]
    actual_complete = True if any(value is True for value in completeness) else (
        False if any(value is False for value in completeness) else None)
    explicitly_partial = actual_complete is False
    actual_truncated = bool(actual_truncated or explicitly_partial)
    matches = match_author_occurrences(cited_names, actual_names)
    used_cited, used_actual = {left for left, _ in matches}, {right for _, right in matches}
    matched = [{'cited': cited_names[left], 'cited_position': left + 1,
                'actual': actual_names[right], 'actual_position': right + 1} for left, right in matches]
    missing = [{'name': name, 'position': index + 1} for index, name in enumerate(actual_names)
               if index not in used_actual and not cited_truncated]
    extra = [{'name': name, 'position': index + 1} for index, name in enumerate(cited_names)
             if index not in used_cited]
    substitutions = []
    if len(cited_names) == len(actual_names) and all(left == right for left, right in matches):
        for index in range(len(cited_names)):
            if index not in used_cited and index not in used_actual:
                substitutions.append({'cited': cited_names[index], 'cited_position': index + 1,
                                      'actual': actual_names[index], 'actual_position': index + 1})
    result = {'status': 'confirmed', 'cited_authors': cited_names, 'actual_authors': actual_names,
              'matched': matched, 'missing': missing, 'extra': extra, 'substitutions': substitutions,
              'order_changes': [item for item in matched if item['cited_position'] != item['actual_position']],
              'cited_truncated': cited_truncated, 'actual_truncated': actual_truncated,
              'actual_complete': actual_complete,
              'unconfirmed_cited': [],
              'reason': 'authors_agree'}
    roles_uncertain = any(role['role_evidence'] and role['status'] != 'resolved'
                          for role in (cited_roles, actual_roles))
    if roles_uncertain:
        result.update(status='uncertain', reason='contributor_roles_unverified')
    elif actual_record.get('web_metadata'):
        result.update(status='uncertain', reason='copied_web_metadata')
    elif not cited_names:
        result.update(status='uncertain' if cited_truncated else 'not_cited',
                      reason='citation_truncated' if cited_truncated else 'authors_not_cited')
    elif not actual_names:
        result.update(status='uncertain', reason='actual_authors_unavailable')
    elif actual_record.get('github_metadata') and (missing or extra):
        # The account that hosts a repository does not name the people or the organization behind it.
        result.update(status='uncertain', reason='repository_account', missing=[], extra=[], substitutions=[])
    else:
        from refchecker.utils.corporate_authorship import institutional_report, supported_institutional_citation
        if (missing or extra) and institutional_report(cited_record, actual_record, cited_names, actual_names):
            evidence = supported_institutional_citation(cited_record, actual_record)
            result.update(status='confirmed' if evidence else 'uncertain',
                          reason='institutional_authorship' if evidence else 'institutional_authorship_unverified',
                          missing=[], extra=[], substitutions=[], unconfirmed_cited=[])
            if evidence:
                result['institutional_author_evidence'] = evidence
            return result
        group_names = [name for name in cited_names if _is_group_author(name)]
        named = [name for name in cited_names if not _is_group_author(name)]
        collective = (len(cited_names) == 1 and _is_collective_author_shorthand(cited_names[0])
                      and enhanced_name_match(cited_names[0], actual_names[0]))
        named_supported = not named or len(match_author_occurrences(named, actual_names)) == len(named)
        group_supported = group_names and named_supported and len(matches) == len(cited_names)
        unsupported_groups = [item for item in extra if _is_group_author(item['name'])]
        if collective or group_supported:
            result.update(missing=[], extra=[], substitutions=[], reason='collective_authorship')
        elif unsupported_groups and named_supported and actual_complete is not True:
            result.update(status='uncertain', reason='collective_authorship_unverified',
                          missing=[], extra=[], substitutions=[], unconfirmed_cited=unsupported_groups)
        elif actual_truncated and extra:
            result.update(status='different' if missing else 'uncertain', reason='actual_list_may_be_incomplete',
                          unconfirmed_cited=extra, extra=[], substitutions=[])
        elif actual_truncated and not missing:
            result.update(status='uncertain', reason='actual_list_may_be_incomplete')
        elif extra and not missing and len(cited_names) > len(actual_names) and actual_complete is not True:
            result.update(status='uncertain', reason='actual_list_may_be_incomplete',
                          unconfirmed_cited=extra, extra=[], substitutions=[])
        elif missing or extra:
            result.update(status='different', reason='author_identities_differ' if extra else 'authors_missing')
        elif result['order_changes']:
            result['reason'] = 'author_order_differs'
    return result


def author_list_findings(diff):
    """Render a complete reviewable finding without guessing a replacement list."""
    if diff['status'] not in {'different', 'uncertain'}:
        return []
    if diff['reason'] in {'actual_authors_unavailable', 'contributor_roles_unverified', 'citation_truncated',
                          'copied_web_metadata', 'repository_account'}:
        return []
    if diff['reason'] == 'institutional_authorship_unverified':
        return [{'warning_type': 'author',
                 'warning_details': 'Institutional authorship requires confirmation: the citation names an organization and the database lists individual contributors. The report\'s recommended citation can confirm the institutional credit.',
                 'metadata_classification': 'author_list_unverified', 'author_list_diff': diff,
                 'cited_value': diff['cited_authors'], 'actual_value': diff['actual_authors'],
                 'correction_supported': False}]
    parts = []
    if diff['missing']:
        parts.append('Missing from citation: ' + '; '.join(item['name'] for item in diff['missing']))
    if diff['extra']:
        label = 'Cited names requiring confirmation' if diff['status'] == 'uncertain' else 'Unmatched cited names'
        parts.append(label + ': ' + '; '.join(item['name'] for item in diff['extra']))
    if diff.get('unconfirmed_cited'):
        parts.append('Cited names requiring confirmation: ' + '; '.join(item['name'] for item in diff['unconfirmed_cited']))
    summary = '. '.join(parts) or 'Available author metadata is abbreviated'
    if diff['status'] == 'uncertain':
        heading = 'Author-list completeness requires confirmation'
        classification, severity = 'author_list_unverified', 'warning'
    else:
        heading = 'Author list differences'
        classification = 'author_list_mismatch'
        severity = 'error' if diff['extra'] else 'warning'
    return [{f'{severity}_type': 'author', f'{severity}_details': f'{heading}. {summary}.',
             'metadata_classification': classification, 'author_list_diff': diff,
             'cited_value': diff['cited_authors'], 'actual_value': diff['actual_authors'],
             'ref_authors_cited': ', '.join(diff['cited_authors']),
             'ref_authors_correct': ', '.join(diff['actual_authors']),
             'correction_supported': False}]
