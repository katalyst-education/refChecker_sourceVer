"""Paper records from the ACL Anthology's official metadata.

The Anthology keeps its metadata in https://github.com/acl-org/acl-anthology:
one XML file per collection below ``data/xml`` and the names of the venues in
``data/json/venues.json``. This module downloads the repository as one archive
(no Git needed) and reads these files straight from it, one at a time; nothing
is unpacked to disk.

A record is a list: Anthology ID, title, authors, year, venue, URL, DOI.
"""
from __future__ import annotations

import gzip
import json
import logging
import re
import tarfile
import time
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, BinaryIO, Callable, Dict, Iterable, Iterator, List, Optional

import requests

logger = logging.getLogger(__name__)

ARCHIVE_URL = 'https://github.com/acl-org/acl-anthology/archive/HEAD.tar.gz'
VENUES_FILE = 'data/json/venues.json'
# In December 2026 the archive had 68 MB, 230 MB unpacked, its largest file 14 MB.
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_UNPACKED_BYTES = 2048 * 1024 * 1024
MAX_FILE_BYTES = 128 * 1024 * 1024
CONNECT_AND_READ_SECONDS = (30, 60)
DOWNLOAD_SECONDS = 1800.0


# --- Text ----------------------------------------------------------------------------

_SYMBOLS = dict(zip(
    'alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa varkappa lambda mu nu xi pi '
    'varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega '
    'Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega '
    'times cdot pm mp div leq le geq ge ll gg neq ne approx sim simeq cong equiv propto infty in notin ni '
    'subset subseteq supset supseteq cup cap forall exists neg land lor wedge vee oplus otimes '
    'to gets rightarrow leftarrow leftrightarrow Rightarrow Leftarrow Leftrightarrow longrightarrow mapsto '
    'uparrow downarrow star ast circ bullet sharp flat natural ell sum prod int partial nabla sqrt '
    'langle rangle mid parallel dots ldots cdots prime dagger ddagger checkmark '
    'textless textgreater textendash textemdash'.split(),
    '𝛼𝛽𝛾𝛿𝜖𝜀𝜁𝜂𝜃𝜗𝜄𝜅𝜘𝜆𝜇𝜈𝜉𝜋𝜛𝜌𝜚𝜎𝜍𝜏𝜐𝜙𝜑𝜒𝜓𝜔'
    '𝛤𝛥𝛩𝛬𝛯𝛱𝛴𝛶𝛷𝛹𝛺'
    '×⋅±∓÷≤≤≥≥≪≫≠≠≈∼≃≅≡∝∞∈∉∋'
    '⊂⊆⊃⊇∪∩∀∃¬∧∨∧∨⊕⊗'
    '→←→←↔⇒⇐⇔⟶↦'
    '↑↓⋆∗∘∙♯♭♮ℓ∑∏∫𝜕∇√'
    '⟨⟩∣∥……⋯′†‡✓<>–—',
    strict=True,
))
_SYMBOLS.update({name: name for name in ('lim', 'log', 'min', 'max')})
_SYMBOLS['underline'] = '\u00a0\u0332'  # a low line on its own; the letters follow it
# Commands that only change the look of their argument.
_SYMBOLS.update(dict.fromkeys(
    'left right bigl bigr rm bf it sc sf tt small normalsize emph text textrm textbf textit textsc texttt '
    'textsubscript textsuperscript mathrm mathbf mathit mathcal mathsf mathtt bm boldsymbol pmb'.split(), ''))
_LETTER_STYLES = {
    'mathbb': 'DOUBLE-STRUCK', 'mathcal': 'SCRIPT', 'mathfrak': 'FRAKTUR', 'mathbf': 'BOLD',
    'mathit': 'ITALIC', 'mathsf': 'SANS-SERIF', 'mathtt': 'MONOSPACE',
}
_FRACTION = re.compile(r'\\frac\{([^{}]*)\}\{([^{}]*)\}')
_TEX = re.compile(
    r'\\(?P<style>' + '|'.join(_LETTER_STYLES) + r')\{(?P<letter>[A-Za-z0-9])\}'
    r'|\\(?P<name>[A-Za-z]+)(?P<arguments>(?:\{[^{}]*\}|\[[^\[\]]*\])*)'
    r'|\\(?P<escaped>[{}$%&#_])'
    r'|[{}^_$]')


def _styled_letter(style: str, letter: str) -> str:
    """The Unicode character for a letter in a mathematical alphabet, e.g. 𝒜 for \\mathcal{A}."""
    name = unicodedata.name(letter).replace('LATIN ', '').replace('LETTER ', '')
    alphabet = _LETTER_STYLES[style]
    # Unicode had some of these letters before the alphabets were added: ℝ, ℛ, ℭ.
    earlier = 'BLACK-LETTER' if alphabet == 'FRAKTUR' else alphabet
    for candidate in (f'MATHEMATICAL {alphabet} {name}', f'{earlier} {name}'):
        try:
            return unicodedata.lookup(candidate)
        except KeyError:
            continue
    return letter


def tex_to_text(formula: str) -> str:
    """A TeX formula as Unicode text; commands without a known character stay as they are."""
    def replace(match: 're.Match[str]') -> str:
        if match['style']:
            return _styled_letter(match['style'], match['letter'])
        if match['name']:
            if match['name'] not in _SYMBOLS:
                return match[0]
            return _SYMBOLS[match['name']] + tex_to_text(match['arguments'])
        return match['escaped'] or ''

    return _TEX.sub(replace, _FRACTION.sub('\\1\u2044\\2', formula))


def plain_text(element: Optional[ET.Element]) -> str:
    """The text of a title without its markup. Replaces the formulas in ``element``."""
    if element is None:
        return ''
    for formula in element.iter('tex-math'):
        formula.text = tex_to_text(formula.text or '')
    return re.sub(' {2,}', ' ', ''.join(element.itertext()).replace('\n', ' ').strip())


# --- XML -----------------------------------------------------------------------------

class _TreeBuilder(ET.TreeBuilder):
    def doctype(self, name: str, pubid: Optional[str], system: Optional[str]) -> None:
        # Called before any declaration is read: no entity is ever defined or fetched.
        raise ValueError('document type declarations are not accepted')


def _parse(data: bytes) -> ET.Element:
    parser = ET.XMLParser(target=_TreeBuilder())
    parser.feed(data)
    collection = parser.close()
    if collection.tag != 'collection' or not collection.get('id'):
        raise ValueError('this is not a collection of the Anthology')
    return collection


def _paper_id(collection: str, volume: str, paper: str) -> str:
    if collection[0].isdigit():  # since 2020: 2022.acl-long.42
        return f'{collection}-{volume}.{paper}'
    # Before: four digits for volume and paper, e.g. P18-1007. Workshops have
    # many small volumes and use two digits for each part, e.g. W18-6310.
    if collection[0] == 'W' or collection == 'C69' or (collection == 'D19' and int(volume) >= 5):
        return f'{collection}-{int(volume):02d}{int(paper):02d}'
    return f'{collection}-{int(volume)}{int(paper):03d}'


def _author(element: ET.Element) -> str:
    # <variant> holds the name in another script and is not part of the citation.
    return ' '.join(filter(None, (element.findtext('first'), element.findtext('last'))))


def _collection_records(collection: ET.Element, venue_names: Dict[str, str]) -> Iterator[List[Any]]:
    collection_id = collection.get('id')
    for volume in collection.iterfind('volume'):
        meta = volume.find('meta')
        if meta is None:
            continue
        volume_title = plain_text(meta.find('booktitle'))
        is_journal = volume.get('type') == 'journal'
        journal = meta.findtext('journal-title') or venue_names.get(meta.findtext('venue') or '')
        try:
            year = int((meta.findtext('year') or '')[:4])
        except ValueError:
            year = None
        for paper in volume.iterfind('paper'):
            if (paper.get('type') == 'frontmatter' or paper.find('retracted') is not None
                    or paper.find('removed') is not None):
                continue
            try:
                full_id = _paper_id(collection_id, volume.get('id') or '', paper.get('id') or '')
            except (IndexError, ValueError) as exc:  # one malformed entry must not cost the file
                logger.debug('ACL Anthology: skipped a paper of %s: %s', collection_id, exc)
                continue
            yield [
                full_id,
                plain_text(paper.find('title')),
                [_author(author) for author in paper.iterfind('author')],
                year,
                (is_journal and (paper.findtext('journal') or journal)) or volume_title,
                f'https://aclanthology.org/{full_id}/',
                paper.findtext('doi') or None,
            ]


def _is_collection(name: str) -> bool:
    return re.fullmatch(r'data/xml/[^/]+\.xml', name) is not None


def _venue_names(data: bytes) -> Dict[str, str]:
    venues = json.loads(data)
    if isinstance(venues, dict) and venues and all(isinstance(venue, dict) for venue in venues.values()):
        names = {key: venue.get('name') for key, venue in venues.items()}
        if all(isinstance(name, str) and name.strip() for name in names.values()):
            return names
    raise ValueError(f'{VENUES_FILE} does not have the expected form')


def _records(names: Iterable[str], read: Callable[[str], bytes]) -> List[List[Any]]:
    """Every paper. One unreadable file is an error: without its papers, the result must not replace a complete index."""
    names = set(names)
    if VENUES_FILE not in names:
        raise ValueError(f'{VENUES_FILE} is missing')
    venue_names = _venue_names(read(VENUES_FILE))
    records: List[List[Any]] = []
    for name in sorted(filter(_is_collection, names)):
        try:
            records.extend(_collection_records(_parse(read(name)), venue_names))
        except (ET.ParseError, LookupError, ValueError) as exc:  # LookupError: an unknown encoding
            raise ValueError(f'{name} cannot be read: {exc}') from exc
    if not records:
        raise ValueError('no papers found in the Anthology data')
    return records


# --- Sources -------------------------------------------------------------------------

def download_archive(target: BinaryIO) -> None:
    """Write the current Anthology repository to ``target`` as a tar.gz archive."""
    deadline = time.monotonic() + DOWNLOAD_SECONDS
    size = 0
    headers = {
        'User-Agent': 'SourceVerifier/0.1.0 (https://github.com/katalyst-education/refChecker_sourceVer)',
        'Accept-Encoding': 'identity',  # the archive is compressed already
    }
    with requests.get(ARCHIVE_URL, headers=headers, stream=True, timeout=CONNECT_AND_READ_SECONDS) as response:
        response.raise_for_status()
        for chunk in response.iter_content(64 * 1024):
            size += len(chunk)
            if size > MAX_ARCHIVE_BYTES:
                raise ValueError(f'the archive is larger than {MAX_ARCHIVE_BYTES} bytes')
            if time.monotonic() > deadline:
                raise TimeoutError(f'the download took longer than {DOWNLOAD_SECONDS:.0f} seconds')
            target.write(chunk)


def read_archive(source: BinaryIO) -> List[List[Any]]:
    """Every paper of a downloaded archive. Raises an error if a part of the archive is missing or malformed."""
    source.seek(0)
    with gzip.open(source) as unpacked, tarfile.open(fileobj=unpacked, mode='r:') as archive:
        members: Dict[str, tarfile.TarInfo] = {}
        size = 0
        for member in archive:
            size += member.size
            if member.size > MAX_FILE_BYTES or size > MAX_UNPACKED_BYTES:
                raise ValueError('the unpacked archive is larger than expected')
            name = member.name.partition('/')[2]  # below the archive's top folder
            if member.isfile() and (name == VENUES_FILE or _is_collection(name)):
                members[name] = member
        # tarfile takes any end for the end of the archive. A complete one has two empty blocks there.
        unpacked.seek(archive.offset)
        if unpacked.read(2 * tarfile.BLOCKSIZE) != bytes(2 * tarfile.BLOCKSIZE):
            raise ValueError('the archive is incomplete')
        while unpacked.read(1024 * 1024):  # At its end, gzip compares the length and the checksum.
            if unpacked.tell() > MAX_UNPACKED_BYTES:
                raise ValueError('the unpacked archive is larger than expected')
        return _records(members, lambda name: archive.extractfile(members[name]).read())


def read_checkout(checkout: Path) -> List[List[Any]]:
    """Every paper of a Git checkout made by an earlier version of SourceVerifier."""
    names = [path.relative_to(checkout).as_posix() for path in checkout.glob('data/*/*') if path.is_file()]
    return _records(names, lambda name: (checkout / name).read_bytes())
