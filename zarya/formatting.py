"""zarya/formatting.py — pure helpers for Zarya (dates, slot labels, intent).

No aiogram / DB imports here so it stays trivially testable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional

from core.slot_label import DOW as _DOW, MSK, slot_label  # noqa: F401 — Zarya's own callers import it from here
# предложный/винительный падеж — «в понедельник», «во вторник», «в среду»...
_DOW_PHRASE = [
    "в понедельник", "во вторник", "в среду", "в четверг",
    "в пятницу", "в субботу", "в воскресенье",
]


def day_phrase(d: date) -> str:
    return _DOW_PHRASE[d.weekday()]

# «когда у Кай окно», «свободные слоты», «когда свободна», «запиши меня»…
_ASK_SLOTS_RE = re.compile(
    r"(свободн\w*|окн[оа]\w*|когда\b.*\b(кай|занят|можн)|слот\w*|запиш\w*|записаться|"
    r"забронир\w*|когда\s+можно|есть\s+время)",
    re.IGNORECASE,
)


def wants_slots(text: str) -> bool:
    return bool(_ASK_SLOTS_RE.search(text or ""))


# #235: «есть слоты на вторник» — раньше отдавала общий список на 4 дня
# вперёд, даже если вторник туда не попадал. Теперь понимает КАКОЙ день
# спрашивают и отвечает конкретно про него.
_WEEKDAY_RE = [
    (re.compile(r"понедельник\w*", re.IGNORECASE), 0),
    (re.compile(r"вторник\w*", re.IGNORECASE), 1),
    (re.compile(r"сред\w*", re.IGNORECASE), 2),
    (re.compile(r"четверг\w*", re.IGNORECASE), 3),
    (re.compile(r"пятниц\w*", re.IGNORECASE), 4),
    (re.compile(r"суббот\w*", re.IGNORECASE), 5),
    (re.compile(r"воскресень\w*", re.IGNORECASE), 6),
]
_POSLEZAVTRA_RE = re.compile(r"послезавтра", re.IGNORECASE)
_ZAVTRA_RE = re.compile(r"\bзавтра\b", re.IGNORECASE)
_SEGODNYA_RE = re.compile(r"сегодня", re.IGNORECASE)


def extract_asked_date(text: str, today: date) -> Optional[date]:
    """Если в тексте явно назван день (сегодня/завтра/послезавтра/день недели)
    — вернуть его дату. Название дня недели без уточнения «на следующей
    неделе» — ближайшее вхождение (сегодня, если сегодня тот же день)."""
    t = text or ""
    if _POSLEZAVTRA_RE.search(t):
        return today + timedelta(days=2)
    if _ZAVTRA_RE.search(t):
        return today + timedelta(days=1)
    if _SEGODNYA_RE.search(t):
        return today
    for pattern, wd in _WEEKDAY_RE:
        if pattern.search(t):
            delta = (wd - today.weekday()) % 7
            return today + timedelta(days=delta)
    return None


# #498: «а попозже?», «а на следующий день?», «и где» — дополнения к прошлому вопросу: день берётся из памяти разговора.
_FOLLOW_UP_RE = re.compile(
    r"^\W*(а|и|ну)\b|попозже|позже|пораньше|раньше|следующ\w*\s+(?:день|сутки)|предыдущ\w*\s+день|тот\s+же\s+день|тогда",
    re.IGNORECASE)
_NEXT_DAY_RE = re.compile(r"следующ\w*\s+(?:день|сутки)|(?:дн[её]м|на\s+день)\s+позже", re.IGNORECASE)
_PREV_DAY_RE = re.compile(r"предыдущ\w*\s+день|(?:дн[её]м|на\s+день)\s+раньше", re.IGNORECASE)
# спрашивают не про тот же день: про всё сразу или про дату, которую правила не разбирают, — память не подставляем
_NOT_SAME_DAY_RE = re.compile(
    r"\bвообще\b|\bвс[её]\b|\bдруг(?:ой|ие|ую|их)\b|недел|выходн|через\s+\w+|\b\d{1,2}[./]\d{1,2}\b|\b\d{1,2}-?(?:го|е|ое)\b|"
    r"\b\d{1,2}\s+(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)", re.IGNORECASE)


def follow_up_day(text: str, today: date, remembered: Optional[date]) -> Optional[date]:
    """День для реплики-дополнения по дню прошлого вопроса; None — память тут ни при чём."""
    t = text or ""
    if remembered is None or not _FOLLOW_UP_RE.search(t) or _NOT_SAME_DAY_RE.search(t):
        return None
    if _NEXT_DAY_RE.search(t):
        remembered += timedelta(days=1)
    elif _PREV_DAY_RE.search(t):
        remembered -= timedelta(days=1)
    return remembered if remembered >= today else None


_LATER_RE = re.compile(r"\b(?:по)?позже\b|\b(?:по)?позднее\b", re.IGNORECASE)
_EARLIER_RE = re.compile(r"\b(?:по)?раньше\b", re.IGNORECASE)


def day_shift(text: str) -> int:
    """«попозже» → 1, «пораньше» → -1: идти от уже показанного дня к ближайшему с окнами. 0 — не про это
    («днём позже» называет конкретный день, «позже на неделе» — другой разговор)."""
    t = text or ""
    if _NOT_SAME_DAY_RE.search(t) or _NEXT_DAY_RE.search(t) or _PREV_DAY_RE.search(t):
        return 0
    return 1 if _LATER_RE.search(t) else -1 if _EARLIER_RE.search(t) else 0


_DAY_NOM = ["свободен понедельник", "свободен вторник", "свободна среда", "свободен четверг",
            "свободна пятница", "свободна суббота", "свободно воскресенье"]


def free_day_phrase(d: date) -> str:
    return _DAY_NOM[d.weekday()]


def day_header(d: datetime) -> str:
    s = d.astimezone(MSK)
    return f"{_DOW[s.weekday()]} {s.day:02d}.{s.month:02d}"


def group_slots_by_day(slots: List[datetime], limit_days: int = 4) -> "list[tuple[str, list[datetime]]]":
    out: "list[tuple[str, list[datetime]]]" = []
    for s in slots:
        h = day_header(s)
        if not out or out[-1][0] != h:
            if len(out) >= limit_days:
                break
            out.append((h, []))
        out[-1][1].append(s)
    return out


def epoch(dt: datetime) -> int:
    return int(dt.astimezone(timezone.utc).timestamp())


def from_epoch(v: str | int) -> datetime:
    return datetime.fromtimestamp(int(v), tz=timezone.utc)


# ── one-shot booking parser: «завтра в 19 шашлыки», «в пятницу с 19 до 23 др» ─
# Детерминированно, без LLM. Нужны дата + время; остаток текста — повод.

_DATE_WORDS = (
    r"послезавтра|завтра|сегодня|понедельник\w*|вторник\w*|сред\w*|четверг\w*|"
    r"пятниц\w*|суббот\w*|воскресень\w*"
)
_DATE_STRIP_RE = re.compile(rf"(?:\b(?:в|во|на)\s+)?\b(?:{_DATE_WORDS})", re.IGNORECASE)
_RANGE_RE = re.compile(
    r"(?:\bс\s+)?\b(\d{1,2})(?::(\d{2}))?\s*(?:до|-|–)\s*(\d{1,2})(?::(\d{2}))?\b",
    re.IGNORECASE,
)
# «с 22 до послезавтра 22», «с 22 до 10 среды»: it ends on a day that is named
_TO_DAY_RE = re.compile(
    rf"\bс\s+(\d{{1,2}})(?::(\d{{2}}))?\s*(?:ч\b|час\w*)?\s*до\s+(?:(?P<day1>{_DATE_WORDS})\s+(?:до\s+|в\s+)?(?P<h1>\d{{1,2}})(?::(?P<m1>\d{{2}}))?"
    rf"|(?P<h2>\d{{1,2}})(?::(?P<m2>\d{{2}}))?\s*(?:ч\b|час\w*)?\s+(?P<day2>{_DATE_WORDS}))", re.IGNORECASE)
_WHOLE_DAY_RE = re.compile(r"\bна\s+сутки\b", re.IGNORECASE)
MAX_HOURS, OWNER_MAX_HOURS = 12, 72
_AT_RE = re.compile(r"\b(?:в|к)\s+(\d{1,2})(?::(\d{2}))?(?:\s*(?:ч\b|час\w*))?(?!\d)", re.IGNORECASE)
# «с 17», «с 17 часов», «с 17:30» БЕЗ «до» — это время начала. Голое «с 5» (без «час/ч»)
# считаем временем, только если за ним конец фразы / знак / «на …»: иначе «шашлыки с 5
# друзьями» превратились бы в бронь на 05:00.
_FROM_RE = re.compile(
    r"\bс\s+(\d{1,2})(?::(\d{2})|\s*(?:ч\b|час\w*)|(?=\s*(?:$|[,.;!?]|на\b)))",
    re.IGNORECASE,
)
_DURATION_RE = re.compile(
    r"(?:\bна\s+)?\b(\d+(?:[.,]\d+)?)\s*(?:ч\b|час\w*)", re.IGNORECASE)
_FILLER_RE = re.compile(
    r"\b(?:запиши|записать|запишите|забронируй|забронировать|поставь|займи|займите|занять|"
    r"меня|мне|пожалуйста|плиз)\b",
    re.IGNORECASE,
)


@dataclass
class QuickBooking:
    day: date
    hour: int
    minute: int
    hours: Optional[float]  # None → не названа
    note: str

    def start(self) -> datetime:
        return datetime.combine(self.day, time(self.hour, self.minute), tzinfo=MSK)


def _over_days(t: str, today: date, longest: float) -> Optional[QuickBooking]:
    m = _TO_DAY_RE.search(t)
    if not m:
        return None
    rest = t[:m.start()] + " " + t[m.end():]
    day, last = extract_asked_date(rest, today), extract_asked_date(m["day1"] or m["day2"], today)
    hour, minute = int(m[1]), int(m[2] or 0)
    till = (int(m["h1"] or m["h2"]), int(m["m1"] or m["m2"] or 0))
    if day is None or last is None or hour > 23 or minute > 59 or till[0] > 23 or till[1] > 59:
        return None
    if last < day:                                                # a day of the week past the one it begins on
        last += timedelta(days=7)
    hours = (datetime.combine(last, time(*till)) - datetime.combine(day, time(hour, minute))).total_seconds() / 3600
    return QuickBooking(day=day, hour=hour, minute=minute, hours=hours, note=_note_of(rest)) if 0 < hours <= longest else None


def _note_of(t: str) -> str:
    t = _FILLER_RE.sub(" ", _DATE_STRIP_RE.sub(" ", t))
    return re.sub(r"\s+", " ", t).strip(" ,.;:—-")


def parse_quick_booking(text: str, today: date, longest: float = MAX_HOURS) -> Optional[QuickBooking]:
    """Дата (extract_asked_date) + время («в 19», «с 19 до 23») → QuickBooking.
    Нет даты или времени → None (идёт обычный показ слотов)."""
    t = text or ""
    if _TO_DAY_RE.search(t):
        return _over_days(t, today, longest)
    day = extract_asked_date(t, today)
    if day is None:
        return None
    hours: Optional[float] = None
    t = _WHOLE_DAY_RE.sub("на 24 часа", t)
    m = _RANGE_RE.search(t)
    if m:
        h1, m1 = int(m.group(1)), int(m.group(2) or 0)
        h2, m2 = int(m.group(3)), int(m.group(4) or 0)
        if not (0 <= h1 < 24 and 0 <= h2 <= 24 and m1 < 60 and m2 < 60):
            return None
        span = (h2 * 60 + m2) - (h1 * 60 + m1)
        if span <= 0:
            span += 24 * 60
        hours = span / 60
        hour, minute = h1, m1
        t = t[:m.start()] + " " + t[m.end():]
    else:
        m = _AT_RE.search(t) or _FROM_RE.search(t)
        if not m:
            return None
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        if hour > 23 or minute > 59:
            return None
        t = t[:m.start()] + " " + t[m.end():]
        d = _DURATION_RE.search(t)
        if d:
            hours = float(d.group(1).replace(",", "."))
            t = t[:d.start()] + " " + t[d.end():]
    if hours is not None and not (0 < hours <= longest):
        return None
    return QuickBooking(day=day, hour=hour, minute=minute, hours=hours, note=_note_of(t))


# ── an answer to a booking that is a command, not what the meeting is for ────

_MOVE_RE = re.compile(r"^\W*(?:перенес(?:и|ти|ём|ем)|(?:пере|с|по|ото)двин(?:ь|уть|ем)|перестав(?:ь|ить))(?:те)?(?![а-яё])", re.IGNORECASE)
_CANCEL_RE = re.compile(r"^\W*(?:отмен(?:и|ить|а|яем|яй)|удали(?:ть)?|убери|убрать)(?:те)?(?:\s+(?:эту\s+)?(?:бронь|встречу|запись))?\W*$", re.IGNORECASE)
_UNTIL_DAY_RE = re.compile(rf"\bдо\s+(?P<day>{_DATE_WORDS})(?:\s+(?:до\s+|в\s+)?(?P<h>\d{{1,2}})(?::(?P<m>\d{{2}}))?)?(?!\d)", re.IGNORECASE)


def wants_move(text: str) -> bool:
    return bool(_MOVE_RE.search(text or ""))


def wants_cancel(text: str) -> bool:
    return bool(_CANCEL_RE.search(text or ""))


def parse_move(text: str, today: date, start_at: datetime, hours: float, longest: float = MAX_HOURS) -> "Optional[tuple[datetime, float]]":
    """«перенеси на сегодня до завтра», «перенеси на пятницу в 19», «передвинь на 20:00» → the new start and length. What is
    not said stays as it was. None: the words are not understood, and nothing is guessed."""
    t = _MOVE_RE.sub(" ", text or "")
    was, till = start_at.astimezone(MSK), (start_at + timedelta(hours=hours)).astimezone(MSK)
    if _TO_DAY_RE.search(t):
        q = parse_quick_booking(t, today, longest)
        return (q.start(), q.hours or hours) if q else None
    until = _UNTIL_DAY_RE.search(t)
    if until:
        t = t[:until.start()] + " " + t[until.end():]
    if re.search(r"следующ", t, re.IGNORECASE):
        return None
    day = extract_asked_date(t, today) or date_from_bot_reply(t, today)
    rest = _DDMM_RE.sub(" ", _DATE_STRIP_RE.sub(" ", t))
    if _NOT_SAME_DAY_RE.search(rest):
        return None
    q = parse_quick_booking(f"сегодня {rest}", day or was.date(), longest)      # the day is known: only the hours are read
    if q is None and (day is None or re.search(r"\d", rest)):
        return None
    start = q.start() if q else datetime.combine(day, was.time(), tzinfo=MSK)
    if until:
        last = extract_asked_date(until["day"], today)
        if last < start.date():
            last += timedelta(days=7)
        h, m = (int(until["h"]), int(until["m"] or 0)) if until["h"] else (till.hour, till.minute)
        if h > 23 or m > 59:
            return None
        hours = (datetime.combine(last, time(h, m), tzinfo=MSK) - start).total_seconds() / 3600
    elif q and q.hours:
        hours = q.hours
    return (start, hours) if 0 < hours <= longest else None


# ── admin agenda: «что у меня завтра», «задачи на неделе» ────────────────────

_AGENDA_RE = re.compile(
    r"(задач|\bдел[аоы]\b|по\s+делам|что\s+у\s+меня|\bплан\w*|расписан|занят)", re.IGNORECASE)
# «как твои дела», «как там дела», «а дела у тебя как» — спрашивают её саму, а не повестку (#506)
_HOW_ARE_YOU_RE = re.compile(
    r"\bкак\s+(?:(?:твои|твои-то|там|вообще|сама|ваши|у\s+тебя|ты|сегодня)\s+)*дела\b(?:\s+у\s+тебя)?"
    r"|\b(?:твои\s+дела|дела\s+у\s+тебя)\b", re.IGNORECASE)
# «свободные окна / запиши» — это про слоты, не про повестку
_SLOTS_WORDS_RE = re.compile(r"(свободн|окн[оа]|слот|запиш|забронир)", re.IGNORECASE)
_WEEK_RE = re.compile(r"недел", re.IGNORECASE)


def wants_agenda(text: str) -> bool:
    t = _HOW_ARE_YOU_RE.sub(" ", text or "")           # the rest of the message may still ask: «как дела? что на завтра по планам»
    return bool(_AGENDA_RE.search(t)) and not _SLOTS_WORDS_RE.search(t)


_DDMM_RE = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{2})(?![\d.:])")


def date_from_bot_reply(reply_text: str, today: date) -> Optional[date]:
    """Первая дата DD.MM в тексте сообщения бота («Не, во вторник (02.12) не выйдет»,
    «ср 02.12 17:00–21:00»). Год — ближайший к today: если дата ушла дальше чем на
    полгода назад, значит речь про следующий год."""
    for m in _DDMM_RE.finditer(reply_text or ""):
        day, month = int(m.group(1)), int(m.group(2))
        try:
            d = date(today.year, month, day)
        except ValueError:
            continue
        if (today - d).days > 183:
            d = date(today.year + 1, month, day)
        return d
    return None


def agenda_range(text: str, today: date, reply_text: str = "") -> "tuple[date, date]":
    """Диапазон дней повестки: «неделя» → 7 дней, назван день → он; дня в тексте нет,
    но это reply на сообщение бота с датой DD.MM → она; иначе сегодня."""
    t = text or ""
    asked = extract_asked_date(t, today) or date_from_bot_reply(reply_text, today)
    if _WEEK_RE.search(t):
        start = asked or today
        return start, start + timedelta(days=6)
    d = asked or today
    return d, d


_WEEKDAY_NOM = [("Понедельник", "чистый"), ("Вторник", "чистый"), ("Среда", "чистая"),
                ("Четверг", "чистый"), ("Пятница", "чистая"), ("Суббота", "чистая"),
                ("Воскресенье", "чистое")]


def _empty_phrase(day_from: date, day_to: date, today: date) -> str:
    if day_from != day_to:
        return "Неделя чистая 💅"
    if day_from == today:
        return "Сегодня чисто 💅"
    if day_from == today + timedelta(days=1):
        return "Завтра чисто 💅"
    name, adj = _WEEKDAY_NOM[day_from.weekday()]
    return f"{name} {adj} 💅"


def format_agenda(items, day_from: date, day_to: date, today: date) -> str:
    """items — AgendaItem-подобные (day/kind/title/start/end/all_day), отсортированы."""
    import html
    if not items:
        return _empty_phrase(day_from, day_to, today)
    blocks: List[str] = []
    for day in sorted({i.day for i in items}):
        lines = [f"🗓 <b>{_DOW[day.weekday()]} {day.day:02d}.{day.month:02d}</b>"]
        for i in (x for x in items if x.day == day):
            title = html.escape(i.title)
            icon = "🔮" if i.kind == "work" else "•"
            if i.all_day:
                when = "весь день:"
            else:
                s = i.start.astimezone(MSK)
                when = f"{s:%H:%M}" + (f"–{i.end.astimezone(MSK):%H:%M}" if i.end else "")
            lines.append(f"{icon} {when} {title}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
