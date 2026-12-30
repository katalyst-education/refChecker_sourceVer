"""
Style-aware journal venue abbreviation handling.

Different citation styles have different conventions:
  - Vancouver / AMA / NLM / IEEE: prefer NLM-style abbreviated titles
    ("J Am Coll Surg", "ANZ J Surg", "N Engl J Med")
  - APA / MLA / Chicago / Harvard: prefer full journal titles
    ("Journal of the American College of Surgeons")
  - BibTeX: typically full, but acceptable in either form

When a citation cites a journal by its NLM abbreviation but the verifier's
authoritative source returned the full name (OpenAlex/Crossref usually do),
the naive substantially-different check fires a "Venue mismatch" warning
even though the citation is perfectly correct for its style.

This module provides:

- ``STYLE_VENUE_POLICY``: per-style policy ("accepts_abbrev", "prefers_abbrev")
- ``NLM_ABBREV_TO_FULL``: lookup table of common NLM abbreviations → full
  names (biomedical core), plus a few non-biomedical/IEEE journals
- ``is_acceptable_abbreviation(cited, full, style)``: returns True when the
  cited string is a known abbreviation of the full venue under the active
  style, so the venue-mismatch check should be suppressed
- ``style_accepts_abbreviated_venue(style)``: convenience predicate

Coverage is intentionally a bootstrap list — full NLM Title Abbreviations
contains tens of thousands of journals. A later pass can load from the
official NLM J_Medline.txt distribution. The handful below covers the
medical / anatomy / surgery / radiology cluster the user is testing.
"""

from __future__ import annotations

from typing import Dict, Optional, Sequence, Set
import html
import re


# Per-style policy: do citations in this style commonly use the
# NLM-abbreviated form ("ANZ J Surg" vs "ANZ journal of surgery")?
# When True, an abbreviated cited venue that matches a known
# NLM-abbreviation for the verified full name should NOT trip the
# "venue mismatch" warning.
STYLE_VENUE_POLICY: Dict[str, Dict[str, bool]] = {
    'vancouver': {'accepts_abbrev': True, 'prefers_abbrev': True},
    'nlm':       {'accepts_abbrev': True, 'prefers_abbrev': True},
    'ama':       {'accepts_abbrev': True, 'prefers_abbrev': True},
    'ieee':      {'accepts_abbrev': True, 'prefers_abbrev': True},
    'acs':       {'accepts_abbrev': True, 'prefers_abbrev': True},
    'aip':       {'accepts_abbrev': True, 'prefers_abbrev': True},

    'apa':       {'accepts_abbrev': False, 'prefers_abbrev': False},
    'mla':       {'accepts_abbrev': False, 'prefers_abbrev': False},
    'chicago':   {'accepts_abbrev': False, 'prefers_abbrev': False},
    'harvard':   {'accepts_abbrev': False, 'prefers_abbrev': False},
    'turabian':  {'accepts_abbrev': False, 'prefers_abbrev': False},

    # BibTeX / Plain text don't prescribe a form, so accept both.
    'bibtex':    {'accepts_abbrev': True, 'prefers_abbrev': False},
    'plaintext': {'accepts_abbrev': True, 'prefers_abbrev': False},
    'acm':       {'accepts_abbrev': True, 'prefers_abbrev': False},
}


# NLM Title Abbreviations — bootstrap list of journals most cited in
# the biomedical / surgical / radiology corpus the user is testing.
# Keys are lowercased abbreviations stripped of trailing punctuation.
# Values are lowercased full titles (normalized for comparison).
#
# Extend this dict as new journals surface in the wild, or load
# https://ftp.ncbi.nlm.nih.gov/pubmed/J_Medline.txt at startup for
# the full table.
NLM_ABBREV_TO_FULL: Dict[str, str] = {
    # General medicine
    'n engl j med':       'new england journal of medicine',
    'jama':               'journal of the american medical association',
    'bmj':                'british medical journal',
    'lancet':             'the lancet',
    'ann intern med':     'annals of internal medicine',

    # Surgery
    'ann surg':           'annals of surgery',
    'br j surg':          'british journal of surgery',
    'j am coll surg':     'journal of the american college of surgeons',
    'anz j surg':         'anz journal of surgery',
    'world j surg':       'world journal of surgery',
    'surgery':            'surgery',
    'jama surg':          'jama surgery',
    'surg endosc':        'surgical endoscopy',
    'dis colon rectum':   'diseases of the colon and rectum',
    'colorectal dis':     'colorectal disease',
    'eur j surg oncol':   'european journal of surgical oncology',
    'j surg oncol':       'journal of surgical oncology',
    'int j colorectal dis': 'international journal of colorectal disease',
    'tech coloproctol':   'techniques in coloproctology',

    # Anatomy / radiology
    'clin anat':          'clinical anatomy',
    'surg radiol anat':   'surgical and radiologic anatomy',
    'j anat':             'journal of anatomy',
    'anat sci int':       'anatomical science international',
    'ann anat':           'annals of anatomy',
    'radiology':          'radiology',
    'eur radiol':         'european radiology',
    'radiographics':      'radiographics',
    'br j radiol':        'british journal of radiology',
    'ajr am j roentgenol': 'american journal of roentgenology',
    'j magn reson imaging': 'journal of magnetic resonance imaging',
    # Orthopaedics / sports medicine — v0.7.58 batch additions
    'orthop clin north am': 'orthopedic clinics of north america',
    'j orthop res':       'journal of orthopaedic research',
    'j bone joint surg am': 'journal of bone and joint surgery american volume',
    'j bone joint surg br': 'journal of bone and joint surgery british volume',
    'j arthroplasty':     'the journal of arthroplasty',
    'am j sports med':    'the american journal of sports medicine',
    'arthrosc':           'arthroscopy',
    'arthroscopy':        'arthroscopy the journal of arthroscopic and related surgery',
    'osteoarthritis cartilage': 'osteoarthritis and cartilage',
    'clin orthop relat res': 'clinical orthopaedics and related research',
    'knee surg sports traumatol arthrosc': 'knee surgery sports traumatology arthroscopy',
    # v0.7.67: more ortho / general-med pairs that caused false venue mismatches
    'bone joint j':       'the bone and joint journal',
    'clin sports med':    'clinics in sports medicine',
    'j orthop trauma':    'journal of orthopaedic trauma',
    'acta diabetol':      'acta diabetologica',
    'jama netw open':     'jama network open',
    'ajnr':               'american journal of neuroradiology',
    'am j neuroradiol':   'american journal of neuroradiology',
    'ajnr am j neuroradiol': 'american journal of neuroradiology',
    'neuroradiology':     'neuroradiology',
    'j neurointerv surg': 'journal of neurointerventional surgery',
    'j neurosurg':        'journal of neurosurgery',
    'neurosurgery':       'neurosurgery',
    'stroke':             'stroke',
    'spine (phila pa 1976)': 'spine',
    'spine':              'spine',
    'j vasc interv radiol': 'journal of vascular and interventional radiology',
    'cardiovasc intervent radiol': 'cardiovascular and interventional radiology',

    # Oncology
    'j clin oncol':       'journal of clinical oncology',
    'cancer':             'cancer',
    'lancet oncol':       'the lancet oncology',
    'ann oncol':          'annals of oncology',
    'jnci':               'journal of the national cancer institute',
    'j natl cancer inst': 'journal of the national cancer institute',

    # Biology / molecular
    'cell':               'cell',
    'nature':             'nature',
    'science':            'science',
    'pnas':               'proceedings of the national academy of sciences',
    'proc natl acad sci u s a': 'proceedings of the national academy of sciences',
    'nat med':            'nature medicine',
    'nat genet':          'nature genetics',
    'nat methods':        'nature methods',
    'nat commun':         'nature communications',
    'plos one':           'plos one',
    'plos med':           'plos medicine',
    'bmc med':            'bmc medicine',

    # CS / IEEE (NLM doesn't cover these but the IEEE/ACS style does)
    'ieee trans pattern anal mach intell': 'ieee transactions on pattern analysis and machine intelligence',
    'ieee trans image process': 'ieee transactions on image processing',
    'ieee trans signal process': 'ieee transactions on signal processing',
    'ieee trans neural netw learn syst': 'ieee transactions on neural networks and learning systems',
    'ieee trans parallel distrib syst': 'ieee transactions on parallel and distributed systems',
}


def _normalize_venue(venue: Optional[str]) -> str:
    """Lowercase, strip terminal periods/commas, collapse whitespace.

    v0.7.67: also strip internal periods, commas, leading "the", and
    hyphens used as compound joiners (e.g. "Journal of Bone and Joint
    Surgery-british Volume" → "journal of bone and joint surgery british
    volume") so common style variants normalize-equal.
    """
    if not venue:
        return ''
    v = str(venue).strip().lower()
    # Strip wrapping quotes / brackets
    v = v.strip('"\'“”‘’<>[](){}')
    # Drop trailing punctuation
    v = re.sub(r'\.\s*$', '', v)
    v = re.sub(r',\s*$', '', v)
    # Strip internal periods/commas (style variants like
    # "Journal of Bone and Joint Surgery. British Volume").
    v = re.sub(r'[\.,]', ' ', v)
    # Convert hyphens used as compound joiners to spaces.
    v = re.sub(r'[-‐‑–—]', ' ', v)
    # Drop a leading "the " (some sources include it, others don't).
    v = re.sub(r'^the\s+', '', v)
    # Collapse multiple spaces
    v = re.sub(r'\s+', ' ', v)
    return v.strip()


def style_accepts_abbreviated_venue(style: Optional[str]) -> bool:
    """Does ``style`` permit citing a journal by its NLM abbreviation?"""
    if not style:
        return True  # No style known → be permissive, don't fire false-positives
    policy = STYLE_VENUE_POLICY.get(style.strip().lower())
    if policy is None:
        return True  # Unknown style → permissive (same reason)
    return bool(policy.get('accepts_abbrev'))


def is_acceptable_abbreviation(
    cited: Optional[str],
    full: Optional[str],
    style: Optional[str] = None,
) -> bool:
    """Is ``cited`` an acceptable NLM-style abbreviation of ``full`` under ``style``?

    Returns True only when:
      1. The active citation style permits abbreviated venues
      2. The cited string normalises to a known NLM abbreviation
      3. That abbreviation's full form matches ``full`` (normalized)

    Returns False otherwise — callers should then proceed to the
    standard venue-mismatch check.
    """
    if not cited or not full:
        return False
    if not style_accepts_abbreviated_venue(style):
        return False

    cited_norm = _normalize_venue(cited)
    full_norm = _normalize_venue(full)
    if not cited_norm or not full_norm:
        return False

    # Direct hit: the cited string is a known abbreviation whose
    # full form matches.
    expected_full = NLM_ABBREV_TO_FULL.get(cited_norm)
    if expected_full and (expected_full == full_norm or expected_full in full_norm):
        return True

    # Reverse: cited might already be the full title and we got the
    # abbreviation back from the database — accept either direction.
    # Build a reverse map lazily.
    if cited_norm in NLM_ABBREV_TO_FULL.values():
        # Find the abbreviation that maps to cited
        for abbrev, full_v in NLM_ABBREV_TO_FULL.items():
            if full_v == cited_norm and abbrev == full_norm:
                return True

    # Permissive fuzzy: if the cited venue is the abbreviation chain
    # (initials of major words in the full title), accept it. E.g.
    # "Eur J Surg Oncol" → "european journal of surgical oncology"
    # without needing the table to enumerate every journal.
    if _looks_like_word_abbreviation(cited_norm, full_norm):
        return True

    return False


_STOPWORDS = {
    'of', 'the', 'and', 'in', 'on', 'for', 'a', 'an', 'to', 'with',
    # Non-English connectives/articles so abbreviations of foreign-language
    # venues align token-for-token, e.g. 'Zentralblatt für Neurochirurgie'.
    'fur', 'für', 'und', 'der', 'die', 'das', 'zur', 'zum', 'im',
    'de', 'del', 'du', 'des', 'da', 'di', 'la', 'le', 'el', 'et',
}


def _token_abbrev_match(c_tok: str, f_tok: str) -> bool:
    """Does cited token ``c_tok`` abbreviate full token ``f_tok``?

    Accepts a prefix ('neurochir' → 'neurochirurgie') OR a same-initial
    subsequence for compound/consonant abbreviations ('zbl' → 'zentralblatt',
    i.e. Z-entral-B-L-att) OR a first+last-letter 2-char abbreviation common in
    medical NLM titles ('jt' → 'joint', 'st' → 'saint', 'mt' → 'mount').
    Each rule is gated (shorter, same first letter) to stay conservative."""
    c, f = c_tok.lower(), f_tok.lower()
    if f.startswith(c):
        return True
    if len(c) >= 3 and len(c) < len(f) and c[0] == f[0]:
        i = 0
        for ch in f:
            if i < len(c) and ch == c[i]:
                i += 1
        return i == len(c)
    # First+last-letter abbreviation: 'jt'->'joint', 'st'->'saint'/'street'.
    if len(c) == 2 and len(f) >= 4 and c[0] == f[0] and c[-1] == f[-1]:
        return True
    return False


# Connector tokens that carry no matching weight; dropped before token
# alignment so 'Bone & Joint' aligns with 'Bone Joint'.
_VENUE_CONNECTORS = {'&', '+'}

# Structural words that an NLM abbreviation routinely omits while keeping the
# distinguishing letter/number, e.g. 'Am J Med Genet A' ↔ 'American Journal of
# Medical Genetics Part A'. Dropping the word (not the 'A') keeps Part A vs
# Part B distinct.
_VENUE_STRUCTURAL = {
    'part', 'pt', 'section', 'sect', 'series', 'ser',
    'supplement', 'suppl', 'volume', 'vol',
}


def _venue_core(venue: Optional[str]) -> str:
    """The journal's core name: the part before a ':' subtitle (the
    '… : official publication of …' boilerplate that publishers append),
    normalised."""
    if not venue:
        return ''
    head = str(venue).split(':', 1)[0]
    return _normalize_venue(head)


# Reporting guidelines that were SIMULTANEOUSLY co-published across several
# journals (PRISMA 2020 appeared in BMJ, PLoS Medicine, J Clin Epidemiol, Int J
# Surg, Systematic Reviews …). Citing one journal's copy is correct even when
# the matched database record is a different journal's copy — so a 'cited BMJ /
# found PLoS Medicine' difference for such a paper is NOT a real venue mismatch.
_REPORTING_GUIDELINE_MARKERS = (
    "prisma", "consort", "strobe", "moose", "spirit", "stard", "arrive",
    "squire", "tripod", "agree", "preferred reporting items",
    "strengthening the reporting", "consolidated standards of reporting",
    "standards for reporting", "enhancing the quality and transparency",
)
_COPUB_VENUE_GROUP = (
    "bmj", "british medical journal",
    "plos medicine", "plos med",
    "annals of internal medicine", "ann intern med",
    "journal of clinical epidemiology", "j clin epidemiol",
    "systematic reviews", "syst rev",
    "international journal of surgery", "int j surg",
    "bmc medicine", "lancet", "jama", "epidemiology", "trials",
    "cmaj", "canadian medical association journal",
    "bulletin of the world health organization", "phlebology",
    "physical therapy", "open medicine", "research methods in medicine",
)


def is_copublication_venue_pair(title: Optional[str], venue1: Optional[str], venue2: Optional[str]) -> bool:
    """True when the paper is a known multi-journal reporting guideline and BOTH
    venues are among its co-publication journals — so the venue difference is a
    co-publication, not a citation error. Bounded to that guideline allowlist."""
    if not title or not venue1 or not venue2:
        return False
    t = str(title).lower()
    if not any(mk in t for mk in _REPORTING_GUIDELINE_MARKERS):
        return False
    n1, n2 = _normalize_venue(venue1), _normalize_venue(venue2)
    if not n1 or not n2:
        return False

    def _in_group(n: str) -> bool:
        return any(g == n or g in n or n in g for g in _COPUB_VENUE_GROUP)

    return _in_group(n1) and _in_group(n2)


def _alnum_key(venue: Optional[str]) -> str:
    """Letters and digits only, case-folded and accent-normalized."""
    import unicodedata
    text = unicodedata.normalize('NFKC', str(venue or '')).casefold()
    return ''.join(char for char in text if char.isalnum())


# Book series cited by their customary abbreviation (ACM/Scopus exports write
# 'Vol. 2694 CCIS') and long official titles whose registry record carries a
# shorter form. Keys are _alnum_key values.
_SERIES_NAMES = {
    'ccis': 'Communications in Computer and Information Science',
    'lncs': 'Lecture Notes in Computer Science',
    'lnai': 'Lecture Notes in Artificial Intelligence',
    'lnbi': 'Lecture Notes in Bioinformatics',
}
_VENUE_IDENTITY_ALIASES = {
    'nationalacademyofsciencesoftheunitedstatesofamerica': 'nationalacademyofsciences',
}
# LNAI and LNBI are subseries of LNCS; Crossref files their volumes under
# the LNCS container title. Only this parent pair is accepted (LNAI vs LNBI
# stays distinct).
_LNCS_KEY = 'lecturenotesincomputerscience'
_SUBSERIES_PARENT = {
    'lecturenotesinartificialintelligence': _LNCS_KEY,
    'lecturenotesinbioinformatics': _LNCS_KEY,
}
# A cited venue naming ONLY a publishing house. Deliberately narrow and
# case-sensitive: named houses plus legal suffix and place ('Cham: ...',
# '..., Cham'). Unlike candidate_identity.looks_like_publisher, it has no
# generic '... Publishing/Press/Books' branch, so journals such as 'Learned
# Publishing' or 'The New York Review of Books' are still compared.
_PLACE = r'[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}'
_PUBLISHER_ONLY_VENUE = re.compile(
    r'^(?:' + _PLACE + r':\s*)?'
    r'(?:Springer(?:[-\s]Verlag)?(?:\s+(?:Science\s*(?:\+|and)\s*Business\s+Media(?:\s+Deutschland)?'
    r'|International\s+Publishing|Nature(?:\s+Switzerland)?))?'
    r'|Elsevier(?:\s+Science)?'
    r'|(?:John\s+)?Wiley(?:\s*(?:&|and)\s*Sons)?'
    r'|IEEE(?:\s+Computer\s+Society)?\s+(?:Press|Inc\.?)'
    r'|ACM\s+Press|Association\s+for\s+Computing\s+Machinery'
    r'|Kluwer(?:\s+Academic\s+Publishers)?|Taylor\s*(?:&|and)\s*Francis|Routledge'
    r'|(?:Walter\s+)?de\s+Gruyter|De\s+Gruyter|World\s+Scientific|Morgan\s+Kaufmann'
    r'|IOS\s+Press|MIT\s+Press|(?:Cambridge|Oxford|Princeton)\s+University\s+Press)'
    r'(?:,?\s+(?:Inc|Ltd|LLC|GmbH|AG|Co|Pte|B\.\s?V)\.?)*'
    r'(?:,\s*' + _PLACE + r'){0,2}\.?$')
_SERIES_VOLUME = re.compile(r'^(?:Vol(?:ume)?\.?\s*\d+\s+([A-Za-z]{3,5})\b|\d+\s+([A-Za-z]{3,5})\s*(?:[,.;:(]|$))')
_SERIES_VOLUME_TAIL = re.compile(r'\s*,?\s+(?:Vol(?:ume)?\.?\s*)?\d+\s+([A-Za-z]{3,5})\s*$')
_SUBSERIES_NOTE = re.compile(r'\s*\(including\s+subseries\b[^)]*\)\s*$', re.I)
_PROCEEDINGS_HEAD = re.compile(r'^(?:in\s*:?\s+)?(?:proceedings\s+of\s+(?:the\s+)?)?', re.I)
_EDITION_HEAD = re.compile(r'^(?:((?:19|20)\d{2})|(\d{1,3})(?:st|nd|rd|th))\s+', re.I)
_ACRONYM_TAIL = re.compile(r'\s*\(([A-Za-z][A-Za-z0-9&-]{1,14})\)\s*$')
# '(2024)' edition year and '(Volume 1: Long Papers)' proceedings part label.
_YEAR_PARENS = re.compile(r'\s*\(((?:19|20)\d{2})\)')
_PROCEEDINGS_VOLUME_LABEL = re.compile(r'\s*\(vol(?:ume)?\.?\s*\d+\b[^)]*\)\s*$', re.I)
# Volume/issue locator appended to a journal name: 'Nature 650',
# 'Social Science Information 22, 2', 'Sensors 21(3)', 'Vol. 5'.
_LOCATOR_TAIL = re.compile(
    r'\s*,?\s+(?:vol(?:ume)?\.?\s*)?\d+(?:\s*,\s*\d+|\s*\(\d+\))?\s*$', re.I)
_NUMBERED_PART = re.compile(r'\b(?:part|series|section|sect|no|number)\.?\s*$', re.I)


def container_title_candidate(value: Optional[str]) -> str:
    """The venue/container a cited string names, or '' for a publisher only.

    'Vol. 2694 CCIS. Springer ...' names the CCIS series, as does '2694 CCIS';
    a volume label after the name of its own series is dropped. 'Springer
    International Publishing, Cham' names no container at all. Empty means
    *no evidence*, never agreement with a particular venue.
    """
    text = ' '.join(str(value or '').split())
    series = _SERIES_VOLUME.match(text)
    label = (series[1] or series[2]).casefold() if series else ''
    if label in _SERIES_NAMES:
        return _SERIES_NAMES[label]
    if _PUBLISHER_ONLY_VENUE.match(text.strip(' ,;')):
        return ''
    volume = _SERIES_VOLUME_TAIL.search(text)
    if volume and volume[1].casefold() in _SERIES_NAMES:
        title = _SUBSERIES_NOTE.sub('', text[:volume.start()])
        series_key = _alnum_key(_SERIES_NAMES[volume[1].casefold()])
        if _alnum_key(title) in (volume[1].casefold(), series_key, _SUBSERIES_PARENT.get(series_key)):
            text = title
    text = _SUBSERIES_NOTE.sub('', text)
    return _SERIES_NAMES.get(_alnum_key(text), text)


def _venue_identity_parts(venue: Optional[str]):
    """Split a venue into its title and its dressing: edition years (head or
    '(YYYY)'), edition ordinal and trailing acronym. The proceedings wrapper
    and a '(Volume N: ...)' part label are dropped."""
    text = _PROCEEDINGS_HEAD.sub('', container_title_candidate(venue), count=1)
    years, ordinal, acronym = set(), None, None
    head = _EDITION_HEAD.match(text)
    if head:
        if head[1]:
            years.add(head[1])
        else:
            ordinal = int(head[2])
        text = text[head.end():]
    years.update(_YEAR_PARENS.findall(text))
    text = _YEAR_PARENS.sub('', text)
    text = _PROCEEDINGS_VOLUME_LABEL.sub('', text)
    tail = _ACRONYM_TAIL.search(text)
    if tail:
        acronym, text = tail[1].casefold(), text[:tail.start()]
    return text, frozenset(years), ordinal, acronym


def _identity_key(text: str, *, drop_locator: bool) -> str:
    if drop_locator:
        tail = _LOCATOR_TAIL.search(text)
        # 'Journal Part 2' / 'Series 1' are distinct venues, not locators.
        if tail and tail.start() and not _NUMBERED_PART.search(text[:tail.start()]):
            text = text[:tail.start()]
    key = _alnum_key(text)
    return _VENUE_IDENTITY_ALIASES.get(key, key)


def venues_identity_match(venue1: Optional[str], venue2: Optional[str]) -> bool:
    """Same venue up to citation dressing, compared by exact identity.

    Dressing is dropped only ONE-SIDEDLY: a volume/issue locator, an edition
    year/ordinal or an acronym is ignored when the other side has none (or
    the same one), so 'Nature 650' <-> 'Nature' and '18th EACL (2024)' <->
    '18th EACL' match while 'Physical Review 12' <-> 'Physical Review A',
    'EMNLP 2023' <-> 'EMNLP 2022' and '17th' <-> '18th' stay distinct.
    No fuzzy/abbreviation matching happens here.
    """
    (text1, years1, ord1, acr1), (text2, years2, ord2, acr2) = (
        _venue_identity_parts(venue1), _venue_identity_parts(venue2))

    def compatible(left, right):
        return not left or not right or left == right

    if not (compatible(years1, years2) and compatible(ord1, ord2) and compatible(acr1, acr2)):
        return False
    plain = [_identity_key(text, drop_locator=False) for text in (text1, text2)]
    if not all(plain):
        return False
    if plain[0] == plain[1] or _SUBSERIES_PARENT.get(plain[0]) == plain[1] \
            or _SUBSERIES_PARENT.get(plain[1]) == plain[0]:
        return True
    return (_identity_key(text1, drop_locator=True) == plain[1]
            or plain[0] == _identity_key(text2, drop_locator=True))


def venues_core_match(venue1: Optional[str], venue2: Optional[str]) -> bool:
    """Style-independent: do two venue strings name the same journal, allowing
    a ':' subtitle on either side and NLM-style word abbreviations?

    Examples that must match (no "Venue mismatch" warning):
        'European spine journal: official publication of …' ↔ 'European spine journal'
        'Eur Spine Journal: Official Publication Eur Spine Soc …' ↔ 'European spine journal'
        'Arch Bone Jt Surg' ↔ 'Archives of Bone & Joint Surgery'
    Returns False when it cannot confidently align the cores (caller then runs
    the standard mismatch check), so it only ever SUPPRESSES false positives.
    """
    # Crossref can deposit "Banking &amp; Finance".
    venue1, venue2 = (html.unescape(venue) if isinstance(venue, str) else venue for venue in (venue1, venue2))
    # Identical once punctuation, case and line-wrap hyphens are ignored
    # ("Journal of ap-plied physics" ↔ "Journal of Applied Physics").
    key1, key2 = _alnum_key(venue1), _alnum_key(venue2)
    if key1 and key1 == key2:
        return True
    if venues_identity_match(venue1, venue2):
        return True

    c1, c2 = _venue_core(venue1), _venue_core(venue2)
    if not c1 or not c2:
        return False
    if c1 == c2:
        return True

    def _strip_connectors(s: str) -> str:
        return ' '.join(t for t in s.split() if t not in _VENUE_CONNECTORS)

    # "Banking and Finance" is "Banking & Finance", but "Business and Economics"
    # is not "Business Economics", so the word is replaced instead of dropped.
    if re.sub(r'\b(?:and|und)\b', '&', c1) == re.sub(r'\b(?:and|und)\b', '&', c2):
        return True
    c1s, c2s = _strip_connectors(c1), _strip_connectors(c2)
    if c1s == c2s:
        return True
    # Token-by-token abbreviation match in EITHER direction (either side may be
    # the abbreviated form). _looks_like_word_abbreviation drops stopwords.
    return _looks_like_word_abbreviation(c1s, c2s) or _looks_like_word_abbreviation(c2s, c1s)


# A subtitle that describes the journal, or its acronym, names no other journal.
_DESCRIPTIVE_SUBTITLE = re.compile(
    r'\s*[A-Z]{2,}\b(?!\s*\d)|(?i:.*\b(?:journal|official|publication|organ|magazine|zeitschrift|revue|issn)\b)', re.S)
# 'Proceedings of … (PNAS)', 'Nano letters (Print)'; a place as in 'Biochemistry (Moscow)' names another journal.
_ACRONYM_OR_MEDIUM = re.compile(r'\s*\((?:[A-Z][A-Za-z&-]*[A-Z][A-Za-z&-]*|(?i:print|online)|\d{4})\)\s*$')
_SECTION_TAIL = re.compile(r'\s(?:[a-z]|[ivx]+)$', re.I)


def venue_place(venue: str) -> str:
    """The place that tells 'Biochemistry (Moscow)' from 'Biochemistry', or ''."""
    match = re.search(r'\(([^()]+)\)\s*$', _ACRONYM_OR_MEDIUM.sub('', venue))
    return match[1].strip().casefold() if match else ''


def venues_name_different_titles(venue1: Optional[str], venue2: Optional[str]) -> bool:
    """Tell apart sister titles that `venues_core_match` lets pass.

    That comparison only suppresses findings, so it tolerates a further word
    ('Cell Reports' ↔ 'Cell Reports Medicine') and any subtitle ('Radiology' ↔
    'Radiology: Artificial Intelligence'). Stating agreement needs more.
    """
    (head1, _, tail1), (head2, _, tail2) = (html.unescape(venue or '').partition(':') for venue in (venue1, venue2))
    if (tail1 or tail2) and not venues_core_match(tail1, tail2) and not all(
        not tail.strip() or _DESCRIPTIVE_SUBTITLE.match(tail) or _SECTION_TAIL.search(head.strip())
        for head, tail in ((head1, tail1), (head2, tail2))
    ):
        return True
    words1, words2 = (
        _filter_venue_tokens(re.sub(r'\s*\([^()]*\)\s*$', '', _venue_core(head)), drop_stopwords=True)
        for head in (head1, head2))
    # One letter at the end names a section ('Physical Review A'), except in 'Sci. U.S.A.'.
    if len(words1) > 1 and len(words2) > 1 and words1[-1] != words2[-1] and any(
            len(words[-1]) == 1 < len(words[-2]) for words in (words1, words2)):
        return True
    return len(words1) != len(words2) and all(
        _token_abbrev_match(left, right) or _token_abbrev_match(right, left)
        for left, right in zip(words1, words2))


def matches_cited_venue(cited: Optional[str], candidates: Sequence[str]) -> bool:
    """Accept an individual venue or a title with a separately confirmed parenthetical venue."""
    if any(venues_core_match(cited, candidate) for candidate in candidates):
        return True
    if len(candidates) < 2 or not isinstance(cited, str):
        return False
    suffix = re.search(r"\s+\(([^()]+)\)\s*$", cited)
    if not suffix:
        return False
    title = cited[:suffix.start()]
    parenthetical = suffix[1]
    return any(
        venues_core_match(title, candidate)
        and any(venues_core_match(parenthetical, other) and not venues_core_match(candidate, other)
                for other in candidates)
        for candidate in candidates
    )


def _tokens_prefix_match(cited_tokens, full_tokens) -> bool:
    if len(cited_tokens) < 2 or len(full_tokens) < 2:
        return False
    if abs(len(cited_tokens) - len(full_tokens)) > 1:
        return False
    f_idx = 0
    for c_tok in cited_tokens:
        if f_idx >= len(full_tokens):
            return False
        if not _token_abbrev_match(c_tok, full_tokens[f_idx]):
            return False
        f_idx += 1
    return True


def _filter_venue_tokens(raw: str, drop_stopwords: bool):
    """Tokenise a venue and drop stopwords/structural words for alignment —
    but NEVER the final token. A journal's trailing single-letter/number part
    designator ('… Part A', '… Series B') collides with the article stopword
    'a'; a real title never ends in an article, so keeping the last token
    preserves the A/B/1/2 distinction that separates Part A from Part B.
    """
    toks = [t.rstrip('.') for t in raw.split() if t.rstrip('.')]
    out = []
    last = len(toks) - 1
    for i, t in enumerate(toks):
        low = t.lower()
        if i != last:
            if low in _VENUE_STRUCTURAL:
                continue
            if drop_stopwords and low in _STOPWORDS:
                continue
        out.append(t)
    return out


def _is_plausible_acronym_of(acr: str, full_tokens) -> bool:
    """Does ``acr`` plausibly derive from the letters of the full title?

    Walks the concatenated full string and checks that every letter of
    ``acr`` appears in order. Recognises "AJNR" inside "American Journal
    of NeuroRadiology" without enumerating every journal.
    """
    if not acr or len(acr) < 2 or len(acr) > 8:
        return False
    if not acr.isalpha():
        return False
    stream = ''.join(full_tokens).lower()
    i = 0
    target = acr.lower()
    for ch in stream:
        if i >= len(target):
            break
        if ch == target[i]:
            i += 1
    return i == len(target)


def _looks_like_word_abbreviation(cited: str, full: str) -> bool:
    """Heuristic: does ``cited`` match the major-word initials of ``full``?

    Splits the full title on whitespace, drops stopwords, then checks
    whether the cited string (token-by-token) is a prefix-match against
    the major words. So "Eur J Surg Oncol" matches "European Journal of
    Surgical Oncology": Eur→European, J→Journal, Surg→Surgical,
    Oncol→Oncology, ignoring the dropped "of".

    Also handles citations that lead with a journal-acronym token like
    "AJNR Am J Neuroradiol": strip the leading token if it plausibly
    derives from the full title's letters, then retry the prefix match.
    """
    cited_tokens = _filter_venue_tokens(cited, drop_stopwords=False)
    full_tokens = _filter_venue_tokens(full, drop_stopwords=True)

    if _tokens_prefix_match(cited_tokens, full_tokens):
        return True
    if len(cited_tokens) >= 2 and _is_plausible_acronym_of(cited_tokens[0], full_tokens):
        if _tokens_prefix_match(cited_tokens[1:], full_tokens):
            return True
    return False
