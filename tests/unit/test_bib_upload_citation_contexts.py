"""B19: .bib bibliographies have no paper body, so no citation contexts are attached."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from backend import refchecker_wrapper as wrapper


ABSTRACT = ("Prior systems face challenges: (1) heterogeneous data, (2) confidentiality, and (3) traceability. "
            "We propose (1) a pipeline, (2) an architecture and (3) a matcher. " * 8)
BIB = "\n".join(
    [f"@article{{Synth{n},\n  title = {{Synthetic article {n}}},\n  author = {{Doe, Jane}},\n  year = {{2020}}\n}}"
     for n in (1, 2, 3)]
    + ["@article{Other,\n  title = {Synthetic article 1 revisited},\n  author = {Roe, Ann},\n"
       f"  abstract = {{{ABSTRACT} Synthetic article 2 and Doe (2020) are cited here [1].}},\n  year = {{2021}}\n}}"]
)


def _refs():
    return [{"index": n, "entry_number": n, "title": f"Synthetic article {n}", "authors": ["Doe, Jane"], "year": 2020}
            for n in (1, 2, 3)]


def _run(paper_source, source_type, monkeypatch, *, cached, kind="bib"):
    checker = wrapper.ProgressRefChecker.__new__(wrapper.ProgressRefChecker)
    checker.check_id = None
    checker.llm = Mock()  # an LLM is configured: its context fallback must not run on BibTeX either
    checker.extraction_mode = "cascade"
    checker.cache_dir = None
    checker.emit_progress = AsyncMock()
    checker._check_cancelled = AsyncMock()
    checker._bibliography_cache_identity = lambda: "fixture"
    checker._attach_citation_contexts_via_llm = AsyncMock(return_value=0)
    refs = _refs()
    checker._check_references_parallel = AsyncMock(return_value=(refs, 0, 0, 0, 0, len(refs), 0, 0, 0, len(refs)))
    checker._extract_references_from_bibtex = AsyncMock(return_value=(refs, "bib"))
    checker._extract_references = AsyncMock(return_value=refs)
    checker._last_reference_parser_method = None
    monkeypatch.setattr(wrapper, "cached_bibliography", Mock(return_value=refs if cached else None))
    monkeypatch.setattr(wrapper, "cache_bibliography", Mock())
    monkeypatch.setattr(wrapper, "_make_cli_checker", lambda *_: SimpleNamespace(parse_references=Mock(return_value=refs)))
    monkeypatch.setattr(checker, "_fetch_body_text", AsyncMock(return_value=""), raising=False)
    checker.bibliography_source_callback = None
    result = asyncio.run(checker.check_paper(paper_source, source_type))
    assert result["bibliography_source_kind"] == kind
    if kind == "bib":
        assert not result["citation_order"]["has_text"]
    return refs, checker


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("source_type", ["file", "text"])
def test_bibliography_gets_no_citation_contexts(tmp_path, monkeypatch, cached, source_type):
    path = tmp_path / "synthetic.bib"
    path.write_text(BIB, encoding="utf-8")
    refs, checker = _run(str(path) if source_type == "file" else BIB, source_type, monkeypatch, cached=cached)
    for ref in refs:
        assert not ref.get("citation_contexts"), ref
        assert not ref.get("citation_context")
        assert not ref.get("citation_count")
    checker._attach_citation_contexts_via_llm.assert_not_awaited()


def test_body_text_still_gets_contexts():
    refs = _refs()
    wrapper._attach_citation_contexts(refs, "Earlier work established the synthetic baseline [1]. " * 3)
    assert refs[0].get("citation_count")


MANUSCRIPT = "Earlier work established the synthetic baseline [1]. A second fixture extends it [2]. " * 3


def test_pasted_manuscript_with_bibtex_appendix_keeps_body_contexts(monkeypatch):
    refs, _ = _run(MANUSCRIPT + "\n\n" + BIB, "text", monkeypatch, cached=False)
    assert refs[0].get("citation_count") and refs[1].get("citation_count")
    # The appendix entries themselves are bibliography, not citing prose.
    assert not refs[2].get("citation_count")
    for ref in refs:
        assert "Synthetic article 2 and Doe (2020)" not in str(ref.get("citation_contexts") or "")


@pytest.mark.parametrize("cached", [False, True])
def test_bibtex_url_gets_no_citation_contexts(monkeypatch, cached):
    from refchecker.utils import url_utils

    response = SimpleNamespace(text=BIB, headers={"Content-Type": "application/x-bibtex"}, raise_for_status=lambda: None)
    monkeypatch.setattr(url_utils, "get_public_url", Mock(return_value=response))
    refs, checker = _run("https://example.org/synthetic.bib", "url", monkeypatch, cached=cached, kind="html")
    for ref in refs:
        assert not ref.get("citation_contexts"), ref
        assert not ref.get("citation_count")
    checker._attach_citation_contexts_via_llm.assert_not_awaited()


def _citing_text_reference(text):
    """The original quadratic implementation, kept as the oracle."""
    from refchecker.utils.bibtex_parser import parse_bibtex_entries
    for entry in parse_bibtex_entries(text or ''):
        text = text.replace(entry['raw_text'], '\n')
    return text if (text or '').strip() else ''


@pytest.mark.parametrize("text", [
    "",
    "   ",
    BIB,
    MANUSCRIPT,
    MANUSCRIPT + "\n\n" + BIB,
    BIB + "\n\nTrailing synthetic prose after the bibliography [2].",
    MANUSCRIPT + "\n" + BIB + "\n" + MANUSCRIPT + "\n" + BIB,
])
def test_citing_text_matches_the_original_result(text):
    assert wrapper._citing_text(text) == _citing_text_reference(text)


def test_many_bibtex_entries_are_removed_in_one_pass():
    entries = "\n".join(f"@misc{{S{n}, title = {{Synthetic {n}}}, year = {{2020}}}}" for n in range(400))
    text = MANUSCRIPT + "\n" + entries
    assert wrapper._citing_text(text) == _citing_text_reference(text)


def test_citation_contexts_are_computed_off_the_event_loop(monkeypatch):
    import threading

    seen = {}
    original_attach = wrapper._attach_citation_contexts
    original_citing = wrapper._citing_text

    def record_attach(references, text):
        seen["attach"] = threading.current_thread() is threading.main_thread()
        return original_attach(references, text)

    def record_citing(text):
        seen["citing"] = threading.current_thread() is threading.main_thread()
        return original_citing(text)

    monkeypatch.setattr(wrapper, "_attach_citation_contexts", record_attach)
    monkeypatch.setattr(wrapper, "_citing_text", record_citing)
    refs, _ = _run(MANUSCRIPT + "\n\n" + BIB, "text", monkeypatch, cached=False)

    assert refs[0].get("citation_count")
    assert seen == {"attach": False, "citing": False}
