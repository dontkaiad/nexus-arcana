"""core/deeds/money.py — the sum of a task note.

A note holds anything: an order or contract number, a flat, a year, a booking. Only a number with a currency is a sum,
and the sum is read by the code alone (ADR-0079).
"""
from __future__ import annotations

import re

_NUM = r"(?<![\d.,])(?P<num>(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,]\d+)?)"
# «к» is thousands only when stuck to the number («20к», not «в 9 к врачу»); «2 р в день» is a count of times
_UNIT = (r"(?:\s*(?P<thousands>тыс(?:яч[аиу]?)?(?!\w))"
         r"|\s*(?:₽|руб(?:л(?:ь|я|ей|ю|и|ем|ям|ями|ях))?(?!\w))"
         r"|\s*р(?![\w-])(?!\s+в\s)"
         r"|(?P<k>к)(?!\w))")
_PATTERNS = (
    re.compile(rf"{_NUM}{_UNIT}", re.IGNORECASE),
    re.compile(rf"₽\s*{_NUM}"),
)


def note_amount(note: str) -> float:
    """The sum the note names, 0 when it names no money."""
    found = next((m for m in (p.search(note or "") for p in _PATTERNS) if m), None)
    if not found:
        return 0.0
    number = float(re.sub(r"[ \u00a0]", "", found.group("num")).replace(",", "."))
    named = found.groupdict()
    return number * 1000 if named.get("thousands") or named.get("k") else number
