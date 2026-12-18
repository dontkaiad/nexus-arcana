"""core/tz_display.py — time zones of tasks and works: naming, re-reading a wall time, showing the zone of setting.

The owner's rule (docs/specs/TIMEZONE.md):
  * a one-off keeps its MOMENT when the owner moves; the zone it was set in is remembered (`tasks.tz_offset`,
    `works.tz_offset`) and shown next to the time while it differs from the current zone;
  * a recurring one lives by the LOCAL CLOCK: on a move its base is re-read in the new zone (`reinterpret`).

Pure functions, no I/O: the bots, the Mini App backend and the scheduler share them.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional

#: Offsets that have a conventional short name in Russian speech; any other offset is shown as «UTC+N».
ZONE_NAMES = {3: "МСК"}

_OFFSET_RE = re.compile(r"(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)(Z|[+-]\d{2}(?::?\d{2})?)$")


def zone_label(offset: int) -> str:
    """3 → «МСК», 5 → «UTC+5», -5 → «UTC-5»."""
    return ZONE_NAMES.get(offset) or f"UTC{offset:+d}"


def tz_of(offset: int) -> timezone:
    return timezone(timedelta(hours=offset))


def explicit_offset(iso: Optional[str]) -> Optional[int]:
    """Whole-hour offset written at the end of an ISO datetime ('…T16:00+05:00' → 5), else None.

    A UTC suffix ('Z', '+00:00') is NOT a zone of setting — writers use it to serialise an instant — so it gives None,
    as does a date without a time and a fractional-hour offset."""
    m = _OFFSET_RE.search((iso or "").strip())
    if not m or m.group(1) == "Z":
        return None
    raw = m.group(1).replace(":", "")
    sign = -1 if raw[0] == "-" else 1
    hours, minutes = int(raw[1:3]), int(raw[3:5] or 0)
    if minutes or hours == 0:
        return None
    return sign * hours


def dt_offset(dt: Optional[datetime]) -> Optional[int]:
    """Whole-hour offset of an AWARE datetime, with the same exclusions as `explicit_offset` (naive, UTC, fractional → None)."""
    if dt is None or dt.tzinfo is None:
        return None
    off = dt.utcoffset()
    if off is None:
        return None
    minutes = int(off.total_seconds() // 60)
    if minutes == 0 or minutes % 60:
        return None
    return minutes // 60


def reinterpret(dt: datetime, old_offset: int, new_offset: int) -> datetime:
    """The same WALL clock of `dt` read in the old zone, put in the new zone: 16:00 UTC+3 → 16:00 UTC+5 (another moment).

    Used for recurring series and for all-day dates; the inverse of `reinterpret(x, new, old)`."""
    wall = dt.astimezone(tz_of(old_offset)).replace(tzinfo=None)
    return wall.replace(tzinfo=tz_of(new_offset))


def origin_note(instant: Optional[datetime], current_offset: int, origin_offset: Optional[int]) -> str:
    """'' when the zones match (or the origin is unknown), else the original time: '14:00 МСК'.

    The date is added only when it differs from the current local date ('19.12 23:00 МСК')."""
    if instant is None or origin_offset is None or origin_offset == current_offset:
        return ""
    cur = instant.astimezone(tz_of(current_offset))
    org = instant.astimezone(tz_of(origin_offset))
    shown = org.strftime("%H:%M") if org.date() == cur.date() else org.strftime("%d.%m %H:%M")
    return f"{shown} {zone_label(origin_offset)}"


def wall_origin_note(wall: str, current_offset: int, origin_offset: Optional[int]) -> str:
    """`origin_note` for a local wall string 'YYYY-MM-DDTHH:MM' of the CURRENT zone. A date without a time → ''."""
    if not wall or "T" not in wall or origin_offset is None or origin_offset == current_offset:
        return ""
    try:
        instant = datetime.strptime(wall[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=tz_of(current_offset))
    except ValueError:
        return ""
    return origin_note(instant, current_offset, origin_offset)


def with_origin(instant: Optional[datetime], current_offset: int, origin_offset: Optional[int]) -> str:
    """'16:00' or '16:00 (14:00 МСК)': the time in the current zone, the original next to it only when the zones differ."""
    if instant is None:
        return ""
    base = instant.astimezone(tz_of(current_offset)).strftime("%H:%M")
    note = origin_note(instant, current_offset, origin_offset)
    return f"{base} ({note})" if note else base
