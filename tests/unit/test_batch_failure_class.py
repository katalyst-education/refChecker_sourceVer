"""The batch summary names why each failed paper failed (QA V4)."""
import asyncio

from backend.database import Database


def _run(coro):
    return asyncio.run(coro)


async def _seed(db):
    user_id = await db.create_or_update_user(
        provider="github", provider_id="batch-failure", email="batch-failure@example.com", name="batch-failure",
    )
    ids = []
    for title in ("Readable", "Damaged"):
        ids.append(await db.create_pending_check(
            paper_title=title, paper_source=title + ".pdf", source_type="file",
            batch_id="batch-failure", batch_label="Failures", user_id=user_id,
        ))
    await db.update_check_status(ids[1], "error", failure_class="unreadable_file")
    return user_id


def test_batch_checks_carry_the_failure_class(tmp_path):
    db = Database(str(tmp_path / "batch.db"))
    _run(db.init_db())
    user_id = _run(_seed(db))
    for checks in (
        _run(db.get_batch_checks("batch-failure", user_id=user_id)),
        _run(db.get_batch_checks_accessible("batch-failure", user_id, [])),
    ):
        by_title = {check["paper_title"]: check for check in checks}
        assert by_title["Damaged"]["failure_class"] == "unreadable_file"
        assert by_title["Readable"]["failure_class"] is None
