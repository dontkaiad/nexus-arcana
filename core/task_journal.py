"""core/task_journal.py — what assistants did to tasks, and its undo (#661).

The undo calls the actions of core/deeds: a created task is cancelled, a moved one is moved back. A task changed since the
write stays as it is. A reminder that has fired since clears itself in the row: that is not a change of hers.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from core import deeds
from core.date_extract import to_local_wall
from core.deeds import moving
from core.repos import pg_task_mcp_repo as repo
from core.repos import pg_tasks_repo

logger = logging.getLogger("core.task_journal")

CLOSED = ("Done", "Complete", "Archived")


#: what she may add to a task afterwards: any of it changed, and the write is no longer undone over it
HERS = ("note", "priority", "category", "duration_min", "repeat", "repeat_time", "day_of_week", "cat_id", "shared",
        "for_sitter", "care_label", "parent_task_id")


def stamp(task) -> Dict[str, Any]:
    """The task as the write left it: what a later change of hers would move."""
    return {"title": task.title, "deadline": task.deadline or "", "reminder": task.reminder or "",
            "all_day": bool(getattr(task, "deadline_all_day", False)), "closed": task.status in CLOSED,
            **{name: str(getattr(task, name, None) or "") for name in HERS}}


def values(task, tz_offset: int) -> Dict[str, str]:
    """Deadline and reminder on the owner's clock, for the screen; ``at_*`` keep the moment itself (a date for «all
    day»), so that an undo after a change of the time zone puts back the same moment."""
    all_day = bool(getattr(task, "deadline_all_day", False))
    deadline = deeds.deadline_wall(task, tz_offset) if task.deadline else ""
    if deadline and all_day and tz_offset >= 0:
        deadline = to_local_wall(task.deadline, tz_offset)[:10]     # after a zone change: stored as local midnight
    reminder = to_local_wall(task.reminder, tz_offset)[:16] if task.reminder else ""
    return {"deadline": deadline, "reminder": reminder,
            "at_deadline": deadline if all_day else (task.deadline or ""), "at_reminder": task.reminder or ""}


def changed_since(write: Dict[str, Any], task) -> bool:
    then, now = dict(write["after"]["stamp"]), stamp(task)
    if then["reminder"] and not now["reminder"]:
        fired = datetime.fromisoformat(then["reminder"].replace("Z", "+00:00"))
        if fired <= datetime.now(fired.tzinfo or timezone.utc):
            then["reminder"] = ""
    return then != now


async def record(user_id: str, action: str, task_id: str, tz_offset: int, client: str,
                 before: Optional[dict] = None) -> None:
    """After a write. A journal that cannot be written costs the undo, never the task."""
    try:
        task = await deeds._repo.retrieve_page(task_id)
        after = {**values(task, tz_offset), "title": task.title, "stamp": stamp(task)}
        await asyncio.to_thread(repo.add, user_id, action, task_id, before, after, client)
    except Exception as e:  # noqa: BLE001 — the type only: an error may carry her texts
        logger.warning("task journal: not written (%s)", type(e).__name__)


def read(user_id: str, before: Optional[int], limit: int):
    """The journal with each task as it is now (None: the task is gone or not hers). Blocking."""
    out = []
    for w in repo.journal(user_id, before, limit):
        task = pg_tasks_repo._get_sync(str(w["task_id"]))
        out.append((w, task if task is not None and task.user_id == user_id else None))
    return out


async def undo(user_id: str, write_id: int, tg_id: int) -> Dict[str, Any]:
    write = await asyncio.to_thread(repo.get, user_id, write_id)
    if write is None:
        return {"outcome": "not_found"}
    if write["undone_at"] is not None:
        return {"outcome": "already_undone"}
    if datetime.now(timezone.utc) - write["created_at"] > timedelta(days=repo.UNDO_DAYS):
        return {"outcome": "expired"}
    task = await deeds._owned(str(write["task_id"]), user_id)
    if task is None:
        return {"outcome": "gone"}
    created = write["action"] == repo.CREATE
    if created and task.status == "Archived":
        return {"outcome": "gone"}
    if changed_since(write, task):
        return {"outcome": "changed_since"}
    if not await asyncio.to_thread(repo.claim_undo, user_id, write_id):
        return {"outcome": "already_undone"}
    try:
        outcome = await (_cancel(user_id, task, tg_id) if created else _move_back(user_id, task, tg_id, write["before"]))
    except Exception:
        await asyncio.to_thread(repo.release_undo, user_id, write_id)
        raise
    if outcome != "undone":
        await asyncio.to_thread(repo.release_undo, user_id, write_id)
    return {"outcome": outcome}


async def _cancel(user_id: str, task, tg_id: int) -> str:
    from core.deeds.cancelling import cancel
    res = await cancel(str(task.id), user_id=user_id, tg_id=tg_id, source="miniapp")          # pressed on a screen: the chat message is edited
    return "undone" if res.ok else "unavailable"


async def _move_back(user_id: str, task, tg_id: int, before: Dict[str, str]) -> str:
    tz = await deeds._tz(tg_id, None)
    deadline, reminder = _wall(before.get("at_deadline", ""), tz), _wall(before.get("at_reminder", ""), tz)
    if reminder and not moving.is_future(reminder, tz, datetime.now(timezone(timedelta(hours=tz)))):
        reminder = ""                        # a past reminder cannot be set again; the deadline goes back anyway

    async def put(**what) -> bool:
        res = await moving.move(str(task.id), user_id=user_id, tg_id=tg_id, keep_time=False,
                                meeting=moving.MEETING_KEEP, tz_offset=tz, **what)
        return res.ok

    if deadline:
        ok = await put(deadline=deadline, reminder=reminder)
    else:                                    # taking the date away takes the reminder too: it goes back after
        ok = await put(deadline="") and (not reminder or await put(reminder=reminder))
    return "undone" if ok else "unavailable"


def _wall(moment: str, tz_offset: int) -> str:
    return to_local_wall(moment, tz_offset)[:16] if "T" in moment else moment
