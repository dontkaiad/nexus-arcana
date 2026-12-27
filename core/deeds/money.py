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
# Asked only when the number stands right by the payment word: between them nothing but these words, after it nothing
# but these. Anything else («комната», «паспорт», «по договору», «юаней») and there is no question.
_LINK = (r"(?:[\s:=~—–\-,]|\b(?:около|примерно|ориентировочно|будет|составит|сумм[аоу]й?|всего|в|за|на месте|при получении"
         r"|наличными|переводом|курьеру|мастеру|врачу|при[её]м\w*|услуг\w*|занят\w+|доставк\w+|ремонт\w*|анализ\w*"
         r"|свет|газ|воду|интернет|связь)\b)*")
_AFTER_WORD = re.compile(_LINK, re.IGNORECASE)
_AFTER_NUMBER = re.compile(
    r"\s*(?:$|[,)(:—–\-|+]|(?:за|на|при|после|до|наличными|картой|переводом|по карте|курьеру|мастеру|врачу)\b)",
    re.IGNORECASE)
_BEFORE_WORD = re.compile(r"\s*(?:—\s*|-\s*)?(?:за\s+)?", re.IGNORECASE)      # «500 за оплату»
_FOREIGN = re.compile(r"[$€£¥₸₺]|\b(?:евро|долл\w*|usd|eur|бакс\w*|тенге|лари|гривн\w*|шекел\w*|юан\w+|злот\w+|фунт\w*"
                      r"|франк\w*|крон|йен\w*|драм\w*|сум(?:ов)?)\b", re.IGNORECASE)
_SMALLEST_ASKED = 50       # below this a bare number is a count, a day or an hour far more often than a price


def asked_amount(note: str) -> float:
    """The number to ask «записать расход?» about: it stands by a payment word, has no currency and is no date, time,
    phone or identifier. 0 when there is nothing to ask."""
    text = note or ""
    if note_amount(text) or _FOREIGN.search(text) or not _PAY_WORD.search(text):
        return 0.0
    for pattern in _NOT_SUMS:
        text = pattern.sub(" | ", text)
    text = _GROUPED.sub(lambda m: m.group(0) if _THOUSANDS.fullmatch(m.group(0)) else " | ", text)
    for clause in re.split(r"[;\n!?]|\.(?=\s|$)", text):
        for number in _CANDIDATE.finditer(clause):
            value = _sum(clause, number)
            if value:
                return value
    return 0.0


def _sum(clause: str, m: re.Match) -> float:
    """The value of a candidate, 0 when it does not stand by a payment word or its size says it is not a price."""
    before, after = clause[:m.start()], clause[m.end():]
    precedes = bool(re.search(r"(?:^|[,:—–])\s*$", before) and _PAY_WORD.match(after, _BEFORE_WORD.match(after).end()))
    if not (precedes or _AFTER_NUMBER.match(after)):
        return 0.0
    follows = any(_AFTER_WORD.fullmatch(before[word.end():]) for word in _PAY_WORD.finditer(before))
    if not (follows or precedes):
        return 0.0
    value = float(re.sub(r"[ \u00a0]", "", m.group(1)) + "." + (m.group(2) or "0"))
    if 2000 <= value <= 2099 and re.search(r"\b(?:в|за|от|с)\s*$", before, re.IGNORECASE):
        return 0.0                                          # a year: «в 2027», «за 2026»
    return value if value >= _SMALLEST_ASKED else 0.0
