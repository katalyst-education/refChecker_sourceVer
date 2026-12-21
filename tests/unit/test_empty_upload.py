"""An empty upload is refused before a check is created (QA B24)."""
import asyncio
import importlib
import io
import threading
import zipfile

import pytest
from fastapi import HTTPException


class _FakeUpload:
    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self._data = data

    async def read(self, size: int = -1) -> bytes:
        data, self._data = self._data, b""
        return data


@pytest.fixture
def api_main(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_empty_upload")
    module = importlib.reload(importlib.import_module("backend.main"))
    created = []

    async def resolve_llm(**_kwargs):
        return ("anthropic", None, None, None, None, None, None, None)

    async def same(value):
        return value

    async def allow(_user_id):
        return True

    async def noop(*_args, **_kwargs):
        return None

    async def create_pending_check(**kwargs):
        created.append(kwargs)
        return 1

    monkeypatch.setattr(module, "_resolve_llm_config_for_request", resolve_llm)
    monkeypatch.setattr(module, "_resolve_semantic_scholar_api_key", same)
    monkeypatch.setattr(module, "_resolve_paperclip_api_key", same)
    monkeypatch.setattr(module, "_acquire_user_check_slot", allow)
    monkeypatch.setattr(module, "_release_user_check_slot", noop)
    monkeypatch.setattr(module, "_log_usage_event_safe", noop)
    monkeypatch.setattr(module, "run_check", noop)
    monkeypatch.setattr(module, "get_uploads_dir", lambda: tmp_path)
    monkeypatch.setattr(module.db, "create_pending_check", create_pending_check)
    module._test_created = created
    return module


def _start(api_main, upload):
    user = api_main.UserInfo(id=1, email="user@example.com", name="User", provider="github", is_admin=False)

    async def run():
        result = await api_main.start_check(
            source_type="file", source_value=None, file=upload, source_text=None,
            llm_config_id=None, llm_provider="anthropic", llm_model=None, use_llm=False,
            api_key=None, semantic_scholar_api_key=None, google_books_api_key=None,
            paperclip_api_key=None, springer_nature_api_key=None,
            current_user=user, http_request=None, target_folder_id=None,
        )
        await asyncio.sleep(0)
        return result

    return asyncio.run(run())


def test_empty_file_is_refused_without_creating_a_check(api_main, tmp_path):
    with pytest.raises(HTTPException) as exc:
        _start(api_main, _FakeUpload("empty.txt", b""))

    assert exc.value.status_code == 422
    assert exc.value.detail == "The file is empty."
    assert api_main._test_created == []
    assert list(tmp_path.rglob("*empty.txt")) == []


def test_non_empty_file_still_starts_a_check(api_main):
    result = _start(api_main, _FakeUpload("refs.txt", b"[1] A. Author, Title, 2020."))

    assert result["check_id"] == 1
    assert api_main._test_created[0]["input_bytes"] > 0


def test_docx_upload_is_converted_off_the_event_loop_and_checks_unpacked_xml(api_main, tmp_path, monkeypatch):
    from backend import docx_text

    xml = (
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:body><w:p><w:r><w:t>[1] A. Author, Title.</w:t></w:r></w:p></w:body></w:document>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    worker_threads = []
    extract = api_main.extract_docx_text

    def checked_extract(path):
        worker_threads.append(threading.get_ident())
        return extract(path)

    monkeypatch.setattr(api_main, "extract_docx_text", checked_extract)
    monkeypatch.setattr(docx_text, "_TEXT_XML_BYTES", len(xml) - 1)
    with pytest.raises(HTTPException) as exc:
        _start(api_main, _FakeUpload("oversized.docx", buffer.getvalue()))
    assert exc.value.status_code == 413
    assert "DOCX" in exc.value.detail and "unpacked XML" in exc.value.detail
    assert api_main._test_created == []
    assert not list(tmp_path.rglob("*oversized.docx*"))

    monkeypatch.setattr(docx_text, "_TEXT_XML_BYTES", len(xml))
    result = _start(api_main, _FakeUpload("valid.docx", buffer.getvalue()))
    assert result["source"].endswith(".docx.txt")
    assert len(worker_threads) == 2
    assert all(ident != threading.get_ident() for ident in worker_threads)


def test_odt_upload_checks_unpacked_content_xml_budget(api_main, tmp_path, monkeypatch):
    from backend import odt_text

    xml = b'<office><body><p>Ordinary reference text.</p></body></office>'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('content.xml', xml)

    monkeypatch.setattr(odt_text, '_ODT_XML_BYTES', len(xml) - 1)
    with pytest.raises(HTTPException) as exc:
        _start(api_main, _FakeUpload('refused.odt', buffer.getvalue()))

    assert exc.value.status_code == 413
    assert 'ODT unpacked XML' in exc.value.detail
    assert api_main._test_created == []
    assert not list(tmp_path.rglob('*refused.odt*'))

    monkeypatch.setattr(odt_text, '_ODT_XML_BYTES', len(xml))
    result = _start(api_main, _FakeUpload('valid.odt', buffer.getvalue()))
    assert result['source'].endswith('.odt.txt')
    converted, = tmp_path.rglob('*valid.odt.txt')
    assert converted.read_text(encoding='utf-8') == 'Ordinary reference text.'


def test_odt_extraction_keeps_text_after_inline_formatting(tmp_path):
    from backend.odt_text import extract_odt_text

    source = tmp_path / 'inline.odt'
    with zipfile.ZipFile(source, 'w') as archive:
        archive.writestr('content.xml', '<office><p>Before <span>formatted</span> after.</p></office>')

    assert extract_odt_text(source).split() == ['Before', 'formatted', 'after.']


def _start_batch(api_main, uploads):
    user = api_main.UserInfo(id=1, email="user@example.com", name="User", provider="github", is_admin=False)

    async def run():
        result = await api_main.start_batch_check_files(
            files=uploads, batch_label=None, llm_config_id=None, llm_provider="anthropic", llm_model=None,
            use_llm=False, api_key=None, semantic_scholar_api_key=None, google_books_api_key=None,
            paperclip_api_key=None, springer_nature_api_key=None, current_user=user, http_request=None,
            target_folder_id=None,
        )
        await asyncio.sleep(0)
        return result

    return asyncio.run(run())


def test_batch_skips_empty_files_and_starts_the_others(api_main, tmp_path):
    result = _start_batch(api_main, [
        _FakeUpload("empty.txt", b""),
        _FakeUpload("refs.txt", b"[1] A. Author, Title, 2020."),
    ])

    assert [check["source"] for check in result["checks"]] == ["refs.txt"]
    assert result["skipped_files"] == [{"filename": "empty.txt", "reason": "The file is empty."}]
    assert [kwargs["original_filename"] for kwargs in api_main._test_created] == ["refs.txt"]
    assert list(tmp_path.rglob("*empty.txt")) == []


def test_batch_of_only_empty_files_is_refused(api_main, tmp_path):
    with pytest.raises(HTTPException) as exc:
        _start_batch(api_main, [_FakeUpload("a.txt", b""), _FakeUpload("b.txt", b"")])

    assert exc.value.status_code == 422
    assert exc.value.detail == "The files are empty."
    assert api_main._test_created == []
    assert list(tmp_path.rglob("*.txt")) == []


def _zip_upload(members):
    import io
    import zipfile

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return _FakeUpload("papers.zip", archive.getvalue())


def test_zip_skips_empty_members_like_empty_files(api_main, tmp_path):
    result = _start_batch(api_main, [_zip_upload({
        "empty.txt": b"", "nested/blank.bib": b"", "refs.txt": b"[1] A. Author, Title, 2020.",
    })])

    assert [check["source"] for check in result["checks"]] == ["refs.txt"]
    assert result["skipped_files"] == [
        {"filename": "empty.txt", "reason": "The file is empty."},
        {"filename": "blank.bib", "reason": "The file is empty."},
    ]
    assert [kwargs["original_filename"] for kwargs in api_main._test_created] == ["refs.txt"]
    assert [path.name.split("_", 2)[2] for path in tmp_path.rglob("*") if path.is_file()] == ["refs.txt"]


def test_zip_of_only_empty_members_is_refused(api_main, tmp_path):
    with pytest.raises(HTTPException) as exc:
        _start_batch(api_main, [_zip_upload({"a.txt": b"", "b.pdf": b""})])

    assert exc.value.status_code == 422
    assert exc.value.detail == "The files are empty."
    assert api_main._test_created == []
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == []


@pytest.mark.parametrize("kind", ["docx", "zip"])
def test_cancelled_upload_reclaims_files_after_worker_finishes(api_main, tmp_path, monkeypatch, kind):
    written = []

    async def scenario():
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        release = threading.Event()

        def finish_after_cancel(source, *_args):
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(timeout=5)
            output = source.with_suffix(source.suffix + ".txt")
            output.write_text("reference", encoding="utf-8")
            written.append(output)
            return output if kind == "docx" else ([{"path": str(output), "filename": output.name}], [])

        upload = _FakeUpload(f"stub.{kind}", b"harmless stub input")
        user = api_main.UserInfo(id=1, provider="test")
        if kind == "docx":
            monkeypatch.setattr(api_main, "_maybe_convert_to_text", finish_after_cancel)
            request = api_main.start_check(source_type="file", file=upload, current_user=user, use_llm=False)
        else:
            monkeypatch.setattr(api_main, "_extract_zip_batch_files", finish_after_cancel)
            request = api_main.start_batch_check_files(files=[upload], current_user=user, use_llm=False)
        task = asyncio.create_task(request)
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()

    asyncio.run(scenario())  # Drains the default executor before inspecting its outputs.
    assert len(written) == 1
    assert api_main._test_created == []
    assert not [path for path in tmp_path.rglob("*") if path.is_file()]


@pytest.mark.parametrize("kind", ["docx", "zip"])
def test_cancelled_upload_reclaims_the_upload_when_its_worker_fails(api_main, tmp_path, monkeypatch, kind):
    source_was_readable = []
    loop_errors = []

    async def scenario():
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _loop, context: loop_errors.append(context))
        entered = asyncio.Event()
        release = threading.Event()

        def fail_after_cancel(source, *_args):
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(timeout=5)
            source_was_readable.append(source.read_bytes() == b"harmless stub input")
            if kind == "docx":
                raise api_main.DocumentXmlBudgetExceeded("stub refusal")
            raise HTTPException(status_code=413, detail="stub refusal")

        upload = _FakeUpload(f"stub.{kind}", b"harmless stub input")
        user = api_main.UserInfo(id=1, provider="test")
        if kind == "docx":
            monkeypatch.setattr(api_main, "_maybe_convert_to_text", fail_after_cancel)
            request = api_main.start_check(source_type="file", file=upload, current_user=user, use_llm=False)
        else:
            monkeypatch.setattr(api_main, "_extract_zip_batch_files", fail_after_cancel)
            request = api_main.start_batch_check_files(files=[upload], current_user=user, use_llm=False)
        task = asyncio.create_task(request)
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()

    asyncio.run(scenario())  # Drains the default executor before inspecting its outputs.
    # The upload outlives the cancelled request while the worker still reads it.
    assert source_was_readable == [True]
    assert loop_errors == []
    assert api_main._test_created == []
    assert not [path for path in tmp_path.rglob("*") if path.is_file()]
