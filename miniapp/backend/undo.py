"""«Отменить» for the last one-press action of the Mini App (#512).

A route marked ``undoable`` keeps what the record was before it ran and, if anything changed, answers with a token.
``POST /api/undo`` puts it all back: the changed columns, the journal, both streaks, the linked booking, the expense
of a purchase and the scheduled reminder. One slot per account: a new action replaces the previous one.
"""
from __future__ import annotations

import functools
import inspect
import logging
import secrets
from typing import Any, Optional

from fastapi import HTTPException

from core import pending_kv
from core.user_manager import get_user_id

logger = logging.getLogger("miniapp.undo")

_KIND = "undo"
TTL_SEC = 120          # the screen offers it for seconds; the rest is for «Повторить»


def undoable(kind: str):
    """Mark a route of one record: kind is task | work | list."""
    def wrap(route):
        signature = inspect.signature(route, eval_str=True)

        @functools.wraps(route)
        async def run(*args, **kwargs):
            call = signature.bind_partial(*args, **kwargs).arguments
            tg_id = call.get("tg_id")
            record_id = call.get({"task": "task_id", "work": "work_id", "list": "item_id"}[kind])
            before = await _quietly(_take(kind, record_id, tg_id))
            result = await route(*args, **kwargs)
            if isinstance(result, dict) and (result.get("meeting_moved") or result.get("meeting_cancelled")):
                return result                  # the friend is told already: there is no quiet way back
            entry = before and await _quietly(_changes(kind, record_id, tg_id, before, result))
            if not entry:
                return result
            token = secrets.token_urlsafe(16)
            pending_kv.save(tg_id, _KIND, {"token": token, **entry}, ttl=TTL_SEC)
            return {**result, "undo": token}
        run.__signature__ = signature
        return run
    return wrap


async def _quietly(step):
    """The action matters more than the way back: without a snapshot it runs, only «Отменить» is not offered."""
    try:
        return await step
    except Exception as e:  # noqa: BLE001
        logger.warning("undo: no snapshot: %s", type(e).__name__)
        return None


async def _take(kind: str, record_id: str, tg_id: int) -> Optional[dict]:
    from miniapp.backend.routes import writes

    if kind == "work":
        owner = (await get_user_id(tg_id)) or ""
        row = await writes._works_pg_repo.snapshot(record_id, owner) if owner else None
        before: dict = {"row": row}
    elif kind == "list":
        owner = (await get_user_id(tg_id)) or ""
        nexus = await writes._nexus_lists_repo.get_by_id(record_id, owner) if owner else None
        if nexus:
            row = await writes._nexus_lists_repo.snapshot(record_id, owner)
        else:
            row = await writes._arcana_inv_repo.snapshot(record_id, owner) if owner else None
        before = {"row": row, "arcana": not nexus}
    else:
        owner = (await get_user_id(tg_id)) or ""
        snap = await writes._tasks_pg_repo.snapshot(record_id, owner) if owner else None
        if not snap:
            return None
        row = snap["row"]
        from core.task_streaks import snapshot_task_streak
        from core.day_streak import snapshot_streak
        before = {**snap, "streak": snapshot_streak(tg_id), "task_streak": snapshot_task_streak(tg_id, record_id)}
    if row is None:
        return None
    if kind != "list":
        from core.booking.repo import get_booking_by_link
        user_id = (await get_user_id(tg_id)) or ""
        booking = await get_booking_by_link(user_id=user_id, **_link(kind, record_id)) if user_id else None
        before["booking"] = [booking.id, booking.status] if booking else None
    return before


def _link(kind: str, record_id: str) -> dict:
    return {"nexus_task_id" if kind == "task" else "arcana_work_id": record_id}


async def _changes(kind: str, record_id: str, tg_id: int, before: dict, result: Any) -> Optional[dict]:
    after = await _take(kind, record_id, tg_id)
    if not after:
        return None
    values = {k: v for k, v in before["row"].items() if after["row"].get(k) != v}
    finance_id = result.get("finance_id") if isinstance(result, dict) else None
    asked = result.get("ask_expense") if isinstance(result, dict) else None
    if not values and not finance_id and not asked:
        return None
    entry = {**before, "kind": kind, "id": record_id, "row": values, "finance_id": finance_id,
             "expense_cycle": asked["cycle"] if asked else None}
    for key in ("streak", "task_streak", "booking"):
        if key in entry and entry[key] == after.get(key):
            del entry[key]
    return entry


async def undo(token: str, tg_id: int) -> None:
    """Every step may run twice: after a failure the same token is tried again."""
    entry = pending_kv.get(tg_id, _KIND, ttl=TTL_SEC)
    if not entry or entry["token"] != token:
        raise HTTPException(status_code=409, detail="nothing to undo")
    if entry.get("done"):
        return
    from miniapp.backend.routes import writes

    kind, record_id = entry["kind"], entry["id"]
    user_id = (await get_user_id(tg_id)) or ""
    if not user_id:
        raise HTTPException(status_code=404, detail="not found")
    if kind == "task":
        await writes._tasks_pg_repo.restore(record_id, entry["row"], entry["journal"], user_id)
        if entry.get("finance_id"):
            from core.deeds import forget_expense
            await forget_expense(record_id, entry["finance_id"], user_id)
        if entry.get("expense_cycle"):              # the question of that «done», and what «Да» to it wrote
            from core.deeds import withdraw_expense
            await withdraw_expense(record_id, entry["expense_cycle"], user_id)
        if "streak" in entry:
            from core.day_streak import restore_streak
            restore_streak(tg_id, entry["streak"], record_id)
        if "task_streak" in entry:
            from core.task_streaks import restore_task_streak
            restore_task_streak(tg_id, record_id, entry["task_streak"])
        await rearm_task(record_id, tg_id)
    elif kind == "work":
        await writes._works_pg_repo.restore(record_id, entry["row"], (await get_user_id(tg_id)) or "")
    else:
        if entry["arcana"]:
            await writes._arcana_inv_repo.restore(record_id, entry["row"], user_id)
        else:
            await writes._nexus_lists_repo.restore(record_id, entry["row"], user_id)
        if entry.get("finance_id"):
            await writes._fin_repo.delete(entry["finance_id"], "🌒 Arcana" if entry["arcana"] else "☀️ Nexus",
                                         user_id=user_id)
    if entry.get("booking"):
        from core.booking.repo import set_booking_status
        await set_booking_status(*entry["booking"], user_id=user_id)
    pending_kv.save(tg_id, _KIND, {"token": token, "done": True}, ttl=TTL_SEC)


async def rearm_task(task_id: str, tg_id: int) -> None:
    """The jobs as they would be set for the restored record. Never raises: restore on start-up rebuilds them."""
    try:
        from core.date_extract import dt_to_local_wall
        from datetime import datetime
        from miniapp.backend._helpers import today_user_tz
        from miniapp.backend.routes import writes
        from core.deeds import deadline_wall as _deadline_wall
        from nexus.handlers.tasks import _flow

        task = await writes._tasks_pg_repo.retrieve_page(task_id, (await get_user_id(tg_id)) or "")
        if not task or task.status in ("Done", "Archived"):
            _flow.remove_jobs(task_id)
            return
        _, tz = await today_user_tz(tg_id)
        reminder = dt_to_local_wall(datetime.fromisoformat(task.reminder), int(tz)) if task.reminder else ""
        await _flow.arm(task_id, task.title, chat_id=tg_id, tz_offset=int(tz), reminder_wall=reminder or None,
                        deadline_wall=_deadline_wall(task, int(tz)) or None, duration_min=task.duration_min)
    except Exception as e:  # noqa: BLE001
        logger.warning("undo: re-arm failed for %s: %s", task_id[:8], type(e).__name__)
