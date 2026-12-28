"""core/follow_up_rules.py — правила сопровождения напоминаний (#492), без Telegram и без базы.

Одно дело = одна живая нитка. Здесь только «что пора сделать» и «на какое время перенести»; кто и куда это шлёт,
решает `core/follow_up.py`. Другой канал (web push, приложение) берёт эти же функции.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Optional

from core.date_extract import day_words, merge_when, parse_when, strip_when_text

MAX_RINGS = 3           # звонков в день на одно дело
REPEAT_AFTER = timedelta(hours=1)
EVENING_HOUR = 19
QUIET_FROM = 22         # с этого часа бот сам не звонит и подводит итог дня
QUIET_TILL = 9
MOVES_BEFORE_QUESTION = 3
DESK_SHOWN_SEC = 45     # the computer has not confirmed that the notification is on the screen (asleep, closed)
DESK_ANSWER_SEC = 300   # shown, but she did nothing with it: she is probably not at the computer

_MEETING_RE = re.compile(r"\b(встреч\w*|созвон\w*|звонок|собеседовани\w*|интервью|приём|прием|консультаци\w*)\b", re.IGNORECASE)


def is_meeting(title: str) -> bool:
    """Встреча или звонок: само не переносится, бот спрашивает, состоялось ли. «Позвонить …» — обычное дело."""
    return bool(_MEETING_RE.search(title or ""))


def is_quiet(now: datetime) -> bool:
    return now.hour >= QUIET_FROM or now.hour < QUIET_TILL


def day_end(first_ring: datetime) -> datetime:
    """Когда день дела кончился без ответа: 22:00 того же дня; позвонили уже ночью — 22:00 следующего."""
    end = first_ring.replace(hour=QUIET_FROM, minute=0, second=0, microsecond=0)
    return end if first_ring < end else end + timedelta(days=1)


def decide(*, phase: str, meeting: bool, rings: int, first_ring: datetime, last_ring: datetime,
           now: datetime, limit: int = MAX_RINGS) -> str:
    """→ 'wait' | 'ring' | 'ask_happened' | 'end_day' для дела без ответа."""
    if phase != "open":
        return "wait"
    if now >= day_end(first_ring):
        return "end_day"
    if is_quiet(now) or rings >= limit or now - last_ring < REPEAT_AFTER:
        return "wait"
    if meeting:
        return "ask_happened" if rings == 1 else "wait"
    if rings == 1:
        return "ring"
    evening = now.replace(hour=EVENING_HOUR, minute=0, second=0, microsecond=0)
    return "ring" if last_ring < evening <= now else "wait"


def next_day_wall(anchor_wall: str, now: datetime) -> str:
    """Тот же час назавтра. «Завтра» считается от сегодняшнего дня пользователя, не от просроченной даты."""
    day = now.date() + timedelta(days=1)
    clock = anchor_wall[11:16]
    return f"{day.isoformat()}T{clock}" if clock else day.isoformat()


#: Готовые кнопки «когда»: код → подпись. Считаются кодом, без модели.
QUICK = (("hour", "Через час"), ("evening", "Вечером"), ("tomorrow", "Завтра"), ("week", "На неделе"))


def quick_wall(choice: str, now: datetime, clock: str = "") -> str:
    """Время по кнопке. «Завтра» и «На неделе» сохраняют час дела (`clock` 'HH:MM', иначе текущий).

    «Вечером» — сегодня в 19:00, а если уже 18:00 и позже, то через два часа, но не позже 23:00.
    «На неделе» — через три дня; выпало на выходные — ближайший понедельник."""
    if choice == "hour":
        at = now + timedelta(hours=1)
    elif choice == "evening":
        at = now.replace(hour=EVENING_HOUR, minute=0)
        if now.hour >= EVENING_HOUR - 1:
            at = min(now + timedelta(hours=2), now.replace(hour=23, minute=0))
            at = max(at, now + timedelta(minutes=30))
    else:
        day = now.date() + timedelta(days=1 if choice == "tomorrow" else 3)
        if choice == "week":
            while day.weekday() >= 5:
                day += timedelta(days=1)
        return f"{day.isoformat()}T{clock or now.strftime('%H:%M')}"
    return at.strftime("%Y-%m-%dT%H:%M")


_FILLER_RE = re.compile(r"\b(напомни(?:ть)?|давай|лучше|перенеси|на|в|во|к|мне|ещё|еще|уже|тогда)\b", re.IGNORECASE)


def wall_from_reply(text: str, tz_offset: int, old_wall: str = "", now: Optional[datetime] = None) -> Optional[str]:
    """Ответ на «когда напомнить?», разобранный кодом: 'YYYY-MM-DDTHH:MM' или None (тогда спрашиваем модель).

    Берётся только фраза, в которой кроме даты, времени и служебных слов ничего нет — «завтра после работы»
    уходит модели, а не превращается молча в «завтра»."""
    low = (text or "").strip().lower()
    if not low:
        return None
    when = parse_when(low, tz_offset, now=now)
    if not (when.get("date") or when.get("time")):
        return None
    rest = _FILLER_RE.sub(" ", strip_when_text(low))
    if re.sub(r"[\W_]+", "", rest):
        return None
    wall = merge_when(when, old_wall, default_time=(old_wall[11:16] or "09:00"))
    return wall if wall and "T" in wall else None


def when_words(wall: str, today) -> str:
    """'2026-12-19T14:00' → «19 декабря в 14:00»; сегодня/завтра — словами."""
    day = datetime.strptime(wall[:10], "%Y-%m-%d").date()
    clock = wall[11:16]
    return day_words(day, today) + (f" в {clock}" if clock else "")
