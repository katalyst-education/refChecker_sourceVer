"""Source-backed contributor roles shared by verification and presentation.

MARC relator terms/codes follow https://www.loc.gov/marc/relators/relaterm.html.
Provider author fields retain their usual meaning when role metadata is absent.
Catalogue added entries require an explicit role before establishing authorship.
"""

from copy import deepcopy
import re
import unicodedata


_GROUPS = ('authors', 'editors', 'supervisors', 'other_contributors',
           'unknown_contributors', 'corporate_contributors')
CONTRIBUTOR_FIELDS = ('authors', 'author', 'creators', 'authorships', 'contributors', 'editors', 'editor',
                      'supervisors', 'other_contributors', 'unknown_contributors', 'corporate_contributors')
_AUTHOR_SOURCES = frozenset({'authors', 'author', 'creators', 'authorships'})
_ROLE_FIELDS = ('role', 'roles', 'contributorType', 'contributor_type', 'relator', 'relators')
_ROLE_ALIASES = {
    'author': ('aut', 'author', 'authors', 'creator', 'verfasser', 'verfasserin',
               'verfasser/in', 'verfasser/in/en', 'autor', 'autorin'),
    'editor': ('edt', 'editor', 'editors', 'herausgeber', 'herausgeberin', 'hrsg', 'hg'),
    'supervisor': ('ths', 'dgs', 'supervisor', 'thesis advisor', 'thesis adviser',
                   'degree supervisor', 'advisor', 'adviser', 'betreuer', 'betreuerin',
                   'gutachter', 'gutachterin', 'prufer', 'pruferin'),
    'other': ('ctb', 'contributor', 'mitwirkender', 'mitwirkende', 'fnd', 'funder',
              'funding body', 'sponsor', 'spn', 'isb', 'issuing body', 'pbl', 'publisher',
              'publishing director', 'degreegrantor', 'degree grantor', 'dgg',
              'trl', 'translator', 'ubersetzer', 'ill', 'illustrator', 'researcher',
              'projectleader', 'project leader', 'projectmanager', 'project manager',
              'contactperson', 'contact person', 'datacurator', 'data curator',
              'rightsholder', 'rights holder', 'hostinginstitution', 'hosting institution',
              'distributor', 'dst', 'manufacturer', 'mfr', 'other'),
}


def _text(value):
    return ' '.join(unicodedata.normalize('NFC', str(value or '')).split()).strip()


def _role_key(value):
    value = unicodedata.normalize('NFKC', _text(value)).casefold().rstrip(' .,:;')
    if '://' in value:
        value = re.split(r'[/#]', value.rstrip('/'))[-1]
    return ''.join(char for char in unicodedata.normalize('NFKD', value)
                   if not unicodedata.combining(char))


_ROLES = {_role_key(alias): role for role, aliases in _ROLE_ALIASES.items() for alias in aliases}


def _items(value):
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value] if isinstance(value, (str, dict)) and value else []


def contributor_name(value):
    """Read one name while preserving surname commas and scientific typography."""
    if isinstance(value, dict):
        nested = value.get('author') if isinstance(value.get('author'), dict) else {}
        value = (value.get('name') or value.get('display_name') or value.get('literal')
                 or nested.get('name') or nested.get('display_name') or ' '.join(filter(None, (
                     value.get('given') or value.get('givenName'),
                     value.get('family') or value.get('familyName'),
                 ))))
    return _text(value) if isinstance(value, str) else ''


def _role_values(value):
    if isinstance(value, dict):
        value = value.get('code') or value.get('id') or value.get('name') or value.get('value') or value.get('role') or ''
    if isinstance(value, (list, tuple)):
        return [role for item in value for role in _role_values(item)]
    return [part.strip() for part in re.split(r'\s*[;,|]\s*', str(value or '')) if part.strip()]


def _kind(person):
    value = _role_key(person.get('kind') or person.get('nameType') or person.get('type') or '')
    if value in {'organization', 'organisation', 'organizational', 'corporate', 'corporatebody'}:
        return 'organization'
    if str(person.get('marc_tag') or '') in {'110', '710', '111', '711'}:
        return 'organization'
    return 'person'


def _identity(person):
    name, kind = person['name'].casefold(), _kind(person)
    if kind == 'person':
        if name.count(',') == 1:
            family, given = name.split(',', 1)
            name = f'{given.strip()} {family.strip()}'
        name = re.sub(r'[.\s]+', ' ', name).strip()
    return name, kind


def _person_identifier(person):
    """Read an explicit contributor identifier independently of display names."""
    nested = person.get('author') if isinstance(person.get('author'), dict) else {}
    orcid = person.get('ORCID') or person.get('orcid') or nested.get('ORCID') or nested.get('orcid')
    if not orcid:
        for identifier in _items(person.get('nameIdentifiers')):
            if isinstance(identifier, dict) and _role_key(identifier.get('nameIdentifierScheme')) == 'orcid':
                orcid = identifier.get('nameIdentifier')
                break
    if orcid:
        value = re.sub(r'^(?:https?://(?:www\.)?orcid\.org/|orcid\s*:\s*)', '', _text(orcid), flags=re.I)
        return 'orcid', re.sub(r'[\s-]', '', value).casefold().rstrip('/')
    for field in ('authorId', 'author_id'):
        if person.get(field) or nested.get(field):
            return 'author_id', _text(person.get(field) or nested[field])
    openalex_id = nested.get('id')
    if isinstance(openalex_id, str) and re.fullmatch(r'https?://openalex\.org/A\d+/?', openalex_id, re.I):
        return 'openalex_author_id', openalex_id.rstrip('/').rsplit('/', 1)[-1].upper()
    return None


def _entry_identities(entries):
    """Align aliases by occurrence while retaining identified namesakes."""
    by_source = {}
    for person, source, _ in entries:
        if source in _AUTHOR_SOURCES:
            by_source.setdefault(_identity(person), {}).setdefault(source, []).append(_person_identifier(person))
    canonical = {
        name: max(sources.values(), key=lambda values: (sum(value is not None for value in values), len(values)))
        for name, sources in by_source.items()
    }
    counts, result = {}, {}
    for person, source, _ in entries:
        name = _identity(person)
        position = counts.get((source, name), 0)
        counts[source, name] = position + 1
        identifier = _person_identifier(person)
        choices = canonical.get(name, [])
        if identifier is None and source in _AUTHOR_SOURCES and position < len(choices):
            identifier = choices[position]
        elif identifier is None and source not in _AUTHOR_SOURCES and len(choices) == 1:
            identifier = next((value for value in choices if value), None)
        # Explicit identifiers reconcile display variants and role evidence.
        # Surplus unlabelled source occurrences retain their own identity.
        result[id(person)] = ('identified', name[1], identifier) if identifier else (*name, ('occurrence', position))
    return result


def normalize_contributors(record):
    """Group contributors by explicit roles and retain source role evidence.

    Unknown MARC added-entry roles remain uncertain. A primary MARC creator
    or a role-free provider author field supplies backwards-compatible authors.
    The returned mapping and contributor records are independent of the input.
    """
    record = record if isinstance(record, dict) else {}
    entries = []
    source_fields = (
        ('authors', 'author'), ('author', 'author'), ('creators', 'author'), ('authorships', 'author'),
        ('contributors', None), ('editors', 'editor'), ('editor', 'editor'),
        ('supervisors', 'supervisor'), ('other_contributors', 'other'),
        ('unknown_contributors', None), ('corporate_contributors', None),
    )
    if isinstance(record.get('contributors'), list) and (
        isinstance(record.get('_contributor_assessment'), dict)
        or isinstance(record.get('assessment'), dict) and 'role_evidence' in record['assessment']
    ):
        # Rebuild derived groups from retained provider evidence on every pass.
        source_fields = (('contributors', None),)
    for field, default in source_fields:
        for item in _items(record.get(field)):
            name = contributor_name(item)
            if not name:
                continue
            person = deepcopy(item) if isinstance(item, dict) else {'name': name}
            person['name'] = name
            if field == 'corporate_contributors' and not any(person.get(key) for key in (
                'kind', 'nameType', 'type', 'marc_tag', 'given', 'givenName', 'family', 'familyName',
            )):
                person['kind'] = 'organization'
            # Preserve the source slot when a normalized record is assessed again.
            source = person.get('_contributor_source') or field
            entries.append((person, source, default))

    typed_kinds = {}
    for person, _, _ in entries:
        if any(person.get(key) for key in (
            'kind', 'nameType', 'type', 'marc_tag', 'given', 'givenName', 'family', 'familyName',
        )):
            typed_kinds.setdefault(person['name'].casefold(), set()).add(_kind(person))
    for person, _, _ in entries:
        if not any(person.get(key) for key in (
            'kind', 'nameType', 'type', 'marc_tag', 'given', 'givenName', 'family', 'familyName',
        )):
            kinds = typed_kinds.get(person['name'].casefold(), set())
            if kinds == {'organization'}:
                person['kind'] = 'organization'

    groups = {group: [] for group in _GROUPS}
    groups['contributors'] = []
    seen = {group: set() for group in groups}
    entries_by_key = {group: {} for group in groups}
    identities = _entry_identities(entries)
    group_identities = {}
    explicit_by_identity = {}
    explicit_exclusions = set()
    role_evidence = any(record.get(field) for field in (
        'editors', 'editor', 'supervisors', 'other_contributors',
        'unknown_contributors', 'corporate_contributors',
    ))

    def add(group, person):
        identity = identities[id(person)]
        key = identity
        if group == 'contributors':
            key = (person['name'].casefold(), _kind(person), identity[2])
            roles = tuple(sorted(_role_key(value) for field in _ROLE_FIELDS
                                 for value in _role_values(person.get(field))))
            tag = str(person.get('marc_tag') or '')
            key += (roles, tag, person.get('_contributor_source') if not roles and not tag else None)
        if key not in seen[group]:
            seen[group].add(key)
            entry = deepcopy(person)
            if group != 'contributors':
                entry.pop('_contributor_source', None)
            groups[group].append(entry)
            entries_by_key[group][key] = entry
            group_identities[id(entry)] = identity
        elif group != 'contributors':
            existing = entries_by_key[group][key]
            for field, value in person.items():
                if field != '_contributor_source' and field not in existing:
                    existing[field] = deepcopy(value)

    for person, source, default in entries:
        identity = identities[id(person)]
        person['_contributor_source'] = source
        raw_roles = [value for field in _ROLE_FIELDS for value in _role_values(person.get(field))]
        explicit_roles = {_ROLES.get(_role_key(value), 'unknown') for value in raw_roles}
        if any(_role_key(value) in {'ctb', 'contributor', 'mitwirkender', 'mitwirkende', 'other'}
               for value in raw_roles):
            explicit_roles.add('unknown')
        if explicit_roles:
            explicit_by_identity.setdefault(identity, set()).update(explicit_roles)
        marc_tag = str(person.get('marc_tag') or '')
        role_evidence = bool(role_evidence or raw_roles or marc_tag or source not in _AUTHOR_SOURCES)
        if explicit_roles:
            roles = explicit_roles
        elif marc_tag in {'700', '710', '711'}:
            roles = {'unknown'}
            explicit_by_identity.setdefault(identity, set()).add('unknown')
        elif marc_tag in {'100', '110', '111'}:
            roles = {'author'}
        else:
            source_default = {'authors': 'author', 'author': 'author', 'creators': 'author', 'authorships': 'author',
                              'editors': 'editor', 'editor': 'editor', 'supervisors': 'supervisor',
                              'other_contributors': 'other'}.get(source)
            roles = {source_default or default or 'unknown'}
        if source in {'editors', 'editor', 'supervisors', 'other_contributors'} and not raw_roles:
            explicit_by_identity.setdefault(identity, set()).update(roles)
        if 'author' not in roles and (
            marc_tag or raw_roles and source not in {'editors', 'editor'}
            or source in {'supervisors', 'other_contributors'}
        ):
            explicit_exclusions.add(identity)
        add('contributors', person)
        for role, group in (('author', 'authors'), ('editor', 'editors'),
                            ('supervisor', 'supervisors'), ('other', 'other_contributors'),
                            ('unknown', 'unknown_contributors')):
            if role in roles:
                add(group, person)
        if _kind(person) == 'organization':
            add('corporate_contributors', person)

    groups['authors'] = [person for person in groups['authors'] if (
        group_identities[id(person)] not in explicit_exclusions
        or 'author' in explicit_by_identity.get(group_identities[id(person)], set()))]
    known = {group_identities[id(person)] for group in (
        'authors', 'editors', 'supervisors', 'other_contributors') for person in groups[group]}
    # A duplicate unlabelled entry adds no uncertainty about an already typed name.
    groups['unknown_contributors'] = [person for person in groups['unknown_contributors']
                                      if group_identities[id(person)] not in known
                                      or any(_ROLES.get(_role_key(value)) is None
                                             or _role_key(value) in {'ctb', 'contributor', 'mitwirkender', 'mitwirkende', 'other'}
                                             for field in _ROLE_FIELDS
                                             for value in _role_values(person.get(field)))]
    unknown_names = [person['name'] for person in groups['unknown_contributors']]
    status = 'uncertain' if unknown_names else ('resolved' if groups['authors'] else 'unavailable')
    groups['assessment'] = {'status': status, 'unknown_role_names': unknown_names,
                            'role_evidence': bool(role_evidence)}
    return groups


def normalize_contributor_record(record):
    """Retain original evidence and expose the supported author list on a record."""
    if not isinstance(record, dict):
        return record
    normalized = normalize_contributors(record)
    if not normalized['assessment']['role_evidence'] and not record.get('authorships'):
        return deepcopy(record)
    result = deepcopy(record)
    for field in (*_GROUPS, 'contributors'):
        result[field] = normalized[field]
    result['_contributor_assessment'] = normalized['assessment']
    return result


def author_names(record):
    """Return supported names for candidate selection and metadata comparison."""
    return [person['name'] for person in normalize_contributors(record)['authors']]


def contributor_snapshot(record):
    """Return stable role evidence for citation and verification cache identity."""
    normalized = normalize_contributors(record)
    if not normalized['assessment']['role_evidence'] and not any(
        _person_identifier(person) for person in normalized['authors']
    ):
        return ()
    return tuple((group, tuple((person['name'], _kind(person), tuple(sorted(
        _role_key(value) for field in _ROLE_FIELDS for value in _role_values(person.get(field)))),
        str(person.get('marc_tag') or ''), _person_identifier(person))
        for person in normalized[group])) for group in _GROUPS)


def assess_contributors(reference, record, findings):
    """Reconcile author findings against current role evidence in the shared core."""
    normalized = normalize_contributor_record(record)
    if not isinstance(normalized, dict):
        return normalized, list(findings or [])
    from refchecker.utils.author_lists import author_list_findings, diff_author_lists
    difference = diff_author_lists(reference, normalized)
    if any('author' in str(issue.get('warning_type') or '').lower()
           and 'update' in str(issue.get('warning_type') or '').lower() for issue in findings or []):
        difference.update(status='uncertain', reason='author_list_version_difference')
        return dict(normalized, _author_list_diff=difference), list(findings or [])
    if difference['reason'] == 'institutional_authorship_unverified' and normalized.get('_institutional_pdf_unavailable'):
        difference['pdf_evidence_pending'] = True
    normalized = dict(normalized, _author_list_diff=difference)
    assessment = normalized.get('_contributor_assessment') or normalize_contributors(normalized)['assessment']
    retained = [finding for finding in findings or [] if not (
        str(finding.get('error_type') or finding.get('warning_type') or '').lower() in {'author', 'authors'}
        and not (finding.get('is_info') or finding.get('is_suggestion')
                 or finding.get('requires_user_confirmation')))]
    cited = normalize_contributors(reference)
    cited_names = [person['name'] for person in cited['authors']]
    if not cited_names and not cited['assessment']['role_evidence']:
        return normalized, retained
    if not assessment['role_evidence'] and not difference['actual_authors']:
        return normalized, list(findings or [])
    if assessment['status'] != 'resolved' or (
        cited['assessment']['role_evidence'] and cited['assessment']['status'] != 'resolved'
    ):
        unknown = assessment['unknown_role_names'] or cited['assessment']['unknown_role_names']
        detail = ('Contributor roles require confirmation: ' + '; '.join(unknown) + '.'
                  if unknown else 'Author attribution requires confirmation from the source contributor roles.')
        retained.append({'warning_type': 'author', 'warning_details': detail,
                         'metadata_classification': 'contributor_role_unverified',
                         'author_list_diff': difference,
                         'cited_value': cited_names, 'correction_supported': False})
        return normalized, retained
    new_findings = author_list_findings(difference)
    if new_findings:
        from refchecker.utils.text_utils import _compare_authors_legacy
        from refchecker.utils.error_utils import is_potential_author_misspelling_details
        _, legacy_detail = _compare_authors_legacy(cited_names, difference['actual_authors'])
        if len(difference['extra']) == len(difference['missing']) == 1 and is_potential_author_misspelling_details(legacy_detail):
            finding = new_findings[0]
            finding['warning_type'] = finding.pop('error_type', 'author')
            finding['warning_details'] = finding.pop('error_details', legacy_detail)
    retained.extend(new_findings)
    return normalized, retained
