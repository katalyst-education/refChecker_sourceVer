"""Word, Markdown and similar files are read in a batch as they are when uploaded alone.

Real app, SQLite and files; only the extraction and verification of references are replaced.
"""

import asyncio
from pathlib import Path

import pytest

from backend import refchecker_wrapper as wrapper
from tests.unit.reference_file_samples import archive, docx
from tests.unit.test_check_attachments import api  # noqa: F401 (fixture)

pytestmark = pytest.mark.anyio

SENTENCE = "Synthetic widgets in everyday practice"
FILES = {
    "paper.docx": docx(SENTENCE),
    "notes.md": f"# {SENTENCE}".encode(),
    "page.HTML": f"<html><body><p>{SENTENCE}</p></body></html>".encode(),
    "old.rtf": ("{\\rtf1 " + SENTENCE + "}").encode(),
    "plain.txt": SENTENCE.encode(),
}


@pytest.fixture
def read(api, monkeypatch):  # noqa: F811
    """What each scan is given to read, by the name of the upload."""
    texts = {}

    async def check_paper(self, paper_source, source_type):
        assert paper_source.endswith(".txt"), paper_source
        texts[Path(paper_source).name.split("_", 2)[-1]] = Path(paper_source).read_text(encoding="utf-8")
        raise asyncio.CancelledError

    monkeypatch.setattr(api.main, "run_check", api.run_check)
    monkeypatch.setattr(wrapper.ProgressRefChecker, "check_paper", check_paper)
    return texts


async def scans(api):  # noqa: F811
    await asyncio.wait_for(asyncio.gather(*[meta["task"] for meta in api.main.active_checks.values()], return_exceptions=True), 20)


async def upload(api, *files):  # noqa: F811
    response = await api.request("POST", "/api/check/batch/files", files=[("files", file) for file in files], data={"use_llm": "false"})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("zipped", [False, True])
async def test_every_format_of_a_batch_is_read(api, read, zipped):  # noqa: F811
    batch = await upload(api, *([("all.zip", archive(FILES))] if zipped else FILES.items()))
    await scans(api)
    assert len(read) == len(FILES) and all(SENTENCE in text for text in read.values()), read

    read.clear()
    again = await api.request("POST", f"/api/recheck/{batch['checks'][0]['check_id']}")
    assert again.status_code == 200, again.text
    await scans(api)
    assert [SENTENCE in text for text in read.values()] == [True]


async def test_the_text_of_a_batch_document_goes_with_its_check(api, read):  # noqa: F811
    batch = await upload(api, ("paper.docx", FILES["paper.docx"]))
    await scans(api)
    folder = api.folder.parent
    assert sorted(path.suffix for path in folder.rglob("*paper.docx*")) == [".docx", ".txt"]
    assert (await api.request("DELETE", f"/api/history/{batch['checks'][0]['check_id']}")).status_code == 200
    assert not list(folder.rglob("*paper.docx*"))


async def test_a_check_deleted_before_its_document_is_converted_leaves_no_text(api, read):  # noqa: F811
    batch = await upload(api, ("paper.docx", FILES["paper.docx"]))
    check_id = batch["checks"][0]["check_id"]
    assert (await api.request("DELETE", f"/api/history/{check_id}")).status_code == 200
    await scans(api)
    assert not list(api.folder.parent.rglob("*paper.docx*"))


async def test_a_damaged_document_of_a_batch_is_reported_as_unreadable(api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(api.main, "run_check", api.run_check)
    batch = await upload(api, ("paper.docx", b"not a document"))
    await scans(api)
    check = await api.database.get_check_by_id(batch["checks"][0]["check_id"])
    assert check["status"] == "error"


async def test_a_document_too_large_to_read_says_so(api, monkeypatch):  # noqa: F811
    reason = "DOCX unpacked XML exceeds the size limit of 32 MB (word/document.xml)."

    def refuse(_path):
        raise api.main.DocumentXmlBudgetExceeded(reason)

    sent = []

    async def send_message(_session, kind, data):
        sent.append((kind, data.get("message", "")))

    monkeypatch.setattr(api.main, "extract_docx_text", refuse)
    monkeypatch.setattr(api.main.manager, "send_message", send_message)
    monkeypatch.setattr(api.main, "run_check", api.run_check)
    batch = await upload(api, ("paper.docx", FILES["paper.docx"]))
    await scans(api)
    check = await api.database.get_check_by_id(batch["checks"][0]["check_id"])
    assert (check["status"], check["failure_class"]) == ("error", "document_too_large")
    assert [message for kind, message in sent if kind == "error"] == [f"Check failed: {reason}"]
