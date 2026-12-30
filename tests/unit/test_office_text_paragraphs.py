"""Formatting inside a paragraph must not split the text of ODT, RTF and HTML uploads."""

import zipfile

import pytest

from backend.main import _maybe_convert_to_text

ENTRY = "[2] M. Müller and D’Arcy. 2026. Reading – of widgets. Nature 650, 857–863."
CITING = "Widgets are common [2, 3] in practice."
NOTE = "A footnote with https://example.org/note"
EXPECTED = [CITING, NOTE, "Cell one", "Cell two", "References", "[1] A. Asai. 2025. First.", ENTRY]

_ODT_NS = " ".join(f'xmlns:{name}="urn:oasis:names:tc:opendocument:xmlns:{uri}:1.0"' for name, uri in (
    ("office", "office"), ("text", "text"), ("table", "table"), ("draw", "drawing"), ("svg", "svg-compatible")))
ODT = f"""<office:document-content {_ODT_NS}><office:body><office:text>
<text:tracked-changes><text:changed-region><text:deletion><text:p>Deleted words</text:p></text:deletion></text:changed-region></text:tracked-changes>
<text:p><text:span>Widgets are common [</text:span><text:a><text:span>2</text:span></text:a>, <text:span>3</text:span>] in<office:annotation><text:p>A comment</text:p></office:annotation>
  practice.<text:note><text:note-citation>1</text:note-citation><text:note-body><text:p>A footnote with <text:a>https://example.org/note</text:a></text:p></text:note-body></text:note></text:p>
<text:p><draw:frame><draw:image/><svg:desc>Alternative text</svg:desc></draw:frame></text:p>
<table:table><table:table-row><table:table-cell><text:p>Cell one</text:p></table:table-cell><table:table-cell><text:p>Cell two</text:p></table:table-cell></table:table-row></table:table>
<text:h>Refer<text:span>ences</text:span></text:h>
<text:list><text:list-item><text:number>[1]</text:number><text:p>A. Asai.<text:s/>2025. <text:span>First.</text:span></text:p></text:list-item></text:list>
<text:p>[2]<text:tab/>M. <text:span>Müller</text:span> and D’Arcy.<text:s text:c="2"/>2026. Reading – of widgets. <text:span>Nature</text:span> 650, 857–863.</text:p>
</office:text></office:body></office:document-content>"""
RTF = r"""{\rtf1\ansi\ansicpg1252\uc1\deff0{\fonttbl{\f0\froman Times New Roman;}{\f1 Calibri;}}{\colortbl;\red0\green0\blue0;}
{\stylesheet{\s0 Normal;}{\s1 heading 1;}}{\*\generator Synthetic}{\info{\title Hidden title}{\author Nobody}}
{\header Running header\par}\pard\plain Widgets are {\b common} [{\field{\*\fldinst HYPERLINK "#bib_2"}{\fldrslt 2}}, 3] in{\v hidden words}
 practice.{\super\chftn{\footnote\pard\plain\chftn  A footnote with https://example.org/note}}\par
{\pict\pngblip\picw10\pich10 89504e470d0a1a0a0000000d49484452}{\*\shppict{\pict\bin4 {}}{}}\par
\trowd\cellx100\cellx200\intbl Cell one\cell Cell two\cell\row\pard
{\b Refer}ences\par{\listtext\pard\plain [1]\tab}A. Asai. 2025. {\i First.}\par
[2]\tab M. M\'fcller and D\rquote Arcy.  2026. Reading \endash  of widgets. {\i Na}ture 650, 857\u8211?863.\par}"""
HTML = f"""<html><head><meta charset="utf-8"><title></title><style>p {{ color: red }}</style><script>var x = "<p>script</p>"</script></head><body>
<p><font size="2">Widgets are
common [<a href="#bib_2"><i>2</i></a>, 3] in</font> practice.</p><div>A footnote with <a href="#">https://example.org/note</a></div>
<table><tr><td>Cell one</td><td>Cell two</td></tr></table><h2>Refer<b>ences</b></h2>
<p>[1] A. Asai. 2025. <i>First.</i><br>[2]&nbsp;M. M&uuml;ller and D’Arcy. 2026.
Reading – of widgets. <i>Nature</i> 650, 857–863.</p><!-- comment --></body></html>"""


def _odt(path):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("content.xml", ODT)


@pytest.mark.parametrize("name, write", [
    ("paper.odt", _odt),
    ("paper.rtf", lambda path: path.write_bytes(RTF.encode("ascii"))),
    ("paper.html", lambda path: path.write_text(HTML, encoding="utf-8")),
])
def test_a_paragraph_stays_one_line(tmp_path, name, write):
    write(tmp_path / name)
    text = _maybe_convert_to_text(tmp_path / name).read_text(encoding="utf-8")
    assert [" ".join(line.split()) for line in text.splitlines() if line.strip()] == EXPECTED


@pytest.mark.parametrize("raw", [
    "<meta charset=windows-1252><p>Müller – Söhne</p>".encode("cp1252"),
    "<p>Müller – Söhne</p>".encode("cp1252"),
    "\ufeff<p>Müller – Söhne</p>".encode("utf-8"),
])
def test_html_of_word_keeps_its_umlauts(tmp_path, raw):
    path = tmp_path / "paper.htm"
    path.write_bytes(raw)
    assert _maybe_convert_to_text(path).read_text(encoding="utf-8").strip() == "Müller – Söhne"


@pytest.mark.parametrize("body, text", [
    (r"\uc2\u8217\'92\'92s", "’s"),
    (r"{\uc0\u-10179\u-8640}", "\U0001f640"),
    (r"a\{b\}c\\d\~e\_f\-g", "a{b}c\\d\u00a0e-fg"),
    (r"one\line two", "one\ntwo"),
])
def test_rtf_symbols(tmp_path, body, text):
    path = tmp_path / "paper.rtf"
    path.write_bytes((r"{\rtf1\ansi " + body + r"\par}").encode("ascii"))
    assert _maybe_convert_to_text(path).read_text(encoding="utf-8").strip() == text


def _read(tmp_path, name, raw):
    (tmp_path / name).write_bytes(raw)
    converted = _maybe_convert_to_text(tmp_path / name)
    return converted.read_text(encoding="utf-8").split("\n") if converted else None


@pytest.mark.parametrize("body, lines", [
    # LibreOffice and Pandoc mark footnotes as optional.
    (r"Text{\super\chftn{\*\footnote\chftn\pard\plain Mueller, 2020, Book.}} goes on.\par", ["Text goes on.", "Mueller, 2020, Book."]),
    # Word writes a text box twice, the second time for older readers.
    (r"Before{\shp{\*\shpinst\shpleft1{\sp{\sn shapeType}{\sv 202}}{\shptxt\pard Fig. 1: Source (Mueller 2020)\par}}"
     r"{\shprslt{\*\do\dptxbx{\dptxbxtext\pard Fig. 1: Source (Mueller 2020)\par}}}} after.\par",
     ["Before after.", "Fig. 1: Source (Mueller 2020)"]),
    (r"See {\object\objemb{\*\objclass Excel}{\*\objdata 0105}{\result Table 1}}.\par", ["See Table 1."]),
    (r"{\field{\fldinst HYPERLINK x}{\fldrslt a link}}\par", ["a link"]),
    (r"pages 857\u8211\endash 863\par", ["pages 857–863"]),
    # Older programs name the character set by the font only.
    (r"{\fonttbl{\f0\fcharset0 Arial;}{\f1\fcharset204 Arial Cyr;}{\f2\fcharset238 Arial CE;}}{\f1 \'cf\'f0\'e8\'e2\'e5\'f2} {\f2 Dvo\'f8\'e1k} \f0 M\'fcller\par",
     ["Привет Dvořák Müller"]),
])
def test_rtf_keeps_every_text_a_reader_sees(tmp_path, body, lines):
    assert _read(tmp_path, "paper.rtf", (r"{\rtf1\ansi\ansicpg1252 " + body + "}").encode("ascii")) == lines


def test_rtf_written_as_utf8(tmp_path):
    assert _read(tmp_path, "paper.rtf", r"{\rtf1 Müller – Söhne\par}".encode()) == ["Müller – Söhne"]


def test_rtf_nested_without_end_is_refused(tmp_path):
    assert _read(tmp_path, "paper.rtf", b"{" * 200_000) is None


@pytest.mark.parametrize("raw, line", [
    (b"<meta charset=utf-8><p>M\xc3\xbcller \xe2\x80\x93 S\xc3\xb6hne\xff</p>", "Müller – Söhne"),
    (b"<p>M\xc3\xbcller \xe2\x80\x93 S\xc3\xb6hne\xff</p>", "Müller – Söhne"),
    ("<meta charset=iso-8859-1><p>Müller – “Söhne”</p>".encode("cp1252"), "Müller – “Söhne”"),
    ("<p>Müller – Söhne</p>".encode("utf-16"), "Müller – Söhne"),
])
def test_html_encodings(tmp_path, raw, line):
    assert _read(tmp_path, "paper.html", raw) == [line]


def test_html_text_after_an_open_noscript_and_in_a_summary(tmp_path):
    raw = b"<details><summary>Title</summary>Text</details><noscript>Enable scripts<p>[1] A. Asai. 2025.</p>"
    assert _read(tmp_path, "paper.html", raw) == ["Title", "Text", "Enable scripts", "[1] A. Asai. 2025."]


def test_odt_numbers_in_paragraphs_and_embedded_images(tmp_path):
    content = (f'<office:document-content {_ODT_NS}><office:body><office:text><text:h><text:number>1.1</text:number>Title</text:h>'
               '<text:p><text:number>[1]</text:number>Entry<draw:frame><draw:image><office:binary-data>iVBORw0KGgo=</office:binary-data>'
               '</draw:image></draw:frame></text:p></office:text></office:body></office:document-content>')
    with zipfile.ZipFile(tmp_path / "paper.odt", "w") as archive:
        archive.writestr("content.xml", content)
    assert _maybe_convert_to_text(tmp_path / "paper.odt").read_text(encoding="utf-8").split("\n") == ["1.1 Title", "[1] Entry"]


@pytest.mark.parametrize("raw, line", [
    ("<meta charset=utf-8><p>pages 857–863".encode() + b"\xff</p>", "pages 857–863"),
    ("<p>Müller 857–8".encode() + "–".encode()[:2], "Müller 857–8"),
    ("<meta charset=UTF-16><p>Müller</p>".encode("cp1252"), "Müller"),
    ("<meta charset=hex><p>Müller</p>".encode("cp1252"), "Müller"),
    ("<meta charset=utf-8><p>Müller</p>".encode("cp1252"), "Müller"),
    ("<meta charset=koi8-r><p>Привет</p>".encode("koi8-r"), "Привет"),
])
def test_html_with_a_wrong_or_damaged_encoding(tmp_path, raw, line):
    assert _read(tmp_path, "paper.html", raw) == [line]


@pytest.mark.parametrize("body, lines", [
    (r"\deff1{\fonttbl{\f0\fcharset0 Arial;}{\f1\fcharset238 Arial CE;}}Dvo\'f8\'e1k\par", ["Dvořák"]),
    (r"left\column right\par", ["left", "right"]),
    (r"Before{\*\do\dobxcolumn\dptxbx{\dptxbxtext\pard Fig. 1: Source 2020\par}\dpx1} after.\par", ["Before after.", "Fig. 1: Source 2020"]),
])
def test_rtf_of_older_programs(tmp_path, body, lines):
    assert _read(tmp_path, "paper.rtf", (r"{\rtf1\ansi " + body + "}").encode("ascii")) == lines


@pytest.mark.anyio
async def test_a_web_page_given_as_link_keeps_its_paragraphs(monkeypatch):
    from types import SimpleNamespace

    from backend.refchecker_wrapper import ProgressRefChecker

    page = "<html><body><nav>Menu</nav><h2>References</h2><p>[1] A. Asai. 2025. <i>First.</i> Nature <b>650</b>,\n 857–863.</p></body></html>"
    seen = []

    class Stop(Exception):
        pass

    async def extract(self, paper_text, *_args, **_kwargs):
        seen.append(paper_text)
        raise Stop

    async def ignore(*_args, **_kwargs):
        return None

    monkeypatch.setattr("refchecker.utils.url_utils.get_public_url",
                        lambda *_args, **_kwargs: SimpleNamespace(text=page, raise_for_status=lambda: None))
    monkeypatch.setattr(ProgressRefChecker, "_extract_references", extract)
    checker = ProgressRefChecker(use_llm=False, progress_callback=ignore)
    with pytest.raises(Stop):
        await checker.check_paper("https://example.org/article", "url")
    assert seen == ["References\n[1] A. Asai. 2025. First. Nature 650, 857–863."]


@pytest.fixture
def anyio_backend():
    return "asyncio"
