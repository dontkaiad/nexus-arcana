"""core/repeat_words.py — «каждую пятницу в 18» and «напомни за час», read by code.

One reading for the agent and for the old path of a message, so that a repeat does not depend on a model. What the tasks
cannot repeat («по будням», «раз в год», two weekdays) is told apart: it is written once and the card says so.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from core.date_extract import apply_daypart, parse_when

DAILY, WEEKLY, MONTHLY = "Ежедневно", "Еженедельно", "Ежемесячно"
DEFAULT_TIME = "09:00"

_NUM = {"два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "десять": 10, "пятнадцать": 15,
        "двадцать": 20, "тридцать": 30}
_N = rf"(\d+|{'|'.join(_NUM)})"
_DAYS = {"понедельник": "Пн", "вторник": "Вт", "сред": "Ср", "четверг": "Чт", "пятниц": "Пт", "суббот": "Сб", "воскресен": "Вс"}
_WD = r"(понедельник|вторник|сред|четверг|пятниц|суббот|воскресен)\w*"
_WD_PLURAL = r"(понедельник|вторник|сред|четверг|пятниц|суббот|воскресен)(?:ам|ям|ьям)"
_B, _E = r"(?<![а-яё])", r"(?![а-яё])"


def _rx(words: str):
    return re.compile(f"{_B}(?:{words}){_E}", re.I)


_UNSUPPORTED = _rx(
    r"ежегодно|каждый год|раз в год|по будням|по выходным|каждые выходные|через день|ежечасно|каждый час|"
    r"каждую вторую\s+\w+|каждый второй\s+\w+|"
    rf"(?:каждые|раз в)\s+(?:(?:\d+|{'|'.join(_NUM)}|пол\w*)\s+)?(?:недели|недель|месяца|месяцев|год\w*|лет|час\w*|минут\w*)|"
    rf"(?:кажд\w+|по)\s+{_WD}(?:\s*,\s*|\s+и\s+)(?:по\s+)?{_WD}")
_EVERY_N = _rx(rf"(?:каждые|раз в)\s+{_N}\s+(?:день|дня|дней)")
_WEEKDAY = _rx(rf"(?:кажд(?:ый|ую|ое)\s+{_WD}|по\s+{_WD_PLURAL})")
_WEEKLY = _rx(r"еженедельно|каждую неделю|раз в неделю")
_MONTHLY = _rx(r"ежемесячно|каждый месяц|раз в месяц|каждое\s+\d{1,2}(?:-?е)?\s+число")
_DAILY = (                                  # words, and the time they name by themselves
    (_rx(r"каждое утро|по утрам"), "09:00"),
    (_rx(r"каждый вечер|по вечерам"), "20:00"),
    (_rx(r"каждую ночь|по ночам"), "23:00"),
    (_rx(r"ежедневно|каждый день(?!\s+рожд)"), None),
)
_UNIT = r"(минут[ауы]?|мин|полчаса|час(?:а|ов)?|день|дня|дней|сутки|суток|неделю|недели|недель)"
_BEFORE = _rx(rf"напомни(?:ть)?(?:\s+мне)?\s+за\s+(?:{_N}\s+)?{_UNIT}|за\s+(?:{_N}\s+)?{_UNIT}\s+напомни(?:ть)?(?:\s+мне)?")


@dataclass(frozen=True)
class Repeat:
    kind: str
    day_of_week: Optional[str] = None
    time: Optional[str] = None
    interval: int = 0
    words: str = ""

    @property
    def repeat_time(self) -> Optional[str]:
        """The «Время повтора» of a task: «HH:MM», «HH:MM|every_Nd» or nothing."""
        if self.interval > 1:
            return f"{self.time or DEFAULT_TIME}|every_{self.interval}d"
        return self.time


def _number(word: Optional[str]) -> int:
    return 1 if not word else int(word) if word.isdigit() else _NUM[word.lower()]


def read_before(text: str) -> Optional[timedelta]:
    """«Напомни за час» → how long before the thing itself."""
    m = _BEFORE.search(text or "")
    if not m:
        return None
    n, unit = _number(m.group(1) or m.group(3)), (m.group(2) or m.group(4)).lower()
    if unit == "полчаса":
        return timedelta(minutes=30)
    if unit.startswith("мин"):
        return timedelta(minutes=n)
    if unit.startswith("ч"):
        return timedelta(hours=n)
    return timedelta(days=n * (7 if unit.startswith("недел") else 1))


def unsupported(text: str) -> str:
    """The words of a repeat that a task cannot hold, or ''."""
    m = _UNSUPPORTED.search(text or "")
    return m.group(0) if m else ""


def read_repeat(text: str) -> Optional[Repeat]:
    text = text or ""
    if unsupported(text):
        return None
    found, kind, day, interval, own = None, "", None, 0, None
    if m := _EVERY_N.search(text):
        found, kind, interval = m, DAILY, _number(m.group(1))
    elif m := _WEEKDAY.search(text):
        found, kind, day = m, WEEKLY, _DAYS[(m.group(1) or m.group(2)).lower()]
    elif m := _WEEKLY.search(text):
        found, kind = m, WEEKLY
    elif m := _MONTHLY.search(text):
        found, kind = m, MONTHLY
    else:
        for rx, at in _DAILY:
            if m := rx.search(text):
                found, kind, own = m, DAILY, at
                break
    if not found:
        return None
    rest = strip(text)                      # «раз в 3 дня» is not «в 3 дня»
    named = apply_daypart(_EVERY_N.sub(" ", text), parse_when(rest, 0)["time"])
    if named and own == "20:00" and 1 <= int(named[:2]) <= 11:        # «каждый вечер в 9» is 21:00
        named = f"{int(named[:2]) + 12:02d}{named[2:]}"
    return Repeat(kind, day, named or own, interval, found.group(0))


def strip(text: str) -> str:
    """The text without the words of the repeat and of «напомни за»: what is left is the thing and its own term."""
    out = text or ""
    for rx in (_BEFORE, _UNSUPPORTED, _EVERY_N, _WEEKDAY, _WEEKLY, _MONTHLY, *(rx for rx, _ in _DAILY)):
        out = rx.sub(" ", out)
    return " ".join(out.split()).strip(" ,;—-") if out != (text or "") else out


def first_run(rep: Repeat, said: Optional[date], now: datetime) -> str:
    """The first reminder of a new series, «YYYY-MM-DDTHH:MM» on the owner's clock (``now`` is that clock, naive)."""
    at = datetime.strptime(rep.time or DEFAULT_TIME, "%H:%M").time()
    if rep.day_of_week:
        ahead = (list(_DAYS.values()).index(rep.day_of_week) - now.weekday()) % 7
        day = now.date() + timedelta(days=ahead)
        if datetime.combine(day, at) <= now:
            day += timedelta(days=7)
    else:
        day = said if said and said >= now.date() else now.date()
        if datetime.combine(day, at) <= now:
            day += timedelta(days=1)
    return datetime.combine(day, at).strftime("%Y-%m-%dT%H:%M")


def apply_to(task: dict, text: str, tz_offset: int, now: Optional[datetime] = None) -> None:
    """The old path: what the words say about a repeat and «напомни за» replaces what the model answered."""
    now = (now or datetime.now(timezone(timedelta(hours=tz_offset)))).replace(tzinfo=None)
    rep, before = read_repeat(text), read_before(text)
    if not rep and not before:
        return
    when = parse_when(strip(text), tz_offset, now.replace(tzinfo=timezone(timedelta(hours=tz_offset))))
    if rep:
        said = date.fromisoformat(when["date"]) if when["date"] else None
        task.update(repeat=rep.kind, day_of_week=rep.day_of_week, repeat_time=rep.repeat_time, deadline=None,
                    reminder=first_run(rep, said, now))
        return
    at = apply_daypart(text, when["time"])
    if at:
        day = date.fromisoformat(when["date"]) if when["date"] else now.date() + timedelta(days=int(at <= now.strftime("%H:%M")))
        task["deadline"] = f"{day.isoformat()}T{at}"
    deadline = str(task.get("deadline") or "")
    if "T" in deadline:
        moment = datetime.strptime(deadline[:16], "%Y-%m-%dT%H:%M") - before
        task["reminder"] = moment.strftime("%Y-%m-%dT%H:%M") if moment > now else None
