"""core/repos/pg_tasks_repo.py — PG adapter of the tasks table (Nexus ✅ Задачи)."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy import func, or_, select, text
from sqlalchemy.engine import Engine

from core import categories
from core.tz_display import explicit_offset, reinterpret
from core.owner import require_owner
from core.repos.tasks_tables import (
    tasks, task_status, task_repeat, task_day_of_week,
    task_priority, task_category, task_completions,
)

from core.repos import row_snapshot

logger = logging.getLogger("core.pg_tasks_repo")

_engine: Optional[Engine] = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        from core.db import get_engine as _core_engine
        _engine = _core_engine()
    return _engine


# ── Domain object ──────────────────────────────────────────────────────────────

@dataclass
class Task:
    """Domain representation of one ✅ Задачи row."""
    id: str
    title: str
    status: str = "Not started"
    priority: str = "🟡 Важно"
    category: str = ""
    repeat: str = "Нет"
    day_of_week: str = ""
    repeat_time: str = ""
    deadline: str = ""       # ISO string or ""
    reminder: str = ""       # ISO string or ""
    completed_at: str = ""   # ISO string or ""
    note: str = ""           # свободная заметка (денежные/прочие детали задачи)
    last_edited: str = ""    # ISO string from updated_at
    created_at: str = ""     # ISO string from created_at
    archived: bool = False
    user_id: str = "" # Notion UUID of owning user
    duration_min: Optional[int] = None  # #241: занимает время (booking busy) — None → дефолт 1ч
    shared: bool = False                # #242: видна Заре для упоминания друзьям
    deadline_all_day: bool = False      # дедлайн задан без времени ("до пятницы") — весь день
    cat_id: Optional[int] = None        # задача про конкретного кота (None — не про кота / про всех)
    for_sitter: bool = False            # входит в расписание ситтера (GET /api/care/schedule)
    tz_offset: Optional[int] = None     # пояс (часы от UTC), в котором поставлены время напоминания/дедлайна; None — неизвестен
    series_reminder: str = ""           # повтор перенесён на один раз: место этого цикла в серии, настенное время
    series_deadline: str = ""

    @property
    def series(self) -> "tuple[str, str]":
        """(reminder, deadline) of this cycle by the series; both empty: the task was not moved."""
        return self.series_reminder, self.series_deadline


# ── Lookup caches (loaded once per process) ────────────────────────────────────

_status_id: Dict[str, int] = {}    # code → id
_status_code: Dict[int, str] = {}  # id → code
_repeat_id: Dict[str, int] = {}
_repeat_code: Dict[int, str] = {}
_dow_id: Dict[str, int] = {}
_dow_code: Dict[int, str] = {}
_priority_id: Dict[str, int] = {}
_priority_code: Dict[int, str] = {}
_category_id: Dict[str, int] = {}
_category_code: Dict[int, str] = {}


def _load_lookups_sync() -> None:
    with get_engine().connect() as conn:
        for row in conn.execute(select(task_status.c.id, task_status.c.code)):
            _status_id[row[1]] = row[0]
            _status_code[row[0]] = row[1]
        for row in conn.execute(select(task_repeat.c.id, task_repeat.c.code)):
            _repeat_id[row[1]] = row[0]
            _repeat_code[row[0]] = row[1]
        for row in conn.execute(select(task_day_of_week.c.id, task_day_of_week.c.code)):
            _dow_id[row[1]] = row[0]
            _dow_code[row[0]] = row[1]
        for row in conn.execute(select(task_priority.c.id, task_priority.c.code)):
            _priority_id[row[1]] = row[0]
            _priority_code[row[0]] = row[1]
        for row in conn.execute(select(task_category.c.id, task_category.c.code)):
            _category_id[row[1]] = row[0]
            _category_code[row[0]] = row[1]


def _ensure_lookups() -> None:
    if not _status_id:
        _load_lookups_sync()


def _match_code(cache: Dict[str, int], raw: Optional[str], default: Optional[str] = None) -> Optional[str]:
    """Return the canonical code string matched from raw.

    Категории сравниваются по смыслу (`core.categories`): эмодзи, ё/е и прежнее название не мешают, а незнакомая
    уходит в `default` не молча — со счётчиком в журнале.
    """
    is_category = cache is _category_id
    if default is not None and is_category:
        default = categories.match_code(cache, default)
    if not raw:
        return default
    if raw in cache:
        return raw
    if is_category:
        found = categories.match_code(cache, raw)
        if found:
            return found
    raw_low = raw.lower()
    for code in cache:
        if raw_low in code.lower() or code.lower() in raw_low:
            return code
    if is_category:
        categories.count_unknown(categories.TASKS)
    return default


def _match(cache: Dict[str, int], raw: Optional[str], default: Optional[str] = None) -> Optional[int]:
    """Fuzzy match raw string to a lookup id."""
    code = _match_code(cache, raw, default)
    return cache.get(code) if code else None


# ── Notion-format prop extractors (used by write side: set_props / create) ────

def _extract_title(prop: dict) -> str:
    parts = prop.get("title", [])
    if parts:
        p = parts[0]
        return p.get("plain_text") or p.get("text", {}).get("content", "")
    return ""


def _extract_select(prop: dict) -> str:
    sel = prop.get("select") or {}
    return sel.get("name", "")


def _extract_status(prop: dict) -> str:
    sel = prop.get("status") or {}
    return sel.get("name", "")


def _extract_date(prop: dict) -> str:
    d = prop.get("date") or {}
    return d.get("start", "")


def _extract_text(prop: dict) -> str:
    parts = prop.get("rich_text", [])
    if parts:
        p = parts[0]
        return p.get("plain_text") or p.get("text", {}).get("content", "")
    return ""


def _extract_number(prop: dict) -> Optional[float]:
    return prop.get("number")


def _extract_checkbox(prop: dict) -> bool:
    return bool(prop.get("checkbox"))


def _is_date_only(s: Optional[str]) -> bool:
    """True for a bare 'YYYY-MM-DD' deadline string — no time was given."""
    return bool(s) and "T" not in s


def _parse_iso(s: Optional[str]) -> Optional[datetime]:
    """Parse ISO datetime string (with or without TZ) to datetime."""
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M%z", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    return None


# ── Row → domain object ───────────────────────────────────────────────────────

def _to_task(row) -> Task:
    """Convert a DB row to a Task domain object."""
    status_c = _status_code.get(row.status_id, "Not started")
    repeat_c = _repeat_code.get(row.repeat_id, "Нет") if row.repeat_id else "Нет"
    dow_c = _dow_code.get(row.day_of_week_id) if row.day_of_week_id else ""
    priority_c = _priority_code.get(row.priority_id, "🟡 Важно") if row.priority_id else "🟡 Важно"
    category_c = _category_code.get(row.category_id, "") if row.category_id else ""

    def _fmt(dt: Optional[datetime]) -> str:
        return dt.isoformat() if dt else ""

    updated = getattr(row, "updated_at", None)
    created = getattr(row, "created_at", None)
    return Task(
        id=str(row.id),
        title=row.title or "",
        status=status_c,
        priority=priority_c,
        category=category_c,
        repeat=repeat_c,
        day_of_week=dow_c or "",
        repeat_time=row.repeat_time or "",
        deadline=_fmt(row.deadline),
        reminder=_fmt(row.reminder),
        completed_at=_fmt(row.completed_at),
        note=getattr(row, "note", "") or "",
        last_edited=_fmt(updated),
        created_at=_fmt(created),
        archived=False,
        user_id=getattr(row, "user_id", "") or "",
        duration_min=getattr(row, "duration_min", None),
        shared=bool(getattr(row, "shared", False)),
        deadline_all_day=bool(getattr(row, "deadline_all_day", False)),
        cat_id=getattr(row, "cat_id", None),
        for_sitter=bool(getattr(row, "for_sitter", False)),
        tz_offset=getattr(row, "tz_offset", None),
        series_reminder=getattr(row, "series_reminder", None) or "",
        series_deadline=getattr(row, "series_deadline", None) or "",
    )


# ── Sync helpers (run in asyncio.to_thread) ───────────────────────────────────

def _find_by_title_sync(query: str, user_id: str) -> List[Task]:
    """ILIKE-поиск активных задач по названию (#152: PG-эквивалент старого
    Notion title-contains для «привязать список к задаче»)."""
    _ensure_lookups()
    q = select(tasks).where(
        tasks.c.status_id.notin_(
            select(task_status.c.id).where(
                task_status.c.code.in_(["Done", "Archived"])
            )
        )
    )
    if query:
        q = q.where(tasks.c.title.ilike(f"%{query}%"))
    q = q.where(tasks.c.user_id == require_owner(user_id))
    q = q.order_by(tasks.c.priority_id.asc().nulls_last()).limit(10)

    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_to_task(r) for r in rows]


def _list_active_sync(user_id: str, include_in_progress: bool) -> List[Task]:
    _ensure_lookups()
    q = select(tasks).where(
        tasks.c.status_id.notin_(
            select(task_status.c.id).where(
                task_status.c.code.in_(["Done", "Archived"])
            )
        )
    )
    if not include_in_progress:
        q = q.where(
            tasks.c.status_id != select(task_status.c.id).where(
                task_status.c.code == "In progress"
            ).scalar_subquery()
        )
    q = q.where(tasks.c.user_id == require_owner(user_id))
    q = q.order_by(tasks.c.priority_id.asc().nulls_last())

    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_to_task(r) for r in rows]


def _get_sync(task_id: str, user_id: str) -> Optional[Task]:
    owner = require_owner(user_id)
    _ensure_lookups()
    try:
        pid = int(task_id)
    except (ValueError, TypeError):
        return None
    with get_engine().connect() as conn:
        row = conn.execute(
            select(tasks).where(tasks.c.id == pid, tasks.c.user_id == owner)
        ).fetchone()
    if row is None:
        return None
    return _to_task(row)


def _get_for_job_sync(task_id: str) -> Optional[Task]:
    """A reminder job holds only the number: the owner is what it reads the task to find out. Jobs only."""
    _ensure_lookups()
    try:
        pid = int(task_id)
    except (ValueError, TypeError):
        return None
    with get_engine().connect() as conn:
        row = conn.execute(select(tasks).where(tasks.c.id == pid)).fetchone()
    return _to_task(row) if row else None


def _list_all_sync(user_id: str) -> List[Task]:
    """Return ALL tasks (including Done/Archived) for stats."""
    _ensure_lookups()
    q = select(tasks).order_by(tasks.c.updated_at.desc())
    q = q.where(tasks.c.user_id == require_owner(user_id))
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_to_task(r) for r in rows]


def _create_sync(
    title: str,
    status: str,
    priority: Optional[str],
    category: Optional[str],
    deadline: Optional[str],
    reminder: Optional[str],
    user_id: str,
    note: Optional[str] = None,
    duration_min: Optional[int] = None,
) -> Optional[int]:
    _ensure_lookups()
    status_id = _match(_status_id, status, "Not started")
    if status_id is None:
        status_id = _status_id.get("Not started")
    vals = {
        "title": title,
        "status_id": status_id,
        "priority_id": _match(_priority_id, priority, "🟡 Важно"),
        "category_id": _match(_category_id, category, "💳 Прочее"),
        "deadline": _parse_iso(deadline),
        "deadline_all_day": _is_date_only(deadline),
        "reminder": _parse_iso(reminder),
        "user_id": user_id or "",
        "note": (note or "").strip() or None,
        "duration_min": duration_min,
    }
    origin = explicit_offset(reminder) if explicit_offset(reminder) is not None else explicit_offset(deadline)
    if origin is not None:
        vals["tz_offset"] = origin
    with get_engine().begin() as conn:
        result = conn.execute(tasks.insert().values(**vals).returning(tasks.c.id))
        return result.fetchone()[0]


def _set_status_sync(task_id: str, status: str, user_id: str) -> bool:
    _ensure_lookups()
    sid = _match(_status_id, status)
    if sid is None:
        return False
    try:
        with get_engine().begin() as conn:
            conn.execute(
                tasks.update()
                .where(tasks.c.id == int(task_id), tasks.c.user_id == require_owner(user_id))
                .values(status_id=sid, updated_at=text("now()"))
            )
        return True
    except Exception as e:
        logger.error("_set_status_sync: %s", e)
        return False


def _record_completion_sync(task_id: str, done_by: str, source: str) -> bool:
    """Одна строка журнала выполнений. Никогда не бросает: сбой журнала не должен ломать закрытие задачи."""
    try:
        with get_engine().begin() as conn:
            conn.execute(task_completions.insert().values(
                task_id=int(task_id), done_by=(done_by or None), source=source or "app"))
        return True
    except Exception as e:
        logger.warning("_record_completion_sync failed for task %s: %s", str(task_id)[:8], e)
        return False


def _set_cat_sync(task_id: str, cat_id: Optional[int], user_id: str) -> bool:
    owner = require_owner(user_id)
    try:
        with get_engine().begin() as conn:
            r = conn.execute(tasks.update().where(tasks.c.id == int(task_id), tasks.c.user_id == owner)
                             .values(cat_id=cat_id, updated_at=text("now()")))
        return bool(r.rowcount)
    except Exception as e:
        logger.error("_set_cat_sync: %s", e)
        return False


def _props_values(props: dict) -> dict:
    """Notion-format props dict → column values."""
    _ensure_lookups()
    vals: dict = {"updated_at": text("now()")}

    for field, prop in props.items():
        if field == "Задача":
            vals["title"] = _extract_title(prop)
        elif field == "Статус":
            raw = _extract_status(prop)
            sid = _match(_status_id, raw)
            if sid:
                vals["status_id"] = sid
        elif field == "Приоритет":
            raw = _extract_select(prop)
            pid = _match(_priority_id, raw)
            if pid:
                vals["priority_id"] = pid
        elif field == "Категория":
            raw = _extract_select(prop)
            cid = _match(_category_id, raw)
            if cid:
                vals["category_id"] = cid
        elif field == "Повтор":
            raw = _extract_select(prop)
            rid = _match(_repeat_id, raw)
            if rid is not None:
                vals["repeat_id"] = rid
        elif field == "День недели":
            raw = _extract_select(prop)
            did = _match(_dow_id, raw) if raw else None
            vals["day_of_week_id"] = did
        elif field == "Время повтора":
            vals["repeat_time"] = _extract_text(prop) or None
        elif field == "Дедлайн":
            raw = _extract_date(prop)
            vals["deadline"] = _parse_iso(raw)
            vals["deadline_all_day"] = _is_date_only(raw)
            if explicit_offset(raw) is not None:
                vals["tz_offset"] = explicit_offset(raw)
        elif field == "Напоминание":
            raw = _extract_date(prop)
            vals["reminder"] = _parse_iso(raw)
            if explicit_offset(raw) is not None:
                vals["tz_offset"] = explicit_offset(raw)
        elif field == "Место в серии":             # (reminder, deadline); None: the move of one time is over
            vals["series_reminder"], vals["series_deadline"] = (x or None for x in prop or ("", ""))
        elif field == "Время завершения":
            vals["completed_at"] = _parse_iso(_extract_date(prop))
        elif field == "Заметка":
            vals["note"] = _extract_text(prop) or None
        elif field == "Длительность":
            n = _extract_number(prop)
            vals["duration_min"] = int(n) if n is not None else None
        elif field == "Расшарено":
            vals["shared"] = _extract_checkbox(prop)

    return vals


def _set_props_sync(task_id: str, props: dict, user_id: Optional[str] = None) -> None:
    vals = _props_values(props)
    if len(vals) <= 1:
        return
    query = tasks.update().where(tasks.c.id == int(task_id))
    if user_id is not None:
        query = query.where(tasks.c.user_id == require_owner(user_id))
    with get_engine().begin() as conn:
        conn.execute(query.values(**vals))


# ── Claims of the actions (core/deeds): one conditional update, the owner in WHERE ─────────────

def _claim_sync(task_id: str, user_id: str, values: dict, *conditions) -> bool:
    with get_engine().begin() as conn:
        r = conn.execute(tasks.update()
                         .where(tasks.c.id == int(task_id), tasks.c.user_id == require_owner(user_id), *conditions)
                         .values(updated_at=text("now()"), **values))
    return r.rowcount == 1


def _claim_done_sync(task_id: str, user_id: str, done_at: datetime) -> bool:
    _ensure_lookups()
    return _claim_sync(task_id, user_id, {"status_id": _status_id["Done"], "completed_at": done_at},
                       tasks.c.status_id.notin_([_status_id["Done"], _status_id["Archived"]]))


def _claim_cancel_sync(task_id: str, user_id: str) -> bool:
    _ensure_lookups()
    return _claim_sync(task_id, user_id, {"status_id": _status_id["Archived"]},
                       tasks.c.status_id != _status_id["Archived"])


def _claim_cycle_sync(task_id: str, user_id: str, done_at: datetime, day_start: datetime, props: dict) -> bool:
    values = _props_values(props or {})
    values.pop("updated_at")
    values.update(status_id=_status_id["In progress"], completed_at=done_at)
    return _claim_sync(task_id, user_id, values,
                       tasks.c.status_id != _status_id["Archived"],
                       or_(tasks.c.completed_at.is_(None), tasks.c.completed_at < day_start))


def _reopen_sync(task_id: str, user_id: str) -> bool:
    _ensure_lookups()
    return _claim_sync(task_id, user_id, {"status_id": _status_id["Not started"], "completed_at": None})


def _set_repeat_fields_sync(
    task_id: str,
    repeat: str,
    day_of_week: Optional[str],
    repeat_time: Optional[str],
    user_id: str,
) -> bool:
    _ensure_lookups()
    vals: dict = {"updated_at": text("now()")}
    rid = _match(_repeat_id, repeat)
    if rid:
        vals["repeat_id"] = rid
    if day_of_week:
        did = _match(_dow_id, day_of_week)
        if did:
            vals["day_of_week_id"] = did
    if repeat_time:
        vals["repeat_time"] = repeat_time
    try:
        with get_engine().begin() as conn:
            res = conn.execute(
                tasks.update()
                .where(tasks.c.id == int(task_id), tasks.c.user_id == require_owner(user_id))
                .values(**vals)
            )
        return res.rowcount > 0
    except Exception as e:
        logger.error("_set_repeat_fields_sync: %s", e)
        return False


# Active tasks with future reminder (for restore_reminders pass 1) ─────────────

def _active_with_future_reminder_sync(user_id: str) -> List[Task]:
    _ensure_lookups()
    done_ids = select(task_status.c.id).where(
        task_status.c.code.in_(["Done", "Archived"])
    )
    q = (
        select(tasks)
        .where(tasks.c.status_id.notin_(done_ids))
        .where(tasks.c.reminder > text("now()"))
    )
    q = q.where(tasks.c.user_id == require_owner(user_id))
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_to_task(r) for r in rows]


def _active_with_past_reminder_sync(user_id: str) -> List[Task]:
    _ensure_lookups()
    done_ids = select(task_status.c.id).where(
        task_status.c.code.in_(["Done", "Archived"])
    )
    q = (
        select(tasks)
        .where(tasks.c.status_id.notin_(done_ids))
        .where(tasks.c.reminder < text("now()"))
        .where(tasks.c.reminder.isnot(None))
    )
    q = q.where(tasks.c.user_id == require_owner(user_id))
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_to_task(r) for r in rows]


def _active_with_future_deadline_no_reminder_sync(user_id: str) -> List[Task]:
    """Активные задачи с будущим deadline и БЕЗ напоминания (#212).

    Дедлайн-пинг ставится только когда у задачи нет reminder (issue #69),
    и раньше нигде не восстанавливался при рестарте — APScheduler теряет
    in-memory job. Этот запрос кормит новый проход restore.
    """
    _ensure_lookups()
    done_ids = select(task_status.c.id).where(
        task_status.c.code.in_(["Done", "Archived"])
    )
    q = (
        select(tasks)
        .where(tasks.c.status_id.notin_(done_ids))
        .where(tasks.c.deadline > text("now()"))
        .where(tasks.c.reminder.is_(None))
    )
    q = q.where(tasks.c.user_id == require_owner(user_id))
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_to_task(r) for r in rows]


def _clear_reminder_sync(task_id: str, user_id: str) -> bool:
    """Обнулить tasks.reminder (напоминание отработало — как missed или live)."""
    try:
        tid = int(task_id)
    except (ValueError, TypeError):
        return False
    with get_engine().begin() as conn:
        res = conn.execute(
            tasks.update().where(tasks.c.id == tid, tasks.c.user_id == require_owner(user_id)).values(reminder=None)
        )
    return res.rowcount > 0


def _active_recurring_without_reminder_sync(user_id: str) -> List[Task]:
    """Активные задачи с repeat_time заполненным, но reminder IS NULL."""
    _ensure_lookups()
    done_ids = select(task_status.c.id).where(
        task_status.c.code.in_(["Done", "Archived"])
    )
    q = (
        select(tasks)
        .where(tasks.c.status_id.notin_(done_ids))
        .where(tasks.c.repeat_time.isnot(None))
        .where(tasks.c.repeat_time != "")
        .where(tasks.c.reminder.is_(None))
    )
    q = q.where(tasks.c.user_id == require_owner(user_id))
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return [_to_task(r) for r in rows]


# ── Public async API ───────────────────────────────────────────────────────────

def _rebase_tz_sync(user_id: str, old_offset: int, new_offset: int) -> int:
    """The owner moved from `old_offset` to `new_offset` (whole hours). Active rows of `user_id` only:

    * a RECURRING task lives by the local clock: reminder and deadline are re-read in the new zone (16:00 stays 16:00),
      its zone of setting becomes the new one → counted in the result;
    * a one-off with an all-day deadline keeps the CALENDAR DAY (midnight of the new zone), otherwise the day would slide;
    * any other one-off keeps its moment; a missing zone of setting is filled with the old zone, so the new one can be
      shown next to the time.

    → number of recurring tasks moved."""
    _ensure_lookups()
    done_ids = select(task_status.c.id).where(task_status.c.code.in_(["Done", "Archived"]))
    q = (
        select(tasks)
        .where(tasks.c.user_id == user_id)
        .where(tasks.c.status_id.notin_(done_ids))
        .where(or_(tasks.c.reminder.isnot(None), tasks.c.deadline.isnot(None)))
    )
    moved = 0
    with get_engine().begin() as conn:
        for row in conn.execute(q).fetchall():
            recurring = bool(row.repeat_id) and _repeat_code.get(row.repeat_id, "Нет") != "Нет"
            vals: dict = {}
            if recurring:
                if row.reminder is not None:
                    vals["reminder"] = reinterpret(row.reminder, old_offset, new_offset)
                if row.deadline is not None:
                    vals["deadline"] = reinterpret(row.deadline, old_offset, new_offset)
                vals["tz_offset"] = new_offset
                moved += 1
            else:
                if row.deadline is not None and row.deadline_all_day:
                    vals["deadline"] = reinterpret(row.deadline, old_offset, new_offset)
                if row.tz_offset is None:
                    vals["tz_offset"] = old_offset
            if vals:
                conn.execute(tasks.update().where(tasks.c.id == row.id).values(**vals))
    return moved


def category_codes_sync() -> List[str]:
    """Every task category, in the order of the directory."""
    with get_engine().connect() as conn:
        rows = conn.execute(select(task_category.c.code).order_by(task_category.c.id)).fetchall()
    return [r[0] for r in rows]


def categories_by_use_sync(user_id: str) -> List[str]:
    """The categories of the owner's tasks, the most used first."""
    query = (select(task_category.c.code).join(tasks, tasks.c.category_id == task_category.c.id)
             .where(tasks.c.user_id == require_owner(user_id)).group_by(task_category.c.code)
             .order_by(func.count().desc(), task_category.c.code))
    with get_engine().connect() as conn:
        return [r[0] for r in conn.execute(query).fetchall()]


class PgTasksRepo:
    async def rebase_tz(self, user_id: str, old_offset: int, new_offset: int) -> int:
        """Owner changed zone: recurring series by local clock, all-day dates keep their day (see `_rebase_tz_sync`)."""
        return await asyncio.to_thread(_rebase_tz_sync, user_id, old_offset, new_offset)

    async def find_by_title(self, query: str, user_id: str = "") -> List[Task]:
        return await asyncio.to_thread(_find_by_title_sync, query, user_id)

    async def active(
        self, user_id: str = "", include_in_progress: bool = True
    ) -> List[Task]:
        return await asyncio.to_thread(
            _list_active_sync, user_id, include_in_progress
        )

    async def retrieve_page(self, page_id: str, user_id: str) -> Optional[Task]:
        return await asyncio.to_thread(_get_sync, page_id, user_id)

    async def retrieve_for_job(self, page_id: str) -> Optional[Task]:
        return await asyncio.to_thread(_get_for_job_sync, page_id)

    async def create(
        self,
        _db_id: str,
        props: dict,
    ) -> Optional[str]:
        title = _extract_title(props.get("Задача", {}))
        status = _extract_status(props.get("Статус", {})) or "Not started"
        priority = _extract_select(props.get("Приоритет", {}))
        category = _extract_select(props.get("Категория", {}))
        deadline = _extract_date(props.get("Дедлайн", {}))
        reminder = _extract_date(props.get("Напоминание", {}))
        note = _extract_text(props.get("Заметка", {}))
        duration = _extract_number(props.get("Длительность", {}))
        user_id = ""
        rel = props.get("🪪 Пользователи", {})
        if rel:
            parts = rel.get("relation", [])
            if parts:
                user_id = parts[0].get("id", "")

        pid = await asyncio.to_thread(
            _create_sync, title, status, priority, category,
            deadline, reminder, user_id, note,
            int(duration) if duration is not None else None,
        )
        return str(pid) if pid else None

    async def set_status(self, page_id: str, status: str, user_id: str) -> bool:
        """A bare status write. «Done» and «reopen» are actions: `core.deeds`."""
        return await asyncio.to_thread(_set_status_sync, page_id, status, user_id)

    async def claim_done(self, page_id: str, user_id: str, *, done_at: datetime) -> bool:
        return await asyncio.to_thread(_claim_done_sync, page_id, user_id, done_at)

    async def claim_cancel(self, page_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(_claim_cancel_sync, page_id, user_id)

    async def claim_cycle(self, page_id: str, user_id: str, *, done_at: datetime, day_start: datetime,
                          props: Optional[dict] = None) -> bool:
        return await asyncio.to_thread(_claim_cycle_sync, page_id, user_id, done_at, day_start, props)

    async def reopen(self, page_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(_reopen_sync, page_id, user_id)

    async def snapshot(self, page_id: str, user_id: str) -> Optional[dict]:
        """The row as it is and the newest line of its journal: what an undo goes back to."""
        def _take():
            row = row_snapshot.take_owned(get_engine(), tasks, page_id, user_id)
            if row is None:
                return None
            with get_engine().connect() as conn:
                last = conn.execute(select(func.max(task_completions.c.id))
                                    .where(task_completions.c.task_id == int(page_id))).scalar()
            return {"row": row, "journal": last or 0}
        return await asyncio.to_thread(_take)

    async def restore(self, page_id: str, values: dict, journal: int, user_id: str) -> None:
        def _put():
            row_snapshot.put_owned(get_engine(), tasks, page_id, values, user_id)
            mine = select(tasks.c.id).where(tasks.c.id == int(page_id), tasks.c.user_id == require_owner(user_id))
            with get_engine().begin() as conn:
                conn.execute(task_completions.delete().where(
                    task_completions.c.task_id.in_(mine), task_completions.c.id > journal))
        await asyncio.to_thread(_put)

    async def record_completion(self, page_id: str, done_by: str = "", source: str = "app") -> bool:
        """Записать выполнение в журнал. Для повторяющихся задач статус не становится Done,
        поэтому вызывается явно (Mini App «done», бот на дедлайн-пинге)."""
        return await asyncio.to_thread(_record_completion_sync, page_id, str(done_by or ""), source)

    async def set_cat(self, page_id: str, cat_id: Optional[int], user_id: str) -> bool:
        """Привязать задачу к коту (None — отвязать). Принадлежность кота владельцу проверяет вызывающий."""
        return await asyncio.to_thread(_set_cat_sync, page_id, cat_id, user_id)

    async def set_in_progress(self, page_id: str, user_id: str) -> None:
        await asyncio.to_thread(_set_status_sync, page_id, "In progress", user_id)

    async def set_archived(self, page_id: str, user_id: str) -> None:
        await asyncio.to_thread(_set_status_sync, page_id, "Archived", user_id)

    async def set_props(self, page_id: str, props: dict, user_id: Optional[str] = None) -> None:
        await asyncio.to_thread(_set_props_sync, page_id, props, user_id)

    async def set_repeat_fields(
        self,
        page_id: str,
        repeat: str,
        day_of_week: Optional[str] = None,
        repeat_time: Optional[str] = None,
        *, user_id: str,
    ) -> bool:
        return await asyncio.to_thread(
            _set_repeat_fields_sync, page_id, repeat, day_of_week, repeat_time, user_id
        )

    async def list_all(self, user_id: str = "") -> List[Task]:
        """Return all tasks (Done/Archived included) for stats."""
        return await asyncio.to_thread(_list_all_sync, user_id)

    async def active_with_future_reminder(self, user_id: str = "") -> List[Task]:
        return await asyncio.to_thread(_active_with_future_reminder_sync, user_id)

    async def active_with_past_reminder(self, user_id: str = "") -> List[Task]:
        return await asyncio.to_thread(_active_with_past_reminder_sync, user_id)

    async def active_recurring_without_reminder(self, user_id: str = "") -> List[Task]:
        return await asyncio.to_thread(_active_recurring_without_reminder_sync, user_id)

    async def active_with_future_deadline_no_reminder(self, user_id: str = "") -> List[Task]:
        return await asyncio.to_thread(_active_with_future_deadline_no_reminder_sync, user_id)

    async def clear_reminder(self, task_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(_clear_reminder_sync, task_id, user_id)
