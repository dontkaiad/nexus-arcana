"""arcana/repos/pg_works_repo.py — PostgreSQL adapter for 🔮 Работы."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional, List

from sqlalchemy import func, or_, select, text

from arcana.repos import pg_practice_journal as journal
from core.owner import require_owner
from arcana.repos.works_repo import Work
from arcana.repos.works_tables import (
    works, work_priority, work_status, work_repeat, work_day_of_week,
)
from core.db import get_engine
from core.tz_display import dt_offset, reinterpret

from core.repos import row_snapshot

logger = logging.getLogger("arcana.pg_works")

# Терминальные статусы работы — не показываются в «открытых» выборках (#95).
# Единый источник: любой новый терминальный код (напр. "cancelled") добавляется
# сюда и автоматически исключается всеми open-запросами.
_TERMINAL_STATUS = ("done", "archived")

# what makes two works one and the same, for «a repeat makes no copy»
_SAME_WORK = ("title", "deadline", "category", "client_id", "day_of_week_id", "repeat_time", "notes",
              "priority_id", "status_id", "duration_min")
# «no repeat» is written as the `none` code by one insert and as NULL by the other (personal practice)
_SAME_REPEAT = ("AND COALESCE(o.repeat_id, (SELECT id FROM work_repeat WHERE code = 'none')) IS NOT DISTINCT FROM "
                "COALESCE(n.repeat_id, (SELECT id FROM work_repeat WHERE code = 'none'))")

_PRIORITY_TO_CODE = {
    "срочно":      "urgent",
    "важно":       "important",
    "можно потом": "later",
    "urgent":      "urgent",
    "important":   "important",
    "later":       "later",
}

# RU label / EN alias → work_repeat.code
_REPEAT_TO_CODE = {
    "нет":         "none",
    "ежедневно":   "daily",
    "еженедельно": "weekly",
    "ежемесячно":  "monthly",
    "none":        "none",
    "daily":       "daily",
    "weekly":      "weekly",
    "monthly":     "monthly",
}

# RU label → work_day_of_week.code
_DOW_TO_CODE = {
    "пн": "mon", "вт": "tue", "ср": "wed", "чт": "thu",
    "пт": "fri", "сб": "sat", "вс": "sun",
}


def _code_for(mapping: dict, raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    return mapping.get(raw.lower().strip())


def _resolve(conn, table, code: Optional[str]) -> Optional[int]:
    if not code:
        return None
    row = conn.execute(
        select(table.c.id).where(table.c.code == code)
    ).fetchone()
    return row[0] if row else None


# ── Слот Зари (#272) ────────────────────────────────────────────────────────
# busy.py блокирует работы только по scheduled_at. Ритуал/расклад с ЯВНЫМ временем
# (не 00:00 локально) ставит scheduled_at = deadline и duration_min = 60 — busy.py
# при этом не меняется. Другие категории и даты без времени слот не занимают.
_SLOT_CATEGORY_MARKERS = ("Ритуал", "Расклад")
DEFAULT_SLOT_MINUTES = 60


def _slot_fields(category: Optional[str], deadline: Optional[datetime], tz_offset: int):
    """(scheduled_at, duration_min) для работы, занимающей слот, иначе None."""
    if not category or deadline is None or deadline.tzinfo is None:
        return None
    if not any(m in category for m in _SLOT_CATEGORY_MARKERS):
        return None
    local = deadline.astimezone(timezone(timedelta(hours=tz_offset)))
    if local.hour == 0 and local.minute == 0:
        return None
    return deadline, DEFAULT_SLOT_MINUTES


def _origin_tz(*dts: Optional[datetime], fallback: Optional[int] = None) -> Optional[int]:
    """Zone of setting for a written time: an explicit `tz_offset` of the caller wins, else the offset of the first
    aware datetime (`wall_to_aware` gives a fixed-offset one); UTC / naive → None (not a zone of setting)."""
    if fallback is not None:
        return fallback if fallback != 0 else None
    for dt in dts:
        off = dt_offset(dt)
        if off is not None:
            return off
    return None


def _row_to_work(row) -> Work:
    # deadline_str здесь НЕ считаем: репозиторий не знает пояс пользователя.
    # Текст дедлайна формирует вызывающий код через work_deadline_str(work, tz_offset)
    # (arcana/repos/works_repo.py) — как Nexus: пояс юзера + to_local_wall.
    deadline_str = ""
    deadline_dt = None
    deadline_iso = ""
    if row.deadline:
        d = row.deadline
        deadline_dt = d
        try:
            deadline_iso = d.isoformat()
        except Exception:
            pass
    cat = row.category or ""
    reminder_dt = getattr(row, "reminder", None) or None
    return Work(
        user_id=row.user_id or "",
        id=str(row.id),
        title=row.title or "",
        priority=row.priority_label or "Можно потом",
        deadline_str=deadline_str,
        category_str=f" · {cat}" if cat else "",
        has_client=bool(row.client_id),
        status=row.status_code or "open",
        client_id=str(row.client_id) if row.client_id else None,
        deadline_dt=deadline_dt,
        reminder_dt=reminder_dt,
        deadline_iso=deadline_iso,
        category=cat,
        repeat=getattr(row, "repeat_label", None) or "Нет",
        day_of_week=getattr(row, "dow_label", None) or "",
        repeat_time=getattr(row, "repeat_time", None) or "",
        notes=getattr(row, "notes", None) or "",
        duration_min=getattr(row, "duration_min", None) or None,
        duration_source=getattr(row, "duration_source", None) or "auto",
        tz_offset=getattr(row, "tz_offset", None),
        updated_at=getattr(row, "updated_at", None),
    )


def _select_works():
    p = work_priority.alias("p")
    rp = work_repeat.alias("rp")
    dw = work_day_of_week.alias("dw")
    return (
        select(
            works.c.id,
            works.c.user_id,
            works.c.title,
            works.c.deadline,
            works.c.reminder,
            works.c.category,
            works.c.notes,
            works.c.client_id,
            works.c.repeat_time,
            works.c.duration_min,
            works.c.duration_source,
            works.c.tz_offset,
            p.c.label.label("priority_label"),
            work_status.c.code.label("status_code"),
            rp.c.label.label("repeat_label"),
            dw.c.label.label("dow_label"),
        )
        .outerjoin(p,           works.c.priority_id == p.c.id)
        .outerjoin(work_status, works.c.status_id   == work_status.c.id)
        .outerjoin(rp,          works.c.repeat_id   == rp.c.id)
        .outerjoin(dw,          works.c.day_of_week_id == dw.c.id)
    )


def _release_auto_slot(conn, wid: int, user_id: str, vals: dict) -> dict:
    """Закрытая/архивная работа не должна занимать слот Зари. busy.py сравнивает коды
    статусов регистрозависимо ('Done'), а у работ они в нижнем регистре ('done') —
    поэтому слот снимаем у писателя: только «наш» (scheduled_at == deadline),
    scheduled_at брони не трогаем."""
    cur = conn.execute(
        select(works.c.deadline, works.c.scheduled_at).where(works.c.id == wid, works.c.user_id == user_id)
    ).fetchone()
    if cur and cur.scheduled_at is not None and cur.scheduled_at == cur.deadline:
        vals["scheduled_at"] = None
    return vals


class PgWorksRepo:

    def _list_open_sync(self, user_id: str) -> List[Work]:
        stmt = (
            _select_works()
            .where(work_status.c.code.notin_(_TERMINAL_STATUS))
            .order_by(works.c.deadline.asc().nullslast())
        )
        stmt = stmt.where(works.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_work(r) for r in rows]

    def _find_by_title_sync(self, query: str, user_id: str) -> List[Work]:
        """ILIKE-поиск открытых Работ по названию (#152: PG-эквивалент старого
        Notion title-contains для «привязать список к работе»)."""
        stmt = _select_works().where(work_status.c.code.notin_(_TERMINAL_STATUS))
        if query:
            stmt = stmt.where(works.c.title.ilike(f"%{query}%"))
        stmt = stmt.where(works.c.user_id == require_owner(user_id))
        stmt = stmt.order_by(works.c.deadline.asc().nullslast()).limit(10)
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_work(r) for r in rows]

    def _list_by_client_sync(self, client_id: str, user_id: str) -> List[Work]:
        """#154 C4: ВСЕ Работы клиента (включая done/archived) — для карточки
        клиента с табами Активные/Завершённые. Сорт: дедлайн desc."""
        try:
            cid = int(client_id)
        except (ValueError, TypeError):
            return []
        stmt = (
            _select_works()
            .where(works.c.client_id == cid)
            .order_by(works.c.deadline.desc().nullslast(), works.c.id.desc())
        )
        stmt = stmt.where(works.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_work(r) for r in rows]

    def _find_active_for_client_sync(
        self, client_id: str, category: str, user_id: str
    ) -> Optional[Work]:
        """Первая открытая Работа клиента нужной категории (для авто-привязки
        записи #151). category — точное совпадение works.category
        («🃏 Расклад»/«✨ Ритуал»). Status не done/archived, сорт дедлайн ASC."""
        try:
            cid = int(client_id)
        except (ValueError, TypeError):
            return None
        stmt = (
            _select_works()
            .where(works.c.client_id == cid)
            .where(works.c.category == category)
            .where(work_status.c.code.notin_(_TERMINAL_STATUS))
            .order_by(works.c.deadline.asc().nullslast())
            .limit(1)
        )
        stmt = stmt.where(works.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            row = conn.execute(stmt).fetchone()
        return _row_to_work(row) if row else None

    def _record_sync(self, user_id: str, personal: bool, fields: dict) -> Optional[tuple]:
        """(work id, journal id); journal id 0: the same open work was there already."""
        owner = require_owner(user_id)
        insert = self._create_personal_in if personal else self._create_in
        with get_engine().begin() as conn:
            journal.lock(conn, owner, "works")
            reminder = fields.pop("reminder", None)
            new_id = insert(conn, user_id=owner, **fields)
            if new_id is None:
                return None
            columns = _SAME_WORK
            if reminder is not None:                    # a reminder she named makes it another work
                conn.execute(works.update().where(works.c.id == int(new_id), works.c.user_id == owner)
                             .values(reminder=reminder))
                columns += ("reminder",)
            same = journal.twin(conn, "works", int(new_id), columns, extra=_SAME_REPEAT)
            if same is not None:
                conn.execute(works.delete().where(works.c.id == int(new_id), works.c.user_id == owner))
                return str(same), 0
            return new_id, journal.added(conn, owner, "work_add", "works", int(new_id))

    async def record(self, *, user_id: str, personal: bool = False, **fields) -> Optional[tuple]:
        return await asyncio.to_thread(self._record_sync, user_id, personal, fields)

    def archive_in(self, conn, work_id: int, user_id: str) -> None:
        archived = _resolve(conn, work_status, "archived")
        vals = _release_auto_slot(conn, work_id, user_id, {"status_id": archived, "updated_at": func.now()})
        conn.execute(works.update().where(works.c.id == work_id, works.c.user_id == user_id).values(**vals))

    def _create_sync(
        self,
        title: str,
        priority: str,
        deadline: Optional[datetime],
        category: Optional[str],
        client_id: Optional[str],
        user_id: str,
        repeat: str = "Нет",
        repeat_time: Optional[str] = None,
        day_of_week: Optional[str] = None,
        notes: Optional[str] = None,
        tz_offset: Optional[int] = None,
        duration_min: Optional[int] = None,
    ) -> Optional[str]:
        with get_engine().begin() as conn:
            return self._create_in(conn, title, priority, deadline, category, client_id, user_id, repeat,
                                   repeat_time, day_of_week, notes, tz_offset, duration_min)

    def _create_in(
        self,
        conn,
        title: str,
        priority: str = "Можно потом",
        deadline: Optional[datetime] = None,
        category: Optional[str] = None,
        client_id: Optional[str] = None,
        user_id: str = "",
        repeat: str = "Нет",
        repeat_time: Optional[str] = None,
        day_of_week: Optional[str] = None,
        notes: Optional[str] = None,
        tz_offset: Optional[int] = None,
        duration_min: Optional[int] = None,
    ) -> Optional[str]:
        pcode = _code_for(_PRIORITY_TO_CODE, priority) or "later"
        slot = _slot_fields(category, deadline, tz_offset) if tz_offset is not None else None
        rcode = _code_for(_REPEAT_TO_CODE, repeat)
        dcode = _code_for(_DOW_TO_CODE, day_of_week)
        open_id  = _resolve(conn, work_status,   "open")
        prio_id  = _resolve(conn, work_priority, pcode)
        rep_id   = _resolve(conn, work_repeat,   rcode) if rcode else None
        dow_id   = _resolve(conn, work_day_of_week, dcode) if dcode else None
        cid_int  = int(client_id) if client_id and client_id.isdigit() else None
        # Слот Зари пишет duration_source='auto'; длительность, заданная пользователем, — 'user'
        # (она же перекрывает авто-60 в busy-калькуляторе, #241).
        extra = (
            {"scheduled_at": slot[0], "duration_min": slot[1], "duration_source": "auto"} if slot else {}
        )
        if duration_min and duration_min > 0:
            extra["duration_min"] = int(duration_min)
            extra["duration_source"] = "user"
        row = conn.execute(
            works.insert().values(
                title=title,
                deadline=deadline,
                category=category or None,
                notes=notes or None,
                priority_id=prio_id,
                status_id=open_id,
                client_id=cid_int,
                repeat_id=rep_id,
                day_of_week_id=dow_id,
                repeat_time=repeat_time or None,
                user_id=user_id or None,
                tz_offset=_origin_tz(deadline, fallback=tz_offset) if deadline else None,
                **extra,
            ).returning(works.c.id)
        ).fetchone()
        return str(row[0]) if row else None

    def _create_personal_sync(
        self,
        title: str,
        priority: str,
        deadline: Optional[datetime],
        category: str,
        user_id: str,
        tz_offset: int,
    ) -> Optional[str]:
        """Личная практика БЕЗ клиента (ADR-0040, MCP). Набор колонок зафиксирован здесь: client_id, notes, repeat*, reminder,
        scheduled_at (кроме слота ритуала/расклада с явным временем, как в _create_sync) и duration_min в INSERT не попадают
        иначе, чем через _slot_fields. Параметра клиента у метода нет, поэтому привязать запись к клиенту через него нельзя.
        Пустой user_id не пишем: работа без владельца видна всем в busy-калькуляторе Зари."""
        if not user_id:
            return None
        with get_engine().begin() as conn:
            return self._create_personal_in(conn, title, priority, deadline, category, user_id, tz_offset)

    def _create_personal_in(self, conn, title: str, priority: str, deadline: Optional[datetime], category: str,
                            user_id: str, tz_offset: int) -> Optional[str]:
        pcode = _code_for(_PRIORITY_TO_CODE, priority) or "later"
        slot = _slot_fields(category, deadline, tz_offset)
        values = {
            "title": title,
            "deadline": deadline,
            "category": category,
            "priority_id": _resolve(conn, work_priority, pcode),
            "status_id": _resolve(conn, work_status, "open"),
            "user_id": user_id,
            "tz_offset": _origin_tz(deadline, fallback=tz_offset) if deadline else None,
        }
        if slot:
            values["scheduled_at"], values["duration_min"] = slot
            values["duration_source"] = "auto"      # слот Зари, не длительность дела
        row = conn.execute(works.insert().values(**values).returning(works.c.id)).fetchone()
        return str(row[0]) if row else None

    def _set_repeat_fields_sync(
        self,
        work_id: str,
        user_id: str,
        repeat: str,
        day_of_week: Optional[str],
        repeat_time: Optional[str],
    ) -> bool:
        try:
            wid = int(work_id)
        except (ValueError, TypeError):
            return False
        rcode = _code_for(_REPEAT_TO_CODE, repeat)
        dcode = _code_for(_DOW_TO_CODE, day_of_week)
        with get_engine().begin() as conn:
            vals: dict = {}
            if rcode:
                vals["repeat_id"] = _resolve(conn, work_repeat, rcode)
            if dcode:
                vals["day_of_week_id"] = _resolve(conn, work_day_of_week, dcode)
            if repeat_time:
                vals["repeat_time"] = repeat_time
            if not vals:
                return False
            res = conn.execute(works.update().where(works.c.id == wid, works.c.user_id == require_owner(user_id)).values(**vals))
        return res.rowcount > 0

    def _mark_done_sync(self, work_id: str, user_id: str) -> bool:
        try:
            wid = int(work_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            done_id = _resolve(conn, work_status, "done")
            vals = _release_auto_slot(conn, wid, require_owner(user_id), {"status_id": done_id, "updated_at": func.now()})
            res = conn.execute(
                works.update()
                .where(works.c.id == wid, works.c.user_id == require_owner(user_id), works.c.status_id.is_distinct_from(done_id))
                .values(**vals)
            )
        return res.rowcount > 0

    def _find_by_id_sync(self, work_id: str, user_id: str) -> Optional[Work]:
        try:
            wid = int(work_id)
        except (ValueError, TypeError):
            return None
        return self._one(_select_works().where(works.c.id == wid, works.c.user_id == require_owner(user_id)))

    def _find_for_job_sync(self, work_id: str) -> Optional[Work]:
        """A reminder job knows only the number; the owner it needs for every write comes from the row."""
        try:
            wid = int(work_id)
        except (ValueError, TypeError):
            return None
        return self._one(_select_works().where(works.c.id == wid))

    def _one(self, stmt) -> Optional[Work]:
        with get_engine().connect() as conn:
            row = conn.execute(stmt).fetchone()
        return _row_to_work(row) if row else None

    def _list_all_sync(self, user_id: str) -> List[Work]:
        stmt = _select_works().order_by(works.c.deadline.asc().nullslast())
        stmt = stmt.where(works.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_work(r) for r in rows]

    def _active_with_future_reminder_sync(self, user_id: str) -> List[Work]:
        """Работы, у которых есть будущее напоминание и статус не done/archived
        (для restore reminders на старте — паритет с Nexus tasks)."""
        stmt = (
            _select_works()
            .where(work_status.c.code.notin_(_TERMINAL_STATUS))
            .where(works.c.reminder.isnot(None))
            .where(works.c.reminder > text("now()"))
        )
        stmt = stmt.where(works.c.user_id == require_owner(user_id))
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_work(r) for r in rows]

    def _open_stmt(self, user_id: str):
        """Не done/archived Работы (+ фильтр по владельцу) — основа выборок restore."""
        stmt = _select_works().where(work_status.c.code.notin_(_TERMINAL_STATUS))
        stmt = stmt.where(works.c.user_id == require_owner(user_id))
        return stmt

    def _fetch_sync(self, stmt) -> List[Work]:
        with get_engine().connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [_row_to_work(r) for r in rows]

    def _active_with_past_reminder_sync(self, user_id: str, now: datetime) -> List[Work]:
        """Открытые Работы с ПРОШЕДШИМ напоминанием (restore pass 2 → «⏰ Пропущено»)."""
        stmt = (self._open_stmt(user_id)
                .where(works.c.reminder.isnot(None))
                .where(works.c.reminder < now))
        return self._fetch_sync(stmt)

    def _active_recurring_without_reminder_sync(self, user_id: str) -> List[Work]:
        """Открытые Работы с repeat_time, но без reminder (restore pass 3 — оживление серии)."""
        stmt = (self._open_stmt(user_id)
                .where(works.c.repeat_time.isnot(None))
                .where(works.c.repeat_time != "")
                .where(works.c.reminder.is_(None)))
        return self._fetch_sync(stmt)

    def _active_with_future_deadline_no_reminder_sync(self, user_id: str, now: datetime) -> List[Work]:
        """Открытые Работы с будущим дедлайном и БЕЗ напоминания (restore pass 4, #212):
        дедлайн-пинг ставится только когда reminder нет (#69) и теряется при рестарте."""
        stmt = (self._open_stmt(user_id)
                .where(works.c.deadline.isnot(None))
                .where(works.c.deadline > now)
                .where(works.c.reminder.is_(None)))
        return self._fetch_sync(stmt)

    def _set_reminder_sync(self, work_id: str, reminder: Optional[datetime], user_id: str) -> bool:
        """reminder=None — обнулить (напоминание отработало: живое или «Пропущено»)."""
        try:
            wid = int(work_id)
        except (ValueError, TypeError):
            return False
        vals: dict = {"reminder": reminder}
        origin = _origin_tz(reminder)
        if origin is not None:
            vals["tz_offset"] = origin
        with get_engine().begin() as conn:
            res = conn.execute(works.update().where(works.c.id == wid, works.c.user_id == require_owner(user_id)).values(**vals))
        return res.rowcount > 0

    def _set_status_sync(self, work_id: str, status_code: str, user_id: str) -> bool:
        try:
            wid = int(work_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            sid = _resolve(conn, work_status, status_code)
            vals = {"status_id": sid, "updated_at": func.now()}
            if status_code in ("done", "archived"):
                vals = _release_auto_slot(conn, wid, require_owner(user_id), vals)
            res = conn.execute(
                works.update()
                .where(works.c.id == wid, works.c.user_id == require_owner(user_id))
                .values(**vals)
            )
        return res.rowcount > 0

    def _set_deadline_sync(self, work_id: str, new_date: date, user_id: str, tz_offset: Optional[int] = None) -> bool:
        try:
            wid = int(work_id)
        except (ValueError, TypeError):
            return False
        # «Без времени» = полночь ЛОКАЛЬНОГО дня (как при создании, #267/#272): только
        # так дата не съезжает в показе и дедлайн-пинг уходит в 09:00, а не в 03:00.
        # Без tz_offset — прежнее поведение (UTC-полночь) для вызывающих без пояса.
        new_dt = datetime(
            new_date.year, new_date.month, new_date.day, 0, 0, 0,
            tzinfo=timezone(timedelta(hours=tz_offset)) if tz_offset is not None else timezone.utc,
        )
        with get_engine().begin() as conn:
            cur = conn.execute(
                select(works.c.deadline, works.c.scheduled_at).where(works.c.id == wid, works.c.user_id == require_owner(user_id))
            ).fetchone()
            vals = {"deadline": new_dt}
            if tz_offset:
                vals["tz_offset"] = tz_offset
            # Перенос на дату без времени: авто-слот (scheduled_at == прежний deadline)
            # снимаем; слот брони/ручной scheduled_at не трогаем.
            if cur and cur.scheduled_at is not None and cur.scheduled_at == cur.deadline:
                vals["scheduled_at"] = None
            res = conn.execute(works.update().where(works.c.id == wid, works.c.user_id == require_owner(user_id)).values(**vals))
        return res.rowcount > 0

    def _set_props_sync(self, work_id: str, fields: dict, user_id: str, tz_offset: int = 3) -> bool:
        try:
            wid = int(work_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            vals = {}
            cat = fields.get("category")
            if cat is not None:
                vals["category"] = str(cat)
            nt = fields.get("notes")
            if nt is not None:
                vals["notes"] = str(nt)
            pr = fields.get("priority")
            if pr is not None:
                pcode = _code_for(_PRIORITY_TO_CODE, pr)
                pid = _resolve(conn, work_priority, pcode) if pcode else None
                if pid:
                    vals["priority_id"] = pid
            dl = fields.get("deadline")
            if dl:
                iso = str(dl).replace(" ", "T")
                parsed = None
                try:
                    parsed = datetime.strptime(iso[:16], "%Y-%m-%dT%H:%M")
                except ValueError:
                    try:
                        parsed = datetime.strptime(iso[:10], "%Y-%m-%d")
                    except ValueError:
                        parsed = None
                if parsed:
                    if parsed.tzinfo is None:
                        # `dl` идёт от Haiku как наивная строка ЛОКАЛЬНОГО
                        # времени юзера, не UTC — раньше здесь молча
                        # ставился timezone.utc, из-за чего в PG уезжало
                        # время (тот же баг что был в reply-правке задач
                        # Nexus, см. core/reply_update.py _with_tz_suffix).
                        parsed = parsed.replace(tzinfo=timezone(timedelta(hours=tz_offset)))
                    vals["deadline"] = parsed
                    origin = _origin_tz(parsed, fallback=tz_offset)
                    if origin is not None:
                        vals["tz_offset"] = origin
            # Длительность: >0 — задана пользователем ('user'); None/0 — снять пользовательскую,
            # вернуться к авто-слоту (если работа его занимает) или к «нет».
            reset_dur = False
            if "duration_min" in fields:
                dm = fields.get("duration_min")
                if dm and int(dm) > 0:
                    vals["duration_min"] = int(dm)
                    vals["duration_source"] = "user"
                else:
                    vals["duration_min"] = None
                    vals["duration_source"] = "auto"
                    reset_dur = True
            if not vals:
                return False
            if "deadline" in vals or "category" in vals or reset_dur:
                cur = conn.execute(
                    select(works.c.category, works.c.deadline,
                           works.c.scheduled_at, works.c.duration_min)
                    .where(works.c.id == wid, works.c.user_id == require_owner(user_id))
                ).fetchone()
                # Слот двигаем только если он «наш» (пуст или равен прежнему deadline);
                # scheduled_at брони (linkage) не трогаем.
                if cur and (cur.scheduled_at is None or cur.scheduled_at == cur.deadline):
                    slot = _slot_fields(
                        vals.get("category", cur.category),
                        vals.get("deadline", cur.deadline), tz_offset,
                    )
                    vals["scheduled_at"] = slot[0] if slot else None
                    # Авто-слот НЕ перезаписывает пользовательскую длительность: пишет 60 только в пустое
                    # место (или после сброса пользовательской) и только как 'auto'.
                    if slot and vals.get("duration_source") != "user" and (not cur.duration_min or reset_dur):
                        vals["duration_min"] = slot[1]
                        vals["duration_source"] = "auto"
            res = conn.execute(works.update().where(works.c.id == wid, works.c.user_id == require_owner(user_id)).values(**vals))
        return res.rowcount > 0

    def _reschedule_cycle_sync(
        self,
        work_id: str,
        user_id: str,
        deadline: Optional[datetime],
        reminder: Optional[datetime],
    ) -> bool:
        """Сдвинуть повторяющуюся Работу на следующий цикл: новые
        deadline/reminder + статус обратно в 'open' (Работы Арканы не имеют
        промежуточного 'in progress' — см. core/deeds/works.py)."""
        try:
            wid = int(work_id)
        except (ValueError, TypeError):
            return False
        with get_engine().begin() as conn:
            open_id = _resolve(conn, work_status, "open")
            vals: dict = {"status_id": open_id}
            if deadline is not None:
                vals["deadline"] = deadline
            if reminder is not None:
                vals["reminder"] = reminder
            origin = _origin_tz(reminder, deadline)
            if origin is not None:
                vals["tz_offset"] = origin
            res = conn.execute(works.update().where(works.c.id == wid, works.c.user_id == require_owner(user_id)).values(**vals))
        return res.rowcount > 0

    async def reschedule_cycle(
        self, work_id: str, user_id: str,
        deadline: Optional[datetime] = None,
        reminder: Optional[datetime] = None,
    ) -> bool:
        return await asyncio.to_thread(
            self._reschedule_cycle_sync, work_id, user_id, deadline, reminder
        )

    async def set_repeat_fields(
        self,
        work_id: str,
        user_id: str,
        repeat: str,
        day_of_week: Optional[str] = None,
        repeat_time: Optional[str] = None,
    ) -> bool:
        return await asyncio.to_thread(
            self._set_repeat_fields_sync, work_id, user_id, repeat, day_of_week, repeat_time
        )

    async def set_props(self, work_id: str, user_id: str, tz_offset: int = 3, **fields) -> bool:
        """Обновить поля Работы (reply-правка #156; переиспользуемо #154).

        Поля: category (Text), priority ('срочно/важно/можно потом'),
        deadline ('YYYY-MM-DD[ HH:MM]'), notes (Text, #300), duration_min (минуты, >0 → duration_source='user';
        None/0 — снять пользовательскую длительность). `tz_offset` —
        часовой пояс юзера, применяется к naive deadline (см. _set_props_sync).
        """
        return await asyncio.to_thread(self._set_props_sync, work_id, fields, user_id, tz_offset)

    def _rebase_tz_sync(self, user_id: str, old_offset: int, new_offset: int) -> int:
        """The owner moved from `old_offset` to `new_offset`. Open works of `user_id` only (same rule as tasks,
        core/repos/pg_tasks_repo.py:_rebase_tz_sync):

        * a RECURRING work is re-read by the local clock (16:00 stays 16:00) and takes the new zone of setting → counted;
        * a one-off whose deadline is local midnight in the old zone («without time») keeps its CALENDAR DAY;
        * any other one-off keeps its moment; a missing zone of setting is filled with the old zone.

        → number of recurring works moved."""
        stmt = (
            select(works.c.id, works.c.deadline, works.c.reminder, works.c.tz_offset, works.c.scheduled_at,
                   works.c.repeat_id, work_repeat.c.code.label("repeat_code"))
            .select_from(works.outerjoin(work_repeat, works.c.repeat_id == work_repeat.c.id)
                         .outerjoin(work_status, works.c.status_id == work_status.c.id))
            .where(works.c.user_id == user_id)
            .where(work_status.c.code.notin_(_TERMINAL_STATUS))
            .where(or_(works.c.reminder.isnot(None), works.c.deadline.isnot(None)))
        )
        moved = 0
        with get_engine().begin() as conn:
            for row in conn.execute(stmt).fetchall():
                recurring = bool(row.repeat_id) and (row.repeat_code or "none") != "none"
                vals: dict = {}
                midnight = (row.deadline is not None
                            and row.deadline.astimezone(timezone(timedelta(hours=old_offset))).time().replace(microsecond=0)
                            == datetime.min.time())
                if recurring:
                    if row.reminder is not None:
                        vals["reminder"] = reinterpret(row.reminder, old_offset, new_offset)
                    if row.deadline is not None:
                        vals["deadline"] = reinterpret(row.deadline, old_offset, new_offset)
                    vals["tz_offset"] = new_offset
                    moved += 1
                else:
                    if midnight:
                        vals["deadline"] = reinterpret(row.deadline, old_offset, new_offset)
                    if row.tz_offset is None:
                        vals["tz_offset"] = old_offset
                if "deadline" in vals and row.scheduled_at is not None and row.scheduled_at == row.deadline:
                    vals["scheduled_at"] = vals["deadline"]      # the auto slot follows its own deadline
                if vals:
                    conn.execute(works.update().where(works.c.id == row.id).values(**vals))
        return moved

    async def rebase_tz(self, user_id: str, old_offset: int, new_offset: int) -> int:
        """Owner changed zone: recurring series by local clock, all-day dates keep their day (see `_rebase_tz_sync`)."""
        return await asyncio.to_thread(self._rebase_tz_sync, user_id, old_offset, new_offset)

    # ── Public async interface ────────────────────────────────────────────────

    async def active_with_past_reminder(self, user_id: str = "") -> List[Work]:
        return await asyncio.to_thread(
            self._active_with_past_reminder_sync, user_id, datetime.now(timezone.utc))

    async def active_recurring_without_reminder(self, user_id: str = "") -> List[Work]:
        return await asyncio.to_thread(self._active_recurring_without_reminder_sync, user_id)

    async def active_with_future_deadline_no_reminder(self, user_id: str = "") -> List[Work]:
        return await asyncio.to_thread(
            self._active_with_future_deadline_no_reminder_sync, user_id, datetime.now(timezone.utc))

    async def clear_reminder(self, work_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(self._set_reminder_sync, work_id, None, user_id)

    async def set_reminder(self, work_id: str, reminder: datetime, user_id: str) -> bool:
        return await asyncio.to_thread(self._set_reminder_sync, work_id, reminder, user_id)

    async def list_open(self, user_id: str = "") -> List[Work]:
        return await asyncio.to_thread(self._list_open_sync, user_id)

    async def snapshot(self, work_id: str, user_id: str) -> Optional[dict]:
        return await asyncio.to_thread(row_snapshot.take_owned, get_engine(), works, work_id, user_id)

    async def restore(self, work_id: str, values: dict, user_id: str) -> None:
        await asyncio.to_thread(row_snapshot.put_owned, get_engine(), works, work_id, values, user_id)

    async def clear_dates(self, work_id: str, user_id: str) -> bool:
        """Без срока и без напоминания. Job процесса Arcana проверит это перед отправкой."""
        def _clear():
            with get_engine().begin() as conn:
                return conn.execute(works.update()
                                    .where(works.c.id == int(work_id), works.c.user_id == require_owner(user_id))
                                    .values(deadline=None, reminder=None, updated_at=func.now())).rowcount > 0
        return await asyncio.to_thread(_clear)

    async def find_by_id(self, work_id: str, user_id: str) -> Optional[Work]:
        return await asyncio.to_thread(self._find_by_id_sync, work_id, user_id)

    async def find_for_job(self, work_id: str) -> Optional[Work]:
        return await asyncio.to_thread(self._find_for_job_sync, work_id)

    async def find_by_title(self, query: str, user_id: str = "") -> List[Work]:
        return await asyncio.to_thread(self._find_by_title_sync, query, user_id)

    async def list_all(self, user_id: str = "") -> List[Work]:
        return await asyncio.to_thread(self._list_all_sync, user_id)

    async def active_with_future_reminder(self, user_id: str = "") -> List[Work]:
        return await asyncio.to_thread(self._active_with_future_reminder_sync, user_id)

    async def find_active_for_client(
        self, client_id: str, category: str, user_id: str = "",
    ) -> Optional[Work]:
        return await asyncio.to_thread(
            self._find_active_for_client_sync, client_id, category, user_id
        )

    async def list_by_client(self, client_id: str, user_id: str = "") -> List[Work]:
        return await asyncio.to_thread(self._list_by_client_sync, client_id, user_id)

    async def set_status(self, work_id: str, status_code: str, user_id: str) -> bool:
        return await asyncio.to_thread(self._set_status_sync, work_id, status_code, user_id)

    async def set_deadline(self, work_id: str, new_date: date, user_id: str, tz_offset: Optional[int] = None) -> bool:
        return await asyncio.to_thread(self._set_deadline_sync, work_id, new_date, user_id, tz_offset)

    async def create(
        self,
        title: str,
        priority: str = "Можно потом",
        deadline: Optional[datetime] = None,
        category: Optional[str] = None,
        client_id: Optional[str] = None,
        user_id: str = "",
        repeat: str = "Нет",
        repeat_time: Optional[str] = None,
        day_of_week: Optional[str] = None,
        notes: Optional[str] = None,
        tz_offset: Optional[int] = None,
        duration_min: Optional[int] = None,
    ) -> Optional[str]:
        return await asyncio.to_thread(
            self._create_sync,
            title, priority, deadline, category, client_id, user_id,
            repeat, repeat_time, day_of_week, notes, tz_offset, duration_min,
        )

    async def create_personal(
        self,
        title: str,
        priority: str,
        deadline: Optional[datetime],
        category: str,
        user_id: str,
        tz_offset: int,
    ) -> Optional[str]:
        """Только личная практика: у метода нет параметра клиента (ADR-0040)."""
        return await asyncio.to_thread(
            self._create_personal_sync, title, priority, deadline, category, user_id, tz_offset,
        )

    async def mark_done(self, work_id: str, user_id: str) -> bool:
        return await asyncio.to_thread(self._mark_done_sync, work_id, user_id)
