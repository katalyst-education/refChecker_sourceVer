"""Schedule and persist retraction lookups independently of verification."""

import asyncio
import logging

from refchecker.core.retraction import lookup_retractions, retraction_doi, retraction_dois

logger = logging.getLogger(__name__)
_jobs = {}
_lookup_slots = asyncio.Semaphore(3)


def schedule_retraction_screening(database, check_id):
    """Consolidate concurrent requests for the same check into one job."""
    key = (database, check_id)
    if key in _jobs:
        task, changed = _jobs[key]
        changed.set()
        return task
    changed = asyncio.Event()
    task = asyncio.create_task(_screen(database, check_id, changed))
    _jobs[key] = (task, changed)
    return task


def screen_changed_doi(database, check_id, previous, current):
    doi = retraction_doi(current)
    if doi and doi != retraction_doi(previous):
        schedule_retraction_screening(database, check_id)


async def _screen(database, check_id, changed):
    try:
        while True:
            changed.clear()
            check = await database.get_check_by_id(check_id)
            if not check or check.get("status") not in {"completed", "cancelled"}:
                return
            known = check.get("retraction_lookup") or {}
            missing = [doi for doi in retraction_dois(check.get("results") or []) if doi not in known]
            if missing:
                async with _lookup_slots:
                    lookup = await asyncio.to_thread(lookup_retractions, missing)
                await database.merge_check_retraction_lookup(check_id, lookup)
            if not changed.is_set():
                return
    except Exception:
        logger.exception("Could not save retraction screening for check %s", check_id)
    finally:
        _jobs.pop((database, check_id), None)
