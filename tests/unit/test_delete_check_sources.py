"""Deleting a check also deletes its uploaded document or pasted text, unless another check uses it.

Real app, real SQLite and real files; only the scan itself is replaced.
"""

import asyncio
import os
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.auth import UserInfo
from backend.database import Database
from refchecker.utils.cache_utils import get_cached_artifact_path
from tests.unit.reference_file_samples import archive, docx, pdf
from tests.unit.test_check_attachments import api  # noqa: F401 (fixture)

pytestmark = pytest.mark.anyio

PDF = pdf(["Synthetic widgets in everyday practice"])
DOCX = docx("Synthetic widgets in everyday practice")
PASTE = "pasted_12345678-1234-1234-1234-123456789abc.txt"


def uploads(api):
    """Every document and pasted text on disk."""
    root = api.folder.parent
    return sorted(path.name.split("_", 1)[-1] for path in root.rglob("*") if path.is_file())


async def start(api, name="paper.pdf", content=PDF):
    response = await api.start(document=(name, content))
    assert response.status_code == 200, response.text
    return response.json()["check_id"], Path(response.json()["source"])


async def add(api, source, source_type="file", owner=None, bibliography=None, **options):
    """A stored check that names this source."""
    check_id = await api.database.create_pending_check("Synthetic", str(source), source_type, user_id=owner, **options)
    if bibliography:
        await api.database.update_check_bibliography_source(check_id, str(bibliography))
    await api.finish(check_id)
    return check_id


async def delete(api, check_id, status=200):
    response = await api.request("DELETE", f"/api/history/{check_id}")
    assert response.status_code == status, response.text


def stored(api, name="0-1_paper.pdf", folder="7"):
    path = api.folder.parent / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"Synthetic")
    return path


# ---- what is deleted ---------------------------------------------------


@pytest.mark.parametrize("name, content, files", [
    ("paper.pdf", PDF, ["paper.pdf"]),
    ("paper.docx", DOCX, ["paper.docx", "paper.docx.txt"]),
    ("notes.MD", b"# Synthetic", ["notes.MD", "notes.MD.txt"]),
    ("paper.docx.TXT", b"Synthetic", ["paper.docx.TXT"]),
])
async def test_the_uploaded_file_goes_with_its_check(api, name, content, files):
    check_id, _ = await start(api, name, content)
    other, _ = await start(api, "other.txt", b"Synthetic")
    assert uploads(api) == sorted([*files, "other.txt"])
    await delete(api, check_id)
    assert uploads(api) == ["other.txt"]


async def test_the_pasted_text_goes_with_its_check(api):
    response = await api.start(document=None, source_type="text", source_text="[1] Synthetic.")
    assert len(uploads(api)) == 1
    await delete(api, response.json()["check_id"])
    assert uploads(api) == []


@pytest.mark.parametrize("name, source_type, stays", [
    (PASTE, "text", False), (PASTE, "file", True), ("thesis.txt", "text", True), ("pasted_notes.txt", "text", True), (f"sub/{PASTE}", "text", True),
])
async def test_only_a_paste_in_the_former_temp_folder_goes_too(api, tmp_path, monkeypatch, name, source_type, stays):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    path = tmp_path / "temp" / "refchecker_texts" / name
    path.parent.mkdir(parents=True)
    path.write_text("Synthetic")
    await delete(api, await add(api, path, source_type))
    assert path.exists() == stays


@pytest.mark.parametrize("stored_as", ["configured", "resolved"])
async def test_the_data_folder_itself_may_be_a_link(api, tmp_path, monkeypatch, stored_as):
    (tmp_path / "volume").mkdir()
    (tmp_path / "data").symlink_to(tmp_path / "volume")
    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(tmp_path / "data"))
    check_id, source = await start(api)
    if stored_as == "resolved":
        await delete(api, check_id)
        source = tmp_path / "volume" / "uploads" / "7" / "0-1_paper.pdf"
        source.parent.mkdir()
        source.write_bytes(PDF)
        check_id = await add(api, source)
    assert source.exists()
    await delete(api, check_id)
    assert not source.exists()


@pytest.mark.parametrize("files", [
    [("a.pdf", PDF), ("b.docx", DOCX)],
    [("all.zip", archive({"a.pdf": PDF, "b.docx": DOCX}))],
])
@pytest.mark.parametrize("whole", [True, False])
async def test_a_batch_takes_its_files_along(api, files, whole):
    started = await api.request("POST", "/api/check/batch/files", files=[("files", item) for item in files], data={"use_llm": "false"})
    assert started.status_code == 200, started.text
    batch = started.json()
    assert uploads(api) == ["1_a.pdf", "2_b.docx"]
    (api.folder.parent / "None" / next(p.name for p in api.folder.parent.rglob("*b.docx"))).with_suffix(".docx.txt").write_text("Converted later")
    left_behind = stored(api, "0-0_left behind.pdf")
    if whole:
        assert (await api.request("DELETE", f"/api/batch/{batch['batch_id']}")).status_code == 200
    else:
        for check in batch["checks"]:
            await delete(api, check["check_id"])
    assert uploads(api) == ["left behind.pdf"] and left_behind.exists()  # Older remains are not looked for.


async def test_the_bibliography_file_of_the_check_goes_too(api):
    bibliography = stored(api, "1_2101.00001_bibliography.txt", "bibliography")
    await delete(api, await add(api, "https://arxiv.org/abs/2101.00001", "url", bibliography=bibliography))
    assert not bibliography.exists()


async def start_link(api, monkeypatch, fetch):
    """The real scan of a link, up to its stored bibliography; only the download is replaced."""
    from backend import refchecker_wrapper as wrapper

    async def stop_after_bibliography(*_):
        raise asyncio.CancelledError

    monkeypatch.setattr(api.main, "run_check", api.run_check)
    monkeypatch.setattr(wrapper, "get_arxiv_paper_by_id", lambda _: SimpleNamespace(title="Synthetic paper"))
    monkeypatch.setattr(wrapper, "get_bibtex_content", fetch)
    monkeypatch.setattr(wrapper.ProgressRefChecker, "_extract_references_from_bibtex", stop_after_bibliography)
    started = await api.start(document=None, source_type="url", source_value="2101.12345")
    assert started.status_code == 200, started.text
    return started.json()["check_id"], api.main.active_checks[started.json()["session_id"]]


async def test_deleting_a_running_link_does_not_leave_a_late_bibliography(api, monkeypatch):
    monkeypatch.setattr(api.main, "get_user_id_filter", lambda user: user.id)
    loop = asyncio.get_running_loop()
    fetching, fetched = asyncio.Event(), asyncio.Event()
    release = threading.Event()

    def fetch(_paper):
        loop.call_soon_threadsafe(fetching.set)
        if not release.wait(10):
            raise RuntimeError("The test did not release the offline fetch")
        loop.call_soon_threadsafe(fetched.set)
        return "@article{synthetic, title={Synthetic paper}}"

    owner = api.user
    check_id, active = await start_link(api, monkeypatch, fetch)
    try:
        await asyncio.wait_for(fetching.wait(), 8)
        api.user = UserInfo(id=9, provider="local", name="Other user")
        await delete(api, check_id, status=404)
        assert not active["cancel_event"].is_set() and not active["task"].done()
        api.user = owner
        await delete(api, check_id)
        assert await api.database.get_check_by_id(check_id) is None
    finally:
        release.set()
        await asyncio.wait_for(active["task"], 10)
    await asyncio.wait_for(fetched.wait(), 10)
    assert uploads(api) == []


async def test_a_bibliography_that_is_just_being_saved_goes_too(api, monkeypatch):
    saving, resume = asyncio.Event(), asyncio.Event()
    save = api.database.update_check_bibliography_source

    async def slow(*args):
        saving.set()
        await resume.wait()
        await save(*args)

    monkeypatch.setattr(api.database, "update_check_bibliography_source", slow)
    check_id, active = await start_link(api, monkeypatch, lambda _: "@article{synthetic, title={Synthetic paper}}")
    await asyncio.wait_for(saving.wait(), 8)
    assert uploads(api) == ["2101.12345_bibliography.txt"]
    deletion = asyncio.create_task(delete(api, check_id))
    await asyncio.sleep(0.3)
    resume.set()
    await asyncio.wait_for(deletion, 10)
    await asyncio.wait_for(active["task"], 10)
    assert uploads(api) == []


async def test_a_link_deleted_before_its_scan_is_registered_gets_no_bibliography(api, monkeypatch):
    """The row is already listed, but there is no scan yet that the deletion could stop."""
    created, resume = asyncio.Event(), asyncio.Event()
    log = api.main._log_usage_event_safe

    async def pause(kind, **details):
        if kind == "check.started":
            created.set()
            await resume.wait()
        await log(kind, **details)

    monkeypatch.setattr(api.main, "_log_usage_event_safe", pause)
    starting = asyncio.create_task(start_link(api, monkeypatch, lambda _: "@article{synthetic, title={Synthetic paper}}"))
    await asyncio.wait_for(created.wait(), 8)
    (listed,) = await api.database.get_history()
    assert not any(meta["check_id"] == listed["id"] for meta in api.main.active_checks.values())
    await delete(api, listed["id"])
    resume.set()
    _, active = await asyncio.wait_for(starting, 10)
    await asyncio.wait_for(active["task"], 10)
    assert uploads(api) == []


async def test_a_text_that_is_still_extracted_is_not_stored_after_the_deletion(api, tmp_path, monkeypatch):
    check_id, _ = await start(api, "notes.txt", b"Synthetic")
    kept = tmp_path / "cache" / "paper_text" / f"{check_id}.txt"
    assert (await api.request("GET", f"/api/paper-text/{check_id}")).json()["text"] == "Synthetic"
    assert kept.exists()
    kept.unlink()
    reading, resume, read = threading.Event(), threading.Event(), api.main._read_source_text_file

    def slow(path):
        text = read(path)
        reading.set()
        assert resume.wait(10)
        return text

    monkeypatch.setattr(api.main, "_read_source_text_file", slow)
    opened = asyncio.create_task(api.request("GET", f"/api/paper-text/{check_id}"))
    assert await asyncio.to_thread(reading.wait, 8)
    try:
        await delete(api, check_id)
    finally:
        resume.set()
    assert (await asyncio.wait_for(opened, 10)).status_code == 200
    assert not kept.exists()


async def test_deleting_an_uploaded_document_stops_its_scan_only(api):
    (first, _), (second, _) = await start(api), await start(api)
    stops = {meta["check_id"]: meta["cancel_event"] for meta in api.main.active_checks.values()}
    await delete(api, first)
    assert stops[first].is_set() and not stops[second].is_set()


async def test_delete_methods_return_only_the_removed_sources(api):
    batch = {"batch_id": "synthetic"}
    bibliography = str(stored(api, "1_2101.00001_bibliography.txt", "bibliography"))
    first = await api.database.create_pending_check("Synthetic", "one.pdf", "file", user_id=7, **batch)
    second = await add(api, "https://example.invalid/paper", "url", owner=7, bibliography=bibliography, **batch)
    other = await add(api, "other.pdf", owner=9, **batch)
    assert await api.database.delete_check(first, user_id=9) == []
    assert await api.database.delete_check(first, user_id=7) == [
        {"id": first, "source_type": "file", "paper_source": "one.pdf", "bibliography_source_path": None},
    ]
    assert await api.database.delete_batch("synthetic", user_id=7) == [
        {"id": second, "source_type": "url", "paper_source": "https://example.invalid/paper",
         "bibliography_source_path": bibliography},
    ]
    assert (await api.database.get_check_by_id(other))["status"] == "completed"
    assert await api.database.delete_batch("synthetic", user_id=7) == []


async def test_texts_and_images_made_from_the_document_go_too(api, tmp_path):
    check_id, source = await start(api)
    again = (await api.request("POST", f"/api/recheck/{check_id}")).json()["check_id"]
    cache = tmp_path / "cache"

    def make(path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Synthetic")
        return path

    own = {number: [make(cache / "paper_text" / f"{number}.txt"), make(cache / "paper_text" / f"{number}.gen.pdf"),
                    make(cache / "annotated" / f"{number}-corrections.pdf")] for number in (check_id, again)}
    images = [make(get_cached_artifact_path(str(cache), str(source), name)) for name in ("thumbnail.png", "preview.png", "page_0000.png")]
    others = [make(get_cached_artifact_path(str(cache), str(source), "bibliography.json")), make(cache / "paper_text" / f"{check_id}0.txt"),
              make(cache / "url_0123456789abcdef" / "thumbnail.png"), make(cache / "llm_responses" / ("0" * 64 + ".json"))]

    await delete(api, check_id)
    assert not any(path.exists() for path in own[check_id])
    assert all(path.exists() for path in [source, *own[again], *images, *others])
    await delete(api, again)
    assert not any(path.exists() for path in [source, *own[again], *images])
    assert all(path.exists() for path in others)


# ---- what another check still uses -------------------------------------


@pytest.mark.parametrize("name, content", [("paper.pdf", PDF), ("paper.docx", DOCX)])
async def test_a_recheck_keeps_the_file_until_it_is_deleted_as_well(api, name, content):
    check_id, source = await start(api, name, content)
    files = uploads(api)
    again = (await api.request("POST", f"/api/recheck/{check_id}")).json()["check_id"]
    await delete(api, check_id)
    assert uploads(api) == files and source.exists()
    await delete(api, again)
    assert uploads(api) == []


@pytest.mark.parametrize("status", ["in_progress", "cancelled", "error", "completed"])
async def test_a_check_of_another_user_counts_in_every_state(api, status):
    source = stored(api)
    other = await add(api, source, owner=9)
    await api.finish(other, status=status)
    await delete(api, await add(api, source))
    assert source.exists()


@pytest.mark.parametrize("spelling", [
    lambda path: path.parent / ".." / path.parent.name / path.name,
    lambda path: f"{path.parent}//./{path.name}",
    lambda path: path.with_name(path.name.upper()),
    lambda path: os.path.relpath(path),
    lambda path: path.parent.parent.parent / "link" / path.name,
    lambda path: path.parent.parent.parent / "link.docx",
    lambda path: f"{path}.txt",
    lambda path: Path("/somewhere/else") / path.name,
])
async def test_other_spellings_of_the_path_count(api, tmp_path, spelling):
    source = stored(api, "0-1_paper.docx")
    (tmp_path / "link").symlink_to(source.parent)
    (tmp_path / "link.docx").symlink_to(source)
    await add(api, spelling(source))
    await delete(api, await add(api, source))
    assert source.exists()


async def test_a_file_named_as_bibliography_of_another_check_stays(api):
    source = stored(api, "1_paper.txt")
    await add(api, "https://example.org/a", "url", bibliography=source)
    await delete(api, await add(api, source))
    assert source.exists()


async def test_a_batch_keeps_a_file_that_a_check_outside_uses(api):
    shared, own = stored(api, "1_shared.pdf"), stored(api, "2_own.pdf")
    await add(api, shared)
    for path in (shared, own, own):
        await add(api, path, batch_id="batch", batch_label="Batch")
    assert (await api.request("DELETE", "/api/batch/batch")).status_code == 200
    assert shared.exists() and not own.exists()


async def test_a_recheck_started_meanwhile_does_not_lose_the_file(api, monkeypatch):
    check_id, source = await start(api)
    has_read, go_on = asyncio.Event(), asyncio.Event()
    acquire = api.main._acquire_user_check_slot

    async def slow(user_id):
        has_read.set()
        await go_on.wait()
        return await acquire(user_id)

    monkeypatch.setattr(api.main, "_acquire_user_check_slot", slow)
    recheck = asyncio.create_task(api.request("POST", f"/api/recheck/{check_id}"))
    await has_read.wait()
    deleting = asyncio.create_task(delete(api, check_id))
    await asyncio.sleep(0.3)
    go_on.set()
    assert (await recheck).status_code == 200
    await deleting
    assert source.exists()


def test_requests_can_wait_for_each_other_in_every_event_loop():
    from backend import main

    running = []

    @main._with_source_files
    async def work():
        running.append(1)
        assert len(running) == 1
        await asyncio.sleep(0.01)
        running.pop()

    async def together():
        await asyncio.gather(work(), work(), work())

    for _ in range(2):
        asyncio.run(together())


async def test_a_cancelled_request_first_finishes_its_files(api, monkeypatch):
    from backend import check_sources

    (first, first_source), (second, second_source) = await start(api), await start(api)
    working, go_on = threading.Event(), threading.Event()
    delete_files = check_sources._delete

    def slow(checks, *args):
        if checks[0]["id"] == first:
            working.set()
            assert go_on.wait(5)
        return delete_files(checks, *args)

    monkeypatch.setattr(check_sources, "_delete", slow)
    cancelled = asyncio.create_task(delete(api, first))
    assert await asyncio.to_thread(working.wait, 5)
    waiting = asyncio.create_task(delete(api, second))
    given_up = asyncio.create_task(delete(api, second))
    await asyncio.sleep(0.1)
    cancelled.cancel()
    given_up.cancel()
    await asyncio.sleep(0.2)
    assert not waiting.done() and second_source.exists()
    go_on.set()
    await waiting
    assert not first_source.exists() and not second_source.exists()
    assert cancelled.cancelled() and given_up.cancelled()


# ---- what is never deleted ---------------------------------------------


@pytest.mark.parametrize("place", ["outside", "dots", "link", "link inside", "linked folder", "dots inside", "folder linked inside", "folder linked from outside", "folder", "attachment", "data", "missing", "inline"])
async def test_only_files_stored_by_the_server_are_deleted(api, tmp_path, place):
    outside = tmp_path / "home" / "thesis.pdf"
    outside.parent.mkdir()
    outside.write_bytes(PDF)
    inside = stored(api)
    linked = inside.parent / "linked"
    linked.symlink_to(outside.parent)
    link = inside.parent / "link.pdf"
    link.symlink_to(outside)
    link_inside = inside.parent / "link inside.pdf"
    link_inside.symlink_to(inside)
    (inside.parent.parent / "other").symlink_to(inside.parent)
    (tmp_path / "alias").symlink_to(inside.parent)
    if place == "attachment":
        await api.add(await api.check(), ("widgets.pdf", PDF))
    attached = api.stored()
    source = {
        "outside": outside, "dots": inside.parent / ".." / ".." / "home" / outside.name, "link": link, "link inside": link_inside, "linked folder": linked / outside.name,
        "dots inside": inside.parent / ".." / inside.parent.name / inside.name, "folder linked inside": inside.parent.parent / "other" / inside.name,
        "folder linked from outside": tmp_path / "alias" / inside.name,
        "folder": inside.parent, "attachment": api.folder / "".join(attached), "data": tmp_path / "history.db",
        "missing": inside.with_name("missing.pdf"), "inline": "Synthetic text, pasted long ago.\n" * 400,
    }[place]
    await delete(api, await add(api, source, "text" if place == "inline" else "file"))
    assert outside.exists() and inside.exists() and link.is_symlink() and api.stored() == attached
    assert (tmp_path / "history.db").exists() and len(attached) == (place == "attachment")


async def test_a_link_never_names_a_file_of_the_server(api):
    source = stored(api)
    await delete(api, await add(api, source, "url"))
    assert source.exists()


async def test_a_linked_temp_folder_leads_nowhere(api, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    (tmp_path / "home").mkdir()
    (tmp_path / "temp").mkdir()
    (tmp_path / "temp" / "refchecker_texts").symlink_to(tmp_path / "home")
    text = tmp_path / "home" / PASTE
    text.write_text("Synthetic")
    await delete(api, await add(api, tmp_path / "temp" / "refchecker_texts" / PASTE, "text"))
    assert text.exists()


@pytest.mark.parametrize("ending", ["", "-wal", "-shm", "-journal"])
@pytest.mark.parametrize("cleared", [False, True])
async def test_a_local_database_named_like_a_cache_file_stays(api, tmp_path, monkeypatch, cleared, ending):
    check_id, source = await start(api)
    main_file = tmp_path / "cache" / "paper_text" / f"{check_id}.txt"
    database = main_file if not ending else tmp_path / "cache" / "llm_responses" / f"{'0' * 64}.json"
    if ending:  # Whatever the cache calls it, a file beside the database belongs to it.
        monkeypatch.setattr(api.main, "scan_cache_dir", lambda *_: ([str(database), f"{database}{ending}"], [], False))
    database.parent.mkdir(parents=True)
    for path in {database, Path(f"{database}{ending}")}:
        path.write_bytes(b"Synthetic database")
    monkeypatch.setenv("REFCHECKER_OPENALEX_DB_PATH", str(database))
    if cleared:
        api.user = UserInfo(id=0, provider="local", name="Admin", is_admin=True)
        assert (await api.request("DELETE", "/api/admin/cache-files")).status_code == 200
    else:
        await delete(api, check_id)
        assert not source.exists()
    assert database.exists() and Path(f"{database}{ending}").exists()


async def test_the_files_beside_a_linked_database_stay(api, tmp_path, monkeypatch):
    database = tmp_path / "cache" / "openalex.db"
    database.parent.mkdir()
    log = Path(f"{database}-wal")
    for path in (database, log):
        path.write_bytes(b"Synthetic database")
    (tmp_path / "linked.db").symlink_to(database)
    monkeypatch.setenv("REFCHECKER_OPENALEX_DB_PATH", str(tmp_path / "linked.db"))
    monkeypatch.setattr(api.main, "scan_cache_dir", lambda *_: ([str(database), str(log)], [], False))
    await delete(api, (await start(api))[0])
    assert database.exists() and log.exists()


async def test_a_document_named_like_a_file_made_for_the_deleted_check_stays(api, tmp_path, monkeypatch):
    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REFCHECKER_CACHE_DIR", str(tmp_path))
    check_id, _ = await start(api)
    document = tmp_path / "paper_text" / f"{check_id}.txt"
    document.parent.mkdir()
    document.write_text("Synthetic")
    await add(api, document)
    await delete(api, check_id)
    assert document.exists()


async def test_a_local_database_among_the_uploads_stays(api, monkeypatch):
    database = stored(api, "openalex.db")
    monkeypatch.setenv("REFCHECKER_OPENALEX_DB_PATH", str(database))
    await delete(api, await add(api, database))
    assert database.exists()


async def test_a_cache_outside_the_data_folder_keeps_files_named_by_number(api, tmp_path, monkeypatch):
    """Another profile can use it as well, and its checks have the same numbers."""
    shared = tmp_path / "elsewhere"
    monkeypatch.setenv("REFCHECKER_CACHE_DIR", str(shared))
    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(tmp_path / "profile"))
    check_id, source = await start(api)
    image = Path(get_cached_artifact_path(str(shared), str(source), "thumbnail.png"))
    others = [shared / "paper_text" / f"{check_id}.txt", shared / "llm_responses" / ("0" * 64 + ".json")]
    for path in (image, *others):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Synthetic")
    await delete(api, check_id)
    assert not source.exists() and not image.exists()
    # Nothing of this one was made, which must not mean everything.
    await delete(api, await add(api, "https://example.org/paper", "url"))
    assert all(path.exists() for path in others)


async def test_the_file_stays_with_a_check_that_is_not_deleted(api, monkeypatch):
    source = stored(api)
    check_id = await add(api, source, owner=9)
    monkeypatch.setattr(api.main, "get_user_id_filter", lambda user: user.id)
    api.user = UserInfo(id=8, provider="local", name="Other")
    await delete(api, check_id, 404)

    async def broken(*args, **options):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(api.database, "delete_check", broken)
    await delete(api, check_id, 500)
    assert source.exists()


async def test_a_file_that_cannot_be_deleted_does_not_stop_the_deletion(api, monkeypatch, caplog):
    stuck, free = stored(api, "1_secret name.pdf"), stored(api, "2_free.pdf")
    for path in (stuck, free):
        await add(api, path, batch_id="batch", batch_label="Batch")
    unlink = Path.unlink

    def refuse(path, *args, **options):
        if path.name == stuck.name:
            raise PermissionError(13, "Permission denied", str(path))
        return unlink(path, *args, **options)

    monkeypatch.setattr(Path, "unlink", refuse)
    assert (await api.request("DELETE", "/api/batch/batch")).json()["deleted_count"] == 2
    assert stuck.exists() and not free.exists()
    assert "PermissionError" in caplog.text and "secret name" not in caplog.text


async def test_an_image_that_cannot_be_deleted_does_not_keep_the_others(api, tmp_path, monkeypatch, caplog):
    check_id, source = await start(api, "secret name.pdf")
    images = [Path(get_cached_artifact_path(str(tmp_path / "cache"), str(source), name, create_dir=True)) for name in ("preview.png", "thumbnail.png")]
    text = tmp_path / "cache" / "paper_text" / f"{check_id}.txt"
    text.parent.mkdir()
    for path in (*images, text):
        path.write_text("Synthetic")
    unlink, refused = os.unlink, []

    def refuse_first(path, *args, **options):
        if "cache" in Path(path).parts and not refused:
            refused.append(Path(path))
            raise PermissionError(13, "Permission denied", str(path))
        return unlink(path, *args, **options)

    monkeypatch.setattr(api.main.os, "unlink", refuse_first)
    await delete(api, check_id)
    assert not source.exists() and [path for path in (*images, text) if path.exists()] == refused
    assert "PermissionError" in caplog.text and "secret name" not in caplog.text.split("Could not delete", 1)[1]


async def test_a_failing_cleanup_does_not_stop_the_deletion(api, monkeypatch, caplog):
    from backend import check_sources

    source = stored(api, "1_secret name.pdf")
    check_id = await add(api, source)

    async def broken(*args):
        raise OSError(5, "Input/output error", str(source))

    monkeypatch.setattr(check_sources, "delete_unused", broken)
    await delete(api, check_id)
    assert (await api.request("GET", f"/api/history/{check_id}")).status_code == 404
    assert "OSError" in caplog.text and "secret name" not in caplog.text
