"""core/memory_dates.py — the date a fact is about (#424): the date written in its text, else the date of the message it came
from. The date a row was written to the database is never used: an import or a cleanup writes old facts today."""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

_ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_DOTS = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d\d|\d\d)\b")
_MONTH = re.compile(r"\b(янв|фев|мар|апр|ма[йя]|июн|июл|авг|сен|окт|ноя|дек)[а-я]*\.?,?\s+(20\d\d)\b", re.I)
_MONTHS = {"янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "мая": 5, "июн": 6, "июл": 7, "авг": 8, "сен": 9, "окт": 10,
           "ноя": 11, "дек": 12}
_FIRST_YEAR = 2015                            # an earlier year in a text is a birthday or a story, not when it was said


def _make(year: int, month: int, day: int, latest: date) -> Optional[date]:
    try:
        found = date(year, month, day)
    except ValueError:
        return None
    return found if _FIRST_YEAR <= found.year and found <= latest else None


def text_date(value: str, *, today: Optional[date] = None) -> Optional[date]:
    """The first date written in `value` («Декабрь 2026: …», «01.10.2026 …», «на янв 2026»); a month alone is its 1st."""
    latest = date(( today or date.today()).year + 1, 12, 31)
    hits = []
    for m in _ISO.finditer(value):
        hits.append((m.start(), _make(int(m[1]), int(m[2]), int(m[3]), latest)))
    for m in _DOTS.finditer(value):
        year = int(m[3]) + (2000 if int(m[3]) < 100 else 0)
        hits.append((m.start(), _make(year, int(m[2]), int(m[1]), latest)))
    for m in _MONTH.finditer(value):
        hits.append((m.start(), _make(int(m[2]), _MONTHS[m[1].lower()[:3] if m[1].lower()[:3] in _MONTHS else m[1].lower()], 1, latest)))
    return next((d for _, d in sorted(hits, key=lambda h: h[0]) if d), None)
