"""core/repos/pg_obraz_care_repo.py — the care history: a routine step marked done on a day (Atelier).

Sync SQLAlchemy Core like pg_obraz_repo; async callers wrap calls in asyncio.to_thread.
Every function takes the owner `user_id` first and never reads or marks another owner's rows.
A step that names a thing (`step_list[].item_id`) counts one use of it. Uses are counted from the day the pack was
opened (`opened_on`), or from the first mark when that is not set. When a thing has `uses_per_pack` and its uses come
close to it, the thing is set to «running low» by itself, so its replacement rises in «Купить». No LLM here.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import (
    obraz_care_marks as marks_t,
    obraz_items as items_t,
    obraz_routines as routines_t,
)

HISTORY_DAYS_MAX = 92


def low_from(uses_per_pack: int) -> int:
    """The use from which a pack counts as running low: the last sixth of it, at least the last use."""
    return max(1, uses_per_pack - max(1, round(uses_per_pack / 6)))


def _step_item(conn, user_id: str, routine_id: int, step_order: int) -> Optional[int]:
    row = conn.execute(select(routines_t.c.step_list).where(routines_t.c.id == routine_id,
                                                           routines_t.c.user_id == user_id)).first()
    if row is None:
        raise repo.NotFound("routine")
    for step in row.step_list or []:
        if step.get("order") == step_order:
            return step.get("item_id")
    raise ValueError("no such step")


def _uses(conn, user_id: str, item_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """item id → marks since its pack was opened."""
    joined = marks_t.join(items_t, and_(items_t.c.id == marks_t.c.item_id, items_t.c.user_id == user_id))
    q = (select(marks_t.c.item_id, func.count()).select_from(joined)
         .where(marks_t.c.user_id == user_id,
                (items_t.c.opened_on.is_(None)) | (marks_t.c.done_on >= items_t.c.opened_on))
         .group_by(marks_t.c.item_id))
    if item_ids is not None:
        q = q.where(marks_t.c.item_id.in_(item_ids))
    return {item_id: count for item_id, count in conn.execute(q)}


def list_marks(user_id: str, start: date, end: date) -> List[Dict[str, Any]]:
    if end < start or (end - start).days > HISTORY_DAYS_MAX:
        raise ValueError("bad period")
    with get_engine().connect() as c:
        rows = c.execute(select(marks_t.c.routine_id, marks_t.c.step_order, marks_t.c.done_on)
                         .where(marks_t.c.user_id == user_id, marks_t.c.done_on >= start, marks_t.c.done_on <= end)
                         .order_by(marks_t.c.done_on, marks_t.c.routine_id, marks_t.c.step_order))
        return [{"routine_id": r.routine_id, "step_order": r.step_order, "done_on": r.done_on.isoformat()} for r in rows]


def uses(user_id: str) -> Dict[int, int]:
    with get_engine().connect() as c:
        return _uses(c, user_id)


def set_mark(user_id: str, routine_id: int, step_order: int, done_on: date, done: bool,
             today: Optional[date] = None) -> Dict[str, Any]:
    """Mark or unmark one step on one day. → {done, item?: {id, name, uses, uses_per_pack, availability, low_now}}."""
    today = today or date.today()
    if done_on > today or done_on < today - timedelta(days=HISTORY_DAYS_MAX):
        raise ValueError("bad day")
    with get_engine().begin() as c:
        item_id = _step_item(c, user_id, routine_id, step_order)
        key = (marks_t.c.user_id == user_id, marks_t.c.routine_id == routine_id,
               marks_t.c.step_order == step_order, marks_t.c.done_on == done_on)
        if done:
            c.execute(pg_insert(marks_t).values(user_id=user_id, routine_id=routine_id, step_order=step_order,
                                                item_id=item_id, done_on=done_on)
                      .on_conflict_do_nothing(constraint="uq_obraz_care_marks_step_day"))
        else:
            c.execute(delete(marks_t).where(*key))
        out: Dict[str, Any] = {"done": done}
        if item_id is None:
            return out
        thing = c.execute(select(items_t.c.id, items_t.c.name, items_t.c.state, items_t.c.availability,
                                 items_t.c.uses_per_pack)
                          .where(items_t.c.id == item_id, items_t.c.user_id == user_id)).first()
        if thing is None:
            return out
        count = _uses(c, user_id, [item_id]).get(item_id, 0)
        low_now = bool(done and thing.state == "owned" and thing.uses_per_pack
                       and thing.availability in (None, "in_stock") and count >= low_from(thing.uses_per_pack))
        availability = thing.availability
        if low_now:
            c.execute(update(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)
                      .values(availability="running_low", updated_at=func.now()))
            availability = "running_low"
        out["item"] = {"id": thing.id, "name": thing.name, "uses": count, "uses_per_pack": thing.uses_per_pack,
                       "availability": availability, "low_now": low_now}
        return out
