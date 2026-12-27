"""Reminders about cats: ordinary Nexus tasks with `cat_id` (ADR-0033, ADR-0080).

Time and reminders belong to the core, so the rules live here and stay when the cats' own code leaves:
  • a visit: a reminder at 09:00 the day before (too late: at 09:00 of the day), the deadline is the day of the visit;
  • a course of medicine: a daily task with a reminder at 09:00; a course that is over closes it.
The cat app asks by its own key (`put` / `drop`); the same request any number of times gives one task.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

from core import cats_gate, deeds
from core.config import config
from core.location import get_user_tz
from core.repos import pg_cat_reminders_repo as repo
from core.user_manager import get_user_id

logger = logging.getLogger("cat_reminders")

REMIND_HOUR = 9
CAT_CATEGORY = "🐾 Коты"
VISIT, COURSE = "visit", "course"
SOURCE = "cat_reminders"

# The API is one process (the Nexus bot), so a lock here is enough. One per owner, not per key: a task being made is held
# by no key yet, and another key with the same cat and title would take it for its own leftover.
_locks: Dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


class Unavailable(RuntimeError):
    """The task could not be written or closed: the caller sends the same request again."""


def _local_dt(day: date, tz: int, hour: int = REMIND_HOUR) -> datetime:
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=timezone(timedelta(hours=tz)))


def visit_reminder(target: date, tz: int, now: datetime) -> Optional[str]:
    """Local 'YYYY-MM-DDTHH:MM': 09:00 the day before, else 09:00 of the day; both passed: no reminder."""
    for d in (target - timedelta(days=1), target):
        if _local_dt(d, tz) > now:
            return d.strftime("%Y-%m-%d") + "T%02d:00" % REMIND_HOUR
    return None


def med_reminder(first_day: date, tz: int, now: datetime) -> str:
    """The first reminder of a course: 09:00 of the first day, if passed: 09:00 of the next one."""
    d = first_day
    while _local_dt(d, tz) <= now:
        d += timedelta(days=1)
    return d.strftime("%Y-%m-%d") + "T%02d:00" % REMIND_HOUR


@dataclass(frozen=True)
class Reminder:
    kind: str                           # visit | course
    cat_id: int                         # an id of the cat app
    title: str
    on: Optional[date] = None           # visit
    starts_on: Optional[date] = None    # course
    ends_on: Optional[date] = None      # course; None: no end
    note: str = ""

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True, default=str).encode()).hexdigest()


async def _today(owner_tg: int) -> Tuple[date, int]:
    tz = await get_user_tz(owner_tg)
    return datetime.now(timezone(timedelta(hours=tz))).date(), tz


async def _close(task_id: int, *, user_id: str, done: bool) -> None:
    """Close for good, a series too. A task already closed or gone is fine."""
    try:
        if done:
            res = await deeds.finish(str(task_id), user_id=user_id, source=SOURCE)
        else:
            res = await deeds.cancel(str(task_id), user_id=user_id, source=SOURCE)
    except Exception as e:  # noqa: BLE001
        logger.warning("cat reminders: close failed: %s", type(e).__name__)
        raise Unavailable("close") from e
    if res.outcome == deeds.FAILED:
        raise Unavailable("close")


async def _create(owner_tg: int, user_id: str, r: Reminder, today: date, tz: int) -> Optional[int]:
    """The task of `r`, or None when there is nothing left to remind about."""
    now = datetime.now(timezone.utc)
    if r.kind == VISIT:
        kwargs = {"deadline": r.on.isoformat(), "reminder": visit_reminder(r.on, tz, now) or ""}
    else:
        if r.ends_on is not None and r.ends_on < today:
            return None
        first = med_reminder(max(r.starts_on, today), tz, now)
        if r.ends_on is not None and first[:10] > r.ends_on.isoformat():
            return None
        kwargs = {"reminder": first, "repeat": "Ежедневно", "repeat_time": "%02d:00" % REMIND_HOUR}
    try:
        created = await deeds.create(user_id=user_id, title=r.title, category=CAT_CATEGORY, cat_id=r.cat_id,
                                     note=r.note, tz_offset=tz, tg_id=owner_tg, **kwargs)
    except Exception as e:  # noqa: BLE001
        logger.warning("cat reminders: create failed: %s", type(e).__name__)
        raise Unavailable("create") from e
    if not created.ok:
        raise Unavailable("create")
    task_id = int(created.task_id)
    if not await asyncio.to_thread(repo.built, user_id, task_id, cat_id=r.cat_id, daily=r.kind == COURSE):
        await _close(task_id, user_id=user_id, done=False)     # a «daily» course that fires once is worse than a retry
        raise Unavailable("create")
    return task_id


async def _close_of(user_id: str, row: Dict, *, done: bool) -> None:
    """Close what the key holds: its task, or what an unfinished attempt left. Such a task is never taken over: it may be
    half made or say yesterday's date."""
    ids = [row["task_id"]] if row["task_id"] is not None else []      # a row the switch wrote has one and no fingerprint
    if row["fingerprint"] == "":
        ids += await asyncio.to_thread(repo.leftovers, user_id, cat_id=row["cat_id"], title=row["title"],
                                       since=row["updated_at"])
    for task_id in ids:
        await _close(task_id, user_id=user_id, done=done)


async def put(owner_tg: int, user_id: str, key: str, r: Reminder) -> Optional[int]:
    """Make the reminder of `key` say `r`. Returns the task id (None: nothing to remind about)."""
    async with _locks[user_id]:
        fp = r.fingerprint()
        row = await asyncio.to_thread(repo.get, user_id, key)
        if row and row["fingerprint"] == fp:
            return row["task_id"]                            # done by the owner since: still not made again
        if row:
            await _close_of(user_id, row, done=False)
        claim = dict(cat_id=r.cat_id, title=r.title, ends_on=r.ends_on)
        await asyncio.to_thread(repo.save, user_id, key, fingerprint="", task_id=None, **claim)
        today, tz = await _today(owner_tg)
        task_id = await _create(owner_tg, user_id, r, today, tz)
        await asyncio.to_thread(repo.save, user_id, key, fingerprint=fp, task_id=task_id, **claim)
        return task_id


async def drop(user_id: str, key: str, *, done: bool = False) -> None:
    """The visit happened (`done`) or is off: close its task and forget the key. Repeating is safe."""
    async with _locks[user_id]:
        row = await asyncio.to_thread(repo.get, user_id, key)
        if not row:
            return
        await _close_of(user_id, row, done=done)
        await asyncio.to_thread(repo.delete, user_id, key)


async def finish_ended(owner_tg: int, user_id: str) -> int:
    """Close the tasks of courses that are over, by the key."""
    today, _ = await _today(owner_tg)
    closed = 0
    for key in await asyncio.to_thread(repo.ended, user_id, today):
        async with _locks[user_id]:
            row = await asyncio.to_thread(repo.get, user_id, key)       # read under the lock: a PUT may have extended it
            if not row or row["ends_on"] is None or row["ends_on"] >= today:
                continue
            await _close_of(user_id, row, done=True)
            await asyncio.to_thread(repo.forget_task, user_id, key)
            closed += 1
    return closed


async def close_finished_courses() -> None:
    """The job: courses that are over stop reminding though nobody opens the health screen (#674)."""
    for owner_tg in config.allowed_ids:
        user_id = await get_user_id(owner_tg)
        if not user_id:
            continue
        for part in (cats_gate.gateway().finish_expired_courses(owner_tg), finish_ended(owner_tg, user_id)):
            try:
                await part
            except Exception as e:  # noqa: BLE001
                logger.error("cat reminders: finished courses not closed: %s", type(e).__name__)
