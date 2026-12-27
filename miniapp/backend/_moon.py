"""miniapp/backend/_moon.py — фазы луны по формулам Меёса («Astronomical Algorithms», гл. 49): главные члены.

Время новолуния, четвертей и полнолуния верно до нескольких минут (средний синодический месяц ошибался до 14 часов, и фаза
выпадала на соседний день). Название крупной фазы держится весь её день в поясе `tz`, между ними луна растёт или убывает.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Optional

MOON_GLYPHS = ["🌑", "🌒", "🌓", "🌔", "🌕", "🌖", "🌗", "🌘"]
MOON_NAMES = [
    "Новолуние", "Растущий серп", "Первая четверть", "Растущая луна",
    "Полнолуние", "Убывающая луна", "Последняя четверть", "Убывающий серп",
]

_EPOCH = datetime(2000, 1, 1, 12, tzinfo=timezone.utc)      # JD 2451545.0
_TT_MINUS_UTC = 69.2                                      # секунд, в наши годы почти не меняется

# (коэффициент, степень E, M, M', F): поправка к среднему времени фазы, в сутках
_NEW = ((-.40720, 0, 0, 1, 0), (.17241, 1, 1, 0, 0), (.01608, 0, 0, 2, 0), (.01039, 0, 0, 0, 2), (.00739, 1, -1, 1, 0), (-.00514, 1, 1, 1, 0),
        (.00208, 2, 2, 0, 0), (-.00111, 0, 0, 1, -2), (-.00057, 0, 0, 1, 2), (.00056, 1, 1, 2, 0), (-.00042, 0, 0, 3, 0),
        (.00042, 1, 1, 0, 2), (.00038, 1, 1, 0, -2), (-.00024, 1, -1, 2, 0))
_FULL = ((-.40614, 0, 0, 1, 0), (.17302, 1, 1, 0, 0), (.01614, 0, 0, 2, 0), (.01043, 0, 0, 0, 2), (.00734, 1, -1, 1, 0), (-.00515, 1, 1, 1, 0),
         (.00209, 2, 2, 0, 0), (-.00111, 0, 0, 1, -2), (-.00057, 0, 0, 1, 2), (.00056, 1, 1, 2, 0), (-.00042, 0, 0, 3, 0),
         (.00042, 1, 1, 0, 2), (.00038, 1, 1, 0, -2), (-.00024, 1, -1, 2, 0))
_QUARTER = ((-.62801, 0, 0, 1, 0), (.17172, 1, 1, 0, 0), (-.01183, 1, 1, 1, 0), (.00862, 0, 0, 2, 0), (.00804, 0, 0, 0, 2), (.00454, 1, -1, 1, 0),
            (.00204, 2, 2, 0, 0), (-.00180, 0, 0, 1, -2), (-.00070, 0, 0, 1, 2), (-.00040, 0, 0, 3, 0), (-.00034, 1, -1, 2, 0),
            (.00032, 1, 1, 0, 2), (.00032, 1, 1, 0, -2), (-.00028, 2, 2, 1, 0), (.00027, 1, 1, 2, 0))


@lru_cache(maxsize=256)
def _event(n: int) -> datetime:
    """Крупная фаза номер n (четверть лунного месяца от января 2000): n % 4 = новолуние, первая четверть, полнолуние, последняя."""
    k = n / 4
    t = k / 1236.85
    e = 1 - .002516 * t - .0000074 * t * t
    sun = math.radians(2.5534 + 29.10535670 * k - .0000014 * t * t)
    moon = math.radians(201.5643 + 385.81693528 * k + .0107582 * t * t)
    node = math.radians(160.7108 + 390.67050284 * k - .0016118 * t * t)
    part = n % 4
    days = 6.09766 + 29.530588861 * k + .00015437 * t * t     # от JD 2451544.0
    for value, power, a, b, c in (_NEW, _QUARTER, _FULL, _QUARTER)[part]:
        days += value * e ** power * math.sin(a * sun + b * moon + c * node)
    if part % 2:
        w = .00306 - .00038 * e * math.cos(sun) + .00026 * math.cos(moon)
        days += w if part == 1 else -w
    return _EPOCH + timedelta(days=days - 1, seconds=-_TT_MINUS_UTC)


def _last_event(at: datetime) -> int:
    """Номер последней крупной фазы, которая уже наступила."""
    n = int((at - _event(0)).total_seconds() / 86400 / 29.530588861 * 4) + 2
    while _event(n) > at:
        n -= 1
    return n


def _utc(dt: Optional[datetime]) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _day(at: datetime, tz: int) -> date:
    return at.astimezone(timezone(timedelta(hours=tz))).date()


def moon_phase(dt: Optional[datetime] = None, tz: int = 0) -> dict:
    """Луна на указанный (или текущий) момент; день считается в поясе `tz` (часы от UTC).

    dict: {"idx": 0..7, "glyph": "🌕", "name": "Полнолуние",
           "days": 0..29, "illum": 0..100, "turn": 0..1 (0 новолуние, 0.5 полнолуние)}
    """
    at = _utc(dt)
    n = _last_event(at)
    turn = (n % 4 + (at - _event(n)) / (_event(n + 1) - _event(n))) / 4
    idx = n % 4 * 2 + 1
    for near in (n, n + 1):
        if _day(_event(near), tz) == _day(at, tz):
            idx = near % 4 * 2
    return {
        "idx": idx,
        "glyph": MOON_GLYPHS[idx],
        "name": MOON_NAMES[idx],
        "days": round((at - _event(n - n % 4)).total_seconds() / 86400),
        "illum": round((1 - math.cos(turn * 2 * math.pi)) * 50),
        "turn": round(turn % 1, 4),
    }


def next_phases(count: int = 4, start: Optional[datetime] = None, tz: int = 0) -> list[dict]:
    """Следующие крупные фазы (новолуние, четверти, полнолуние) с датой в поясе `tz`.

    Каждый элемент: {"idx": int, "glyph": str, "name": str, "date": "YYYY-MM-DD"}
    """
    at = _utc(start)
    n = _last_event(at)
    if _event(n) < at:
        n += 1
    return [{"idx": i % 4 * 2, "glyph": MOON_GLYPHS[i % 4 * 2], "name": MOON_NAMES[i % 4 * 2], "date": _day(_event(i), tz).isoformat()}
            for i in range(n, n + count)]
