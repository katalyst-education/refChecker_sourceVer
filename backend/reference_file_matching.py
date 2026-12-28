"""Assign an attached reference file to the reference it belongs to.

Uses only the metadata and the start of the file: no network, no LLM, and
nothing here takes part in the verification. A file is assigned when its title
stands at the start and an identifier or an author agrees as well. Weaker
evidence is only suggested, and the reason is always reported.
"""

import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

from .docx_text import extract_docx_preview_text
from .document_xml import DOCUMENT_TEXT_XML_BYTES, read_unpacked_xml

EVIDENCE_VERSION = 1
_TITLE_AREA = 1500  # Characters in which a paper prints its own title.
_FIRST_PAGE = 4000
_HTML_BYTES = 2 * 1024 * 1024
_SHORT_TITLE = 20  # Letters and digits; shorter titles must fill their line.
_DOI = re.compile(r"10\.\d{4,9}/[^\s\"<>{}|\\^]+", re.IGNORECASE)
_ARXIV = re.compile(r"(?:arxiv[:.]\s*|arxiv\.org/(?:abs|pdf|html)/)(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})", re.IGNORECASE)
_ARXIV_FILE = re.compile(r"(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)
_YEAR = re.compile(r"(?<![\d.])(?:19|20)\d{2}(?!\d|\.\d)")


# ---- what a file says about itself -------------------------------------


def file_evidence(path: Path, kind: str, filename: str) -> Dict[str, Any]:
    """Titles, authors, identifiers and the first text of a file. Never raises for a damaged file."""
    evidence: Dict[str, Any] = {"version": EVIDENCE_VERSION, "readable": True, "titles": [], "authors": [],
                                "metadata": "", "first": "", "second": ""}
    try:
        {"pdf": _read_pdf, "docx": _read_docx, "html": _read_html}[kind](path, evidence)
    except Exception:  # Parsers of foreign files fail in many ways; the file stays attached.
        evidence["readable"] = False
    stem = _ARXIV_FILE.fullmatch(Path(filename).stem)
    if stem:
        evidence["metadata"] += " arXiv:" + stem.group(1)
    evidence["titles"] = [str(title)[:500] for title in evidence["titles"] if str(title or "").strip()]
    evidence["first"] = evidence["first"][:_FIRST_PAGE]
    evidence["second"] = evidence["second"][:_TITLE_AREA]
    evidence["metadata"] = evidence["metadata"][:_FIRST_PAGE]
    return evidence


def _read_pdf(path: Path, evidence: Dict[str, Any]) -> None:
    from pypdf import PdfReader

    reader = PdfReader(str(path), strict=False)
    if reader.is_encrypted:
        reader.decrypt("")
    info = {str(key): str(value) for key, value in (reader.metadata or {}).items()}
    evidence["titles"].append(info.get("/Title"))
    evidence["authors"].append(info.get("/Author", ""))
    evidence["metadata"] = " ".join(info.values())
    packet = reader.trailer["/Root"].get("/Metadata")
    if packet is not None:
        evidence["metadata"] += " " + " ".join(_DOI.findall(packet.get_object().get_data()[:1_000_000].decode("utf-8", "replace")))
    pages = [reader.pages[index].extract_text() or "" for index in range(min(2, len(reader.pages)))]
    evidence["first"], evidence["second"] = (pages + ["", ""])[:2]


def _read_docx(path: Path, evidence: Dict[str, Any]) -> None:
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile

    evidence["first"] = extract_docx_preview_text(path).lstrip()
    with ZipFile(path) as archive:
        if "docProps/core.xml" not in archive.namelist():
            return
        core = ET.fromstring(read_unpacked_xml(archive, "docProps/core.xml", DOCUMENT_TEXT_XML_BYTES, format_name="DOCX"))
    values = {node.tag.rsplit("}", 1)[-1]: node.text or "" for node in core}
    evidence["titles"].append(values.get("title"))
    evidence["authors"].append(values.get("creator", ""))
    evidence["metadata"] = " ".join(values.get(key, "") for key in ("title", "subject", "description", "identifier", "keywords"))


def _read_html(path: Path, evidence: Dict[str, Any]) -> None:
    from bs4 import BeautifulSoup

    with open(path, "rb") as source:
        soup = BeautifulSoup(source.read(_HTML_BYTES), "html.parser")
    for tag in soup.find_all("meta"):
        name = str(tag.get("name") or tag.get("property") or "").lower()
        content = str(tag.get("content") or "")
        if name in {"citation_title", "dc.title", "og:title"}:
            evidence["titles"].append(content)
        elif name in {"citation_author", "dc.creator", "author"}:
            evidence["authors"].append(content)
        elif name in {"citation_doi", "citation_arxiv_id", "dc.identifier", "citation_date", "citation_publication_date", "dc.date"}:
            evidence["metadata"] += (" arXiv:" if "arxiv" in name else " ") + content
    if soup.title:
        evidence["titles"].append(soup.title.get_text(" ", strip=True))
    for tag in soup(["script", "style", "noscript", "title", "nav"]):
        tag.decompose()
    for heading in soup.find_all("h1")[:3]:
        evidence["titles"].append(heading.get_text(" ", strip=True))
    evidence["first"] = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())


# ---- comparable forms --------------------------------------------------


def _plain(value: Any) -> str:
    """Without accents and ligatures, in the original case."""
    text = unicodedata.normalize("NFKD", value if isinstance(value, str) else "")
    return "".join(char for char in text if not unicodedata.combining(char))


def _letters(value: Any) -> str:
    """Letters and digits only, so that line breaks, hyphens and punctuation do not matter."""
    return "".join(char for char in _plain(value).casefold() if char.isalnum())


def _words(value: Any) -> List[str]:
    return re.findall(r"\w+", _plain(value).casefold())


def _dois(text: str) -> set:
    return {doi.casefold().rstrip(".,;:)]'") for doi in _DOI.findall(text)}


def _arxiv_ids(text: str) -> set:
    return {found.casefold() for found in _ARXIV.findall(text)}


class _Page(NamedTuple):
    letters: str
    line_starts: frozenset
    line_ends: frozenset
    words: List[str]
    vocabulary: frozenset
    lines: List[str]

    @classmethod
    def of(cls, text: str) -> "_Page":
        letters, starts, ends = "", set(), set()
        lines = [own for line in text.splitlines() if (own := _letters(line))]
        for own in lines:
            starts.add(len(letters))
            letters += own
            ends.add(len(letters))
        words = _words(text)
        return cls(letters, frozenset(starts), frozenset(ends), words, frozenset(words), lines)

    def title(self, title: str) -> Optional[str]:
        """'start' if the title begins a line, 'inside' if it stands within one."""
        found, position = None, self.letters.find(title)
        while position >= 0:
            whole = position in self.line_starts
            if whole and (len(title) >= _SHORT_TITLE or position + len(title) in self.line_ends):
                return "start"
            if len(title) >= _SHORT_TITLE:
                found = "inside"
            position = self.letters.find(title, position + 1)
        return found

    def similar(self, words: List[str]) -> bool:
        if len(words) < 4 or sum(word in self.vocabulary for word in words) < 0.75 * len(words):
            return False
        return any(SequenceMatcher(None, words, self.words[start:start + len(words)], autojunk=False).ratio() >= 0.8
                   for start in range(max(1, len(self.words) - len(words) + 1)))


class _File:
    def __init__(self, evidence: Dict[str, Any]):
        first = evidence["first"]
        self.has_text = len(_letters(first)) >= 40 or bool(evidence["titles"])
        self.titles = [_Page.of(title.replace("\n", " ")) for title in evidence["titles"]]
        self.start = _Page.of(first[:_TITLE_AREA])
        self.second = _Page.of(evidence["second"])
        # What can be the file's own title: its first long line and the titles in its metadata.
        first_long = [line for line in self.start.lines if len(line) >= _SHORT_TITLE][:1]
        self.own_titles = first_long + [page.letters for page in self.titles if len(page.letters) >= _SHORT_TITLE]
        self.names = _plain(" ".join([first, *evidence["authors"]]))
        self.names_nearby = self.names + " " + _plain(evidence["second"])
        self.own_dois = _dois(evidence["metadata"])
        self.dois = self.own_dois | _dois(first)
        # The stamp on the first page names the paper itself.
        self.own_arxiv = _arxiv_ids(evidence["metadata"]) | _arxiv_ids(first[:_TITLE_AREA])
        self.years = {int(year) for year in _YEAR.findall(first + " " + evidence["metadata"])}


class _Reference:
    def __init__(self, reference: Dict[str, Any]):
        cited = reference.get("cited_metadata")
        sources = [reference, cited if isinstance(cited, dict) else {}]

        def values(*keys: str) -> List[Any]:
            return [source[key] for source in sources for key in keys if source.get(key)]

        titles = [title for title in values("title", "verified_title") if isinstance(title, str)]
        self.titles = [(_letters(title), _words(title)) for title in dict.fromkeys(titles) if len(_letters(title)) >= 5]
        self.uid = reference["ref_uid"]
        surnames = {surname for authors in values("authors", "verified_authors") for surname in _surnames(authors)}
        self.names = _any_name(surnames) if surnames else None
        self.years = {int(year) for value in values("year", "verified_year") for year in _YEAR.findall(str(value))}
        links = " ".join(str(value) for value in values("doi", "verified_doi", "cited_url", "url", "verified_url", "arxiv_id"))
        links += "".join(f" arXiv:{value}" for value in values("arxiv_id", "verified_arxiv_id"))
        self.dois = {doi for doi in _dois(links) if not doi.startswith("10.48550/")}
        self.arxiv = _arxiv_ids(links)


def _surnames(authors: Any) -> Iterable[str]:
    for author in [authors] if isinstance(authors, (str, dict)) else authors if isinstance(authors, list) else []:
        if isinstance(author, dict):
            author = author.get("familyName") or author.get("family") or author.get("name")
        name = _plain(author).strip()
        parts = (name.split(",")[0] if "," in name else name).split()
        while len(parts) > 1 and parts[-1].casefold().rstrip(".") in {"jr", "sr", "ii", "iii"}:
            parts.pop()
        if parts and len(parts[-1].strip(".")) >= 2 and name.casefold() not in {"et al", "et al.", "others"}:
            yield parts[-1]


def _any_name(surnames: Iterable[str]) -> re.Pattern:
    names = sorted({form for name in surnames for form in (name, name.upper())})
    return re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, names))})(?!\w)")


# ---- the decision ------------------------------------------------------


class _Finding(NamedTuple):
    uid: str
    certain: bool
    identified: bool
    title: str
    reason: str


def _judge(file: _File, reference: _Reference) -> Optional[_Finding]:
    place, title = None, ""
    for letters, words in reference.titles:
        if file.start.title(letters) == "start" or any(page.title(letters) == "start" for page in file.titles):
            if place != "start" or len(letters) > len(title):
                place, title = "start", letters
        elif place is None and (file.start.title(letters) or file.second.title(letters) or file.start.similar(words)
                                or any(page.title(letters) or page.similar(words) for page in file.titles)):
            place, title = "similar", letters

    # The other way round: extraction can leave the whole citation in the title of the reference.
    wrapped = next((own for own in file.own_titles for letters, _ in reference.titles if own in letters), "") if place is None else ""
    title = title or wrapped

    identifier = "DOI" if file.dois & reference.dois else "arXiv ID" if file.own_arxiv & reference.arxiv else None
    own = bool(file.own_dois & reference.dois) or identifier == "arXiv ID"
    author = bool(place and reference.names and reference.names.search(file.names))
    year = any(abs(ours - theirs) <= 1 for ours in reference.years for theirs in file.years)

    def finding(certain: bool, reason: str) -> _Finding:
        return _Finding(reference.uid, certain, bool(identifier), title, reason)

    if identifier:
        if title or (own and not file.has_text):
            return finding(True, f"The {identifier} and the title match." if title else f"The {identifier} matches.")
        return finding(False, f"The {identifier} matches, but the title was not found at the start of the file.")
    if place == "start":
        if file.dois and reference.dois:
            return finding(False, "The title matches, but the file names a different DOI.")
        if reference.names and not author:
            return finding(False, "The title matches, but no author of this reference was found in the file.")
        if reference.years and file.years and not year:
            return finding(False, "The title matches, but the year does not.")
        if not reference.names and not year:
            return finding(False, "The title matches, but neither an author nor a year confirms it.")
        return finding(True, "Title and author match." if author else "Title and year match.")
    if place and reference.names and reference.names.search(file.names_nearby):
        return finding(False, "The file has a similar title and names an author of this reference.")
    if wrapped:
        return finding(False, "The reference contains the title of this file.")
    return None


def comparable(references: Iterable[Any]) -> List[_Reference]:
    """The references in the form that match_reference() compares, to be built once for all files."""
    return [_Reference(row) for row in references if isinstance(row, dict) and row.get("ref_uid")]


def match_reference(evidence: Dict[str, Any], references: List[_Reference]) -> Dict[str, Any]:
    """'assigned' or 'uncertain' with one candidate, 'several' with more, or 'none'; always with a reason."""
    file = _File(evidence)
    findings = [found for reference in references if (found := _judge(file, reference))]
    certain = _without_outdone([found for found in findings if found.certain])
    if len(certain) == 1:
        return _result("assigned", certain[0].reason, certain)
    if certain:
        return _result("several", "Several references match this file.", certain)
    # A title says more about the file than the DOI of a work that it may only cite.
    possible = [found for found in findings if found.title] or findings
    if len(possible) == 1:
        return _result("uncertain", possible[0].reason, possible)
    if possible:
        return _result("several", "Several references could match this file.", possible)
    if not evidence["readable"]:
        return _result("none", "The file could not be read.", [])
    if not file.has_text:
        return _result("none", "The file has no readable text, for example because it is a scan.", [])
    return _result("none", "No reference with this title or identifier was found.", [])


def _without_outdone(findings: List[_Finding]) -> List[_Finding]:
    """Drop a match by title if another one covers that title and has the identifier or the longer title."""
    def outdone(one: _Finding) -> bool:
        return not one.identified and any(
            other.title.startswith(one.title) and (other.identified or len(other.title) > len(one.title))
            for other in findings if other is not one)

    return [found for found in findings if not outdone(found)]


def _result(state: str, reason: str, findings: List[_Finding]) -> Dict[str, Any]:
    return {"state": state, "reason": reason, "candidates": [found.uid for found in findings]}
