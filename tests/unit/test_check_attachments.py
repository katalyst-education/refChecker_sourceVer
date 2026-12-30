"""Reference files attached to a check: upload, ZIP, limits, access, assignment and deletion.

Real app, real SQLite and real files; only the scan itself is replaced.
"""

import asyncio
import json
import sqlite3
import sys
import zipfile

import pytest
from httpx import ASGITransport, AsyncClient

from backend.auth import UserInfo
from backend.database import Database
from tests.unit.reference_file_samples import archive, docx, html, pdf

pytestmark = pytest.mark.anyio

WIDGETS = {"title": "Synthetic widgets in everyday practice", "authors": ["Ada Example"], "year": 2021, "status": "verified"}
GADGETS = {"title": "Reliable gadgets at rest", "authors": ["C. Tester"], "year": 2019, "status": "unverified"}
WIDGETS_PDF = pdf(["Synthetic widgets in everyday practice", "Ada Example", "2021"])
GADGETS_DOCX = docx("Reliable gadgets at rest", "C. Tester", "2019")
OTHER_HTML = html("<h1>Something else entirely</h1><p>Nobody Known, in a longer synthetic sentence.</p>")
UNSUPPORTED = "Only PDF, DOCX and HTML files can be attached."


class Api:
    """The app as one user sees it; ``user`` can change between requests."""

    def __init__(self, main, database, folder):
        self.main, self.database, self.folder = main, database, folder
        self.user = UserInfo(id=0, provider="local", name="Fixture")
        self.scans = []
        self.run_check = main.run_check

    async def request(self, method, path, **options):
        async with AsyncClient(transport=ASGITransport(app=self.main.app), base_url="http://test") as client:
            return await client.request(method, path, **options)

    async def start(self, *files, document=("paper.txt", b"Synthetic document"), **data):
        parts = [("reference_files", (name, content)) for name, content in files]
        if document:
            parts.append(("file", document))
        return await self.request("POST", "/api/check", files=parts, data={"source_type": "file", "use_llm": "false", **data})

    async def check(self, refs=(WIDGETS, GADGETS), status="completed", owner=None):
        document = self.folder.parents[1] / "paper.txt"
        document.write_text("Synthetic document", encoding="utf-8")
        check_id = await self.database.create_pending_check("Synthetic", str(document), "file", user_id=owner)
        await self.finish(check_id, refs, status)
        return check_id

    async def finish(self, check_id, refs=(WIDGETS, GADGETS), status="completed"):
        await self.database.update_check_results(
            check_id=check_id, paper_title="Synthetic", total_refs=len(refs), errors_count=0, warnings_count=0,
            suggestions_count=0, unverified_count=0, refs_with_errors=0, refs_with_warnings_only=0, refs_verified=0,
            results=[dict(ref) for ref in refs], status=status)

    async def add(self, check_id, *files, **data):
        return await self.request("POST", f"/api/check/{check_id}/attachments",
                                  files=[("reference_files", item) for item in files], data=data)

    async def files(self, check_id):
        """The list once every file has been read."""
        for _ in range(200):
            response = await self.request("GET", f"/api/check/{check_id}/attachments")
            assert response.status_code == 200, response.text
            files = response.json()["files"]
            if all(item["match"]["state"] != "reading" for item in files):
                return files
            await asyncio.sleep(0.01)
        raise AssertionError("The files were never read")

    async def references(self, check_id):
        return (await self.request("GET", f"/api/history/{check_id}")).json()["results"]

    def stored(self):
        return sorted(path.name for path in self.folder.glob("*")) if self.folder.exists() else []


@pytest.fixture
async def api(tmp_path, monkeypatch):
    from backend import attachment_routes, main

    database = Database(str(tmp_path / "history.db"))
    await database.init_db()
    found = Api(main, database, tmp_path / "uploads" / "attachments")
    monkeypatch.setattr(main, "db", database)
    monkeypatch.setenv("REFCHECKER_DATA_DIR", str(tmp_path))

    async def scan(*args, **options):
        found.scans.append((args, options))

    monkeypatch.setattr(main, "run_check", scan)
    # Other tests reload backend.auth and backend.main.
    for dependency in {sys.modules["backend.auth"].require_user, attachment_routes.require_user, main.require_user}:
        monkeypatch.setitem(main.app.dependency_overrides, dependency, lambda: found.user)
    yield found
    for session, active in list(main.active_checks.items()):
        if active["check_id"] in {args[1] for args, _ in found.scans}:
            main.active_checks.pop(session)


# ---- starting a check --------------------------------------------------


async def test_files_and_a_zip_start_one_check(api):
    response = await api.start(("widgets.pdf", WIDGETS_PDF), ("sources.zip", archive({
        "sources/gadgets.docx": GADGETS_DOCX, "page.HTM": OTHER_HTML, "data.xlsx": b"x", "__MACOSX/._a.pdf": b"x", ".DS_Store": b"x"})))
    assert response.status_code == 200, response.text
    started = response.json()
    assert started["attachments"] == {"added": 3, "rejected": [{"name": "data.xlsx", "archive": "sources.zip", "reason": UNSUPPORTED}]}
    assert len(api.scans) == 1 and "batch_id" not in started
    files = await api.files(started["check_id"])
    assert [(item["name"], item["type"], item["archive"]) for item in files] == [
        ("widgets.pdf", "PDF", None), ("gadgets.docx", "DOCX", "sources.zip"), ("page.HTM", "HTML", "sources.zip")]
    assert files[0]["size"] == len(WIDGETS_PDF) and len(api.stored()) == 3
    assert {item["match"]["state"] for item in files} == {"waiting"}  # The references are not read yet.


async def test_pasted_text_takes_reference_files_as_well(api):
    response = await api.start(("widgets.pdf", WIDGETS_PDF), document=None, source_type="text", source_text="[1] Synthetic.")
    assert response.json()["attachments"]["added"] == 1


async def test_the_scan_does_not_learn_about_the_files(api):
    """AC9: the check runs with the same input, with and without attached files."""
    await api.start()
    await api.start(("widgets.pdf", WIDGETS_PDF))
    (plain, plain_options), (attached, attached_options) = api.scans
    assert plain_options == attached_options

    def comparable(args):
        return [value for index, value in enumerate(args) if index not in (0, 1, 2) and not isinstance(value, asyncio.Event)]

    assert comparable(plain) == comparable(attached)
    assert "attach" not in str(attached[2])


async def test_files_removed_from_a_zip_before_the_start_are_not_stored(api):
    zipped = archive({"a.pdf": WIDGETS_PDF, "b.docx": GADGETS_DOCX, "c.html": OTHER_HTML})
    response = await api.start(("one.pdf", WIDGETS_PDF), ("sources.zip", zipped), reference_skip=json.dumps({"1": [0, 2]}))
    assert [item["name"] for item in await api.files(response.json()["check_id"])] == ["one.pdf", "b.docx"]


@pytest.mark.parametrize("skip", ["{", "[1]", '{"0": "x"}', '{"x": [1]}', '{"0": [1e999]}', "[" * 100_000])
async def test_an_unusable_selection_is_refused(api, skip):
    assert (await api.start(("a.pdf", WIDGETS_PDF), reference_skip=skip)).status_code == 422
    assert api.scans == [] and api.stored() == []


# ---- what is accepted --------------------------------------------------


@pytest.mark.parametrize("name, content, reason", [
    ("notes.txt", b"text", UNSUPPORTED), ("inner.zip.exe", b"x", UNSUPPORTED), ("noextension", b"x", UNSUPPORTED),
    ("empty.pdf", b"", "The file is empty."), ("fake.pdf", b"not a pdf", "The file is not a valid PDF file."),
    ("fake.docx", b"PK\x03\x04", "The file is not a valid DOCX file."),
    ("zip.docx", archive({"a.txt": b"x"}), "The file is not a valid DOCX file."),
    ("binary.html", b"\x00\x01\x02", "The file is not a valid HTML file."),
])
async def test_an_unsuitable_file_is_refused_with_its_reason(api, name, content, reason):
    check_id = await api.check()
    alone = await api.add(check_id, (name, content), ("good.pdf", WIDGETS_PDF))
    assert alone.json() == {"added": 1, "rejected": [{"name": name, "archive": None, "reason": reason}]}
    zipped = await api.add(check_id, ("sources.zip", archive({name: content, "good.pdf": WIDGETS_PDF})))
    assert zipped.json() == {"added": 1, "rejected": [{"name": name, "archive": "sources.zip", "reason": reason}]}
    assert len(api.stored()) == 2


@pytest.mark.parametrize("name", ["../../evil.pdf", "/etc/evil.pdf", "a/../../evil.pdf", "..\\evil.pdf", "C:\\evil.pdf"])
async def test_paths_outside_the_archive_are_refused(api, name):
    response = await api.add(await api.check(), ("sources.zip", archive({name: WIDGETS_PDF, "sub/good.pdf": WIDGETS_PDF})))
    assert response.json()["added"] == 1
    [refused] = response.json()["rejected"]
    assert refused["reason"] == "The path points outside the archive." and "/" not in refused["name"]
    assert len(api.stored()) == 1


async def test_limits_for_size_number_and_unpacked_total(api, monkeypatch):
    from backend import check_attachments

    check_id = await api.check()
    large = WIDGETS_PDF + b" " * 5000
    monkeypatch.setattr(check_attachments, "MAX_FILE_BYTES", 4000)
    response = await api.add(check_id, ("large.pdf", large), ("sources.zip", archive({"large.pdf": large, "good.pdf": WIDGETS_PDF})))
    assert response.json()["added"] == 1
    assert ["larger than" in item["reason"] for item in response.json()["rejected"]] == [True, True]

    monkeypatch.setattr(check_attachments, "MAX_FILES", 3)
    response = await api.add(check_id, *[(f"{number}.pdf", WIDGETS_PDF) for number in range(4)])
    assert response.json()["added"] == 2
    assert {item["reason"] for item in response.json()["rejected"]} == {"A check can have at most 3 reference files."}
    assert len(await api.files(check_id)) == 3

    monkeypatch.setattr(check_attachments, "MAX_FILES", 0)
    monkeypatch.setattr(check_attachments, "MAX_TOTAL_BYTES", len(WIDGETS_PDF) + 10)
    for upload in ([("sources.zip", archive({"a.pdf": WIDGETS_PDF, "b.pdf": WIDGETS_PDF}))], [("a.pdf", WIDGETS_PDF), ("b.pdf", WIDGETS_PDF)]):
        response = await api.add(check_id, *upload)
        assert response.json()["added"] == 1
        assert "in one upload" in response.json()["rejected"][0]["reason"]
    assert len(api.stored()) == 5


async def test_by_default_there_are_no_limits(api):
    check_id = await api.check()
    assert (await api.request("GET", f"/api/check/{check_id}/attachments")).json()["limits"] == {"files": None, "file_bytes": None, "total_bytes": None}
    large = WIDGETS_PDF + b" " * (30 * 1024 * 1024)
    response = await api.add(check_id, ("large.pdf", large), ("sources.zip", archive({f"{number}.pdf": WIDGETS_PDF for number in range(2100)})))
    assert response.json() == {"added": 2101, "rejected": []}


async def test_an_archive_that_unpacks_to_far_more_than_its_size_is_refused(api, monkeypatch):
    from backend import check_attachments

    monkeypatch.setattr(check_attachments, "EXPANSION_FROM_BYTES", 1_000_000)
    bomb = archive({f"{number}.html": b"<p>" + b" " * 900_000 for number in range(4)})
    response = await api.add(await api.check(), ("bomb.zip", bomb))
    assert response.json()["added"] == 1
    assert {item["reason"] for item in response.json()["rejected"]} == {"The ZIP archive unpacks to far more than its size."}
    assert len(api.stored()) == 1


@pytest.mark.parametrize("name, content", [("a.pdf", WIDGETS_PDF), ("a.zip", archive({"b.pdf": WIDGETS_PDF}))])
async def test_the_last_free_space_is_not_used(api, monkeypatch, name, content):
    from backend import check_attachments

    check_id = await api.check()
    monkeypatch.setattr(check_attachments, "MIN_FREE_BYTES", 2 ** 60)
    response = await api.add(check_id, (name, content))
    assert response.json()["added"] == 0 and response.json()["rejected"][0]["reason"] == "There is not enough space left on the server."
    assert api.stored() == []


async def test_a_zip_header_that_lies_about_the_size_does_not_help(api, monkeypatch):
    from backend import check_attachments

    large = WIDGETS_PDF + b" " * 50_000
    zipped = bytearray(archive({"bomb.pdf": large}))
    zipped = bytes(zipped).replace(len(large).to_bytes(4, "little"), (100).to_bytes(4, "little"))
    monkeypatch.setattr(check_attachments, "MAX_FILE_BYTES", 4000)
    response = await api.add(await api.check(), ("sources.zip", zipped))
    assert response.json()["added"] == 0 and len(response.json()["rejected"]) == 1
    assert api.stored() == []


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
async def test_a_compression_that_unpacks_without_a_limit_is_refused(api, compression):
    zipped = archive({"a.pdf": WIDGETS_PDF}, compression)
    response = await api.add(await api.check(), ("sources.zip", zipped))
    assert response.json() == {"added": 0, "rejected": [
        {"name": "a.pdf", "archive": "sources.zip", "reason": "The file is compressed in a way that is not supported."}]}
    assert api.stored() == []


@pytest.mark.parametrize("content, reason", [
    (b"no archive", "The ZIP archive could not be read."), (archive({}), "The ZIP archive has no files."),
])
async def test_an_unusable_archive_is_reported_as_a_whole(api, content, reason):
    response = await api.add(await api.check(), ("sources.zip", content))
    assert response.json() == {"added": 0, "rejected": [{"name": "sources.zip", "archive": None, "reason": reason}]}
    assert api.stored() == []


@pytest.mark.parametrize("name, reason", [("sources.zip", "The ZIP archive has too many entries."), ("sources.docx", "The file is not a valid DOCX file.")])
async def test_a_huge_directory_is_refused_before_it_is_read(api, monkeypatch, name, reason):
    import zipfile

    from backend import check_attachments

    content = archive({"word/document.xml": b"x", **{f"{number}.pdf": b"" for number in range(200)}})
    check_id = await api.check()
    monkeypatch.setattr(check_attachments, "MAX_DIRECTORY_BYTES", 5000)
    monkeypatch.setattr(zipfile.ZipFile, "_RealGetContents", lambda self: pytest.fail("The directory was read"))
    response = await api.add(check_id, (name, content))
    assert response.json() == {"added": 0, "rejected": [{"name": name, "archive": None, "reason": reason}]}
    assert api.stored() == []


@pytest.mark.parametrize("name", ["a.pdf", "a.zip"])
async def test_a_full_disk_leaves_nothing_behind(api, monkeypatch, name):
    from backend import check_attachments

    check_id = await api.check()
    monkeypatch.setattr(check_attachments, "_CHUNK", 100)

    def full(received, size):
        if size > 200:
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(check_attachments.Received, "require_size", full)
    monkeypatch.setattr(check_attachments, "_require_archive_size", lambda size: full(None, size))
    with pytest.raises(OSError):
        await api.add(check_id, (name, WIDGETS_PDF))
    assert api.stored() == []


async def test_names_in_a_zip_keep_their_umlauts(api):
    unmarked = archive({"Xbersicht.pdf": WIDGETS_PDF}).replace(b"Xbersicht.pdf", "Übersicht".encode()[:2] + b"ersicht.pdf")
    check_id = await api.check()
    await api.add(check_id, ("a.zip", archive({"Größe.pdf": WIDGETS_PDF})), ("b.zip", unmarked))
    assert [item["name"] for item in await api.files(check_id)] == ["Größe.pdf", "Üersicht.pdf"]


async def test_an_encrypted_member_is_refused(api):
    zipped = bytearray(archive({"secret.pdf": WIDGETS_PDF}))
    for signature, flags in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        zipped[zipped.index(signature) + flags] |= 1
    response = await api.add(await api.check(), ("sources.zip", bytes(zipped)))
    assert response.json()["rejected"][0]["reason"] == "The file is password-protected."


# ---- assignment --------------------------------------------------------


async def test_the_system_assigns_files_once_the_check_is_finished(api):
    started = (await api.start(("widgets.pdf", WIDGETS_PDF), ("gadgets.docx", GADGETS_DOCX), ("other.html", OTHER_HTML))).json()
    check_id = started["check_id"]
    await api.finish(check_id)
    widgets, gadgets = [ref["ref_uid"] for ref in await api.references(check_id)]
    files = await api.files(check_id)
    assert [item["reference"] for item in files] == [widgets, gadgets, None]
    assert [item["match"]["state"] for item in files] == ["assigned", "assigned", "none"]
    assert all(item["match"]["reason"] for item in files)


async def test_an_uncertain_match_applies_only_after_confirmation(api):
    check_id = await api.check()
    await api.add(check_id, ("w.pdf", pdf(["Synthetic widgets in everyday practice", "Someone Else", "2021"])))
    widgets = (await api.references(check_id))[0]["ref_uid"]
    [item] = await api.files(check_id)
    assert item["reference"] is None
    assert (item["match"]["state"], item["match"]["candidates"]) == ("uncertain", [widgets])
    response = await api.request("PUT", f"/api/check/{check_id}/attachments/{item['id']}/reference", json={"ref_uid": widgets})
    assert response.status_code == 200 and response.json()["reference"] == widgets
    assert (await api.files(check_id))[0]["match"]["state"] == "chosen"


async def test_the_user_changes_clears_and_shares_a_reference(api):
    check_id = await api.check()
    await api.add(check_id, ("widgets.pdf", WIDGETS_PDF), ("other.html", OTHER_HTML))
    widgets, gadgets = [ref["ref_uid"] for ref in await api.references(check_id)]
    first, second = [f"/api/check/{check_id}/attachments/{item['id']}/reference" for item in await api.files(check_id)]
    for path, uid in ((first, gadgets), (second, gadgets)):
        assert (await api.request("PUT", path, json={"ref_uid": uid})).status_code == 200
    assert [item["reference"] for item in await api.files(check_id)] == [gadgets, gadgets]
    assert (await api.request("PUT", first, json={"ref_uid": None})).status_code == 200
    [cleared, _] = await api.files(check_id)
    assert (cleared["reference"], cleared["match"]["state"]) == (None, "cleared")  # The system does not assign it again.
    assert (await api.request("PUT", first, json={"ref_uid": "unknown"})).status_code == 422
    assert (await api.request("PUT", first, json={})).status_code == 422


@pytest.mark.parametrize("chosen", [False, True])
async def test_removing_a_reference_keeps_its_file_unassigned(api, chosen):
    check_id = await api.check()
    await api.add(check_id, ("widgets.pdf", WIDGETS_PDF))
    widgets = (await api.references(check_id))[0]["ref_uid"]
    [item] = await api.files(check_id)
    if chosen:
        await api.request("PUT", f"/api/check/{check_id}/attachments/{item['id']}/reference", json={"ref_uid": widgets})
    assert (await api.request("DELETE", f"/api/history/{check_id}/references/uid:{widgets}")).status_code == 200
    [item] = await api.files(check_id)
    assert (item["reference"], item["match"]["state"]) == (None, "none") and item["match"]["reason"]
    assert (await api.request("POST", f"/api/history/{check_id}/references/uid:{widgets}/restore")).status_code == 200
    assert (await api.files(check_id))[0]["reference"] == widgets


async def test_the_file_of_a_removed_reference_does_not_move_to_another_version(api):
    article, conference = {**WIDGETS, "doi": "10.5555/widgets.21"}, WIDGETS
    check_id = await api.check([article, conference])
    await api.add(check_id, ("widgets.pdf", pdf(["Synthetic widgets in everyday practice", "Ada Example", "2021", "https://doi.org/10.5555/widgets.21"])))
    journal = (await api.references(check_id))[0]["ref_uid"]
    assert (await api.files(check_id))[0]["reference"] == journal  # Its DOI is in the file.
    await api.request("DELETE", f"/api/history/{check_id}/references/uid:{journal}")
    [item] = await api.files(check_id)
    assert (item["reference"], item["match"]["reason"]) == (None, "Its reference is no longer in the list.")
    await api.request("POST", f"/api/history/{check_id}/references/uid:{journal}/restore")
    assert (await api.files(check_id))[0]["reference"] == journal


async def test_a_file_belongs_to_the_reference_that_is_left_of_two_equal_ones(api):
    check_id = await api.check([WIDGETS, GADGETS, WIDGETS])
    await api.add(check_id, ("widgets.pdf", WIDGETS_PDF))
    first, _, second = [ref["ref_uid"] for ref in await api.references(check_id)]
    assert (await api.files(check_id))[0]["match"]["state"] == "several"
    await api.request("DELETE", f"/api/history/{check_id}/references/uid:{first}")
    assert (await api.files(check_id))[0]["reference"] == second


async def test_a_chosen_file_does_not_move_to_the_same_work_listed_twice(api):
    check_id = await api.check([WIDGETS, GADGETS, WIDGETS])
    await api.add(check_id, ("widgets.pdf", WIDGETS_PDF))
    first, _, second = [ref["ref_uid"] for ref in await api.references(check_id)]
    [item] = await api.files(check_id)
    assert (item["match"]["state"], item["match"]["candidates"]) == ("several", [first, second])
    await api.request("PUT", f"/api/check/{check_id}/attachments/{item['id']}/reference", json={"ref_uid": first})
    await api.request("DELETE", f"/api/history/{check_id}/references/uid:{first}")
    assert (await api.files(check_id))[0]["reference"] is None


async def test_references_cannot_be_chosen_while_the_check_runs(api):
    check_id = (await api.start(("widgets.pdf", WIDGETS_PDF))).json()["check_id"]
    [item] = await api.files(check_id)
    response = await api.request("PUT", f"/api/check/{check_id}/attachments/{item['id']}/reference", json={"ref_uid": None})
    assert response.status_code == 409


async def test_assignments_do_not_change_the_check(api):
    check_id = await api.check()

    def saved():
        with sqlite3.connect(api.database.db_path) as con:
            return con.execute("SELECT * FROM check_history").fetchall()

    before = saved()
    await api.add(check_id, ("widgets.pdf", WIDGETS_PDF))
    [item] = await api.files(check_id)
    await api.request("PUT", f"/api/check/{check_id}/attachments/{item['id']}/reference", json={"ref_uid": None})
    assert saved() == before


# ---- keeping and deleting ----------------------------------------------


async def test_a_recheck_takes_the_files_and_the_users_choice_over(api):
    check_id = await api.check()
    await api.add(check_id, ("widgets.pdf", WIDGETS_PDF), ("other.html", OTHER_HTML))
    gadgets = (await api.references(check_id))[1]["ref_uid"]
    chosen = (await api.files(check_id))[1]["id"]
    await api.request("PUT", f"/api/check/{check_id}/attachments/{chosen}/reference", json={"ref_uid": gadgets})
    again = (await api.request("POST", f"/api/recheck/{check_id}")).json()["check_id"]
    # The new scan reads the second reference slightly differently, so it gets another uid.
    await api.finish(again, [WIDGETS, {**GADGETS, "venue": "Journal of Rest", "year": "2019", "authors": ["Tester, C."]}])
    references = await api.references(again)
    assert references[1]["ref_uid"] != gadgets
    assert [item["reference"] for item in await api.files(again)] == [ref["ref_uid"] for ref in references]
    assert len(api.stored()) == 2

    assert (await api.request("DELETE", f"/api/history/{check_id}")).status_code == 200
    assert len(api.stored()) == 2  # The new check still uses them.
    [first, _] = await api.files(again)
    assert (await api.request("GET", f"/api/check/{again}/attachments/{first['id']}/file")).content == WIDGETS_PDF
    await api.request("DELETE", f"/api/history/{again}")
    assert api.stored() == []


@pytest.mark.parametrize("again, kept", [
    ([{"title": "Gear safety handbook", "authors": ["B. Other"], "cited_url": "https://example.org/view.php?id=99"}, {"title": "Gear handbook"}], 1),
    ([{"title": "Gear safety handbook", "authors": ["B. Other"], "cited_url": "https://example.org/view.php?id=99"}], None),
])
async def test_a_recheck_never_moves_a_choice_to_another_reference(api, again, kept):
    check_id = await api.check([{"title": "Gear handbook", "authors": ["Ada Example"], "cited_url": "https://example.org/view.php?id=17"}])
    await api.add(check_id, ("other.html", OTHER_HTML))
    [item] = await api.files(check_id)
    uid = (await api.references(check_id))[0]["ref_uid"]
    await api.request("PUT", f"/api/check/{check_id}/attachments/{item['id']}/reference", json={"ref_uid": uid})
    new = (await api.request("POST", f"/api/recheck/{check_id}")).json()["check_id"]
    await api.finish(new, again)
    references = await api.references(new)
    [item] = await api.files(new)
    assert item["reference"] == (None if kept is None else references[kept]["ref_uid"])


async def test_removing_a_file_deletes_it(api):
    check_id = await api.check()
    await api.add(check_id, ("a.pdf", WIDGETS_PDF), ("b.html", OTHER_HTML))
    [first, second] = await api.files(check_id)
    assert (await api.request("DELETE", f"/api/check/{check_id}/attachments/{first['id']}")).status_code == 204
    assert [item["id"] for item in await api.files(check_id)] == [second["id"]] and len(api.stored()) == 1
    assert (await api.request("DELETE", f"/api/check/{check_id}/attachments/{first['id']}")).status_code == 404


async def test_deleting_a_batch_deletes_the_files_of_its_checks(api):
    check_id = await api.database.create_pending_check("Synthetic", "paper.txt", "file", batch_id="batch", batch_label="Batch")
    await api.finish(check_id)
    await api.add(check_id, ("a.pdf", WIDGETS_PDF))
    assert (await api.request("DELETE", "/api/batch/batch")).status_code == 200
    assert api.stored() == []


async def test_the_start_removes_files_that_no_check_uses(api):
    from backend import check_attachments

    check_id = await api.check()
    await api.add(check_id, ("a.pdf", WIDGETS_PDF))
    kept = api.stored()
    (api.folder / "0123456789abcdef0123456789abcdef").write_bytes(b"left behind")
    await check_attachments.remove_unused_files(api.database.db_path, api.folder)
    assert api.stored() == kept


@pytest.mark.parametrize("stored", [None, '{"version": 1, "readable": true, "first": "What an older version kept"}'])
async def test_a_file_is_read_again_after_a_restart_or_an_update(api, stored):
    check_id = await api.check()
    await api.add(check_id, ("a.pdf", WIDGETS_PDF))
    await api.files(check_id)
    with sqlite3.connect(api.database.db_path) as con:
        con.execute("UPDATE check_attachment SET evidence_json = ?", (stored,))
    assert (await api.files(check_id))[0]["match"]["state"] == "assigned"


# ---- access and download -----------------------------------------------


async def test_waiting_for_other_files_is_not_reading(api, monkeypatch):
    """Only the time a file itself takes counts; one that never got its turn is tried again later."""
    import time

    from backend import check_attachments

    def slow(path, kind, filename):
        time.sleep(0.1)
        return original(path, kind, filename)

    original = check_attachments.file_evidence
    monkeypatch.setattr(check_attachments, "file_evidence", slow)
    monkeypatch.setattr(check_attachments, "_READ_SECONDS", 0.25)
    checks = [await api.check() for _ in range(5)]
    for check_id in checks:
        await api.add(check_id, ("a.pdf", WIDGETS_PDF))
    found = await asyncio.gather(*[api.files(check_id) for check_id in checks])
    assert [item["match"]["state"] for [item] in found] == ["assigned"] * 5


async def test_a_file_that_takes_too_long_does_not_stop_the_next(api, monkeypatch):
    import threading

    from backend import check_attachments

    release = threading.Event()
    original = check_attachments.file_evidence
    monkeypatch.setattr(check_attachments, "file_evidence",
                        lambda path, kind, filename: release.wait(20) if filename == "slow.pdf" else original(path, kind, filename))
    monkeypatch.setattr(check_attachments, "_READ_SECONDS", 0.2)
    check_id = await api.check()
    await api.add(check_id, ("slow.pdf", WIDGETS_PDF), ("a.pdf", WIDGETS_PDF))
    try:
        assert [item["match"]["state"] for item in await api.files(check_id)] == ["none", "assigned"]
    finally:
        release.set()


async def test_checks_waiting_behind_a_stuck_file_go_on(api, monkeypatch):
    import threading

    from backend import check_attachments

    release, read = threading.Event(), []
    original = check_attachments.file_evidence

    def evidence(path, kind, filename):
        read.append(filename)
        return release.wait(20) if filename == "slow.pdf" else original(path, kind, filename)

    monkeypatch.setattr(check_attachments, "file_evidence", evidence)
    monkeypatch.setattr(check_attachments, "_READ_SECONDS", 0.3)
    checks = [await api.check() for _ in range(3)]
    for check_id, name in zip(checks, ("slow.pdf", "b.pdf", "c.pdf")):
        await api.add(check_id, (name, WIDGETS_PDF))
        await api.request("GET", f"/api/check/{check_id}/attachments")
    try:
        found = await asyncio.gather(*[api.files(check_id) for check_id in checks])
        assert [item["match"]["state"] for [item] in found] == ["none", "assigned", "assigned"]
        assert sorted(read) == ["b.pdf", "c.pdf", "slow.pdf"]
    finally:
        release.set()


async def test_a_file_is_removed_even_if_the_cleanup_fails(api, monkeypatch):
    from backend import check_attachments

    check_id = await api.check()
    await api.add(check_id, ("a.pdf", WIDGETS_PDF))
    [item] = await api.files(check_id)

    async def locked(*args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(check_attachments, "remove_unused_files", locked)
    assert (await api.request("DELETE", f"/api/check/{check_id}/attachments/{item['id']}")).status_code == 204
    assert await api.files(check_id) == []


async def test_only_the_owner_and_admins_reach_the_files(api):
    def user(number, admin=False):
        return UserInfo(id=number, provider="github", name="Fixture", is_admin=admin)

    with sqlite3.connect(api.database.db_path) as con:
        con.executemany("INSERT INTO users (id, provider, provider_id, name) VALUES (?, 'github', ?, 'Fixture')",
                        [(number, str(number)) for number in (1, 2, 3)])
    api.user = user(1)
    check_id = await api.check(owner=1)
    await api.add(check_id, ("a.pdf", WIDGETS_PDF))
    [item] = await api.files(check_id)
    base = f"/api/check/{check_id}/attachments"
    team = await api.database.create_team("Team", 1)
    team_id = team["id"] if isinstance(team, dict) else team
    with sqlite3.connect(api.database.db_path) as con:
        con.execute("INSERT OR IGNORE INTO team_members (team_id, user_id) VALUES (?, 2)", (team_id,))
        con.execute("UPDATE check_history SET team_id = ?", (team_id,))

    api.user = user(2)  # Shares the check through the team, not its files.
    for method, path, options in (("GET", base, {}), ("GET", f"{base}/{item['id']}/file", {}), ("DELETE", f"{base}/{item['id']}", {}),
                                  ("PUT", f"{base}/{item['id']}/reference", {"json": {"ref_uid": None}}),
                                  ("POST", base, {"files": [("reference_files", ("b.pdf", WIDGETS_PDF))]})):
        assert (await api.request(method, path, **options)).status_code == 404, (method, path)
    assert len(api.stored()) == 1

    api.user = user(3, admin=True)
    assert len(await api.files(check_id)) == 1
    api.user = user(1)
    other = await api.check(owner=1)
    assert (await api.request("GET", f"/api/check/{other}/attachments/{item['id']}/file")).status_code == 404


async def test_only_a_pdf_opens_in_the_browser(api):
    check_id = await api.check()
    await api.add(check_id, ('ä "quoted".pdf', WIDGETS_PDF), ("page.html", OTHER_HTML), ("text.docx", GADGETS_DOCX))
    for item in await api.files(check_id):
        path = f"/api/check/{check_id}/attachments/{item['id']}/file"
        shown = await api.request("GET", path)
        saved = await api.request("GET", path, params={"download": "true"})
        assert saved.headers["content-disposition"].startswith("attachment")
        assert shown.headers["content-disposition"].startswith("inline" if item["type"] == "PDF" else "attachment")
        assert "html" not in shown.headers["content-type"]
        assert shown.headers["x-content-type-options"] == "nosniff" and "no-store" in shown.headers["cache-control"]
        assert saved.content == shown.content and len(shown.content) == item["size"]
