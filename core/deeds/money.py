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


# ── A number without a currency: not money, but after «done» it is worth a question ──

_PAY_WORD = re.compile(
    r"\b(?:(?:о|за|у|пред|до)?плат(?:а|ы|у|е|ой|ить|и|ишь|им|ят|ил\w*)\b|(?:о|за|у)плач\w+|плачу\b|пошлин\w*|взнос\w*"
    r"|аванс\w*|предоплат\w*|доплат\w*|стоимост\w*|стоит\b|стоить\b|цен[аыуе]\b)", re.IGNORECASE)
# phones, dates, times and ranges are cut out before a number is looked for
_NOT_SUMS = (
    re.compile(r"(?:\+\d|\b8)[\d\s()\-]{8,}\d"),                      # a phone
    re.compile(r"\d+(?:\s*[:/\-–—]\s*\d+)+"),                              # 10:30, 1/2, 5-7, 2026-12-01
    re.compile(r"(?<!\d)\d{1,2}\.\d{1,2}(?:\.\d{2,4})?(?!\d)"),           # 01.07, 01.07.2026
)
_GROUPED = re.compile(r"(?<!\d)\d{2,4}(?:[ \u00a0]\d{2,4}){2,}(?!\d)")   # «999 123 45 67», not «1 500 000»
_THOUSANDS = re.compile(r"\d{1,3}(?:[ \u00a0]\d{3})+")
_CANDIDATE = re.compile(r"(?<![\w.,№#])(\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,6})(?:[.,](\d{1,2}))?(?![\w%]|[.,]\d)")
# the word before says the number names something
_NAMES_BEFORE = re.compile(
    r"(?:№|#|\b(?:номер\w*|договор\w*|сч[её]т\w*|квартир\w*|кв|дом\w?|корпус|подъезд\w*|этаж\w*|кабинет\w*|каб|офис\w*"
    r"|ауд\w*|окн[оауе]|талон\w*|заказ\w*|код\w*|пин|карт[аыеу]|инн|уин|лицев\w+|квитанци\w+|артикул\w*|рейс\w*"
    r"|маршрут\w*|автобус\w*|участ[ок]\w*|школ\w+|поликлиник\w+|тел|телефон\w*))\s*[.:№#]*\s*$", re.IGNORECASE)
# the word after says it is a date, a time, a count or other money
_NAMES_AFTER = re.compile(
    r"^\s*(?:январ|феврал|март|апрел|мая\b|июн|июл|август|сентябр|октябр|ноябр|декабр|числ|час|ч\b|мин|сек|утра|вечера"
    r"|дн|день|дня|сут|недел|месяц|мес\b|год|лет\b|г\b|процент|шт|раз\b|раза\b|кг|гр?\b|л\b|мл|м\b|км|см|мм|чел"
    r"|квитанц|заняти|урок|сеанс|этаж|каб|кв\b|квартир|подъезд|офис|\$|€|евро|долл|usd|eur|бакс|тенге|лари|грив|шекел)",
    re.IGNORECASE)
_SMALLEST_ASKED = 50       # below this a bare number is a count, a day or an hour far more often than a price


def asked_amount(note: str) -> float:
    """The number to ask «записать расход?» about: the note has a payment word and a number without a currency that
    is no date, time, phone or identifier. 0 when there is nothing to ask."""
    text = note or ""
    if note_amount(text) or not _PAY_WORD.search(text):
        return 0.0
    for pattern in _NOT_SUMS:
        text = pattern.sub(" | ", text)
    text = _GROUPED.sub(lambda m: m.group(0) if _THOUSANDS.fullmatch(m.group(0)) else " | ", text)
    for clause in re.split(r"[;\n!?]|\.(?=\s|$)", text):
        word = _PAY_WORD.search(clause)
        if not word:
            continue
        found = [(m.start(), value) for m in _CANDIDATE.finditer(clause) if (value := _sum(clause, m))]
        after = [value for at, value in found if at > word.start()]
        if found:
            return after[0] if after else found[-1][1]      # the one after the word, else the nearest before it
    return 0.0


def _sum(clause: str, m: re.Match) -> float:
    """The value of a candidate, 0 when its surroundings or size say it is not a price."""
    before, after = clause[:m.start()], clause[m.end():]
    if _NAMES_BEFORE.search(before) or _NAMES_AFTER.search(after):
        return 0.0
    value = float(re.sub(r"[ \u00a0]", "", m.group(1)) + "." + (m.group(2) or "0"))
    if 2000 <= value <= 2099 and re.search(r"\b(?:в|за|от|с)\s*$", before, re.IGNORECASE):
        return 0.0                                          # a year: «в 2027», «за 2026»
    return value if value >= _SMALLEST_ASKED else 0.0
