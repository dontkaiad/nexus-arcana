"""How a booked slot is named («пн 14.09 14:00–16:00», Moscow time). Zarya and the owner's side say it the same way;
it lives in core so that the image of Nexus and Arcana does not carry Zarya's code (heylark-infra#1)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

MSK = timezone(timedelta(hours=3))
DOW = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def slot_label(start: datetime, *, hours: float = 1.0) -> str:
    s = start.astimezone(MSK)
    e = s + timedelta(hours=hours)
    till = f"{e:%H:%M}" if hours < 24 else f"{DOW[e.weekday()]} {e.day:02d}.{e.month:02d} {e:%H:%M}"
    return f"{DOW[s.weekday()]} {s.day:02d}.{s.month:02d} {s:%H:%M}–{till}"
