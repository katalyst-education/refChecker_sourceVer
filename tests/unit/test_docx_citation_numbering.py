import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from xml.sax.saxutils import escape
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from backend import main, refchecker_wrapper as wrapper
from backend.auth import UserInfo
from backend.database import Database
from refchecker.core.inline_citation_checker import audit_citation_numbering


REFS = [{"entry_number": n, "title": f"Synthetic article {n}"} for n in range(1, 5)]
BIB = [f"[{n}] Author {n}. Synthetic article {n}. Journal of Fixtures, 2020." for n in range(1, 5)]
BODY = [
    "Earlier work established the first synthetic baseline [1].",
    "Independent experiments replicated the second observation [2].",
    "The later analysis uses an alternative synthetic dataset [4].",
]
MIXED = BODY + [
    "Another test uses the first baseline (1) on an independent sample.",
    "The second method (2) uses synthetic inputs to assess the variance.",
    "The final evaluation (4) confirms the earlier experimental result.",
]


WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _docx(tmp_path, paragraphs, *, superscripts=(), run_style=None, styles="", styles_part="styles.xml"):
    path = tmp_path / "synthetic.DOCX"
    body = ""
    for i, paragraph in enumerate(paragraphs):
        run = f'<w:r><w:t xml:space="preserve">{escape(paragraph)}</w:t></w:r>'
        if i < len(superscripts):
            formatting = (
                f'<w:rStyle w:val="{run_style}"/>' if run_style else '<w:vertAlign w:val="superscript"/>'
            )
            run += (
                f'<w:r><w:rPr>{formatting}</w:rPr>'
                f'<w:t>{superscripts[i]}</w:t></w:r><w:r><w:t>.</w:t></w:r>'
            )
        body += f"<w:p>{run}</w:p>"
    with ZipFile(path, "w") as docx:
        style_type = (
            f'<Override PartName="/word/{styles_part}" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
            if styles else ""
        )
        docx.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            f'{style_type}</Types>',
        )
        docx.writestr(
            "_rels/.rels", f'<Relationships xmlns="{REL_NS}">'
            f'<Relationship Id="rId1" Type="{OFFICE_REL}/officeDocument" Target="word/document.xml"/>'
            '</Relationships>',
        )
        docx.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{WORD_NS}">'
            f"<w:body>{body}</w:body></w:document>",
        )
        if styles:
            docx.writestr(
                "word/_rels/document.xml.rels", f'<Relationships xmlns="{REL_NS}">'
                f'<Relationship Id="rId1" Type="{OFFICE_REL}/styles" Target="{styles_part}"/>'
                '</Relationships>',
            )
            docx.writestr(f"word/{styles_part}", f'<w:styles xmlns:w="{WORD_NS}">{styles}</w:styles>')
    return path


def _run_wrapper(path, monkeypatch, *, cached=True):
    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.check_id = None
    checker.llm = None
    checker.extraction_mode = "cascade"
    checker.cache_dir = None
    checker.emit_progress = AsyncMock()
    checker._check_cancelled = AsyncMock()
    checker._bibliography_cache_identity = lambda: "fixture"
    refs = [dict(ref) for ref in REFS]
    checker._check_references_parallel = AsyncMock(
        return_value=(refs, 0, 0, 0, 0, len(refs), 0, 0, 0, len(refs)),
    )
    monkeypatch.setattr(wrapper, "cached_bibliography", Mock(return_value=refs if cached else None))
    if cached:
        monkeypatch.setattr(wrapper, "_make_cli_checker", lambda *_: SimpleNamespace(
            parse_references=Mock(return_value=[]), incomplete_extraction=None))
    else:
        checker.bibliography_source_callback = None
        monkeypatch.setattr(wrapper, "cache_bibliography", Mock())
    return asyncio.run(checker.check_paper(str(path), "file"))["citation_order"]


@pytest.mark.parametrize("body, scheme", [(BODY, "bracket"), (MIXED, "mixed")])
def test_converted_docx_checks_only_the_document_body(tmp_path, monkeypatch, body, scheme):
    path = main._maybe_convert_to_text(_docx(tmp_path, body + ["References", *BIB]))
    report = _run_wrapper(path, monkeypatch)
    assert report["has_text"] is True
    assert report["scheme"] == scheme
    if scheme == "mixed":
        assert report["abstain_reason"] == "mixed citation schemes"
        assert report["issues"] == []
    else:
        assert report["abstained"] is False
        assert report["counts"]["total_markers"] == 3
        assert any(issue["type"] == "gap" and issue["ref_index"] == 3 for issue in report["issues"])


@pytest.mark.parametrize("entry, issues", [
    ("[Exa20] Example AG: First page. 2020.", []),
    ("[Exa20] Example AG: Another page. 2020.", ["undefined", "uncited"]),
])
def test_docx_accepts_a_key_printed_in_its_bibliography(tmp_path, entry, issues):
    body = "We cite [Knu97], [AHU74] and [Cor09] in this text, and [Exa20] as well. " * 2
    entries = ["[AHU74] Aho, A.; Hopcroft, J.; Ullman, J.: Compilers. 1974.", "[Cor09] Cormen, T.: Algorithms. 2009.",
               entry, "[Knu97] Knuth, D.: Art of Programming. 1997."]
    references = [{"title": title, "authors": authors, "year": year} for title, authors, year in (
        ("Compilers", ["A. Aho", "J. Hopcroft", "J. Ullman"], 1974), ("Algorithms", ["T. Cormen"], 2009),
        ("First page", ["Example AG"], 2020), ("Art of Programming", ["Donald Knuth"], 1997))]

    report = wrapper._audit_docx_citations(_docx(tmp_path, [body, "7. References", *entries]), references)

    assert (report["scheme"], [issue["type"] for issue in report["issues"]]) == ("alpha-key", issues)


def test_converted_docx_with_real_local_reference_extraction(tmp_path, monkeypatch):
    path = main._maybe_convert_to_text(_docx(tmp_path, BODY + ["References", *BIB]))
    report = _run_wrapper(path, monkeypatch, cached=False)
    assert report["abstained"] is False
    assert report["counts"]["references"] == len(BIB)
    assert [(issue["type"], issue["ref_index"]) for issue in report["issues"]] == [("gap", 3)]


@pytest.mark.parametrize("punctuation", ["", "."])
def test_word_superscript_runs_prevent_false_bracket_gap(tmp_path, monkeypatch, punctuation):
    body = [line + " A supporting experiment" + punctuation for line in BODY]
    path = main._maybe_convert_to_text(_docx(
        tmp_path, body + ["References", *BIB], superscripts=(1, 2, 3),
    ))
    # The reference-extraction / summary input stays plain text.
    assert path.read_text(encoding="utf-8").splitlines()[:3] == [
        f"{line}{n}." for n, line in enumerate(body, 1)
    ]
    report = _run_wrapper(path, monkeypatch, cached=False)
    assert report["counts"]["references"] == len(BIB)
    assert report["abstained"] is True
    assert report["issues"] == []


@pytest.mark.parametrize("punctuation", ["", "."])
def test_word_superscript_only_with_one_marker_after_punctuation_abstains(tmp_path, monkeypatch, punctuation):
    body = ["Earlier work established the baseline", "Another team replicated the result",
            "The next analysis confirmed the comparison" + punctuation, "The final study used a new dataset"]
    path = main._maybe_convert_to_text(_docx(
        tmp_path, body + ["References", *BIB], superscripts=(1, 2, 3, 4),
    ))
    report = _run_wrapper(path, monkeypatch, cached=False)
    assert report["abstained"] is bool(punctuation)
    assert report["issues"] == []
    if not punctuation:
        assert report["scheme"] == "superscript"
        assert report["counts"]["total_markers"] == 4


@pytest.mark.parametrize("styles_part", ["styles.xml", "custom-styles.xml"])
@pytest.mark.parametrize("raised_rule", ['<w:vertAlign w:val="superscript"/>', '<w:position w:val="6"/>'])
def test_word_character_style_can_hide_a_citation_marker(tmp_path, monkeypatch, styles_part, raised_rule):
    styles = (
        '<w:style w:type="character" w:styleId="Raised">'
        f'<w:rPr>{raised_rule}</w:rPr></w:style>'
        '<w:style w:type="character" w:styleId="Citation"><w:basedOn w:val="Raised"/></w:style>'
    )
    path = main._maybe_convert_to_text(_docx(
        tmp_path, [*(line + " A supporting experiment" for line in BODY), "References", *BIB],
        superscripts=(1, 2, 3), run_style="Citation", styles=styles, styles_part=styles_part,
    ))
    assert "experiment3." in path.read_text(encoding="utf-8")
    report = _run_wrapper(path, monkeypatch, cached=False)
    assert report["abstained"] is True
    assert report["abstain_reason"] == "ambiguous Word superscript styles"
    assert report["issues"] == []


def test_word_ordinary_character_style_and_digits_keep_audit(tmp_path, monkeypatch):
    styles = (
        '<w:style w:type="character" w:styleId="Bold"><w:rPr><w:b/></w:rPr></w:style>'
        '<w:style w:type="character" w:styleId="UnusedFootnote">'
        '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr></w:style>'
    )
    path = main._maybe_convert_to_text(_docx(
        tmp_path, [*(line + " Sample size: " for line in BODY), "6. References", *BIB],
        superscripts=(10, 20, 30), run_style="Bold", styles=styles,
    ))
    report = _run_wrapper(path, monkeypatch, cached=False)
    assert report["abstained"] is False
    assert report["counts"]["total_markers"] == 3
    assert [(issue["type"], issue["ref_index"]) for issue in report["issues"]] == [("gap", 3)]


def test_word_default_run_formatting_can_hide_a_citation_marker(tmp_path, monkeypatch):
    styles = (
        '<w:docDefaults><w:rPrDefault><w:rPr><w:vertAlign w:val="superscript"/>'
        '</w:rPr></w:rPrDefault></w:docDefaults>'
    )
    path = main._maybe_convert_to_text(_docx(tmp_path, [*BODY, "References", *BIB], styles=styles))
    report = _run_wrapper(path, monkeypatch)
    assert report["abstain_reason"] == "ambiguous Word superscript styles"
    assert report["issues"] == []


@pytest.mark.parametrize("indent", ["", " "])
def test_docx_numbered_sections_of_a_reference_list_are_not_a_body(tmp_path, monkeypatch, indent):
    path = main._maybe_convert_to_text(_docx(tmp_path, [
        "Primary studies", indent + BIB[0], indent + BIB[1], "Secondary studies", indent + BIB[3],
        "References", *BIB,
    ]))
    report = _run_wrapper(path, monkeypatch)
    assert report["abstained"] is True
    assert report["issues"] == []


@pytest.mark.parametrize("bullet, labels", [("• ", "[{}]"), (" • ", "({})"), ("- ", "[{}]"), ("○ ", "[{}]")])
def test_docx_bulleted_numbered_list_is_not_citation_prose(tmp_path, monkeypatch, bullet, labels):
    entries = [bullet + labels.format(n) + entry[3:] for n, entry in enumerate(BIB, 1)]
    path = main._maybe_convert_to_text(_docx(tmp_path, [
        "Primary studies", entries[0], entries[1], "Secondary studies", entries[3], "6. References", *BIB,
    ]))
    report = _run_wrapper(path, monkeypatch)
    assert report["abstain_reason"] == "ambiguous numbered list before bibliography"
    assert report["issues"] == []


def test_docx_numbered_references_heading_ends_the_body(tmp_path, monkeypatch):
    path = main._maybe_convert_to_text(_docx(tmp_path, [*BODY, "6. References", *BIB]))
    report = _run_wrapper(path, monkeypatch, cached=False)
    assert report["counts"]["total_markers"] == 3
    assert [(issue["type"], issue["ref_index"]) for issue in report["issues"]] == [("gap", 3)]


@pytest.mark.parametrize("heading", [[], ["References"], ["6. References"]])
def test_converted_docx_reference_list_alone_still_abstains(tmp_path, monkeypatch, heading):
    path = main._maybe_convert_to_text(_docx(tmp_path, [*heading, *BIB]))
    report = _run_wrapper(path, monkeypatch)
    assert report["has_text"] is False
    assert report["abstained"] is True
    assert report["issues"] == []


@pytest.mark.parametrize("name", ["references.txt", "not-a-docx.docx.txt"])
def test_plain_txt_keeps_bibliography_input_contract(tmp_path, monkeypatch, name):
    path = tmp_path / name
    path.write_text("\n".join([*BODY, "References", *BIB]), encoding="utf-8")
    assert _run_wrapper(path, monkeypatch) == audit_citation_numbering("", REFS)


def test_pdf_keeps_the_normal_numbering_audit(tmp_path, monkeypatch):
    path = tmp_path / "synthetic.pdf"
    text = "\n".join([*BODY, "References", *BIB])
    monkeypatch.setattr(wrapper.ProgressRefChecker, "_extract_pdf_text", Mock(return_value=text))
    monkeypatch.setattr(wrapper.PDFProcessor, "extract_title_from_pdf", Mock(return_value=None))
    assert _run_wrapper(path, monkeypatch) == audit_citation_numbering(text, REFS)


def _check_client(monkeypatch, check):
    monkeypatch.setattr(main, "_get_accessible_check_or_404", AsyncMock(return_value=check))
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: UserInfo(id=1, provider="test"))
    return TestClient(main.app)


def _stored_check(path):
    return {
        "status": "completed", "user_id": 1, "source_type": "file",
        "original_filename": path.name, "paper_source": str(path.with_suffix(".DOCX.txt")),
        "citation_order": audit_citation_numbering("", REFS), "results": REFS,
    }


@pytest.fixture
def owner_uploads(tmp_path, monkeypatch):
    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(tmp_path / "data"))
    uploads = tmp_path / "data" / "uploads" / "1"
    uploads.mkdir(parents=True)
    return uploads


def test_saved_docx_abstention_is_not_replaced_using_lossy_text(owner_uploads, monkeypatch):
    # Bracket citations seem to have a gap after the old artifact loses formatting.
    source = _docx(owner_uploads, [*(line + " Another result" for line in BODY), "References", *BIB],
                   superscripts=(1, 2, 3))
    artifact = main._maybe_convert_to_text(source)
    check = _stored_check(source)
    lossy_report = audit_citation_numbering(artifact.read_text(encoding="utf-8"), REFS)
    assert any(issue["type"] == "gap" for issue in lossy_report["issues"])
    extract = AsyncMock(side_effect=AssertionError("Saved reports must not reopen the source"))
    monkeypatch.setattr(main, "_extract_paper_text_for_check", extract)
    client = _check_client(monkeypatch, check)
    response = client.get("/api/check/1/citation-integrity")
    assert response.status_code == 200
    assert response.json() == check["citation_order"]
    detail = client.get("/api/history/1")
    assert detail.status_code == 200
    assert "citation_order_recoverable" not in detail.json()
    assert detail.json()["citation_order"] == check["citation_order"]
    extract.assert_not_awaited()


def test_missing_docx_report_keeps_default_owned_audit(tmp_path, monkeypatch):
    check = _stored_check(tmp_path / "synthetic.DOCX")
    check["citation_order"] = None
    text = "\n".join([*BODY, "References", *BIB])
    owned = AsyncMock(return_value=check)
    extract = AsyncMock(return_value=text)
    monkeypatch.setattr(main, "_get_owned_check_or_404", owned)
    monkeypatch.setattr(main, "_extract_paper_text_for_check", extract)
    response = _check_client(monkeypatch, check).get("/api/check/1/citation-integrity")
    assert response.status_code == 200
    assert response.json() == audit_citation_numbering(text, REFS)
    owned.assert_awaited_once()
    extract.assert_awaited_once_with(1, check)


def test_recheck_uses_original_docx_runs_and_refuses_a_lossy_fallback(tmp_path, monkeypatch):
    text = ["Earlier work established the baseline", "Another team replicated the result",
            "The next analysis confirmed the comparison", "The final study used a new dataset"]
    source = _docx(tmp_path, [*text, "References", *BIB], superscripts=(1, 3, 2, 4))
    converted = main._maybe_convert_to_text(source)
    database = Database(str(tmp_path / "checks.db"))
    asyncio.run(database.init_db())
    check_id = asyncio.run(database.create_pending_check("Synthetic DOCX", str(converted), "file", user_id=1))
    asyncio.run(database.update_check_results(
        check_id, "Synthetic DOCX", len(REFS), 0, 0, 0, 0, 0, 0, 0, REFS,
        citation_order=audit_citation_numbering("", REFS),
    ))
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setitem(main.app.dependency_overrides, main.require_user, lambda: UserInfo(id=1, provider="test"))
    client = TestClient(main.app)
    path = f"/api/check/{check_id}/citation-integrity"

    response = client.post(path)
    assert response.status_code == 200
    updated = response.json()
    assert updated["scheme"] == "superscript"
    assert updated["ordering"]["consistent"] is False
    assert updated["counts"]["out_of_order"] == 1
    assert client.get(path).json() == updated

    source.rename(tmp_path / "unavailable.docx")
    assert converted.is_file()
    assert client.post(path).status_code == 409
    assert client.get(path).json() == updated


PLAIN_STYLE = '<w:style w:type="character" w:styleId="Plain"><w:name w:val="Plain"/></w:style>'


def _unpacked_sizes(source):
    with ZipFile(source) as archive:
        return {name: archive.getinfo(name).file_size for name in archive.namelist() if name.startswith("word/")}


@pytest.mark.parametrize("budget", ["_AUDIT_PART_BYTES", "_AUDIT_TOTAL_BYTES"])
def test_docx_audit_abstains_beyond_its_unpacked_xml_budget_and_the_check_continues(tmp_path, monkeypatch, budget):
    from backend import docx_text
    from backend.document_xml import DocumentXmlBudgetExceeded

    source = _docx(tmp_path, BODY + ["References", *BIB], styles=PLAIN_STYLE)
    sizes = _unpacked_sizes(source)
    path = main._maybe_convert_to_text(source)
    # Per part: the largest part. Cumulative: all parts the audit reads together.
    needed = max(sizes.values()) if budget == "_AUDIT_PART_BYTES" else sum(sizes.values())

    monkeypatch.setattr(docx_text, budget, needed)
    assert _run_wrapper(path, monkeypatch)["abstained"] is False

    monkeypatch.setattr(docx_text, budget, needed - 1)
    with pytest.raises(DocumentXmlBudgetExceeded):
        docx_text.extract_docx_citation_text(source)
    # The reference check itself still completes; only the audit is unavailable.
    report = _run_wrapper(path, monkeypatch)
    assert (report["abstained"], report["has_text"], report["issues"]) == (True, False, [])
    assert docx_text.extract_docx_text(source).startswith(BODY[0])


def test_docx_audit_budget_counts_unpacked_bytes_not_the_archive_size(tmp_path, monkeypatch):
    from zipfile import ZIP_DEFLATED
    from backend import docx_text
    from backend.document_xml import DocumentXmlBudgetExceeded

    source = tmp_path / "padded.docx"
    padding = "<w:p><w:r><w:t>" + "0" * 200_000 + "</w:t></w:r></w:p>"
    with ZipFile(source, "w", ZIP_DEFLATED) as docx:
        docx.writestr("word/document.xml", f'<w:document xmlns:w="{WORD_NS}"><w:body>{padding}</w:body></w:document>')
    assert source.stat().st_size < 2_000
    monkeypatch.setattr(docx_text, "_AUDIT_PART_BYTES", 100_000)

    with pytest.raises(DocumentXmlBudgetExceeded):
        docx_text.extract_docx_citation_text(source)
    report = wrapper._audit_docx_citations(source, REFS)
    assert (report["abstained"], report["has_text"]) == (True, False)
