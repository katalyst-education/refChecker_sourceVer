"""Assign an attached reference file to the reference it belongs to.

Uses only the metadata and the start of the file: no network, no LLM, and
nothing here takes part in the verification. A file is assigned only if it is
the cited work itself: the title of the reference is the file's own title, an
identifier or an author next to it agrees, and the file looks like a
publication. A printed web page shows its title anywhere, so that its file name
with author, year and title and the address of the site count instead. What belongs to a work, such as a supplement, a peer review file
or a correction, carries the same title and authors and is at most suggested,
like a title that merely occurs. The reason is always reported.
"""

import re
import unicodedata
from difflib import SequenceMatcher
from functools import cached_property
from html import unescape
from itertools import islice
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from .docx_text import extract_docx_preview_text
from .document_xml import DOCUMENT_TEXT_XML_BYTES, read_unpacked_xml

# Increase it when file_evidence() reads something else; stored evidence is then read again.
EVIDENCE_VERSION = 4
_TITLE_AREA = 1500  # Characters in which a paper prints its own title.
_TITLE_LINES = 10  # Lines above the title: journal, volume, article type.
_BYLINE = 400  # Characters next to the title in which its authors stand.
_FIRST_PAGE = 4000
_FOOT = 500
_FRONT_PAGES = 8  # In which a book has cover, title page and imprint.
_COVER = 600  # Characters; a page with fewer belongs to the front matter.
_BOOK_PAGES = 49  # With fewer pages, a file with the imprint of a book is a sample or its front matter.
_HTML_BYTES = 2 * 1024 * 1024
_SHORT_TITLE = 20  # Letters and digits; shorter titles are often mere terms.
_SHORT_TITLE_LINES = 4
_COMPARED_WORDS = 40
_COMPARED_LETTERS = 500
_LINES_ABOVE = 5  # On a web page.
_READABLE = 40  # Letters; with fewer the file is a scan or empty.
_DOI = re.compile(r"10\.\d{4,9}/[^\s\"<>{}|\\^]+", re.IGNORECASE)
_PAGES_OF_DOI = {"full", "htm", "html", "pdf", "epdf", "abstract", "meta"}  # Publishers' addresses continue after the DOI.
_ARXIV = re.compile(r"(?:arxiv[:.]\s*|arxiv\.org/(?:abs|pdf|html)/)(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})", re.IGNORECASE)
_ARXIV_STAMP = re.compile(r"arxiv:\S+\s*\[[a-z-]+(?:\.[a-z-]+)?\]", re.IGNORECASE)  # Printed on the first page of a preprint.
_ARXIV_FILE = re.compile(r"(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)
_YEAR = re.compile(r"(?<![\d.])(?:19|20)\d{2}(?!\d|\.\d)")
# At the beginning of a line, as a heading or in front of the title it is about.
_ABOUT_ANOTHER_WORK = re.compile(
    r"^[^\w\n]*(?:(?:publisher'?s?|author'?s?|editorial) )?(?:errat(?:um|a)|corrigend(?:um|a)|addend(?:um|a)|additions? (?:to|and corrections?)|corrections?(?:of|to)?|withdraw(?:n|al)|retraction(?:of)?|retracted|(?:notice of )?retraction|retract and replace|expression of concern"
    r"|supplement(?:ary|al)? (?:materials?|information|data)|comment(?:s|ary)? (?:on|to)|invited (?:commentary|discussion)|commentaire sur|leserbriefe? (?:zu|an)|(?:in )?reply|response to|rejoinder|book reviews?|letters? to the editor"
    r"|(?:reviews?|discussion) of(?=[^\w\n]*$)"  # Followed by more, it is a journal: "Review of Scientific Instruments".
    r"|berichtigung|richtigstellung|korrektur|rezension(?:en)?|buchbesprechung(?:en)?|review essay|essay review|kommentar|erwiderung|stellungnahme zu"
    r"|rectificatif|comptes? rendus?|reponse a|correccion(?:es)?|fe de erratas|respuesta a|resenas?|recensioni?|recensione)\b", re.IGNORECASE | re.MULTILINE)
_SUPPLEMENT_WORDS = (
    r"(?:supplement(?:ary|al)?\s*(?:online\s*)?(?:materials?|information|data|appendi(?:x|ces)|figures?|tables?|texts?|notes?|methods?|files?|results?|contents?)\b"
    r"|supporting\s*(?:online\s*)?(?:information|materials?)\b|\bSI\s*appendix\b|statistical analysis plan\b"
    r"|zusatz(?:liches\s*)?material(?:ien)?\b|erganzende[sn]?\s*(?:material(?:ien)?|informationen|angaben)\b"
    r"|(?:materiel|informations?)\s*supplementaires?\b|(?:material|informacion)\s*(?:suplementari[ao]|complementari[ao]|adicional)\b)(?!\s+(?:is|are|can|may|contains?|accompan\w+|for this|associated)\b)")  # Not where an article mentions its supplement.
_APPENDIX_WORDS = r"(?:(?:internet|web)\s*)?appendi(?:x|ces)|anhang|annexe?s?|anexos?|online\s*resource\s*\d+|prisma\b[^\n]{0,20}\bchecklist"
_SUPPLEMENT_NAMED = re.compile(_SUPPLEMENT_WORDS, re.IGNORECASE)
# PDF text can lack the spaces between words.
_SUPPLEMENT = re.compile(
    rf"^[^\w\n]*(?:\d{{1,4}}[^\w\n]*)?(?:(?:on-?line|electronic|web|data)\s*)*(?:{_SUPPLEMENT_WORDS}|supplements?\s*(?:to\b|for\b|:|$)|(?:{_APPENDIX_WORDS})\b|additional\s*files?\b)"
    r"|^[^\w\n]*S-?1[ \t]*$", re.IGNORECASE | re.MULTILINE)  # Page "S1".
# After the title, articles say where their supplement is; a supplement has a heading or shows its content.
_SUPPLEMENT_BELOW = re.compile(
    rf"^[^\w\n]*(?:(?:on-?line|electronic|web|data)\s*)*(?:{_SUPPLEMENT_WORDS}|supplement|{_APPENDIX_WORDS})[^\w\n]*(?:\d{{1,4}}[^\w\n]*)?$|\blegends?\s*(?:for|to|of)\s*supp"
    r"|^[^\w\n]*(?:supplement\w*\s*)?(?:fig(?:ure|\.)?|table|text|movie)\s*S\s?\d+\s*[.:|]|^[^\w\n]*S-?1[ \t]*$", re.IGNORECASE | re.MULTILINE)
_PEER_REVIEW_WORDS = r"(?:peer\s*)?review[\s_]*(?:file|history|timeline|form)|peer\s*review\s*(?:reports?|comments?)|(?:reviewers?|referees?)[’']?s?[’']?[\s_]*(?:comments?|reports?)"
_PEER_REVIEW = re.compile(
    rf"^[^\w\n]*(?:(?:{_PEER_REVIEW_WORDS})\b(?!: *\w)|review\s*timeline\b|(?:reviewers?|referees?)\s*#?\s*\d+\b|decision letter\b|author'?s?'? response\b|(?:response|reply) to (?:the )?(?:reviewers?|referees?)\b|reporting summary\b)|\bcommitted to open peer review\b",
    re.IGNORECASE | re.MULTILINE)
_PEER_REVIEW_FILE = re.compile(rf"{_PEER_REVIEW_WORDS}|reporting.?summary", re.IGNORECASE)
# Names that publishers give to supplements: MOESM1_ESM, mmc1, x.sapp, x_si_001, x-s001, DataSheet1, sj-pdf-1-x.
_SUPPLEMENT_FILE = re.compile(
    r"moesm\d|(?<![a-z])(?:esm|sapp|appendix|si|anhang|zusatzmaterial)(?![a-z])|^mmc\d|[._-]si[._-]?\d|[._-]s\d{3,4}(?!\d)|^sj-[a-z]+-\d+-|^(?:data_?sheet|presentation|table|image)_?\d"
    r"|(?<![a-z])supp(?:l(?:ement(?:ary|al|s)?)?)?(?![a-z])|supporting.?information|additional.?file", re.IGNORECASE)
# A correction or retraction can lack such a heading, but says what it does.
_CORRECTS = re.compile(
    r"\boriginal(?:ly)?\s+(?:published\s+|online\s+)*(?:version|article|paper|publication)\b(?=[^.]{0,120}\b(?:errors?|mistakes?|incorrect\w*|wrong\w*|correct(?:ed|ion)|missed|omitted|inadvertent\w*|updated)\b)"
    r"|\bauthors?\s+(?:would\s+like\s+to\s+|wish\s+to\s+|sincerely\s+)?(?:apologi[sz]e|regret)\b|\bapologi[sz]e\s+for\s+(?:the|this|these|any)\s+(?:errors?|mistakes?|inconvenience|oversight|confusion)"
    r"|\b(?:publisher|editors?|authors?|journal)\s+(?:has|have)\s+retracted\b", re.IGNORECASE)
_FILE_ABOUT_ANOTHER_WORK = re.compile(
    r"(?<![a-z])(?:errat(?:um|a)|corrigend(?:um|a)|correction|retraction|book.?review|rezension|comment(?:ary)?.?on|kommentar|reply.?to)(?![a-z])|^reviews?.of(?![a-z])", re.IGNORECASE)
_REVIEWED_BY = re.compile(r"\b(?:[Rr]eviewed by|REVIEWED BY)\W+[^\W\d_a-z]")  # A name follows.
# What a review tells about the book or film below its title.
_REVIEWED_PRODUCT = re.compile(
    r"[£$€]\s?\d|\b(?:EUR|USD|GBP|CHF)\s?\d|\b\d{3,4}\s*(?:pp|pages|seiten)\b|\b(?:bibliographical details|bibliogra(?:f|ph)ische angaben|written and directed by|hosted by)\b",
    re.IGNORECASE)
_EDITED_BY = re.compile(r"\bedited by\b", re.IGNORECASE)
_CHAPTER = re.compile(r"^[^\w\n]*(?:chapter|kapitel)\s+(?:\d+|[ivx]+)\b", re.IGNORECASE | re.MULTILINE)
_CONTENTS = re.compile(r"^[^\w\n]*(?:table of )?contents\b|^[^\w\n]*inhalt(?:sverzeichnis)?\b", re.IGNORECASE | re.MULTILINE)  # Of a whole book.
_CONTENTS_ALONE = re.compile(r"^[^\w\n]*(?:(?:table of )?contents|inhalt(?:sverzeichnis)?|table des matieres|indice)[^\w\n]*$", re.IGNORECASE | re.MULTILINE)
_BLANK_LINES = re.compile(r"\n\s+")
# What follows such a line are other works.
_OTHER_WORKS = re.compile(r"^[^\w\n]*(?:you may also like|see also|refers to|(?:see )?related (?:research |original )?articles?|also (?:in|by)\b[^\n]{0,40}|other (?:titles|books)\b[^\n]{0,40}|by the same author|in derselben reihe|weitere titel\b[^\n]{0,40}|(?:linked|related|similar|recommended) (?:articles?|content|papers?|works?)|recommended for you|more from"
                          r"|data (?:and (?:code|materials?) )?availability|availability of data[^\n]*|data ?sets?|references|bibliography|literatur(?:verzeichnis)?)[^\w\n]*$", re.IGNORECASE | re.MULTILINE)
_BODY_BEGINS = re.compile(r"\b(?:abstract|summary|zusammenfassung|keywords|introduction|einleitung)\b", re.IGNORECASE)
# A supplement often repeats title and authors of the article, but not these.
_PUBLICATION = re.compile(r"\b(?:abstract|summary|zusammenfassung|resumen|resume|keywords?|key words|introduction|einleitung"
                          r"|received|accepted|published|publishers?|press|verlag|edition|auflage|copyright|isbn|issn)\b|©", re.IGNORECASE)
_CITATION = re.compile(r"[^\W\d_]+(?:,? (?:and|&|und) [^\W\d_]+)?(?: et al\.?)?,? \((?:19|20)\d{2}[a-z]?\)|[^\W\d_]+ et al\b", re.IGNORECASE)
_TITLE_ENDS = re.compile(r"\d{0,2}[\s.,?!*†‡§¶\"'”’»)]*")
_TITLE_CONTINUES = re.compile(r"\s*[:–—-]|[^\w\n]*\n[^\w\n]*(?:(?:part|volume|vol\.|book|teil|band|tome?|parte)\s+)?(?:\d{1,2}|[IVX]{1,4})[^\w\n]*(?:\n|$)", re.IGNORECASE)
_LATER_EDITION = re.compile(r"\b(?:[2-9]|1\d)(?:nd|rd|th)\s+(?:\w+\s+)?ed(?:ition|\.)|\b(?:second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|revised|new)\s+edition\b"
                            r"|\b(?:[2-9]|1\d)\.\s*(?:\w+\s+){0,3}(?:auflage|aufl\.|ed(?:ition|icion)\b)|\b[2-9]e edition\b", re.IGNORECASE)
_IN_BOOK = re.compile(r"\bIn:\s[^\n]*(?:\n[^\n]*){0,3}\Z")
_TRANSLITERATED = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ø": "oe", "ß": "ss"})


# ---- what a file says about itself -------------------------------------


def unreadable_evidence(kind: str) -> Dict[str, Any]:
    return {"version": EVIDENCE_VERSION, "readable": False, "kind": kind, "name": "", "titles": [], "authors": [],
            "metadata": "", "dates": "", "first": "", "foot": "", "second": "", "part": False}


def file_evidence(path: Path, kind: str, filename: str) -> Dict[str, Any]:
    """Titles, authors, identifiers and the first text of a file. Never raises for a damaged file."""
    evidence = {**unreadable_evidence(kind), "readable": True, "name": Path(filename).stem[:200]}
    try:
        {"pdf": _read_pdf, "docx": _read_docx, "html": _read_html}[kind](path, evidence)
    except Exception:  # Parsers of foreign files fail in many ways; the file stays attached.
        evidence["readable"] = False
    stem = _ARXIV_FILE.fullmatch(Path(filename).stem)
    if stem:
        evidence["metadata"] += " arXiv:" + stem.group(1)
    evidence["titles"] = [unescape(str(title))[:500] for title in evidence["titles"] if str(title or "").strip()][:20]
    evidence["authors"] = [str(author)[:500] for author in evidence["authors"][:50]]
    if kind == "pdf":  # Often names journal, year and DOI.
        evidence["foot"] = evidence["first"][_FIRST_PAGE:][-_FOOT:]
    evidence["first"] = evidence["first"][:_FIRST_PAGE]
    evidence["second"] = evidence["second"][:_FIRST_PAGE]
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
    pages = (page.extract_text() or "" for page in islice(reader.pages, _FRONT_PAGES))
    first = next(pages, "")
    is_book = len(first) < _COVER
    if is_book:
        front = [first, *pages]
        evidence["part"] = _is_part_of_a_book(front, len(reader.pages))
        pages = iter(front[1:])
    while len(first) < _COVER and (page := next(pages, None)) is not None:
        first += "\n" + page
    evidence["first"], evidence["second"] = first, next(pages, "")
    if is_book:  # The page with the ISBN also names the DOI of the book, and sometimes those of other editions.
        imprint = next((page for page in [first, evidence["second"], *pages] if re.search(r"\bISBN\b", page)), "")
        found = _dois(imprint)
        if len(found) == 1:
            evidence["metadata"] += " " + " ".join(found)
        elif found:
            evidence["first"], evidence["second"] = _DOI.sub(" ", first), _DOI.sub(" ", evidence["second"])


def _is_part_of_a_book(front: List[str], count: int) -> bool:
    """Only the front matter or a sample: there are few pages, or the contents go on after the last one."""
    if not any(re.search(r"\bISBN\b", page) for page in front):
        return False
    start = next((number for number, page in enumerate(front) if _CONTENTS_ALONE.search(_plain(page))), len(front))
    listed = [int(number) for page in front[start:] for number in re.findall(r"[^\d\n](\d{1,4})[ \t]*$", page, re.MULTILINE)]
    return count < _BOOK_PAGES or sum(count < number < 1900 for number in listed) >= 3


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
    names = {str(tag.get("name") or "").lower() for tag in soup.find_all("meta")}
    is_chapter = "citation_inbook_title" in names
    is_book = "citation_isbn" in names and not is_chapter or bool(soup.find("meta", property="og:type", content=re.compile("^book", re.IGNORECASE))) or bool(
        soup.find("meta", attrs={"name": re.compile(r"^dc\.type$", re.IGNORECASE)}, content=re.compile(r"^text\.book$", re.IGNORECASE)))
    page_titles = []
    for tag in soup.find_all("meta"):
        name = str(tag.get("name") or tag.get("property") or "").lower()
        content = str(tag.get("content") or "")
        if name in {"citation_title", "dc.title"}:
            evidence["titles"].append(content)
        elif name == "og:title":
            page_titles.append(content)
        elif name in {"citation_author", "dc.creator", "author"}:
            evidence["authors"].append(content)
        elif name in {"citation_date", "citation_publication_date", "dc.date"}:
            evidence["dates"] += " " + content[:40]
        elif name in {"citation_doi", "citation_arxiv_id", "dc.identifier"}:
            evidence["metadata"] += (" arXiv:" if "arxiv" in name else " ") + content
    if soup.title:
        page_titles.append(soup.title.get_text(" ", strip=True))
    for tag in soup(["script", "style", "noscript", "title", "nav"]):
        tag.decompose()
    heading = soup.find("h1")
    if heading:
        evidence["titles"].append(heading.get_text(" ", strip=True))
    # "Title | Journal" is only needed if the page does not say more clearly what it is.
    evidence["titles"] = evidence["titles"] or [title.split(" | ")[0] for title in page_titles]
    evidence["first"] = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    # The page of a publisher or shop about a book; the page of a chapter names the book as well.
    evidence["part"] = is_book or not is_chapter and bool(re.search(r"\bISBN\b", evidence["first"][:_FIRST_PAGE]))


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


def _name_words(value: Any) -> List[str]:
    """Words as they appear in file names, where Molekül can be Molekuel or Molekul."""
    text = _plain((value if isinstance(value, str) else "").translate(_TRANSLITERATED)).casefold()
    return re.findall(r"[^\W_]+", re.sub(r"(?<=[aou])e", "", text))


def _contains(words: List[str], part: List[str]) -> bool:
    return bool(part) and any(words[start:start + len(part)] == part for start in range(len(words) - len(part) + 1))


def _without_page(doi: str) -> str:
    for _ in range(3):
        start, _, end = doi.rpartition("/")
        if end not in _PAGES_OF_DOI or "/" not in start:
            break
        doi = start
    return doi


def _dois(text: str) -> set:
    """DOIs in a text. An arXiv DOI names a preprint, whose published version has another one."""
    found = {_without_page(doi.casefold().rstrip(".,;:)]'")) for doi in _DOI.findall(text)}
    return {doi for doi in found if not doi.startswith("10.48550/")}


def _years(text: str) -> set:
    return {int(year) for year in _YEAR.findall(text)}


def _arxiv_ids(text: str) -> set:
    return {found.casefold() for found in _ARXIV.findall(text)}


# Where the title of a reference stands, best first: the file's own title, the beginning of its own title,
# in lines of its own further down, or somewhere in the text.
_KINDS = ("own", "longer", "line", "inside")


class _Place(NamedTuple):
    kind: str
    before: str
    after: str


class _Text:
    """A text with its letters, from which positions lead back to the text."""

    def __init__(self, text: str):
        self.plain = _plain(text)
        letters, self.origin, self.lines = [], [], {}
        new_line = True
        for position, char in enumerate(self.plain):
            if char == "\n":
                new_line = True
            for letter in char.casefold():
                if letter.isalnum():
                    if new_line:
                        self.lines[len(letters)] = len(self.lines)
                        new_line = False
                    letters.append(letter)
                    self.origin.append(position)
        self.letters = "".join(letters)

    def shows(self, title: str) -> bool:
        """Does the text print the title, rather than only mention the work?"""
        begins = _BODY_BEGINS.search(self.plain)
        at = self.letters.find(title)
        while at >= 0:
            start = self.origin[at]
            # "In: Title of the book" on the page of a chapter only names the book.
            if (at in self.lines or not begins or start < begins.start()) and not _IN_BOOK.search(self.plain[max(0, start - 500):start]):
                return True
            at = self.letters.find(title, at + 1)
        return False

    def find(self, title: str) -> Optional[_Place]:
        """The best place of a title. In the text of a PDF it can come after everything else on the page."""
        short = len(title) < _SHORT_TITLE
        best, at = None, self.letters.find(title)
        while at >= 0:
            start, end = self.origin[at], self.origin[at + len(title) - 1] + 1
            line_end = self.plain.find("\n", end)
            rest = self.plain[end:line_end if line_end >= 0 else None]
            place = _Place("inside", self.plain[:start], self.plain[end:])
            if at in self.lines and not _OTHER_WORKS.search(place.before):
                top = self.lines[at] < (_SHORT_TITLE_LINES if short else _TITLE_LINES) and not _BODY_BEGINS.search(place.before)
                complete = _TITLE_ENDS.fullmatch(rest) and not _TITLE_CONTINUES.match(self.plain, end)
                place = place._replace(kind=("own" if complete else "longer") if top else "line" if complete else "inside")
            if place.kind == "own":
                return place
            if self.origin[at] >= _TITLE_AREA and place.kind != "line":
                place = None
            # A short title within a line is just a phrase.
            if place and not short and (best is None or _KINDS.index(place.kind) < _KINDS.index(best.kind)):
                best = place
            at = self.letters.find(title, at + 1)
        return best


class _File:
    def __init__(self, evidence: Dict[str, Any]):
        first = _BLANK_LINES.sub("\n", evidence["first"])
        self.first = _Text(first)
        self.is_page = evidence["kind"] == "html"
        self.is_part = evidence["part"]
        self.plain_text = "\n".join([first, evidence["foot"], evidence["second"]]).casefold()
        self.name = evidence["name"]
        self.name_words = _name_words(self.name)
        self.name_years = _years(self.name)
        self.titles = _plain("\n".join(evidence["titles"]))
        # The metadata of a PDF or DOCX often still describe the document it was made from.
        self.declared = [title for title in (_Text(title.replace("\n", " ")) for title in evidence["titles"])
                         if self.is_page or len(self.first.letters) < _READABLE or self.first.shows(title.letters)]
        self.second = _Text(_BLANK_LINES.sub("\n", evidence["second"]))
        # A web page names its title; what stands in its text are mostly links to other articles.
        self.text_has_title = not (self.is_page and self.declared)
        self.has_text = len(self.first.letters) >= _READABLE
        foot = evidence["foot"]
        self.is_publication = self.is_page or not self.has_text or bool(_PUBLICATION.search("\n".join([self.first.plain, foot, self.second.plain])))
        self.words = _words(first[:_TITLE_AREA])
        self.vocabulary = frozenset(self.words)
        self.authors = _plain(" ; ".join(evidence["authors"]))
        self.own_dois = _dois(evidence["metadata"])
        self.dois = self.own_dois | _dois(first) | _dois(foot)
        printed = _DOI.search(first + "\n" + foot)
        self.first_doi = _dois(printed.group()) if printed else set()
        self.own_arxiv = _arxiv_ids(evidence["metadata"] + " " + " ".join(_ARXIV_STAMP.findall(first)))
        self.arxiv = self.own_arxiv | _arxiv_ids(first)
        self.own_years = _years(evidence["dates"])
        self.years = _years(_CITATION.sub(" ", first + "\n" + foot)) | self.own_years
        # What can be the file's own title: its first long line and the declared titles.
        long_lines = [line for line in map(_letters, first[:_TITLE_AREA].splitlines()) if len(line) >= _SHORT_TITLE][:1]
        self.own_titles = (long_lines if self.text_has_title else []) + [
            title.letters for title in self.declared if len(title.letters) >= _SHORT_TITLE]

    def place(self, title: str) -> Optional[_Place]:
        in_text = self.first.find(title)
        # What stands around the title on the page also counts if the metadata name it.
        before, after = in_text[1:] if in_text else self._around(title)
        found = [text.find(title) for text in self.declared]
        found = [place and place._replace(before=before, after=after) for place in found]
        if in_text and not self.text_has_title:
            in_text = in_text._replace(kind="inside")
        return min((place for place in [*found, in_text] if place), key=lambda place: _KINDS.index(place.kind), default=None)

    def _around(self, title: str) -> Tuple[str, str]:
        at = self.first.letters.find(title)
        if at < 0:
            return "", self.first.plain
        return self.first.plain[:self.first.origin[at]], self.first.plain[self.first.origin[at + len(title) - 1] + 1:]

    @cached_property
    def corrects(self) -> bool:
        return bool(_CORRECTS.search(self.first.plain + "\n" + self.second.plain))

    @cached_property
    def _lines_like_names(self) -> List[str]:
        """The first page in the form of _Reference.named_by()."""
        return [line for line in ("".join(_name_words(line)) for line in self.first.plain.splitlines()) if line]

    def has_line(self, title: str) -> bool:
        """Does the title fill lines of its own, rather than stand in a sentence?"""
        lines = self._lines_like_names
        return any("".join(lines[start:end]) == title for start, line in enumerate(lines) if title.startswith(line)
                   for end in range(start + 1, min(start + 7, len(lines) + 1)))

    def similar(self, words: List[str]) -> bool:
        words = words[:_COMPARED_WORDS]
        if len(words) < 4 or sum(word in self.vocabulary for word in words) < 0.75 * len(words):
            return False
        matcher = SequenceMatcher(None, b=words, autojunk=False)
        for start in range(max(1, len(self.words) - len(words) + 1)):
            if self.words[start] not in words:
                continue
            matcher.set_seq1(self.words[start:start + len(words)])
            if matcher.quick_ratio() >= 0.8:
                return matcher.ratio() >= 0.8
        return False


class _Reference:
    def __init__(self, reference: Dict[str, Any]):
        cited = reference.get("cited_metadata")
        sources = [reference, cited if isinstance(cited, dict) else {}]

        def values(*keys: str) -> List[Any]:
            return [source[key] for source in sources for key in keys if source.get(key)]

        self.uid = reference.get("ref_uid")
        titles = [title for title in values("title", "verified_title") if isinstance(title, str)]
        self.raw_titles = [title for title in dict.fromkeys(titles) if len(_letters(title)) >= 5]
        self.titles = [(_letters(title), _words(title)) for title in self.raw_titles]
        self.plain_titles = "\n".join(map(_plain, titles))
        surnames = [name for authors in values("authors", "verified_authors") for name in _surnames(authors)]
        self.surnames = {form for name in surnames for form in _spellings(name)}
        self.name_surnames = [_name_words(name) for name in surnames]
        # File names often leave out the subtitle.
        self.name_titles = [words for title in self.raw_titles for part in (title, re.split(r"[:.?!–—]\s", title)[0])
                            if len("".join(words := _name_words(part))) >= 4]
        # Footnote marks follow a name directly ("Example1", "Examplea,b"), other letters do not. PDF text can lack the space before it.
        self.names = re.compile(rf"(?:(?<![^\W\d_])|(?<=[a-z])(?=[A-Z]))(?:{'|'.join(map(re.escape, sorted(self.surnames)))})(?=[a-z][,*\d]|[\W\d_]|$)") if self.surnames else None
        self.years = _years(" ".join(str(value) for value in values("year", "verified_year")))
        links = " ".join(str(value) for value in values("doi", "verified_doi", "cited_url", "url", "verified_url", "arxiv_id"))
        links += "".join(f" arXiv:{value}" for value in values("arxiv_id", "verified_arxiv_id"))
        self.sites = {host.casefold() for host in re.findall(r"https?://(?:www\.)?([\w.-]+\.\w{2,})", links, re.IGNORECASE)
                      if not re.search(r"(?:^|\.)(?:doi|arxiv|handle)\.", host, re.IGNORECASE)}
        self.dois = _dois(links)
        self.arxiv = _arxiv_ids(links)

    def names_someone_in(self, text: str) -> bool:
        return bool(self.names and self.names.search(text))

    def named_by(self, file: "_File") -> List[str]:
        """The title, with and without subtitle, in a file name that also has an author and the year. In letters, longest first."""
        if not (self.years & file.name_years and any(_contains(file.name_words, name) for name in self.name_surnames)):
            return []
        return sorted(("".join(title) for title in self.name_titles if _contains(file.name_words, title)), key=len, reverse=True)

    def is_from(self, years: set) -> bool:
        """A preprint is often a year older than its publication."""
        return any(abs(ours - theirs) <= 1 for ours in self.years for theirs in years)


def _surnames(authors: Any) -> Iterable[str]:
    for author in [authors] if isinstance(authors, (str, dict)) else authors if isinstance(authors, list) else []:
        if isinstance(author, dict):
            author = author.get("familyName") or author.get("family") or author.get("name")
        name = author.strip() if isinstance(author, str) else ""
        if name.casefold().rstrip(".") in {"", "et al", "others"}:
            continue
        parts = (name.split(",")[0] if "," in name else name).split()
        # "Smith JA", "Smith Jr."
        while len(parts) > 1 and (re.fullmatch(r"[A-Z]{1,3}", parts[-1]) or parts[-1].casefold().rstrip(".") in {"jr", "sr", "ii", "iii"}):
            parts.pop()
        if parts and len(parts[-1].strip(".")) >= 2:
            yield parts[-1]


def _spellings(name: str) -> Iterable[str]:
    """Müller, Muller, Mueller and MUELLER are one name."""
    plain = _plain(name)
    for form in {plain, _plain(name.translate(_TRANSLITERATED)), re.sub(r"(?<=[aou])e", "", plain)}:
        yield from (form, form.upper())


# ---- the decision ------------------------------------------------------


class _Finding(NamedTuple):
    uid: str
    certain: bool
    identified: bool
    title: str
    reason: str


def _not_the_work(file: _File, reference: _Reference, place: Optional[_Place]) -> Optional[str]:
    """Why the file is probably something about the work or a part of it, although title and authors are the same."""
    before = place.before if place else file.first.plain[:_TITLE_AREA]
    after = place.after if place else ""
    if file.is_page:  # Menus and links surround the title.
        before = "\n".join(before.splitlines()[-_LINES_ABOVE:])
    begins = _BODY_BEGINS.search(after)
    title_block = "" if file.is_page else after[:min(_TITLE_AREA, begins.start() if begins else _TITLE_AREA)]
    declared = "\n".join(title.plain for title in file.declared)

    def says(pattern: re.Pattern, *texts: str) -> bool:
        """A work can have such a word in its own title."""
        return not pattern.search(reference.plain_titles) and any(pattern.search(text) for text in texts)

    if says(_PEER_REVIEW, before, title_block, declared) or says(_PEER_REVIEW_FILE, file.name, file.titles):
        return "This looks like a peer review file of this reference."
    if says(_SUPPLEMENT, before, declared) or says(_SUPPLEMENT_BELOW, title_block) or says(_SUPPLEMENT_NAMED, file.titles) or says(_SUPPLEMENT_FILE, file.name):
        return "This looks like a supplement to this reference."
    # Some journals name editor and reviewers of the paper itself.
    reviewed = _REVIEWED_BY.search(after[:_BYLINE]) and not _EDITED_BY.search(after[:_BYLINE])
    reviewed = reviewed or not file.is_page and _REVIEWED_PRODUCT.search(title_block[:_BYLINE])  # A shop also sells the book itself.
    if says(_ABOUT_ANOTHER_WORK, before, declared) or says(_FILE_ABOUT_ANOTHER_WORK, file.name) or file.corrects or reviewed:
        return "This looks like a comment, a correction or a review about this reference."
    if place and _CONTENTS_ALONE.search("\n".join(before.splitlines()[-2:])):
        return "This looks like the table of contents of this reference."
    contents = _CONTENTS.search(after[:_BYLINE])
    if (file.is_part or place and _CHAPTER.search("\n".join(before.splitlines()[-3:]))
            or _CHAPTER.search(after[:contents.start() if contents else _BYLINE])):
        return "This looks like only a part or a description of this reference."
    return None


def _judge(file: _File, reference: _Reference) -> Optional[_Finding]:
    places = [(letters, place) for letters, _ in reference.titles if (place := file.place(letters))]
    title, place = min(places, key=lambda found: (_KINDS.index(found[1].kind), -len(found[0])), default=("", None))
    # The other way round: extraction can leave the whole citation in the title of the reference.
    wrapped = "" if place else next((own for own in file.own_titles for letters, _ in reference.titles if own in letters), "")
    partly = bool(place) or bool(wrapped) or any(file.similar(words) or file.second.find(letters) for letters, words in reference.titles)

    identifier = "DOI" if file.dois & reference.dois else "arXiv ID" if file.arxiv & reference.arxiv else None
    # An identifier in the text can belong to a work that the file only cites.
    own_identifier = bool(file.own_dois & reference.dois or file.own_arxiv & reference.arxiv)
    after = place.after[:_BYLINE] if place else ""
    begins = _BODY_BEGINS.search(after)
    around = _CITATION.sub(" ", (place.before[-_BYLINE:] if place else "") + "\n" + (after[:begins.start()] if begins else after))
    author = reference.names_someone_in(around + " " + file.authors)

    def finding(certain: bool, reason: str) -> _Finding:
        return _Finding(reference.uid, certain, bool(identifier), title or wrapped or "".join(named[:1]), reason)

    if place and not identifier and len(place.before) >= _TITLE_AREA:
        place, partly = None, False  # Rather a work that the file cites.
    named = reference.named_by(file)
    if (identifier or place or named) and (other := _not_the_work(file, reference, place)):
        return finding(False, other)
    if (place or named) and file.own_dois and reference.dois and not own_identifier:
        return finding(False, "The title matches, but the file names a different DOI.")
    # Text order can put the title below the abstract, but there it can also be another work, so that the first DOI and an author must agree.
    printed = place and (place.kind == "own" or place.kind == "line" and (
        own_identifier or not _BODY_BEGINS.search(place.before) or author and file.first_doi & reference.dois))
    if identifier:
        if printed or wrapped or (own_identifier and partly):
            return finding(True, f"The {identifier} and the title match.")
        if own_identifier and not file.has_text:
            return finding(True, f"The {identifier} matches.")
        return finding(False, f"The {identifier} matches, but the title " + ("only partly does." if partly else "was not found at the start of the file."))

    if named and (place is None or place.kind != "own"):
        has_other_title = file.is_page and file.declared and not any(
            title in "".join(_name_words(declared.plain)) for declared in file.declared for title in named)
        is_from_site = any(site in file.plain_text for site in reference.sites)
        if is_from_site and file.is_publication and not has_other_title and any(map(file.has_line, named)):
            return _Finding(reference.uid, True, False, named[0], "The file name and the web page match.")
        return finding(False, "The file name fits, but the text of the file does not confirm it.")
    if place and place.kind == "own":
        year = reference.is_from(file.years)
        if file.dois and reference.dois:
            return finding(False, "The title matches, but the file names a different DOI.")
        if reference.names and not author:
            return finding(False, "The title matches, but no author of this reference stands next to it.")
        # Years further down usually belong to works that the file cites.
        years = _years(around) | file.own_years
        if reference.years and years and not reference.is_from(years):
            return finding(False, "The title matches, but the year does not.")
        if reference.years and file.years and not reference.years & file.years and _LATER_EDITION.search(place.before + "\n" + after):
            return finding(False, "The title matches, but this is another edition.")
        if not reference.names and not year:
            return finding(False, "The title matches, but neither an author nor a year confirms it.")
        if not year and not file.is_publication:
            return finding(False, "The title and an author match, but the file could be a supplement: it has no abstract, year or publisher.")
        return finding(True, "Title and author match." if author else "Title and year match.")
    if wrapped:
        return finding(False, "The reference contains the title of this file.")
    if partly and (author or reference.names_someone_in(file.first.plain + " " + file.second.plain)):
        return finding(False, "The file has a similar title and names an author of this reference.")
    return None


def comparable(references: Iterable[Any]) -> List[_Reference]:
    """The references in the form that match_reference() compares, to be built once for all files."""
    return [_Reference(row) for row in references if isinstance(row, dict) and row.get("ref_uid")]


def match_reference(evidence: Dict[str, Any], references: List[_Reference]) -> Dict[str, Any]:
    """'assigned' or 'uncertain' with one candidate, 'several' with more, or 'none'; always with a reason."""
    file = _File(evidence)
    findings = [found for reference in references if (found := _judge(file, reference))]
    certain = _without_outdone([found for found in findings if found.certain])
    if len(certain) == 1 and not certain[0].identified:
        versions = _versions(certain[0].uid, references)
        if len(versions) > 1:
            return {"state": "several", "reason": "The list has several versions of this work.", "candidates": versions}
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


def _numbers(words: List[str]) -> List[str]:
    """What tells the works of a series apart: "Report 2020", "Part II"."""
    return [word for word in words if word.isdigit() or re.fullmatch(r"[ivx]+", word)]


def _versions(uid: str, references: List[_Reference]) -> List[str]:
    """This reference and others of the same work, such as a conference and a journal version. Only the user can tell them apart."""
    chosen = next(reference for reference in references if reference.uid == uid)

    def same_title(one: str, other: str) -> bool:
        if one == other:
            return True
        if min(len(one), len(other)) < _SHORT_TITLE:
            return False
        matcher = SequenceMatcher(None, one[:_COMPARED_LETTERS], other[:_COMPARED_LETTERS], autojunk=False)
        # Perhaps misspelled.
        return matcher.real_quick_ratio() >= 0.93 and matcher.quick_ratio() >= 0.93 and matcher.ratio() >= 0.93

    def is_version(other: _Reference) -> bool:
        if chosen.surnames and other.surnames and not chosen.surnames & other.surnames:
            return False
        whole_citation = not other.surnames

        def same_number(words: List[str], other_words: List[str]) -> bool:
            # A number in only one of them can be a year or volume left over from the citation.
            ours, theirs = _numbers(words), _numbers(other_words)
            return not ours or not theirs or ours == theirs

        return any((same_title(one, two) and same_number(words, other_words))
                   or (whole_citation and len(one) >= _SHORT_TITLE and one in two and len(two) > len(one) + 10 and _YEAR.search(raw))
                   for one, words in chosen.titles for (two, other_words), raw in zip(other.titles, other.raw_titles))

    return [reference.uid for reference in references if reference is chosen or is_version(reference)]


def _result(state: str, reason: str, findings: List[_Finding]) -> Dict[str, Any]:
    return {"state": state, "reason": reason, "candidates": [found.uid for found in findings]}


def same_reference(snapshot: Dict[str, Any], references: List[_Reference]) -> Optional[str]:
    """The reference that a new scan has read slightly differently, or None if that is not clear."""
    wanted = _Reference(snapshot)
    titles = {letters for letters, _ in wanted.titles}
    words = {word for _, own in wanted.titles for word in own if len(word) > 3}

    def agrees(reference: _Reference) -> bool:
        same_authors = not (wanted.surnames and reference.surnames) or wanted.surnames & reference.surnames
        same_year = not (wanted.years and reference.years) or wanted.years & reference.years
        return bool(same_authors and (same_year or wanted.dois & reference.dois))

    found = [reference for reference in references if titles & {letters for letters, _ in reference.titles} and agrees(reference)]
    if len(found) > 1:
        found = [reference for reference in found if wanted.dois & reference.dois] or [
            reference for reference in found if wanted.years & reference.years] or found
    if not found and wanted.dois:
        # The title was read differently as well, so it must at least resemble the old one.
        found = [reference for reference in references if wanted.dois & reference.dois and agrees(reference)
                 and any(2 * len(words & set(own)) > len(words) for _, own in reference.titles)]
    return found[0].uid if len(found) == 1 else None
