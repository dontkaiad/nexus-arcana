"""core/deeds/cancelling.py — the one way a task is cancelled, and its way back (ADR-0079).

Cancelled = «Archived». A standing meeting ahead is never cancelled silently: where there are buttons the entry asks
first, where there are none the meeting stays and the answer says so.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta, timezone
from typing import Optional

from core import deeds
from core.deeds import ports

logger = logging.getLogger("core.deeds")

CANCELLED, ASK_MEETING, MEETING_FAILED = "cancelled", "ask_meeting", "meeting_failed"
ASK, CANCEL, STAY = "ask", "cancel", "stay"      # what to do with a standing meeting; STAY sends nothing


@dataclass
class Cancelled:
    outcome: str
    title: str = ""
    meeting_cancelled: bool = False
    meeting_note: str = ""            # what to add to the answer about the cancelled meeting
    meeting_stays: str = ""           # local wall time of a meeting left standing
    undo: Optional[dict] = None

    @property
    def ok(self) -> bool:
        return self.outcome == CANCELLED


async def cancel(task_id: str, *, user_id: str, tg_id: int = 0, source: str, meeting: str = STAY,
                 tz_offset: Optional[int] = None, notify=None) -> Cancelled:
    from core.booking.owner_cancel import booking_ahead, cancel_linked

    task = await deeds._owned(task_id, user_id)
    if not task:
        return Cancelled(deeds.NOT_FOUND)
    if task.status == "Archived":
        return Cancelled(deeds.ALREADY, title=task.title)
    result = Cancelled(CANCELLED, title=task.title)
    try:
        ahead = await booking_ahead(user_id=user_id, nexus_task_id=str(task.id))
    except Exception as e:  # noqa: BLE001
        logger.warning("deeds: meeting lookup failed: %s", type(e).__name__)
        if meeting != STAY:                       # a task with a meeting must not go unasked
            return Cancelled(deeds.FAILED, title=task.title)
        ahead = None
    if ahead and meeting == ASK:
        return Cancelled(ASK_MEETING, title=task.title)

    before = await deeds._repo.snapshot(task.id, user_id)
    if not await deeds._repo.claim_cancel(task.id, user_id):    # the claim first: one press tells the friend
        return Cancelled(deeds.ALREADY, title=task.title)
    after = await deeds._repo.snapshot(task.id, user_id)
    if before and after:
        result.undo = {"row": {k: v for k, v in before["row"].items() if after["row"].get(k) != v},
                       "journal": before["journal"]}
    if ahead and meeting == CANCEL:
        note = await cancel_linked(user_id=user_id, nexus_task_id=str(task.id), notify=notify)
        if note is None:                          # the friend heard nothing: the task stays as it was
            await restore(task.id, user_id=user_id, undo=result.undo)
            return Cancelled(MEETING_FAILED, title=task.title)
        result.meeting_cancelled, result.meeting_note = True, note
    elif ahead:
        tz = await deeds._tz(tg_id, tz_offset)
        start = ahead.start_at if ahead.start_at.tzinfo else ahead.start_at.replace(tzinfo=timezone.utc)
        result.meeting_stays = start.astimezone(timezone(timedelta(hours=tz))).strftime("%Y-%m-%dT%H:%M")

    if ports.jobs:
        await deeds._quietly("jobs", lambda: deeds._remove_jobs(task.id))
    await deeds._quietly("reminder message", lambda: _drop_message(task.id, source))
    return result


async def restore(task_id: str, *, user_id: str, undo: Optional[dict]) -> bool:
    """The row and its journal as they were before the cancel. The caller sets the jobs."""
    if not undo or not await deeds._owned(task_id, user_id):
        return False
    await deeds._repo.restore(task_id, undo["row"], undo["journal"], user_id)
    return True


async def _drop_message(task_id: str, source: str) -> None:
    """The live reminder message: the app edits it, in the chat the answer is right there."""
    if source == "miniapp":
        from core.bot_notify import clear_task_reminder
        await clear_task_reminder(task_id, bot="nexus")
    else:
        from core.task_reminder_msg import delete_task_reminder
        await delete_task_reminder(task_id)
