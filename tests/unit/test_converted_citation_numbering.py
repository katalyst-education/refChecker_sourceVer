"""The numbering of ODT, RTF, Markdown and HTML documents is checked against their body (QA B96)."""
import asyncio
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest

from backend import main
from tests.unit.test_docx_citation_numbering import BIB, BODY, REFS, _run_wrapper

RAISED = {
    "odt": '<style:style style:name="T1"><style:text-properties style:text-position="super 58%"/></style:style>',
    "rtf": r"{\super 3}", "md": "<sup>3</sup>", "html": "<sup>3</sup>",
}


def _source(tmp_path, kind, body=BODY, *, raised=False, heading="References", named_style=None):
    lines, extra = [*body, heading, *BIB] if heading else BIB, RAISED[kind] if raised else ""
    path = tmp_path / f"paper.{kind}"
    if kind == "odt":
        text = "".join(f"<text:p>{line}</text:p>" for line in lines)
        if raised or named_style == "used":
            text = f'<text:p><text:span text:style-name="T1">3</text:span></text:p>{text}'
        with ZipFile(path, "w") as archive:
            if named_style:
                archive.writestr("styles.xml", (
                    '<office:document-styles xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
                    ' xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0">' + RAISED["odt"] + "</office:document-styles>"))
            archive.writestr("content.xml", (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
                ' xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"'
                ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                f"<office:automatic-styles>{extra}</office:automatic-styles>"
                f"<office:body><office:text>{text}</office:text></office:body></office:document-content>"))
    elif kind == "rtf":
        # Word and LibreOffice define raised styles in every file; only their use in the text counts.
        styles = r"{\stylesheet{\*\cs10 \super Footnote Characters;}}"
        path.write_text(r"{\rtf1\ansi " + styles + r"\sectd\pard " + extra + r"\par ".join(lines) + r"\par}", encoding="ascii")
    elif kind == "html":
        path.write_text(extra + "".join(f"<p>{line}</p>" for line in lines), encoding="utf-8")
    else:
        path.write_text(extra + "\n\n".join(f"## {line}" if line == heading else line for line in lines), encoding="utf-8")
    return path


@pytest.mark.parametrize("kind", ["odt", "rtf", "md", "html"])
def test_a_converted_document_is_checked(tmp_path, monkeypatch, kind):
    source = _source(tmp_path, kind)
    converted = main._maybe_convert_to_text(source)
    report = _run_wrapper(converted, monkeypatch)
    assert (report["abstained"], report["scheme"]) == (False, "bracket")
    for stored in (converted, source):
        check = {"source_type": "file", "paper_source": str(stored)}
        monkeypatch.setattr(main, "_get_configured_cache_dir", AsyncMock(return_value=None))
        assert asyncio.run(main._recompute_citation_order(1, check, REFS)) == report


@pytest.mark.parametrize("kind", ["odt", "rtf", "md", "html"])
def test_raised_digits_that_the_text_cannot_show_leave_it_open(tmp_path, monkeypatch, kind):
    report = _run_wrapper(main._maybe_convert_to_text(_source(tmp_path, kind, raised=True)), monkeypatch)
    assert (report["abstained"], report["has_text"], report["issues"]) == (True, True, [])


@pytest.mark.parametrize("named_style, open_", [("used", True), ("defined", False)])
def test_a_named_style_of_an_odt_counts_where_it_is_used(tmp_path, monkeypatch, named_style, open_):
    report = _run_wrapper(main._maybe_convert_to_text(_source(tmp_path, "odt", named_style=named_style)), monkeypatch)
    assert report["abstained"] is open_


@pytest.mark.parametrize("kind", ["odt", "rtf", "md", "html"])
def test_a_reference_list_alone_has_no_body(tmp_path, monkeypatch, kind):
    report = _run_wrapper(main._maybe_convert_to_text(_source(tmp_path, kind, heading=None)), monkeypatch)
    assert (report["abstained"], report["issues"]) == (True, [])
