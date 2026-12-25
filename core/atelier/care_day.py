"""core/atelier/care_day.py — the care of a day, the same list the Atelier screen of this repository shows.

A port of `careDay` from miniapp/frontend/src/atelier/logic.js (tests/test_today_module.py runs both on the same routines);
a change goes into both. The richer day plan of the standalone Atelier (its ADR-0065) is not here. The answer is the items
of the ADR-0063 contract, kind `steps`.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

EPOCH_MONDAY = date(2026, 1, 5)
NIGHT_ENDS_HOUR = 4                                # until then the care is still of the evening before
CARE_WEEKDAY = 6                                   # weekly falls on Sunday, monthly on the first Sunday
PARTS = ("утро", "день", "вечер", "по графику")
PART_CODES = {"утро": "morning", "день": "day", "вечер": "evening", "по графику": "any"}
_DAYTIME = re.compile(r"в течение дня|днём|днем|каждый день|ежедневно")
_PERIOD = re.compile(r"месячн")
_STEP_PART = re.compile(r"^(утро|утром|день|днём|днем|вечер|вечером|на ночь|ночь)\s*:\s*", re.IGNORECASE)
_PART_OF = {"утро": "утро", "утром": "утро", "день": "день", "днём": "день", "днем": "день", "вечер": "вечер",
            "вечером": "вечер", "на ночь": "вечер", "ночь": "вечер"}
_SITUATIONAL = re.compile(r"(^|[^а-я])(если|когда|выходишь|по ситуации|при необходимости|в обильные|по желанию)([^а-я]|$)")
_ITEM_ID = re.compile(r"^routine-(\d{1,18})(?:-(morning|day|evening|any))?$")


def local_now(tz_offset: int) -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=tz_offset)


def care_date(local: datetime) -> date:
    """The day whose care is open at this moment of her clock."""
    return (local - timedelta(hours=NIGHT_ENDS_HOUR)).date()


def part_of(hour: int) -> str:
    """The part of the day that is open: the small hours are the evening before."""
    if hour < NIGHT_ENDS_HOUR:
        return "evening"
    return "morning" if hour < 11 else "day" if hour < 17 else "evening"


def fold(value: Any) -> str:
    return str(value or "").lower().replace("ё", "е")


def care_part(routine: Dict[str, Any]) -> str:
    kind = routine.get("schedule_kind")
    if kind == "daily_am":
        return "утро"
    if kind == "daily_pm":
        return "вечер"
    if not kind and _DAYTIME.search(fold(f"{routine.get('periodicity') or ''} {routine.get('name')}")):
        return "день"
    return "по графику"


def routine_due(routine: Dict[str, Any], day: date) -> bool:
    kind = routine.get("schedule_kind")
    if kind in ("daily_am", "daily_pm"):
        return True
    if not kind:
        return care_part(routine) == "день"
    if kind == "every_n_days":
        n = max(1, routine.get("every_n_days") or 2)
        return ((day - EPOCH_MONDAY).days - routine["id"] % n) % n == 0
    if kind == "weekly":
        return day.weekday() == CARE_WEEKDAY
    if kind == "monthly":
        return day.weekday() == CARE_WEEKDAY and day.day <= 7
    return False


def _period_parts(routine: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    by_part: Dict[str, List[Dict[str, Any]]] = {}
    for index, step in enumerate(routine.get("steps") or []):
        text = str(step.get("text") or "")
        found = _STEP_PART.match(text)
        part = _PART_OF[found.group(1).lower()] if found else "день"
        rest = text[found.end():] if found else text
        shown = f"На ночь: {rest}" if found and "ноч" in found.group(1).lower() else rest
        order = step.get("order") if step.get("order") is not None else index + 1
        by_part.setdefault(part, []).append({**step, "order": order, "text": shown})
    return [(part, {**routine, "steps": steps}) for part, steps in by_part.items()]


def care_day(routines: List[Dict[str, Any]], day: date) -> List[Tuple[str, Dict[str, Any], bool]]:
    """(part, routine, is the period routine), in the screen's order."""
    due = [r for r in routines if routine_due(r, day)]
    period = next((r for r in routines if r.get("schedule_kind") == "rare" and _PERIOD.search(fold(r.get("name")))), None)
    since = ((period or {}).get("attrs") or {}).get("on_since")
    extra = _period_parts(period) if since and str(since) <= day.isoformat() else []
    out: List[Tuple[str, Dict[str, Any], bool]] = []
    for part in PARTS:
        out += [(part, r, False) for r in due if care_part(r) == part]
        out += [(part, r, True) for p, r in extra if p == part]
    return out


def day_items(routines: List[Dict[str, Any]], day: date, marked: Set[Tuple[int, int]], link: str) -> List[Dict[str, Any]]:
    out = []
    for part, routine, is_period in care_day(routines, day):
        steps = []
        for index, step in enumerate(routine.get("steps") or []):
            order = step.get("order") if step.get("order") is not None else index + 1
            steps.append({"id": str(order), "title": step.get("text") or "", "done": (routine["id"], order) in marked,
                          "situational": bool(_SITUATIONAL.search(fold(step.get("text"))))})
        ident = f"routine-{routine['id']}-{PART_CODES[part]}" if is_period else f"routine-{routine['id']}"
        out.append({"id": ident, "kind": "steps", "title": routine.get("name") or "", "part": PART_CODES[part],
                    "time": None, "steps": steps, "actions": ["done", "undo"], "link": link})
    return out


def parse_item_id(raw: str) -> Optional[int]:
    found = _ITEM_ID.match(raw or "")
    return int(found.group(1)) if found else None
