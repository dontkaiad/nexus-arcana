"""core/deeds/creating.py — the one way a task is created (ADR-0079).

A task has an owner. A dated task with no reminder gets its deadline ping. A reminder is added by the entry, never here:
only where the date was said in words.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Optional

from core import deeds
from core.date_extract import to_local_wall
from core.deeds import ports
from core.props import _date, _number, _relation, _select, _status, _text, _title

logger = logging.getLogger("core.deeds")

CREATED, NO_OWNER = "created", "no_owner"
ALL_DAY_PING = "09:00"


@dataclass
class Created:
    outcome: str
    task_id: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome == CREATED


def _aware(value: str, tz_offset: Optional[int]) -> str:
    """A wall time takes the owner's offset; a date, or a moment with no offset given (already UTC), stays."""
    if tz_offset is None or "T" not in value or "+" in value[10:] or "-" in value[10:] or value.endswith("Z"):
        return value
    return f"{value}{int(tz_offset):+03d}:00"


async def create(*, user_id: str, title: str, priority: str = "", category: str = "", deadline: str = "",
                 reminder: str = "", tz_offset: Optional[int] = None, tg_id: int = 0, chat_id: Optional[int] = None,
                 duration: Optional[int] = None, note: str = "", repeat: str = "", day_of_week: Optional[str] = None,
                 repeat_time: Optional[str] = None, cat_id: Optional[int] = None, ping: bool = True) -> Created:
    """``deadline`` — «YYYY-MM-DD» or «YYYY-MM-DDTHH:MM», ``reminder`` — the latter; both on the owner's clock of
    ``tz_offset``. ``ping=False`` for a task that is announced some other way. The jobs are set when there is somebody
    to send to; otherwise the periodic re-arm reads the row."""
    if not user_id:
        return Created(NO_OWNER)
    props = {"Задача": _title(title), "Статус": _status("Not started"), "🪪 Пользователи": _relation(user_id)}
    if priority:
        props["Приоритет"] = _select(priority)
    if category:
        props["Категория"] = _select(category)
    if deadline:
        props["Дедлайн"] = _date(_aware(deadline, tz_offset))
    if reminder:
        props["Напоминание"] = _date(_aware(reminder, tz_offset))
    if duration:
        props["Длительность"] = _number(duration)
    if (note or "").strip():
        props["Заметка"] = _text(note.strip())
    task_id = await deeds._repo.create("", props)
    if not task_id:
        return Created(deeds.FAILED)
    task_id = str(task_id)
    if cat_id is not None:
        await deeds._repo.set_cat(task_id, cat_id, user_id)
    if repeat and repeat != "Нет":
        await deeds._repo.set_repeat_fields(task_id, repeat, day_of_week, repeat_time, user_id=user_id)

    to = chat_id or tg_id
    if ping and to and ports.jobs and (reminder or deadline):
        await deeds._quietly("jobs", lambda: _set_jobs(task_id, title, to, tg_id, tz_offset, reminder, deadline,
                                                       duration))
    return Created(CREATED, task_id)


async def _set_jobs(task_id: str, title: str, chat_id: int, tg_id: int, tz_offset: Optional[int], reminder: str,
                    deadline: str, duration: Optional[int]) -> None:
    tz = await deeds._tz(tg_id or chat_id, tz_offset)
    reminder, deadline = (to_local_wall(v, tz) if "T" in v and ("+" in v[10:] or v.endswith("Z")) else v[:16]
                          for v in (reminder, deadline))        # an aware moment becomes the owner's clock
    if deadline and "T" not in deadline:
        deadline = f"{deadline}T{ALL_DAY_PING}"
    await deeds._arm(SimpleNamespace(id=task_id, title=title, duration_min=duration), chat_id=chat_id, tz_offset=tz,
                     reminder=reminder, deadline=deadline)
