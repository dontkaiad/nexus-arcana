"""core/deeds/money.py — is there money in a task note.

A note holds anything: a booking number, a flat number, the last day of a course. Only a number with a currency or a
payment word is a sum (ADR-0079).
"""
from __future__ import annotations

import re

_NUM = r"\d(?:[\d \u00a0]*\d)?(?:[.,]\d+)?"
# «к» is thousands only when stuck to the number: «в 9 к врачу», «дом 3 к 2». «2 р в день» is a count of times.
_UNIT = r"(?:\s*(?:₽|руб\w*|тыс\w*)|\s*р(?![\w\d])(?!\s+в\s)|к(?![\w\d]))"
# without a currency a sum has three digits or more: «2 фото, оплата на месте», «залог, этаж 3»; and a number after
# «до» or before «числа» is a date: «оплатить до 15 числа»
_BIG = r"(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d{3,})(?:[.,]\d+)?"
_SUM = rf"(?<![\d.:/#№])(?<!до )(?P<sum>{_BIG})(?![.:/]?\d)(?!\s*числ)"
_WORD = (r"(?<!\w)(?:пред|за|до|о)?(?:оплат\w*|плата|платы|плату|плат[её]ж\w*|платить|платила?)(?!\w)"
         r"|(?<!\w)(?:стоимост\w*|стоит|цена|цену|сумм[аыу]\w*|взнос\w*|штраф\w*|аванс\w*|залог\w*)")
_PATTERNS = (
    re.compile(rf"(?P<sum>{_NUM}{_UNIT})", re.IGNORECASE),
    re.compile(rf"(?:{_WORD})[^\d#№]{{0,20}}{_SUM}", re.IGNORECASE),
    re.compile(rf"{_SUM}[^\d]{{0,20}}?(?:{_WORD})", re.IGNORECASE),
)


def money_in_note(note: str) -> str:
    """The piece of the note that names the sum, empty when the note has no money."""
    for pattern in _PATTERNS:
        found = pattern.search(note or "")
        if found:
            return found.group("sum")
    return ""
