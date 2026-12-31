"""core/asked_period.py — the days her question is about («сегодня», «на этой неделе»), counted by code."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional, Tuple

from core.date_extract import parse_when

_WEEK = r"недел(?:я|и|е|ю|ей)(?![а-я])"           # not «неделимый»
_PATTERNS = (
    (r"послезавтра", "day", 2), (r"завтра", "day", 1), (r"вчера", "day", -1), (r"сегодня|горит|горящ", "day", 0),
    (rf"следующ\w+\s+{_WEEK}|через\s+неделю", "week", 1),
    (rf"прошл\w+\s+{_WEEK}|(?:на\s+)?той\s+неделе|неделю\s+назад", "week", -1), (_WEEK, "week", 0),
    (r"выходн", "weekend", 0), (r"прошл\w+\s+месяц|месяц\s+назад", "month", -1),
    (r"следующ\w+\s+месяц|через\s+месяц", "month", 1),
    (r"месяц(?:е)?(?![а-я])", "month", 0),
)


def period(text: str, today: date) -> Optional[Tuple[date, date]]:
    """→ (first day, last day) named in the words, or None: no days are asked about."""
    low = str(text or "").casefold().replace("ё", "е")
    for pattern, kind, shift in _PATTERNS:
        if not re.search(rf"(?<![а-я])(?:{pattern})", low):
            continue
        if kind == "day":
            day = today + timedelta(days=shift)
            return day, day
        monday = today - timedelta(days=today.weekday())
        if kind == "week":
            return monday + timedelta(weeks=shift), monday + timedelta(weeks=shift, days=6)
        if kind == "weekend":
            return monday + timedelta(days=5), monday + timedelta(days=6)
        months = today.year * 12 + today.month - 1 + shift
        first = date(months // 12, months % 12 + 1, 1)
        return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    named = parse_when(low, 3, datetime.combine(today, time(12), timezone(timedelta(hours=3))))["date"]
    if named:                                       # «в пятницу», «20.11»: the reading of dates every bot uses
        day = date.fromisoformat(str(named)[:10])
        return day, day
    return None


def shown_day(day: date) -> str:
    return f"{day:%d.%m} {('пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс')[day.weekday()]}"
