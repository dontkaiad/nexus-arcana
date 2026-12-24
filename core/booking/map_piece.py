"""The place of Zarya, the booking, on the map (core/module_map): when, never who."""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from core.booking.tables import BLOCKING_BOOKING_STATUSES, booking
from core.db import get_engine
from core.module_map import Place


def _booking(user_id: str, shelf: str, about: str, query: str) -> Any:
    with get_engine().connect() as c:
        rows = c.execute(select(booking.c.start_at, booking.c.status).where(
            booking.c.user_id == user_id, booking.c.status.in_(BLOCKING_BOOKING_STATUSES),
            booking.c.end_at >= func.now()).order_by(booking.c.start_at).limit(10)).all()
    return [f"{r.start_at:%Y-%m-%d %H:%M} UTC, {r.status}" for r in rows] or "предстоящих записей нет"


PLACES = [Place("booking", "booking", "записи к ней на встречи", _booking)]
