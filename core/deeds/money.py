"""core/deeds/money.py — is there money in a task note.

A note holds anything: a booking number, a flat number, the last day of a course. Only a number with a currency or a
payment word is a sum (ADR-0079).
"""
from __future__ import annotations

import re

_NUM = r"\d(?:[\d \u00a0]*\d)?(?:[.,]\d+)?"
_UNIT = r"(?:₽|руб\w*|тыс\w*|(?:р|к)(?![\w\d]))"
_WORD = (r"(?<!\w)(?:пред|за|до|о)?(?:оплат\w*|плата|платы|плату|плат[её]ж\w*|платить|платила?)(?!\w)"
         r"|(?<!\w)(?:стоимост\w*|стоит|цена|цену|сумм[аыу]\w*|взнос\w*|штраф\w*|аванс\w*|залог\w*)")
_PATTERNS = (
    re.compile(rf"(?P<sum>{_NUM}\s*{_UNIT})", re.IGNORECASE),
    re.compile(rf"(?:{_WORD})[^\d#№]{{0,20}}(?<![\d.:/])(?P<sum>{_NUM})(?![\d.:/]?\d)", re.IGNORECASE),
    re.compile(rf"(?<![\d.:/#№])(?P<sum>{_NUM})(?![.:/]?\d)[^\d]{{0,20}}?(?:{_WORD})", re.IGNORECASE),
)


def money_in_note(note: str) -> str:
    """The piece of the note that names the sum, empty when the note has no money."""
    for pattern in _PATTERNS:
        found = pattern.search(note or "")
        if found:
            return found.group("sum")
    return ""
