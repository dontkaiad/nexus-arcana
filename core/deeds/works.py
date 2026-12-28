"""core/deeds/works.py — actions on a work of Arcana (#377 stage 3, ADR-0079). Works stay their own table (ADR-0002).

«Done» from every entry: the owner is required, a one-off is closed with its booking and its jobs removed, a repeating
work steps to its next cycle. No streak and no expense: a work has neither. The words stay in the channel.
"""
from __future__ import annotations

from typing import Optional

from core.deeds import ALREADY, CLOSED, DONE, FAILED, NOT_FOUND, Done, _quietly


async def done(work_id: str, *, user_id: str, tg_id: int, chat_id: Optional[int] = None,
               tz_offset: Optional[int] = None) -> Done:
    from arcana import work_cycle
    from arcana.repos.pg_works_repo import PgWorksRepo

    work = await PgWorksRepo().find_by_id(work_id) if user_id and work_id else None
    if work is None or work.user_id != user_id:
        return Done(NOT_FOUND)
    recurring = (work.repeat or "Нет") != "Нет"
    result = Done(FAILED, title=work.title, recurring=recurring, repeat=work.repeat if recurring else "")
    if work.status == "archived":
        result.outcome = CLOSED
    elif recurring:
        if tz_offset is None:
            from core.shared_handlers import get_user_tz
            tz_offset = int(await get_user_tz(tg_id))
        result.outcome, result.next_wall = await work_cycle.complete_recurring_work(
            work_id, work, work.title, tz_offset=int(tz_offset), chat_id=chat_id or tg_id, tg_id=tg_id)
    elif work.status == "done":
        result.outcome = ALREADY
    elif await work_cycle.finish_work(work_id):
        result.outcome = DONE
        await _quietly("work jobs", lambda: _remove_jobs(work_id))
    return result


async def _remove_jobs(work_id: str) -> None:
    """In the Nexus process (the Mini App) the Arcana scheduler is not there: a no-op, its own sweep tidies up."""
    from arcana.bot import arcana_reminder_flow
    arcana_reminder_flow.remove_jobs(work_id)
