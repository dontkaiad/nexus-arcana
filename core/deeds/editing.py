"""core/deeds/editing.py — the one way a task's fields are edited (ADR-0079). Dates are «move», a status that closes or
opens a task is «done», «cancel», «reopen».

An unknown category or priority is refused and said, never replaced or half matched.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from core import categories, deeds
from core.date_extract import to_local_wall
from core.deeds import ports
from core.props import _checkbox, _number, _select, _status, _text, _title
from core.repos import pg_tasks_repo
from core.task_categories import resolve_task_category

logger = logging.getLogger("core.deeds")

EDITED, UNCHANGED = "edited", "unchanged"
CATEGORY, PRIORITY = "category", "priority"
OPEN_STATUSES = ("Not started", "In progress")
KEEP = object()                                  # «this field was not given», where None means «clear»


@dataclass
class Rejected:
    what: str                                    # CATEGORY or PRIORITY
    value: str
    known: list = field(default_factory=list)    # the closest categories, or every priority


@dataclass
class Edited:
    outcome: str
    title: str = ""                              # as it is after the edit
    values: dict = field(default_factory=dict)   # what was written, the canonical code for category and priority
    rejected: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.outcome in (EDITED, UNCHANGED)


def _plain(word: str) -> str:
    return word.replace("\ufe0f", "").strip().lower()


def priority_code(raw: str) -> Optional[str]:
    """The priority the word means: its code, its emoji or its name."""
    wanted = _plain(raw)
    for code in pg_tasks_repo._priority_id:
        emoji, _, name = _plain(code).partition(" ")
        if wanted and wanted in (_plain(code), emoji, name, name.removeprefix("можно ")):
            return code
    return None


def category_code(raw: str) -> "tuple[Optional[str], list]":
    """→ (the code, []) or (None, the closest names)."""
    code = categories.match_code(pg_tasks_repo._category_id, raw)
    if code:
        return code, []
    matched, similar = resolve_task_category(raw)
    said = categories.fold(raw)
    names = categories.task_names()

    def starts_a_word(part: str, whole: str, to_its_end: bool) -> bool:
        return bool(re.search(rf"(?<!\w){re.escape(part)}" + (r"(?!\w)" if to_its_end else ""), whole))

    # a whole name said inside a phrase («прочее или что там»), else the start of a name's word («хобби», «здоров»);
    # a piece of another word («домофон») is neither
    hit = next((n for n in names if starts_a_word(categories.fold(n), said, True)), None) or (
        len(said) >= 3 and next((n for n in names if starts_a_word(said, categories.fold(n), False)), None))
    if hit:
        return categories.match_code(pg_tasks_repo._category_id, hit), []
    return None, similar or ([matched] if matched else [])


async def check(category: Optional[str] = None, priority: Optional[str] = None) -> "tuple[dict, list]":
    """→ (the codes of what is known, what is refused). For an entry that must refuse the whole request."""
    await asyncio.to_thread(pg_tasks_repo._ensure_lookups)
    codes, refused = {}, []
    if category:
        code, similar = category_code(category)
        if code:
            codes[CATEGORY] = code
        else:
            refused.append(Rejected(CATEGORY, category, similar))
    if priority:
        code = priority_code(priority)
        if code:
            codes[PRIORITY] = code
        else:
            refused.append(Rejected(PRIORITY, priority, list(pg_tasks_repo._priority_id)))
    return codes, refused


async def edit(task_id: str, *, user_id: str, tg_id: int = 0, title: Optional[str] = None,
               category: Optional[str] = None, priority: Optional[str] = None, duration=KEEP,
               shared: Optional[bool] = None, note_add: Optional[str] = None, status: Optional[str] = None,
               cat_id=KEEP, chat_id: Optional[int] = None, tz_offset: Optional[int] = None) -> Edited:
    """``duration=None`` clears it. A field that is known is written even when another one is refused."""
    task = await deeds._owned(task_id, user_id)
    if not task:
        return Edited(deeds.NOT_FOUND)
    if task.status == "Archived":
        return Edited(deeds.CLOSED, title=task.title)
    codes, refused = await check(category, priority)
    props, values = {}, dict(codes)
    title = (title or "").strip()
    if title:
        props["Задача"], values["title"] = _title(title), title
    if CATEGORY in codes:
        props["Категория"] = _select(codes[CATEGORY])
    if PRIORITY in codes:
        props["Приоритет"] = _select(codes[PRIORITY])
    if duration is not KEEP:
        props["Длительность"] = _number(duration) if duration else {"number": None}
        values["duration"] = duration
    if shared is not None:
        props["Расшарено"], values["shared"] = _checkbox(shared), shared
    note_add = (note_add or "").strip()
    if note_add:                                                  # appended, what was written before stays
        old = (task.note or "").strip()
        props["Заметка"], values["note"] = _text(f"{old}\n{note_add}" if old else note_add), note_add
    if status in OPEN_STATUSES:
        props["Статус"], values["status"] = _status(status), status

    if duration is not KEEP and duration and not deeds.is_recurring(task) and _goes_past_the_ring(task, duration):
        # «напомни позже» was said when the task was shorter: it goes on over that hour, so she is asked at its end
        props["Напоминание"] = {"date": None}
        task = dataclasses.replace(task, reminder="")

    if props:
        await deeds._repo.set_props(task.id, props, user_id=user_id)
    if cat_id is not KEEP:
        if not await deeds._repo.set_cat(task.id, cat_id, user_id):
            return Edited(deeds.FAILED, title=task.title)
        values["cat_id"] = cat_id
    result = Edited(EDITED if values else UNCHANGED, title=title or task.title, values=values, rejected=refused)
    renamed = bool(title) and title != task.title
    lasts = duration is not KEEP and duration != task.duration_min
    if (renamed or lasts) and task.status != "Done" and (chat_id or tg_id):
        # the job carries the title, and «Сделал?» rings after the duration; with nobody to send to the jobs stay
        fresh = dataclasses.replace(task, title=result.title,
                                    duration_min=duration if lasts else task.duration_min)
        await deeds._quietly("jobs", lambda: _rearm(fresh, tg_id, chat_id or tg_id, tz_offset))
    return result


def _goes_past_the_ring(task, duration: int) -> bool:
    """The reminder stood after the old end of the task and falls inside the new length. One set inside the task on purpose
    stands before the old end and stays."""
    if not task.reminder or not task.deadline or getattr(task, "deadline_all_day", False):
        return False
    start, rings = (datetime.fromisoformat(to_local_wall(v, 0)[:16]) for v in (task.deadline, task.reminder))
    old_end = start + timedelta(minutes=task.duration_min or 0)
    return start < rings and old_end <= rings < start + timedelta(minutes=duration)


async def _rearm(task, tg_id: int, chat_id: int, tz_offset: Optional[int]) -> None:
    if not ports.jobs:
        return                                   # a process without jobs: the periodic re-arm reads the row
    tz = await deeds._tz(tg_id, tz_offset)
    reminder = to_local_wall(task.reminder, tz) if task.reminder else ""
    if reminder < datetime.now(timezone(timedelta(hours=tz))).strftime("%Y-%m-%dT%H:%M"):
        reminder = ""                            # a passed one sets no job: the deadline ping stays
    await deeds._arm(task, chat_id=chat_id, tz_offset=tz, reminder=reminder,
                     deadline=deeds.deadline_wall(task, tz))
