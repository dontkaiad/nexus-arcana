"""core/booking/busy.py — free/busy aggregator for Lark Booking (#23 / ADR-0026).

`busy_intervals(user_id, start, end)` returns every interval the owner is
committed during `[start, end)`, from four internal sources:

- **Nexus tasks** — any active (not Done/Archived) task with a `deadline`
  *that has a time of day* counts as a 1-hour meeting at that time (or its own
  `duration_min`). Kai: "по дедлайнам все мои задачи маркируются как встречи".
  A task with a date-only deadline (`deadline_all_day`) does NOT block — it is
  a "sometime that day" to-do, not a commitment at an hour. Blocking and
  display are different things: by default such a task is left out (slots,
  clash checks, the public view), but `busy_intervals(..., include_all_day=True)`
  returns it as a whole-local-day `all_day` interval for the calendar / ICS feed.
  A task with only a `reminder` does NOT block either (a reminder is a poke,
  not a commitment).
- **Arcana works** — an active work with `scheduled_at` set (a forward-looking
  esoteric appointment), 1 hour.
- **Confirmed / held bookings** — `booking` rows in a slot-holding status
  (`pending`/`confirmed`), using their real `start_at`/`end_at`.
- **Manual blocks** — `booking_block` rows (vacation, "не беспокоить").

The availability-window → bookable-slots layer sits on top of this and lands
in a later phase (B2 backend / B5 web).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import sqlalchemy as sa

from core.owner import require_owner
from arcana.repos.works_tables import works, work_status
from core.booking.tables import BLOCKING_BOOKING_STATUSES, booking, booking_block
from nexus.repos.tasks_tables import tasks, task_status

# A Nexus task / Arcana work is a point in time; treat it as this long by
# default (#241: overridable per-row via tasks.duration_min / works.duration_min).
DEFAULT_BUSY_MINUTES = 60
# #241: widen the point-event fetch window so a task/work with a long custom
# duration, starting just before `start`, is still caught. A day is generous —
# nothing books longer than that.
_MAX_PLAUSIBLE_DURATION_MIN = 24 * 60

# Закрытые статусы. Регистр РАЗНЫЙ: у задач Nexus 'Done'/'Archived', у works в PG
# 'done'/'archived' — поэтому сравниваем через lower() (#273). Единственное место,
# agenda.py берёт отсюда же.
DONE_CODES = ("done", "archived")


def done_status_ids(status_table):
    """SELECT id статусов «закрыто/архив» без учёта регистра кода (task_status / work_status)."""
    return sa.select(status_table.c.id).where(sa.func.lower(status_table.c.code).in_(DONE_CODES))

# Kai's display zone for the booking UI/ICS/Zarya (no per-user tz lookup here —
# busy.py runs sync in a thread off a plain SQLAlchemy engine, and the whole
# booking surface already hardcodes MSK, e.g. booking_web/index.html's MSK()).
_DISPLAY_TZ = timezone(timedelta(hours=3))


@dataclass
class BusyInterval:
    start: datetime          # tz-aware, UTC
    end: datetime            # tz-aware, UTC
    source: str              # 'task' | 'work' | 'booking' | 'block'
    label: str = ""          # title / reason — hide from non-admin viewers
    ref_id: str = ""
    context: str = ""        # of a booking: 'friends' | 'arcana'
    all_day: bool = False    # whole-local-day span (ICS VALUE=DATE); display-only, emitted only with include_all_day=True

    def overlaps(self, start: datetime, end: datetime) -> bool:
        return self.start < end and self.end > start


def _all_day_span(d: datetime) -> tuple:
    """Local (Kai's display tz) midnight-to-midnight span covering `d`'s date."""
    local_date = d.astimezone(_DISPLAY_TZ).date()
    start = datetime(local_date.year, local_date.month, local_date.day,
                      tzinfo=_DISPLAY_TZ).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def _as_utc(value) -> Optional[datetime]:
    """Normalize a DB datetime/ISO string to a tz-aware UTC datetime."""
    if value is None:
        return None
    if isinstance(value, str):
        s = value.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(s)
        except ValueError:
            return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _busy_sync(engine, user_id: str, start: datetime, end: datetime,
               include_all_day: bool = False) -> List[BusyInterval]:
    start = _as_utc(start)
    end = _as_utc(end)
    if start is None or end is None or start >= end:
        return []

    default_dur = timedelta(minutes=DEFAULT_BUSY_MINUTES)
    # widen the point-event fetch so an event starting just before `start`
    # whose tail (max plausible duration) reaches into the window is still caught
    fetch_from = start - timedelta(minutes=_MAX_PLAUSIBLE_DURATION_MIN)
    out: List[BusyInterval] = []

    with engine.connect() as conn:
        # ── Nexus tasks with a deadline ─────────────────────────────────────
        # A task auto-created by linkage.py for a confirmed/held booking
        # (`booking.nexus_task_id`) is EXCLUDED here — the "Bookings" source
        # below already represents that same real-world commitment with its
        # own authoritative start_at/end_at. Without this exclusion, one
        # booked meeting showed up TWICE: once as a 1h "task" block (the
        # task's own duration_min at creation was a separate, since-fixed
        # bug — #26x) and once as the correct-length "booking" block.
        linked_task_ids = (
            sa.select(booking.c.nexus_task_id)
            .where(booking.c.status.in_(BLOCKING_BOOKING_STATUSES))
            .where(booking.c.nexus_task_id.isnot(None))
        )
        done_ids = done_status_ids(task_status)
        q = (
            sa.select(tasks.c.id, tasks.c.title, tasks.c.deadline, tasks.c.duration_min,
                      tasks.c.deadline_all_day)
            .where(tasks.c.status_id.notin_(done_ids))
            .where(tasks.c.deadline.isnot(None))
            .where(tasks.c.deadline >= fetch_from)
            .where(tasks.c.deadline < end)
            .where(sa.cast(tasks.c.id, sa.Text).notin_(linked_task_ids))
        )
        q = q.where(tasks.c.user_id.in_([require_owner(user_id), ""]))
        for row in conn.execute(q):
            d = _as_utc(row.deadline)
            if d is None:
                continue
            if getattr(row, "deadline_all_day", False):
                # дедлайн без времени («до пятницы») — дело «на этот день», а не встреча в
                # конкретный час: слоты не режет. Для показа (календарь/ICS) отдаём как
                # all_day-интервал на весь МСК-день, но только по запросу include_all_day.
                if include_all_day:
                    day_start, day_end = _all_day_span(d)
                    iv = BusyInterval(day_start, day_end, "task", row.title or "Задача",
                                       str(row.id), all_day=True)
                    if iv.overlaps(start, end):
                        out.append(iv)
                continue
            # #241: своя длительность задачи, если Кай её выставила — иначе дефолт 1ч
            dur = timedelta(minutes=row.duration_min) if row.duration_min else default_dur
            iv = BusyInterval(d, d + dur, "task", row.title or "Задача", str(row.id))
            if iv.overlaps(start, end):
                out.append(iv)

        # ── Arcana works with scheduled_at ─────────────────────────────────
        wdone = done_status_ids(work_status)
        wq = (
            sa.select(works.c.id, works.c.title, works.c.scheduled_at, works.c.duration_min)
            .where(works.c.scheduled_at.isnot(None))
            .where(works.c.scheduled_at >= fetch_from)
            .where(works.c.scheduled_at < end)
        )
        # work_status may lack the Done/Archived codes on older DBs — notin_ of an
        # empty subquery is still fine
        wq = wq.where(works.c.status_id.notin_(wdone))
        wq = wq.where(works.c.user_id.in_([require_owner(user_id), ""]))
        # a work made for a booking is that booking below, with its own hours, as with the tasks above
        wq = wq.where(sa.cast(works.c.id, sa.Text).notin_(
            sa.select(booking.c.arcana_work_id)
            .where(booking.c.status.in_(BLOCKING_BOOKING_STATUSES))
            .where(booking.c.arcana_work_id.isnot(None))))
        for row in conn.execute(wq):
            s = _as_utc(row.scheduled_at)
            if s is None:
                continue
            dur = timedelta(minutes=row.duration_min) if row.duration_min else default_dur
            iv = BusyInterval(s, s + dur, "work", row.title or "Работа", str(row.id))
            if iv.overlaps(start, end):
                out.append(iv)

        # ── Bookings holding a slot ────────────────────────────────────────
        bq = (
            sa.select(booking.c.id, booking.c.start_at, booking.c.end_at,
                      booking.c.requester_name, booking.c.note, booking.c.status, booking.c.context)
            .where(booking.c.status.in_(BLOCKING_BOOKING_STATUSES))
            .where(booking.c.start_at < end)
            .where(booking.c.end_at > start)
        )
        bq = bq.where(booking.c.user_id.in_([require_owner(user_id), ""]))
        for row in conn.execute(bq):
            bs, be = _as_utc(row.start_at), _as_utc(row.end_at)
            if bs is None or be is None:
                continue
            # #26x: раньше label = только requester_name ("Олег") — тема
            # брони (note, "зачем забронировали") нигде не показывалась,
            # хотя для линкованной Nexus-задачи в этот же label шёл title
            # (повод). Формат "Имя · тема" — симметрично с task/work.
            name = (row.requester_name or "").strip()
            topic = (row.note or "").strip()
            label = f"{name} · {topic}" if name and topic else (name or topic)
            out.append(BusyInterval(bs, be, "booking", label, str(row.id), context=row.context))

        # ── Manual blocks ─────────────────────────────────────────────────
        kq = (
            sa.select(booking_block.c.id, booking_block.c.start_at,
                      booking_block.c.end_at, booking_block.c.reason)
            .where(booking_block.c.start_at < end)
            .where(booking_block.c.end_at > start)
        )
        kq = kq.where(booking_block.c.user_id.in_([require_owner(user_id), ""]))
        for row in conn.execute(kq):
            ks, ke = _as_utc(row.start_at), _as_utc(row.end_at)
            if ks is None or ke is None:
                continue
            out.append(BusyInterval(ks, ke, "block", row.reason or "", str(row.id)))

    out.sort(key=lambda i: (i.start, i.end))
    return out


def merge_intervals(intervals: List[BusyInterval]) -> List[tuple]:
    """Collapse a sorted BusyInterval list into merged (start, end) tuples —
    the shape the slot computation and the public (opaque) view want."""
    merged: List[tuple] = []
    for iv in sorted(intervals, key=lambda i: (i.start, i.end)):
        if merged and iv.start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], iv.end))
        else:
            merged.append((iv.start, iv.end))
    return merged


async def busy_intervals(
    user_id: str,
    start: datetime,
    end: datetime,
    *,
    engine=None,
    include_all_day: bool = False,
) -> List[BusyInterval]:
    """All intervals the owner is committed during [start, end), sorted.

    `include_all_day=True` additionally returns date-only task deadlines as
    `all_day` whole-day intervals — for display (calendar, ICS) only; they are
    never a commitment, so slot/clash/public-availability callers leave it off."""
    if engine is None:
        from core.db import get_engine
        engine = get_engine()
    return await asyncio.to_thread(_busy_sync, engine, user_id, start, end, include_all_day)
