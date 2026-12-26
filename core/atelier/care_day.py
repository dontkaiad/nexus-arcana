"""core/atelier/care_day.py — the day of the care, for «Сегодня»: before the night ends it is still yesterday, and the
hour says which part of the day is open. The list itself comes from the Atelier."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

NIGHT_ENDS_HOUR = 4                                # until then the care is still of the evening before


def local_now(tz_offset: int) -> datetime:
    """The owner's wall clock."""
    return datetime.now(timezone.utc) + timedelta(hours=tz_offset)


def care_date(local: datetime) -> date:
    """The day the care belongs to: before NIGHT_ENDS_HOUR it is still yesterday."""
    return (local - timedelta(hours=NIGHT_ENDS_HOUR)).date()


def part_of(hour: int) -> str:
    """The part of the day that is open now; the night counts as the evening before it."""
    if hour < NIGHT_ENDS_HOUR:
        return "evening"
    return "morning" if hour < 11 else "day" if hour < 17 else "evening"
