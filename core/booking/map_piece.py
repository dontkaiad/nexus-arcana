"""The place of Zarya, the booking, on the map (core/module_map): when, never who."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import select

from core import module_map
from core.asked_period import period, shown_day

from core.booking.tables import BLOCKING_BOOKING_STATUSES, booking
from core.db import get_engine
from core.module_map import Listing, Place


def _booking(user_id: str, shelf: str, about: str, query: str) -> Any:
    """No days asked: what is ahead. Days asked: all of them, what has passed is marked and what was cancelled is counted."""
    words, now = module_map.asked()
    days = period(words, now.date()) or period(query, now.date())
    q = select(booking.c.start_at, booking.c.end_at, booking.c.status).where(booking.c.user_id == user_id)
    if days:
        first = datetime.combine(days[0], time.min, now.tzinfo)
        q = q.where(booking.c.start_at >= first, booking.c.start_at < datetime.combine(days[1], time.min, now.tzinfo)
                    + timedelta(days=1))
    else:
        q = q.where(booking.c.status.in_(BLOCKING_BOOKING_STATUSES), booking.c.end_at >= now)
    with get_engine().connect() as c:
        rows = c.execute(q.order_by(booking.c.start_at)).all()
    lines = []
    for r in rows:
        if r.status not in (*BLOCKING_BOOKING_STATUSES, "completed"):
            continue
        start, end = r.start_at.astimezone(now.tzinfo), r.end_at.astimezone(now.tzinfo)
        mark = ("уже было" if end < now else "ждёт подтверждения" if r.status == "pending" else "впереди")
        lines.append(f"{shown_day(start.date())} {start:%H:%M}–{end:%H:%M}, {mark}")
    if not days:
        return Listing(lines, f"Впереди записей: {len(lines)}" if lines else "предстоящих записей нет")
    span = f"{shown_day(days[0])} — {shown_day(days[1])}"
    cancelled = sum(r.status.startswith("cancelled") or r.status == "declined" for r in rows)
    head = f"Записи за {span}: {len(lines)}" if lines else f"Записей за {span} нет"
    return Listing(lines, head + (f"; отменённых за эти дни: {cancelled}" if cancelled else ""))


PLACES = [Place("booking", "booking", "записи к ней на встречи", _booking)]
