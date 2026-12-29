"""The first screen of the Mini App and its navigation (#497): GET /api/day, /api/sections, /api/search-index, /api/notes.

Everything here is read through the existing repos; no model is called. «Ждёт тебя» comes with ready actions (path + body of an existing
write route), so the screen does not need to know what kind of thing it is answering."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from arcana.repos.pg_clients_repo import PgClientsRepo
from arcana.repos.pg_rituals_repo import PgRitualsRepo
from arcana.repos.pg_sessions_repo import PgSessionsRepo
from arcana.repos.pg_works_repo import PgWorksRepo
from core import arcana_gate
from core import atelier, memory_inbox, module_shelf
from core.atelier import care_day
from core.atelier.vocab import ITEM_TYPES
from core.memory_mcp_scope import EXCLUDED_KEY_PREFIXES
from core.booking.repo import list_bookings
from core.booking.tables import BLOCKING_BOOKING_STATUSES
from core import cats_gate
from core.deeds import is_recurring, repeat_kind, series_place
from core.repos import pg_people_repo
from core.repos.pg_memory_repo import PgMemoryRepo
from core.repos.pg_nexus_lists_repo import PgArcanaInventoryRepo, PgNexusListsRepo
from core.date_extract import to_local_wall
from core.record_card import plain
from core.user_manager import get_user_id
from miniapp.backend._helpers import cat_from_notion, extract_time, prio_from_notion, select_of, title_plain, to_local_date, today_user_tz
from miniapp.backend._moon import moon_phase, next_phases
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes._arcana_common import (
    SESSION_UNVERIFIED, client_name_from, load_clients_map, ritual_to_stub, triplet_to_stub,
)
from miniapp.backend.routes.today import occurs_on
from nexus.repos.pg_notes_repo import PgNotesRepo
from core.repos.pg_tasks_repo import PgTasksRepo

logger = logging.getLogger("miniapp.shell")
router = APIRouter()

_tasks = PgTasksRepo()
_lists = PgNexusListsRepo()
_inventory = PgArcanaInventoryRepo()
_works = PgWorksRepo()
_sessions = PgSessionsRepo()
_rituals = PgRitualsRepo()
_clients = PgClientsRepo()
_memory = PgMemoryRepo()
# budget rows and goals are shown in Деньги, not among the facts
_MONEY_KEYS = ("income_", "постоянно_", "разовый_", "лимит_", "цель_") + EXCLUDED_KEY_PREFIXES
_notes = PgNotesRepo()

_CLOSED_WORK = ("done", "archived")
# inbox kinds that are one-press guesses of an agent; the bulk reviews (import, cleanup, repeats) stay inside Память
_GUESSES = ("inference", "extracted")
_MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
_WEEKDAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]


async def _owner(tg_id: int) -> str:
    return (await get_user_id(tg_id)) or ""


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


async def _safe(coro, fallback):
    """One broken source must not blank the whole screen."""
    try:
        return await coro
    except Exception as e:  # noqa: BLE001
        logger.warning("shell source failed: %s", type(e).__name__)
        return fallback


def _day_label(d: date) -> str:
    return f"{_WEEKDAYS[d.weekday()]}, {d.day} {_MONTHS[d.month - 1]}"


def _moon_line(today: date, tz: int) -> str:
    midnight = datetime(today.year, today.month, today.day, tzinfo=timezone(timedelta(hours=tz)))
    phase = next_phases(count=1, start=midnight, tz=tz)[0]
    days = (date.fromisoformat(phase["date"]) - today).days
    name = phase["name"].lower()
    if days <= 0:
        return f"Сегодня {name}"
    if days == 1:
        return f"Завтра {name}"
    return f"{phase['name']} {date.fromisoformat(phase['date']).day} {_MONTHS[date.fromisoformat(phase['date']).month - 1]}"


# ── Nexus: tasks ─────────────────────────────────────────────────────────────

def _task_section(task) -> str:
    if task.cat_id:
        return "Коты"
    name = cat_from_notion(task.category).get("name") or ""
    return "Дела" if name in ("", "Прочее") else name


def _task_item(task, today: date, tz: int, subtasks: List[dict], done: bool) -> dict:
    all_day = bool(getattr(task, "deadline_all_day", False))
    deadline = to_local_date(task.deadline, tz)
    repeat_time = (task.repeat_time or "").split("|")[0].strip()
    own = extract_time(task.deadline, tz, all_day) if deadline == today else None
    if not own and to_local_date(task.reminder, tz) == today:
        own = extract_time(task.reminder, tz)
    # a series stands at its hour, unless this one time was moved to another
    place = series_place(task)
    moved = any(place) and own not in (None, *(x[11:16] for x in place))
    time = own if moved else repeat_time or own
    return {
        "id": task.id, "source": "task", "title": task.title, "time": time or "", "section": _task_section(task), "done": done,
        "subtasks": subtasks,
        # what the task sheet needs to open without another request
        "cat": task.category or "", "prio": prio_from_notion(task.priority), "date": deadline.isoformat() if deadline else "",
        "repeat": repeat_kind(task) if is_recurring(task) else "",
        "remind": bool(task.reminder),
        "dur": task.duration_min or 0,       # minutes; 0: not said
        "ring": to_local_wall(task.reminder, tz)[:16] if task.reminder else "",
        "note": task.note or "", "sitter": bool(getattr(task, "for_sitter", False)),
    }


def _by_weight(items: List[dict]) -> List[dict]:
    """Things without a date: the urgent first."""
    order = {"🔴": 0, "Срочно": 0, "🟡": 1, "Важно": 1}      # a task carries the sign, a work the word
    return sorted(items, key=lambda x: (order.get(x["prio"], 2), x["title"]))


# what is put at the small hours is planned the evening before: it stands under the midnight of that day (`late`), and after
# midnight, when the day turns, at its own hour
_SMALL_HOURS = "04:00"
_TURNS = 4


def _is_small(time: str) -> bool:
    return bool(time) and time < _SMALL_HOURS


def _late_time(task, today: date, tz: int) -> str:
    """The hour of a thing of the coming night, or "". A series stays on its own day."""
    if (task.repeat_time or "").strip() or getattr(task, "deadline_all_day", False) or to_local_date(task.deadline, tz) != today + timedelta(days=1):
        return ""
    time = extract_time(task.deadline, tz) or ""
    return time if _is_small(time) else ""


def _by_hour(x: dict) -> tuple:
    time = x["time"] or "99:99"
    return (f"{int(time[:2]) + 24}{time[2:]}" if x.get("late") else time, x["title"])


async def _task_points(user_id: str):
    """→ the subtasks of a task: the points tied to it, else the checklist that carries its name."""
    checks = await _safe(_lists.get_summary_items(user_id, list_type="📋 Чеклист"), [])
    by_task: Dict[str, list] = {}
    by_group: Dict[str, list] = {}
    for c in checks:
        row = {"id": c.id, "title": c.name, "done": c.status == "done"}
        if c.task_id:
            by_task.setdefault(str(c.task_id), []).append(row)
        elif c.group_name:
            by_group.setdefault(_norm(c.group_name), []).append(row)
    return lambda task: by_task.get(str(task.id)) or by_group.get(_norm(task.title)) or []


def _still_evening(tz: int, now: Optional[datetime] = None) -> bool:
    """After midnight and before four: the plan on screen is the one of the evening before."""
    return ((now or datetime.now(timezone.utc)) + timedelta(hours=tz)).strftime("%H:%M") < _SMALL_HOURS


async def _nexus_plan(user_id: str, today: date, tz: int, real: Optional[date] = None, evening: bool = False) -> Dict[str, Any]:
    """The plan of `today`. `real`: the day it is now, when `today` is another one, leafed to. What of a series was missed is not
    known for a day gone, and it does not stand before its own day.
    `evening`: it is past midnight and this day still goes on, what is closed now is closed on it.
    From four on the small hours of this date are over with the evening before: they do not draw the day from midnight."""
    fresh = real is None and not evening and _still_evening(tz)      # the new date before four: its day has not begun
    turned = real is None and not evening and not fresh
    tasks, points = await asyncio.gather(_safe(_tasks.list_all(user_id), []), _task_points(user_id))
    plan: List[dict] = []
    overdue: List[dict] = []
    undated: List[dict] = []
    for t in tasks:
        if t.archived or t.status == "Archived":
            continue
        subtasks = points(t)
        # a task closed by the bot may carry no completion time: the last change stands for it
        closed = t.completed_at or (t.last_edited if t.status in ("Done", "Complete") else "")
        if t.status in ("Done", "Complete"):
            if to_local_date(closed, tz if fresh else tz - _TURNS) == today:      # closed at one at night: of the evening before
                item = _task_item(t, today, tz, subtasks, True)
                if late := _late_time(t, today, tz):
                    item.update(time=late, late=True, date=(today + timedelta(days=1)).isoformat())
                elif turned and not item["repeat"] and _is_small(item["time"]):
                    item["time"] = ""
                plan.append(item)
            continue
        done_today = to_local_date(closed, tz) in (today, *([today + timedelta(days=1)] if evening else []))
        repeating = bool((t.repeat_time or "").strip())
        if repeating and done_today:
            plan.append(_task_item(t, today, tz, subtasks, True))
            continue
        if repeating and real and (today < real or not _stands_on(t, today, tz)):
            continue
        deadline = to_local_date(t.deadline, tz)
        small = turned and not repeating and _is_small(_task_item(t, today, tz, [], False)["time"])
        if deadline and (deadline < today or small and deadline == today) and not (repeating and real):
            overdue.append({"id": t.id, "title": t.title, "section": _task_section(t), "days": max(1, (today - deadline).days),
                            "item": _task_item(t, today, tz, subtasks, False)})
            continue
        if late := _late_time(t, today, tz):
            plan.append({**_task_item(t, today + timedelta(days=1), tz, subtasks, False), "time": late, "late": True})
        elif occurs_on(t, today, tz):
            plan.append({**_task_item(t, today, tz, subtasks, False), **({"time": ""} if small else {})})
        elif not (deadline or t.reminder or repeating):
            undated.append(_task_item(t, today, tz, subtasks, False))
    plan.sort(key=_by_hour)
    overdue.sort(key=lambda x: -x["days"])
    loose = _by_weight(undated) if user_id else []
    return {"plan": plan, "overdue": overdue, "undated": loose[:3], "loose": loose}


async def _guesses(user_id: str) -> List[dict]:
    out: List[dict] = []
    for kind in _GUESSES:
        res = await _safe(asyncio.to_thread(memory_inbox.cards, user_id, kind=kind, limit=20), {"cards": []})
        for card in res["cards"]:
            fact = (card.get("fact") or {}).get("text")
            if not fact:
                continue
            path = f"/api/memory/inbox/{card['id']}"
            out.append({
                "key": f"memory:{card['id']}", "question": f"Запомнить: «{fact}»?", "section": "Память", "open": {"section": "mem"},
                "yes": {"label": "Да", "path": path, "body": {"action": "accept"}},
                "no": {"label": "Нет", "path": path, "body": {"action": "reject"}},
            })
    return out


def _overdue_cards(overdue: List[dict], tomorrow: date) -> List[dict]:
    return [{
        "key": f"task:{o['id']}", "question": o["title"], "section": f"{o['section']}, просрочено на {o['days']} дн.",
        "open": {"task": o["item"]},
        "yes": {"label": "Сделано", "path": f"/api/tasks/{o['id']}/done", "body": {}},
        "no": {"label": "На завтра", "path": f"/api/tasks/{o['id']}/postpone", "body": {"date": tomorrow.isoformat()}},
    } for o in overdue]


# ── Arcana ───────────────────────────────────────────────────────────────────

_NIGHT_ENDS = 6      # her day is a night: it runs past midnight, till six in the morning


def _tonight(tz: int, now: Optional[datetime] = None) -> date:
    """The night that is on (or is coming): at two in the morning it is still the one of yesterday."""
    return ((now or datetime.now(timezone.utc)) + timedelta(hours=tz - _NIGHT_ENDS)).date()


def _night_of(moment: Optional[datetime], tz: int) -> Optional[date]:
    """The night a moment belongs to. Midnight sharp means «no time»: such a thing belongs to its calendar day."""
    if not moment:
        return None
    local = moment.astimezone(timezone(timedelta(hours=tz)))
    timeless = (local.hour, local.minute) == (0, 0)
    return local.date() if timeless else (local - timedelta(hours=_NIGHT_ENDS)).date()


def _work_item(w, tz: int, time: str = "", closed: bool = False, fixed: bool = False) -> dict:
    deadline = to_local_date(w.deadline_dt.isoformat(), tz) if w.deadline_dt else None
    return {"id": w.id, "source": "work", "title": w.title, "time": time, "section": w.category or "Работа",
            "done": closed, "subtasks": [], "prio": w.priority, "cat": w.category or "", "date": deadline.isoformat() if deadline else "",
            "repeat": w.repeat if w.repeat != "Нет" else "", "remind": bool(w.reminder_dt), "dur": w.duration_min or 0,
            "fixed": fixed}      # it only rings tonight, its day is another one: a drag would move that day


async def _add_work_points(user_id: str, rows: List[dict]) -> None:
    items = await _safe(_inventory.get_items_for_works([p["id"] for p in rows], user_id), []) if rows else []
    for it in items:
        for p in rows:
            if p["id"] == it.works_id:
                p["subtasks"].append({"id": it.id, "title": it.name, "done": it.status == "done"})


async def _arcana_plan(user_id: str, today: date, tz: int, night: Optional[date] = None, works: Optional[list] = None) -> Dict[str, Any]:
    night = night or today
    works = await _safe(_works.list_all(user_id), []) if works is None else works
    plan: List[dict] = []
    overdue: List[dict] = []
    undated: List[dict] = []

    def here(moment: Optional[datetime]) -> bool:
        """Tonight; after midnight also what is written for the new date without an hour."""
        if not moment:
            return False
        local = moment.astimezone(timezone(timedelta(hours=tz)))
        return _night_of(moment, tz) == night or ((local.hour, local.minute) == (0, 0) and local.date() == today)

    for w in works:
        due, rings = here(w.deadline_dt), here(w.reminder_dt)
        closed = w.status in _CLOSED_WORK
        if closed:
            if not (w.status == "done" and _night_of(w.updated_at, tz) == night and (due or rings)):
                continue
        elif w.deadline_dt and _night_of(w.deadline_dt, tz) < night:
            overdue.append(w)
            continue
        elif not (due or rings):
            if not (w.deadline_dt or w.reminder_dt):
                undated.append(_work_item(w, tz))
            continue
        time = extract_time(w.reminder_dt.isoformat(), tz) if rings else None
        if not time and due:
            time = extract_time(w.deadline_dt.isoformat(), tz)
            if time == "00:00":
                time = ""
        plan.append(_work_item(w, tz, time or "", closed, bool(w.deadline_dt) and not due))
    await _add_work_points(user_id, plan + undated)
    small_hours = f"{_NIGHT_ENDS:02d}:00"
    plan.sort(key=lambda x: (not x["time"], bool(x["time"]) and x["time"] < small_hours, x["time"], x["title"]))
    loose = _by_weight(undated) if user_id else []
    return {"plan": plan, "overdue": overdue, "undated": loose[:3], "loose": loose}


async def _unverified_spreads(user_id: str, today: date, tz: int) -> List[dict]:
    """Spreads of earlier days without a verdict, the newest first."""
    triplets, clients = await asyncio.gather(_safe(_sessions.list_all(user_id=user_id), []), _safe(load_clients_map(user_id), {}))
    rows = []
    for t in triplets:
        stub = triplet_to_stub(t)
        if select_of(stub, "Сбылось") not in SESSION_UNVERIFIED:
            continue
        day = to_local_date(t.date or "", tz)
        if not day or day >= today:
            continue
        rows.append((day, t, stub))
    rows.sort(key=lambda r: r[0], reverse=True)
    out = []
    for day, t, stub in rows:
        name, _ = client_name_from(stub, clients)
        title = title_plain(stub, "Тема") or "Расклад"
        out.append({
            "key": f"session:{t.id}", "question": f"«{title}» сбылся?",
            "section": ", ".join(x for x in ("Расклады", name, f"{day.day} {_MONTHS[day.month - 1]}") if x),
            "open": {"session": {"id": t.id}},
            "yes": {"label": "Сбылся", "path": f"/api/arcana/sessions/{t.id}/verify", "body": {"status": "✅ Да"}},
            # «not yet» is not a verdict: nothing is written, the screen asks again another day
            "no": {"label": "Ещё нет"},
        })
    return out


def _work_cards(overdue: list, today: date, tz: int) -> List[dict]:
    out = []
    for w in sorted(overdue, key=lambda x: x.deadline_dt):
        days = max(1, (today - _night_of(w.deadline_dt, tz)).days)
        out.append({
            "key": f"work:{w.id}", "question": w.title, "section": f"Работы, просрочено на {days} дн.", "open": {"section": "anote"},
            "yes": {"label": "Сделано", "path": f"/api/arcana/works/{w.id}/done", "body": {}},
            "no": {"label": "На завтра", "path": f"/api/arcana/works/{w.id}/postpone",
                   "body": {"date": (today + timedelta(days=1)).isoformat()}},
        })
    return out


# ── routes ───────────────────────────────────────────────────────────────────

@router.get("/day")
async def get_day(mode: str = Query("nexus", pattern="^(nexus|arcana)$"), tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    today, tz = await today_user_tz(tg_id)
    user_id = await _owner(tg_id)
    out: Dict[str, Any] = {"date": today.isoformat(), "tz_offset": tz}
    if mode == "arcana":
        night = _tonight(tz)
        day, spreads = await asyncio.gather(_arcana_plan(user_id, today, tz, night), _unverified_spreads(user_id, today, tz))
        out.update(label=_moon_line(today, tz), night=night.isoformat(), plan=day["plan"], undated=day["undated"], loose=day["loose"],
                   waiting=_work_cards(day["overdue"], today, tz) + spreads,
                   moon={**moon_phase(tz=tz), "next": next_phases(tz=tz)})
        return out
    from core.day_streak import get_streak

    day, guesses = await asyncio.gather(_nexus_plan(user_id, today, tz), _guesses(user_id))
    streak = get_streak(tg_id, today.isoformat())
    out.update(
        label=_day_label(today), plan=day["plan"], undated=day["undated"], loose=day["loose"], waiting=_overdue_cards(day["overdue"], today + timedelta(days=1)) + guesses,
        streak={"current": streak.get("streak", 0), "today": streak.get("last_activity_date") == today.isoformat()},
    )
    return out


@router.get("/day/plan")
async def get_day_plan(day: date = Query(...), mode: str = Query("nexus", pattern="^(nexus|arcana)$"),
                       tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """The plan alone of another day (or night), leafed to from the one on screen: what was closed on it and what stands on it."""
    today, tz = await today_user_tz(tg_id)
    here = _tonight(tz) if mode == "arcana" else today
    if abs((day - here).days) > 365:
        raise HTTPException(status_code=422, detail="too far")
    user_id = await _owner(tg_id)
    evening = _still_evening(tz)
    goes_on = evening and day == today - timedelta(days=1)
    got = await (_arcana_plan(user_id, today if day == here else day, tz, day) if mode == "arcana"
                 else _nexus_plan(user_id, day, tz, None if day == today or goes_on else today, goes_on))
    plan = got["plan"]
    if mode == "nexus" and (day != today or evening):      # its own small hours stand on the evening before
        plan = [x for x in plan if x.get("late") or x["repeat"] or not x["time"] or x["time"] >= _SMALL_HOURS]
    return {"date": day.isoformat(), "label": f"{_SHORT[day.weekday()]}, {_day_month(day)}", "plan": plan}


_WEEK = 7
_SHORT = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def _day_month(d: date) -> str:
    return f"{d.day} {_MONTHS[d.month - 1]}"


def _is_daily(task) -> bool:
    """Rings every day: said once for the week instead of standing in each of its days."""
    clock = (task.repeat_time or "").strip()
    gap = re.search(r"every_(\d+)d", clock)
    return bool(clock) and task.repeat not in ("Еженедельно", "Ежемесячно") and (not gap or gap.group(1) == "1")


def _stands_on(task, day: date, tz: int) -> bool:
    """The day of the week a thing stands on, once: its own day, else the day it rings. A series: each of its days ahead."""
    own = to_local_date(task.deadline, tz) or to_local_date(task.reminder, tz)
    if not (task.repeat_time or "").strip():
        return own == day
    return bool(own) and day >= own and occurs_on(task, day, tz)


async def _nexus_week(user_id: str, today: date, tz: int, days: List[date]) -> Dict[str, Any]:
    first, tasks, points = await asyncio.gather(_nexus_plan(user_id, today, tz), _safe(_tasks.list_all(user_id), []), _task_points(user_id))
    live = [t for t in tasks if not t.archived and t.status not in ("Archived", "Done", "Complete")]
    out = {}
    for d in days:
        if d == today:
            out[d] = [x for x in first["plan"] if not x.get("late") and (not x["repeat"] or not any(_is_daily(t) for t in tasks if t.id == x["id"]))]
            continue
        # `ahead`: a later cycle of a series, only the nearest one can be moved
        rows = [{**_task_item(t, d, tz, points(t), False), "ahead": d not in (to_local_date(t.deadline, tz), to_local_date(t.reminder, tz))}
                for t in live if not _is_daily(t) and _stands_on(t, d, tz)]
        out[d] = sorted(rows, key=lambda x: (x["time"] or "99:99", x["title"]))
    daily = sorted(t.title for t in live if _is_daily(t))
    past = [x["item"] for x in sorted(first["overdue"], key=lambda x: x["days"])]
    own = [(to_local_date(t.deadline, tz) or to_local_date(t.reminder, tz), t) for t in live if not _is_daily(t)]
    later = [{**_task_item(t, d, tz, points(t), False), "stands": _day_month(d)}
             for d, t in sorted(((d, t) for d, t in own if d and d > days[-1]), key=lambda x: (x[0], x[1].title))]
    return {"plans": out, "loose": first["loose"], "daily": daily, "past": past, "later": later}


async def _arcana_week(user_id: str, today: date, tz: int, days: List[date]) -> Dict[str, Any]:
    works = await _safe(_works.list_all(user_id), [])
    tonight = _tonight(tz)
    got = await asyncio.gather(*(_arcana_plan(user_id, today if d == tonight else d, tz, d, works) for d in days))
    past = [_work_item(w, tz) for w in sorted(got[0]["overdue"], key=lambda w: w.deadline_dt, reverse=True)]
    own = [(_night_of(w.deadline_dt or w.reminder_dt, tz), w) for w in works if w.status not in _CLOSED_WORK and (w.deadline_dt or w.reminder_dt)]
    later = [{**_work_item(w, tz), "stands": _day_month(d)}
             for d, w in sorted(((d, w) for d, w in own if d > days[-1]), key=lambda x: (x[0], x[1].title))]
    await _add_work_points(user_id, past + later)
    return {"plans": {d: [x for x in g["plan"] if not x["fixed"]] for d, g in zip(days, got)}, "loose": got[0]["loose"], "daily": [],
            "past": past, "later": later}


@router.get("/week")
async def get_week(mode: str = Query("nexus", pattern="^(nexus|arcana)$"), start: Optional[date] = Query(None),
                   tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """Every open thing by its day: seven days from today (or from a later day), what was left from the days before (only when the
    days begin today), what comes after them and what has no day."""
    today, tz = await today_user_tz(tg_id)
    user_id = await _owner(tg_id)
    here = _tonight(tz) if mode == "arcana" else today
    first = max(here, min(start or here, here + timedelta(days=365)))
    days = [first + timedelta(days=i) for i in range(_WEEK)]
    week = await (_arcana_week if mode == "arcana" else _nexus_week)(user_id, today, tz, days)
    return {"today": here.isoformat(), "start": first.isoformat(), "loose": week["loose"], "daily": week["daily"],
            "past": week["past"] if first == here else [], "later": week["later"],
            "days": [{"date": d.isoformat(), "name": _SHORT[d.weekday()], "day": _day_month(d), "items": week["plans"][d]}
                     for d in days]}


@router.get("/day/task/{task_id}")
async def get_day_task(task_id: str, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """One thing as the plan gives it: a notification opens its card, and it may stand in no plan of today."""
    today, tz = await today_user_tz(tg_id)
    user_id = await _owner(tg_id)
    task = await _tasks.retrieve_page(task_id, user_id) if user_id and task_id.isdigit() else None
    if task is None or task.user_id != user_id:
        raise HTTPException(status_code=404, detail="not found")
    checks = await _safe(_lists.get_summary_items(user_id, list_type="📋 Чеклист"), [])
    subtasks = [{"id": c.id, "title": c.name, "done": c.status == "done"} for c in checks
                if (str(c.task_id) == str(task.id) if c.task_id else _norm(c.group_name or "") == _norm(task.title))]
    return _task_item(task, today, tz, subtasks, task.status in ("Done", "Complete"))


async def _facts(user_id: str) -> list:
    """Current facts of Память, without budget lines (those live in Деньги)."""
    if not user_id:
        return []
    rows = await _safe(_memory.find_current(user_id, page_size=5000), [])
    return [m for m in rows if not (m.key or "").lower().startswith(_MONEY_KEYS)]


@router.get("/sections")
async def get_sections(mode: str = Query("nexus", pattern="^(nexus|arcana)$"), tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """One live number per section, only where there is a real one. A source that fails is left out, not shown as zero."""
    today, tz = await today_user_tz(tg_id)
    user_id = await _owner(tg_id)
    counts: Dict[str, int] = {}

    async def put(key: str, coro, value) -> None:
        try:
            counts[key] = value(await coro)
        except Exception as e:  # noqa: BLE001
            logger.warning("section count %s failed: %s", key, type(e).__name__)

    # Zarya: what is ahead on this side. A consultation that waits for an answer is counted on both, so that it is seen by day too
    ahead = list_bookings(user_id, statuses=BLOCKING_BOOKING_STATUSES, upcoming_only=True)

    def meetings(rows):
        return sum(1 for b in rows if (b.context == "arcana") == (mode == "arcana") or b.status == "pending")

    if mode == "arcana":
        def future(rows):
            return sum(1 for r in rows if (to_local_date(select_date(ritual_to_stub(r)), tz) or date.min) >= today)

        def select_date(stub):
            return ((stub.get("properties", {}).get("Дата", {}).get("date") or {}).get("start")) or ""

        await asyncio.gather(
            put("za", ahead, meetings),
            put("cli", _clients.list_all(user_id), lambda rows: sum(1 for c in rows if c.status_code == "active" and c.type_code != "self")),
            put("spr", _unverified_spreads(user_id, today, tz), len),
            put("rit", _rituals.list_all(user_id=user_id), future),
            put("gri", arcana_gate.gateway().grimoire_find(user_id), len),
            put("anote", _works.list_all(user_id), lambda rows: sum(1 for w in rows if w.status not in _CLOSED_WORK)),
            put("ainv", _inventory.get_list(user_id=user_id, page_size=1000), lambda rows: sum(1 for i in rows if i.status not in ("done", "archived"))),
        )
        return {"counts": counts}

    await asyncio.gather(
        put("mem", _facts(user_id), len),
        put("ppl", asyncio.to_thread(pg_people_repo.list_people, user_id),
            lambda rows: sum(1 for p in rows if p.get("status") != "rejected" and not p.get("is_self"))),
        put("shop", _lists.get_summary_items(user_id, list_type="🛒 Покупки"),
            lambda rows: sum(1 for i in rows if i.status not in ("done", "archived"))),
        put("inv", _lists.get_summary_items(user_id, list_type="📦 Инвентарь"),
            lambda rows: sum(1 for i in rows if i.status not in ("done", "archived"))),
        put("notes", _notes.list_recent(user_id=user_id, limit=1000), len),
        put("tasks", _tasks.list_all(user_id), lambda rows: sum(1 for t in rows if not t.archived and t.status not in ("Done", "Complete", "Archived"))),
        put("cats", _nexus_plan(user_id, today, tz), lambda d: sum(1 for p in d["plan"] if p["section"] == "Коты" and not p["done"])),
        put("za", ahead, meetings),
    )
    return {"counts": counts}


@router.get("/search-index")
async def get_search_index(mode: str = Query("nexus", pattern="^(nexus|arcana)$"), tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """Everything the line can find, loaded once and filtered on the device: instant, no model."""
    user_id = await _owner(tg_id)
    out: List[dict] = []

    def add(section: str, title: str, sub: str = "", words: str = "") -> None:
        if title:
            out.append({"section": section, "title": title, "sub": sub, "words": words})

    if mode == "arcana":
        clients, works, grimoire, inventory, triplets, rituals = await asyncio.gather(
            _safe(load_clients_map(user_id), {}), _safe(_works.list_all(user_id), []), _safe(arcana_gate.gateway().grimoire_find(user_id), []),
            _safe(_inventory.get_list(user_id=user_id, page_size=1000), []), _safe(_sessions.list_all(user_id=user_id), []),
            _safe(_rituals.list_all(user_id=user_id), []),
        )
        for c in clients.values():
            add("cli", c["name"], c["request"], c["contact"])
        for w in works:
            if w.status not in _CLOSED_WORK:
                add("anote", w.title, w.category)
        for g in grimoire:
            add("gri", g.title)
        for i in inventory:
            add("ainv", i.name, i.category, i.note)
        for t in triplets:
            stub = triplet_to_stub(t)
            name, _ = client_name_from(stub, clients)
            add("spr", title_plain(stub, "Тема"), name)
        for r in rituals:
            add("rit", title_plain(ritual_to_stub(r), "Название"))
        return {"items": out}

    facts, people, items, notes, tasks, cats, owned = await asyncio.gather(
        _facts(user_id),
        _safe(asyncio.to_thread(pg_people_repo.list_people, user_id), []),
        _safe(_lists.get_summary_items(user_id), []),
        _safe(_notes.list_recent(user_id=user_id, limit=500), []),
        _safe(_tasks.active(user_id), []),
        _safe(asyncio.to_thread(cats_gate.gateway().list_cats, user_id), []),
        _safe(asyncio.to_thread(atelier.gateway().owned, user_id), {"items": []}),
    )
    for m in facts:
        add("mem", m.fact, "", m.related_to)
    for p in people:
        if p.get("status") != "rejected":
            add("ppl", p["name"], "", " ".join(p.get("aliases") or []))
    for i in items:
        kind = (i.list_type or "").lower()
        section = "inv" if "инвентар" in kind else "shop" if "покуп" in kind else ""
        if section and i.status not in ("done", "archived"):
            add(section, i.name, getattr(i, "location", "") or "", i.note)
    for i in _owned_rows(owned):
        add("inv", i["name"], i["shelf"], i["about"])
    for n in notes:
        add("notes", n.title, "", " ".join(n.tags))
    for t in tasks:
        add("tasks", t.title, cat_from_notion(t.category).get("name") or "")
    for c in cats:
        add("cats", c["name"], "", " ".join(c.get("aliases") or []))
    return {"items": out}


@router.get("/notes")
async def get_notes(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    rows = await _notes.list_recent(user_id=user_id, limit=200)
    return {"notes": [{"id": n.id, "title": n.title, "tags": n.tags, "date": n.date} for n in rows],
            "tags": [code for _, code in await _notes.tags_by_use(user_id)] if user_id else []}


class NoteTags(BaseModel):
    tags: List[str] = Field(min_length=1, max_length=8)


@router.post("/notes/{note_id}/tags")
async def set_note_tags(note_id: str, body: NoteTags, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """The tags of her note, all of them at once. A new word becomes a new tag; one she has is found without its emoji too."""
    user_id = await _owner(tg_id)
    if not user_id or await _notes.get_own(note_id, user_id) is None:
        raise HTTPException(status_code=404, detail="not found")
    known = {plain(code).casefold(): code for _, code in await _notes.tags_by_use(user_id)}
    said = [" ".join(t.split()) for t in body.tags]
    if any(not plain(t) or len(t) > 40 for t in said):
        raise HTTPException(status_code=422, detail="bad tag")
    tags: List[str] = []
    for t in said:                                   # «Полки» and «полки» are one new tag
        code = known.setdefault(plain(t).casefold(), t)
        if code not in tags:
            tags.append(code)
    await _notes.update_tags(note_id, tags, user_id)
    return {"ok": True, "tags": tags}


@router.get("/shell/atelier")
async def shell_atelier(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """The Atelier section of the Mini App: the look of the day and what asks for attention. A silent Atelier: the last ones
    with `available: False` and the time they were read."""
    user_id = await _owner(tg_id)
    _, tz_offset = await today_user_tz(tg_id)
    day = care_day.care_date(care_day.local_now(tz_offset))           # the Atelier's day: it is not over at midnight
    return await asyncio.to_thread(atelier.gateway().board, user_id, day)


# the shelves of the Inventory that the Atelier fills: type → (shelf, the page of the Atelier with such things)
_CARE = ("care", "hygiene", "perfume")
_ATELIER_PAGE = {"care": "care", "hygiene": "care", "jewelry": "jewelry", "perfume": "jewelry"}
_STOCK = {"running_low": "заканчивается", "out": "закончилось"}


def _owned_rows(res: Dict[str, Any]) -> List[Dict[str, Any]]:
    url = (res.get("url") or "").rstrip("/")
    return [{
        "id": f"atelier-{i['id']}", "name": i["name"], "shelf": "Уход" if i["type"] in _CARE else "Гардероб",
        "about": " · ".join(filter(None, [ITEM_TYPES.get(i["type"], ""), i.get("brand"), _STOCK.get(i.get("availability") or "")])),
        "link": url + "/#/items" + (f"/{_ATELIER_PAGE[i['type']]}" if i["type"] in _ATELIER_PAGE else "") if url else "",
    } for i in res["items"]]


@router.get("/shell/atelier/things")
async def shell_atelier_things(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """What she has in the Atelier, shown in the Inventory (#767). Read there each time, never copied into the lists."""
    res = await asyncio.to_thread(atelier.gateway().owned, await _owner(tg_id))
    return {"available": res["available"], "generated_at": res["generated_at"], "items": _owned_rows(res)}


@router.get("/shell/atelier/to-buy")
async def shell_atelier_to_buy(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """What the Atelier wants bought, shown among the purchases: what ran out or runs out, the urgent wishes. Not copied there."""
    res = await asyncio.to_thread(atelier.gateway().to_buy, await _owner(tg_id))
    rows = [{**row, "wish": i["state"] == "wishlist", "about": " · ".join(filter(None, [
        row["about"], "срочно" if i["state"] == "wishlist" else ""]))} for row, i in zip(_owned_rows(res), res["items"])]
    return {"available": res["available"], "generated_at": res["generated_at"], "items": rows}


class AtelierBought(BaseModel):
    item_id: int = Field(ge=1)
    wish: bool


class ModuleUndo(BaseModel):
    undo_id: int = Field(ge=1)


async def _ask_module(call, silent, say: str, rejected=()):
    """One call to another app. Silent: 503 with its words; refused: 409 with the code."""
    try:
        return await asyncio.to_thread(call)
    except silent:
        raise HTTPException(status_code=503, detail=say)
    except rejected as e:
        raise HTTPException(status_code=409, detail=e.code)


@router.post("/shell/atelier/bought")
async def shell_atelier_bought(body: AtelierBought, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """Ticked off among the purchases: it is bought in the Atelier. No money is written."""
    today, _ = await today_user_tz(tg_id)
    user_id = await _owner(tg_id)
    undo_id = await _ask_module(lambda: atelier.gateway().bought(user_id, body.item_id, wish=body.wish, today=today),
                                atelier.AtelierUnavailable, atelier.CANNOT_LOOK, atelier.AtelierRejected)
    return {"ok": True, "undo_id": undo_id}


@router.post("/shell/atelier/bought/undo")
async def shell_atelier_bought_undo(body: ModuleUndo, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    user_id = await _owner(tg_id)
    res = await _ask_module(lambda: atelier.gateway().undo_write(user_id, body.undo_id),
                            atelier.AtelierUnavailable, atelier.CANNOT_LOOK)
    return {"outcome": res["outcome"]}


# ── the cats' supplies among the purchases (#677) ──
_SUPPLY_KINDS = {"food": "корм", "litter": "наполнитель", "medicine": "лекарства", "other": ""}


def _supply_end(s: Dict[str, Any]) -> str:
    if s.get("ran_out") or not s.get("runs_out_on"):
        return "закончилось"
    end = date.fromisoformat(s["runs_out_on"])          # a date, not days left: a kept answer stays true
    return f"хватит до {end:%d.%m}"


@router.get("/shell/cats/to-buy")
async def shell_cats_to_buy(tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """What is time to buy for the cats, read in the cat app. Without the module settings there is no shelf."""
    cats = cats_gate.supplies()
    if cats is None:
        return {"available": True, "generated_at": None, "items": []}
    user_id = await _owner(tg_id)
    res = await asyncio.to_thread(module_shelf.shelf, "cats_to_buy.json", user_id, "",
                                  lambda: cats.supplies_to_buy(user_id), cats_gate.CatsUnavailable,
                                  keep=cats.owns_supplies(user_id))   # another visit does not wipe the owner's answer
    return {"available": res["available"], "generated_at": res["generated_at"], "items": [{
        "id": f"cats-{s['id']}", "name": s["name"], "shelf": "🐾 Коты", "link": "",
        "about": " · ".join(filter(None, [_SUPPLY_KINDS.get(s["kind"], ""), _supply_end(s)])),
    } for s in res["items"]]}


class SupplyBought(BaseModel):
    item_id: int = Field(ge=1)


def _cats_or_503():
    cats = cats_gate.supplies()
    if cats is None:
        raise HTTPException(status_code=503, detail=cats_gate.CatsUnavailable.say)
    return cats


@router.post("/shell/cats/bought")
async def shell_cats_bought(body: SupplyBought, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """Ticked off among the purchases: the count starts again in the cat app. No money is written."""
    cats, user_id = _cats_or_503(), await _owner(tg_id)
    undo_id = await _ask_module(lambda: cats.supply_bought(user_id, body.item_id),
                                cats_gate.CatsUnavailable, cats_gate.CatsUnavailable.say)
    return {"ok": True, "undo_id": undo_id}


@router.post("/shell/cats/bought/undo")
async def shell_cats_bought_undo(body: ModuleUndo, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    cats, user_id = _cats_or_503(), await _owner(tg_id)
    outcome = await _ask_module(lambda: cats.undo_write(user_id, body.undo_id),
                                cats_gate.CatsUnavailable, cats_gate.CatsUnavailable.say)
    return {"outcome": outcome}


class AtelierTap(BaseModel):
    action: Literal["other", "occasion", "swap", "wear", "bought", "back"]
    item_id: Optional[int] = Field(default=None, ge=1)
    scenario: Optional[str] = Field(default=None, max_length=60)
    key: Optional[str] = Field(default=None, max_length=20)
    look_id: Optional[int] = Field(default=None, ge=1)
    shown: Optional[List[int]] = Field(default=None, max_length=60)


@router.post("/shell/atelier/act")
async def shell_atelier_act(body: AtelierTap, tg_id: int = Depends(current_user_id)) -> Dict[str, Any]:
    """One tap → the section as it is now. 409: the look was changed on the other screen; 503: the Atelier is silent."""
    user_id = await _owner(tg_id)
    try:
        board = await asyncio.to_thread(atelier.gateway().board_act, user_id, body.model_dump(exclude_none=True))
    except atelier.AtelierUnavailable:
        raise HTTPException(status_code=503, detail=atelier.CANNOT_LOOK)
    except atelier.AtelierRejected as e:
        raise HTTPException(status_code=409 if e.code == "changed" else 422, detail=e.code)
    return board
