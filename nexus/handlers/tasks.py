"""nexus/handlers/tasks.py — Новый флоу с напоминаниями и дедлайнами"""
from __future__ import annotations

import asyncio
import json
import random
from html import escape as _html_escape
import logging
import sqlite3 as _sqlite3
import time as _time
from datetime import date, datetime, timezone, timedelta
from dataclasses import dataclass
from typing import List, Optional, Tuple

from aiogram import Router, F, Bot
from aiogram.filters import BaseFilter
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from core.task_categories import resolve_task_category  # noqa: F401  (бот и тесты берут отсюда)
from core.date_extract import day_words
from core.follow_up_rules import wall_from_reply, when_words
from core.claude_client import ask_claude
from core.props import _title, _select, _date, _status, _relation, _text, _number, _checkbox
from core import care as _care
from core.recurrence import (
    parse_repeat_time as _parse_repeat_time,
    interval_label as _interval_label,
    next_cycle_date as _next_cycle_date,
)
from nexus.repos.tasks_repo import _repo
from nexus.handlers.utils import react
from core.layout import maybe_convert
from core.utils import cancel_button, secondary_button
from core.task_reminder_msg import (
    save_task_reminder, delete_task_reminder, save_fired_reminder, get_fired_reminder, delete_fired_reminder,
)
from core.reminder_scheduler import (
    ReminderAdapter, ReminderItem, ReminderScheduler, plan_done_shift, shift_cycle,
)
from core.duration import parse_duration_minutes, format_duration
from core.tz_change import change_user_tz, tz_change_reply
from core.tz_display import wall_origin_note
from core.location import (
    CITY_TZ as _CITY_TZ,
    get_user_tz as _location_get_user_tz,
    resolve_offset as _resolve_offset,
    _tz_offsets as _user_tz_offset,
)

logger = logging.getLogger("nexus.tasks")
MOSCOW_TZ = timezone(timedelta(hours=3))

# Дефолтное напоминание для задачи с дедлайном, но без явного «напомни»:
# дедлайн со временем → за DEFAULT_REMINDER_LEAD_MIN минут; дедлайн на весь
# день → в DEFAULT_ALLDAY_REMINDER_HOUR:00 дня дедлайна. Уже прошло → без.
DEFAULT_REMINDER_LEAD_MIN = 60
DEFAULT_ALLDAY_REMINDER_HOUR = 10


def _tz_suffix(tz_offset: int) -> str:
    """Format tz offset as '+03:00' / '-05:00' for ISO 8601."""
    sign = "+" if tz_offset >= 0 else "-"
    h = abs(tz_offset)
    return f"{sign}{h:02d}:00"


def _date_with_tz(iso: str, tz_offset: int) -> dict:
    """Wrap _date() but append timezone suffix for datetime strings (with 'T').

    Date-only strings ('2026-04-09') pass through unchanged.
    Datetime strings ('2026-04-09T17:00') get '+03:00' appended so Notion
    stores the correct local time instead of interpreting it as UTC.
    """
    if "T" in iso and "+" not in iso and "Z" not in iso:
        iso = iso + _tz_suffix(tz_offset)
    return _date(iso)

router = Router()

CATEGORIES = [
    "🐾 Коты", "🏠 Жильё", "🚬 Привычки", "🍜 Продукты",
    "🍱 Кафе/Доставка", "🚕 Транспорт", "💅 Бьюти", "👗 Гардероб",
    "💻 Подписки", "🏥 Здоровье", "📚 Хобби/Учеба",
    "💰 Зарплата", "💳 Прочее", "👥 Люди", "📣 Личный бренд",
]
PRACTICE_CATEGORIES = {"🕯️ Расходники", "🔮 Практика"}

_PRIORITY_ICONS = {"Срочно": "🔴", "Важно": "🟡", "Можно потом": "⚪"}

# Auto-suggest memory: count title occurrences per user (uid → {normalized_title → count})
from collections import defaultdict as _defaultdict
_autosuggest_counts: dict[int, dict[str, int]] = _defaultdict(lambda: _defaultdict(int))
_AUTOSUGGEST_MIN_REPEATS = 3


def _priority_display(priority: str) -> str:
    """'Важно' → '🟡 Важно', '🟡 Важно' → '🟡 Важно'."""
    p = (priority or "Важно").strip()
    for name, icon in _PRIORITY_ICONS.items():
        if name in p:
            return f"{icon} {name}"
    return f"🟡 {p}"


# ── SQLite persistent pending ──────────────────────────────────────────────────
import os as _os
from core.data_paths import data_db_path as _data_db_path  # volume /app/data, не корень (#191)
_PENDING_DB = _data_db_path("pending_tasks.db")
_PENDING_TTL = 1800  # 30 minutes

def _pdb() -> _sqlite3.Connection:
    con = _sqlite3.connect(_PENDING_DB)
    con.execute(
        "CREATE TABLE IF NOT EXISTS pending "
        "(uid INTEGER PRIMARY KEY, data TEXT, ts REAL)"
    )
    con.commit()
    return con

def _pending_set(uid: int, data: dict) -> None:
    with _pdb() as con:
        con.execute(
            "INSERT OR REPLACE INTO pending (uid, data, ts) VALUES (?,?,?)",
            (uid, json.dumps(data, ensure_ascii=False), _time.time())
        )

def _pending_get(uid: int) -> Optional[dict]:
    with _pdb() as con:
        row = con.execute(
            "SELECT data, ts FROM pending WHERE uid=?", (uid,)
        ).fetchone()
    if not row:
        return None
    if _time.time() - row[1] > _PENDING_TTL:
        _pending_del(uid)
        return None
    return json.loads(row[0])

def _pending_del(uid: int) -> None:
    with _pdb() as con:
        con.execute("DELETE FROM pending WHERE uid=?", (uid,))

def _pending_pop(uid: int) -> Optional[dict]:
    data = _pending_get(uid)
    if data is not None:
        _pending_del(uid)
    return data

def _pending_has(uid: int) -> bool:
    return _pending_get(uid) is not None


# ── last_record: запоминаем последнюю созданную запись пользователя ─────────────
def _lrdb() -> _sqlite3.Connection:
    con = _sqlite3.connect(_PENDING_DB)
    con.execute(
        "CREATE TABLE IF NOT EXISTS last_record "
        "(uid INTEGER PRIMARY KEY, db_type TEXT, page_id TEXT)"
    )
    con.commit()
    return con


def last_record_set(uid: int, db_type: str, page_id: str) -> None:
    """Сохранить последнюю запись пользователя. db_type: 'task' | 'finance'."""
    with _lrdb() as con:
        con.execute(
            "INSERT OR REPLACE INTO last_record (uid, db_type, page_id) VALUES (?,?,?)",
            (uid, db_type, page_id),
        )


def last_record_get(uid: int) -> Optional[tuple]:
    """Вернуть (db_type, page_id) или None."""
    with _lrdb() as con:
        row = con.execute(
            "SELECT db_type, page_id FROM last_record WHERE uid=?", (uid,)
        ).fetchone()
    return row  # (db_type, page_id) or None


# ── last_task: последняя созданная задача для уточнений ────────────────────────
# Скользящий TTL 10 мин (продлевается ТОЛЬКО успешной правкой, см.
# _last_task_touch) + абсолютный потолок 30 мин от создания — иначе цепочка
# правок держала бы контекст вечно. Хранится в SQLite, переживает рестарт.
_LAST_TASK_TTL = 600  # 10 minutes, sliding
_LAST_TASK_MAX_AGE = 1800  # 30 minutes since creation, absolute


def _ltdb() -> _sqlite3.Connection:
    con = _sqlite3.connect(_PENDING_DB)
    con.execute(
        "CREATE TABLE IF NOT EXISTS last_task "
        "(uid INTEGER PRIMARY KEY, page_id TEXT, ts REAL)"
    )
    cols = {r[1] for r in con.execute("PRAGMA table_info(last_task)").fetchall()}
    if "created_ts" not in cols:  # idempotent ALTER для уже существующих .db
        con.execute("ALTER TABLE last_task ADD COLUMN created_ts REAL")
    con.commit()
    return con


def _last_task_set(uid: int, page_id: str) -> None:
    now = _time.time()
    with _ltdb() as con:
        con.execute(
            "INSERT OR REPLACE INTO last_task (uid, page_id, ts, created_ts) VALUES (?,?,?,?)",
            (uid, page_id, now, now),
        )


def _last_task_touch(uid: int) -> None:
    """Продлить скользящее окно — вызывается только когда правка применилась."""
    with _ltdb() as con:
        con.execute("UPDATE last_task SET ts=? WHERE uid=?", (_time.time(), uid))


def _last_task_get(uid: int) -> Optional[str]:
    """Вернуть page_id последней задачи или None (истёк TTL или потолок)."""
    with _ltdb() as con:
        row = con.execute(
            "SELECT page_id, ts, created_ts FROM last_task WHERE uid=?", (uid,)
        ).fetchone()
    if not row:
        return None
    now = _time.time()
    created = row[2] if row[2] is not None else row[1]
    if now - row[1] > _LAST_TASK_TTL or now - created > _LAST_TASK_MAX_AGE:
        _last_task_del(uid)
        return None
    return row[0]


def _last_task_del(uid: int) -> None:
    with _ltdb() as con:
        con.execute("DELETE FROM last_task WHERE uid=?", (uid,))


# ── Global state ───────────────────────────────────────────────────────────────
# _user_tz_offset импортируется из core.location (#170) — единый tz-кеш,
# общий для бота и _now(); пишется через set_user_location.
_scheduler = None
_bot: Optional[Bot] = None

# ── Multi-select state for task_done ──────────────────────────────────────────
_done_multi_tasks: dict[int, list] = {}     # uid → [(score, title, task_id, Task), ...]
_done_multi_selected: dict[int, set] = {}   # uid → set of selected task_ids


def _done_multi_kb(uid: int) -> InlineKeyboardMarkup:
    tasks = _done_multi_tasks.get(uid, [])
    selected = _done_multi_selected.get(uid, set())
    buttons = []
    for _, title, task_id, _ in tasks:
        short = title[:30] + ("…" if len(title) > 30 else "")
        icon = "☑" if task_id in selected else "☐"
        buttons.append([InlineKeyboardButton(
            text=f"{icon} {short}",
            callback_data=f"done_multi_toggle:{task_id}",
        )])
    buttons.append([
        InlineKeyboardButton(text="✅ Готово", callback_data="done_multi_confirm"),
        cancel_button("❌ Отмена", "done_multi_cancel"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

class _HasPending(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return message.from_user is not None and _pending_has(message.from_user.id)

# ── Scheduler ──────────────────────────────────────────────────────────────────
def init_scheduler(bot: Bot) -> None:
    global _scheduler, _bot
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    _bot = bot
    _scheduler = AsyncIOScheduler(timezone=MOSCOW_TZ)
    _scheduler.start()
    logger.info("APScheduler started")


def _remove_task_jobs(task_id: str) -> None:
    """Remove all APScheduler jobs for a task (reminder + deadline)."""
    _flow.remove_jobs(task_id)


class _NexusReminderAdapter(ReminderAdapter):
    """Различия Задачи Nexus для общего движка core.reminder_scheduler.

    Все обращения к _repo/_bot/save_task_reminder/_get_user_tz/_care идут через
    глобалы модуля в момент вызова (а не через замыкание при импорте) — на этом
    держатся патчи в тестах и ленивая инициализация scheduler'а."""

    name = "task"
    callback_prefix = "task"
    default_title = "Задача"
    ask_reminder = "Сделано?"
    ask_deadline = "Сделал?"

    async def complete(self, task_id: str, title: str, *, tg_id: int, chat_id: int, tz_offset: int) -> str:
        import html
        shown = html.escape(title, quote=False)
        task = await _repo.retrieve_page(task_id)
        await delete_task_reminder(task_id)
        if is_recurring_task(task):
            res = await complete_recurring_task(task_id, task, task.repeat, title, uid=tg_id, chat_id=chat_id,
                                                tz_offset=tz_offset, source="bot")
            nxt = f" Следующий раз: {day_words(date.fromisoformat(res.next_date[:10]), _now(tg_id).date())}." if res.next_date else ""
            return f"✅ {shown} — сделано.{nxt}"
        if not await _repo.set_status(task_id, "Done"):
            raise RuntimeError("status not saved")
        _remove_task_jobs(task_id)
        streak = await _update_streak_line(tg_id, task_id)
        return f"✅ {shown} — сделано. {random.choice(_DONE_PHRASES)}{streak}"

    async def snooze(self, task_id: str, title: str, wall: str, *, tg_id: int, chat_id: int,
                     tz_offset: int) -> str:
        await delete_task_reminder(task_id)
        shifted = await _reschedule_reminder_with_deadline(chat_id, task_id, title, wall, tz_offset)
        if shifted is None:
            await _schedule_reminder(chat_id, title, wall, task_id, tz_offset)
            await _update_notion_on_reschedule(task_id, wall, tz_offset)
            return ""
        return shifted

    async def move(self, item: ReminderItem, reminder_wall: Optional[str], deadline_wall: Optional[str],
                   tz_offset: int) -> None:
        props: dict = {"Статус": _status("Not started")}
        if reminder_wall:
            props["Напоминание"] = _date_with_tz(reminder_wall, tz_offset)
        if deadline_wall:
            props["Дедлайн"] = _date_with_tz(deadline_wall, tz_offset)
        await _repo.set_props(item.id, props)

    async def archive(self, task_id: str) -> str:
        await delete_task_reminder(task_id)
        await _repo.set_archived(task_id)
        from core.booking.repo import get_booking_by_link
        try:
            booking = await get_booking_by_link(nexus_task_id=str(task_id))
        except Exception as e:
            logger.warning("archive: booking lookup %s", type(e).__name__)
            return ""
        if booking and booking.start_at <= datetime.now(timezone.utc):
            return ""                                  # встреча уже прошла: кнопка под напоминанием другу не пишет
        return (await _cancel_linked_booking(task_id)).strip()      # как при отмене текстом: другу уходит сообщение

    def ask_time(self, tg_id: int, task_id: str, title: str) -> None:
        _pending_set(tg_id, {"task_id": task_id, "action": "reschedule", "title": title})

    async def keeps_its_time(self, raw) -> bool:
        from core.booking.repo import get_booking_by_link
        from core.booking.tables import BLOCKING_BOOKING_STATUSES
        try:
            booking = await get_booking_by_link(nexus_task_id=str(raw.id))
        except Exception as e:
            logger.warning("keeps_its_time: %s", type(e).__name__)
            return True                                  # не знаем — не переносим сами
        return bool(booking) and booking.status in BLOCKING_BOOKING_STATUSES

    def now(self) -> datetime:
        return _now()

    async def get(self, task_id: str):
        return await _repo.retrieve_page(task_id)

    async def current_tz(self, tg_id: int):
        return await _get_user_tz(tg_id)

    async def is_muted(self, raw, tz_offset: int) -> bool:
        # Уход за котами: в период ухода напоминания задач ситтера владельцу молчат
        # (задачу ведёт ситтер; о просрочке предупредит core.care.send_overdue_alerts).
        return await asyncio.to_thread(_care.is_muted, raw, tz_offset)

    async def on_fire(self, task_id: str) -> None:
        # Одноразовое напоминание очистится сразу после отправки — запоминаем, на какое время оно
        # стояло, чтобы «⏳ Отложить» посчитал дельту (и сдвинул дедлайн/бронь на неё).
        try:
            page = await _repo.retrieve_page(task_id)
            if page and page.reminder:
                await save_fired_reminder(task_id, page.reminder)
        except Exception as e:
            logger.warning("on_fire: fired reminder not saved for %s: %s", task_id, e)
        await _repo.set_in_progress(task_id)

    async def after_sent(self, task_id: str, first_message, title: str) -> None:
        await save_task_reminder(task_id, first_message.chat.id, first_message.message_id, title)
        # Плашка «⏰ Дедлайн» — это уже не отложка напоминания: прежнее сработавшее время
        # нельзя брать за основу дельты (иначе дедлайн уедет на часы лишнего).
        if str(getattr(first_message, "text", "") or "").startswith("⏰ Дедлайн"):
            await delete_fired_reminder(task_id)

    async def clear_reminder(self, task_id: str) -> None:
        await _repo.clear_reminder(task_id)

    async def set_reminder(self, task_id: str, wall: str, tz_offset: int) -> None:
        await _repo.set_props(task_id, {"Напоминание": _date_with_tz(wall, tz_offset)})

    async def shift_series(self, item: ReminderItem, new_reminder_wall: str,
                           new_deadline_wall: Optional[str], tz_offset: int) -> None:
        props: dict = {"Напоминание": _date_with_tz(new_reminder_wall, tz_offset),
                       "Статус": _status("Not started")}
        if new_deadline_wall:
            # со временем, если оно было ('весь день' остаётся датой → deadline_all_day не слетает)
            props["Дедлайн"] = _date_with_tz(new_deadline_wall, tz_offset)
        await _repo.set_props(item.id, props)

    async def owner_groups(self):
        # Два TG-аккаунта Кай делят один user_id (#202): один проход на user_id,
        # рассылка во все его чаты (recipients) — иначе второй проход
        # replace_existing перетирал бы job первого.
        from core.config import config
        from core.user_manager import get_user
        groups: dict = {}
        tz_by_tg: dict = {}
        for tg in config.allowed_ids:
            ud = await get_user(tg)
            if not ud:
                continue
            uid = ud.get("user_id", "")
            if not uid:
                continue
            groups.setdefault(uid, []).append(tg)
            try:
                tz_by_tg[tg] = await _get_user_tz(tg)
            except Exception:
                tz_by_tg[tg] = 3
        return groups, tz_by_tg

    async def fetch_future_reminder(self, user_id: str):
        from nexus.repos.pg_tasks_repo import PgTasksRepo
        return await PgTasksRepo().active_with_future_reminder(user_id)

    async def fetch_past_reminder(self, user_id: str):
        from nexus.repos.pg_tasks_repo import PgTasksRepo
        return await PgTasksRepo().active_with_past_reminder(user_id)

    async def fetch_recurring_no_reminder(self, user_id: str):
        from nexus.repos.pg_tasks_repo import PgTasksRepo
        return await PgTasksRepo().active_recurring_without_reminder(user_id)

    async def fetch_future_deadline_no_reminder(self, user_id: str):
        from nexus.repos.pg_tasks_repo import PgTasksRepo
        return await PgTasksRepo().active_with_future_deadline_no_reminder(user_id)

    def to_item(self, task, tz_offset: int) -> ReminderItem:
        return ReminderItem(
            id=task.id,
            title=task.title or self.default_title,
            repeat=task.repeat or "Нет",
            repeat_time=task.repeat_time or "",
            reminder_wall=_to_local_wall(task.reminder, tz_offset) if task.reminder else "",
            deadline_wall=_deadline_wall(task, tz_offset),
            duration_min=task.duration_min,
            raw=task,
        )


# ЕДИНЫЙ движок напоминаний (core/reminder_scheduler.py) — тот же, что у Arcana.
# bot/scheduler читаются лениво из глобалов модуля (init_scheduler присваивает их позже).
_flow = ReminderScheduler(adapter=_NexusReminderAdapter())
_flow.bind(lambda: _bot, lambda: _scheduler)


async def restore_reminders_on_startup(periodic: bool = False) -> None:
    """Восстановить APScheduler jobs из PG: проходы 1–4 (логика — в core.reminder_scheduler).

    ``periodic=True`` — интервальный re-arm каждые 90 с (#210): APScheduler теряет
    in-memory job'ы при рестарте, pass 1/3/4 идемпотентны, а pass 2 для повторяющихся в
    periodic-режиме молчит, пока идёт цикл (иначе «⏰ Пропущено» сразу после живого «🔔»), и сдвигает
    серию, когда срок следующего цикла пришёл, а ответа нет."""
    await _flow.restore(periodic=periodic)


def _now(uid: int = 0) -> datetime:
    offset = _user_tz_offset.get(uid, 3)
    return datetime.now(timezone(timedelta(hours=offset)))


def _ensure_datetime(iso: str, default_time: str = "09:00") -> str:
    """Normalize date-only string to datetime: '2026-04-11' → '2026-04-11T09:00'."""
    if not iso:
        return iso
    if "T" not in iso:
        return iso[:10] + "T" + default_time
    return iso


from core.date_extract import to_local_wall as _to_local_wall  # noqa: E402  общий код Nexus/Arcana (#143, #267)


def _say(value: str, uid: int = 0) -> str:
    """Дата словами («завтра в 10:00», «19 декабря»); не дата — как есть."""
    try:
        return when_words(value, _now(uid).date())
    except (ValueError, TypeError):
        return value


def _format_task_dates(
    deadline_raw: str,
    reminder_raw: str,
    is_repeat: bool = False,
    repeat_label: str = "",
    tz_offset: Optional[int] = None,
    origin_tz: Optional[int] = None,
) -> str:
    """Единый формат дат задачи для /tasks и дейли-пинга (issue #169).

    Дедлайн и напоминание — две независимые даты (обе полный timestamp, любая
    может отсутствовать, могут различаться по дню/часу — штатно). Разводим
    визуально, иконками как в пушах бота ("⏰ Дедлайн" / "🔔 Напоминание"):
      - дедлайн     → "⏰ DD.MM HH:MM" (HH:MM только если у дедлайна есть время)
      - напоминание → "🔔 DD.MM HH:MM"
      - показываем ТОЛЬКО присутствующие, склейка через " · "
      - повторяющиеся → "🔄 <label>", дат не показываем

    Вход — УЖЕ локализованные настенные строки (см. `_to_local_wall`), формат
    'YYYY-MM-DD' или 'YYYY-MM-DDTHH:MM'. Возвращает строку (может быть пустой).

    Если известны ТЕКУЩИЙ пояс (`tz_offset`) и пояс постановки (`origin_tz`) и они различаются, рядом со временем
    показываем исходное: «⏰ 20.12 16:00 (14:00 МСК)» (docs/specs/TIMEZONE.md). Совпали или неизвестны — без скобок.
    """
    if is_repeat:
        return f"🔄 {repeat_label}" if repeat_label else "🔄"

    parts = []
    for icon, raw in (("⏰", deadline_raw or ""), ("🔔", reminder_raw or "")):
        if not raw or len(raw) < 10:
            continue
        date_part = raw[:10]
        s = f"{icon} {date_part[8:10]}.{date_part[5:7]}"
        if "T" in raw:
            time_part = raw.split("T", 1)[1][:5]
            if time_part:
                s += f" {time_part}"
                if tz_offset is not None:
                    note = wall_origin_note(raw, tz_offset, origin_tz)
                    if note:
                        s += f" ({note})"
        parts.append(s)
    return " · ".join(parts)


def _default_reminder(deadline: str, tz_offset: int) -> Optional[str]:
    """Дефолтное напоминание по дедлайну ('YYYY-MM-DD[THH:MM]', локальное время)
    или None, если оно уже в прошлом / дедлайн не разобрать."""
    if not deadline:
        return None
    tz = timezone(timedelta(hours=tz_offset))
    try:
        if "T" in deadline:
            dl = datetime.strptime(deadline[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=tz)
            rem = dl - timedelta(minutes=DEFAULT_REMINDER_LEAD_MIN)
        else:
            day = datetime.strptime(deadline[:10], "%Y-%m-%d")
            rem = day.replace(hour=DEFAULT_ALLDAY_REMINDER_HOUR, tzinfo=tz)
    except ValueError:
        return None
    if rem <= datetime.now(tz):
        return None
    return rem.strftime("%Y-%m-%dT%H:%M")


async def _schedule_reminder(chat_id: int, title: str, reminder_dt: str, task_id: str, tz_offset: int = 3,
                             recipients: Optional[List[int]] = None) -> None:
    """Тонкая обёртка над общим движком (core.reminder_scheduler). Имя и сигнатура
    сохранены: её зовут ~15 мест и патчат тесты."""
    await _flow.schedule_reminder(chat_id, title, reminder_dt, task_id, tz_offset, recipients=recipients)


async def _schedule_deadline_check(chat_id: int, title: str, deadline_dt: str, task_id: str, tz_offset: int = 3,
                                   recipients: Optional[List[int]] = None,
                                   duration_min: Optional[int] = None) -> None:
    """Тонкая обёртка над общим движком; ``duration_min`` сдвигает пинг на конец дела."""
    await _flow.schedule_deadline_check(chat_id, title, deadline_dt, task_id, tz_offset,
                                        recipients=recipients, duration_min=duration_min)


async def _get_user_tz(uid: int) -> int:
    """tz пользователя из единого источника (core.location, #170)."""
    return await _location_get_user_tz(uid)


async def _get_effective_tz(uid: int, text: str) -> Tuple[int, str]:
    """tz ДЛЯ РАЗБОРА ЭТОГО КОНКРЕТНОГО текста — явная зона/город в самом
    сообщении ("13:00 мск", "по питерскому времени") побеждает сохранённый
    tz_{uid}, БЕЗ побочной записи в память (перелёты: пишет ДО прилёта в
    старом поясе про время в целевом, #26x). Возвращает (offset, label —
    для подстановки в Haiku-промпт вместо старого захардкоженного "МСК").

    Фолбэк идёт через локальный `_get_user_tz` (не напрямую
    `core.location.get_user_tz`) — многие тесты мокают именно
    `tasks._get_user_tz`; вызов напрямую тихо ломал бы им фолбэк на
    реальную PG (Connection refused в тестовом окружении без Postgres)."""
    override, city = _resolve_offset(text or "")
    if override is not None:
        return override, (city or f"UTC{override:+d}")
    stored = await _get_user_tz(uid)
    return stored, f"UTC{stored:+d}"


async def _update_user_tz(message: Message, text: str, user_id: str = "") -> None:
    uid = message.from_user.id

    # Город/UTC → offset через общий справочник (#170).
    offset, matched_city = _resolve_offset(text)

    # Справочник не распознал город (нишевый/незнакомый) — спрашиваем Claude
    # (Haiku) за offset И канонiчное название города В ОДНОМ вызове, иначе
    # matched_city остаётся None и set_user_location молча не пишет city_ —
    # погода/Mini App продолжают показывать старую локацию, даже когда tz
    # обновился верно (issue: "я в уфе" — офсет от Haiku приходил, а город в
    # памяти не менялся, потому что справочник не совпал по падежу и Haiku
    # об этом никто не спрашивал).
    confident = True
    if offset is None:
        system = """Пользователь указывает где он находится (город/регион). Ответь ТОЛЬКО JSON без markdown:
{"offset": <смещение UTC в часах, целое число, или null>, "city": "<канонiчное имя города на английском для геокодинга погоды, или null>", "confident": <true|false>}

Примеры:
"я в екатеринбурге" → {"offset":5,"city":"Yekaterinburg","confident":true}
"переехала в дубай" → {"offset":4,"city":"Dubai","confident":true}
"я в улан-баторе" → {"offset":8,"city":"Ulaanbaatar","confident":true}
confident=false ТОЛЬКО если реально не можешь определить ни город, ни офсет по тексту (не путать с "непопулярный город" — если понял что за город, offset обычно ясен)."""
        try:
            raw = await ask_claude(text, system=system, max_tokens=100, role="parse", temperature=0)
            parsed = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
            confident = bool(parsed.get("confident", True))
            if confident:
                offset = int(parsed["offset"])
                matched_city = parsed.get("city") or matched_city
            else:
                offset = None
        except Exception as e:
            # Сбой модели (сеть / битый JSON) — НЕ то же самое, что «Москва»: пояс не трогаем и честно говорим,
            # что не поняли. Раньше здесь молча ставился UTC+3, и серии уезжали при каждой ошибке API.
            logger.warning("_update_user_tz: model failed, zone unchanged: %s", e)
            await message.answer(
                "🌍 Не получилось разобрать город — попробуй ещё раз или напиши смещение, например UTC+5. "
                "Пояс остался прежним."
            )
            return

    if not confident or offset is None or not -12 <= offset <= 14:
        await message.answer(
            "🌍 Не распознан город — уточни страну или область (например «Россия, Башкортостан» "
            "или просто UTC+5), и я обновлю пояс и погоду. Пояс остался прежним."
        )
        return

    # ЕДИНАЯ точка смены пояса (бот, /tz обоих ботов, Mini App): core/tz_change.py.
    res = await change_user_tz(uid, offset=offset, city=matched_city, user_id=user_id)
    await message.answer(f"🕐 {tz_change_reply(res)}")


# ── Human date → ISO converter ────────────────────────────────────────────────

from core.date_extract import (  # общий код Nexus/Arcana
    HUMAN_DATE_MAP as _HUMAN_DATE_MAP,
    WEEKDAY_MAP as _WEEKDAY_MAP,
)


async def _human_date_to_iso(value: str, uid: int = 0) -> Optional[str]:
    """Конвертировать человекочитаемую дату в ISO строку.

    Обрабатывает: ISO даты (passthrough), 'завтра', 'послезавтра',
    'через N дней', дни недели, fallback через Claude Haiku.
    """
    import re as _re
    v = value.strip()

    # Уже ISO дата
    if _re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return v

    tz_offset = await _get_user_tz(uid)
    now = datetime.now(timezone(timedelta(hours=tz_offset)))

    # "завтра", "послезавтра", "сегодня"
    low = v.lower().strip()
    if low in _HUMAN_DATE_MAP:
        result = now + timedelta(days=_HUMAN_DATE_MAP[low])
        return result.strftime("%Y-%m-%d")

    # "через N дней"
    m = _re.search(r"через\s+(\d+)\s*(дн[а-я]*|день|дней)", low)
    if m:
        days = int(m.group(1))
        result = now + timedelta(days=days)
        return result.strftime("%Y-%m-%d")

    # День недели: "в пятницу", "в понедельник"
    for day_name, wd in _WEEKDAY_MAP.items():
        if day_name in low:
            current_wd = now.weekday()
            diff = (wd - current_wd) % 7
            if diff == 0:
                diff = 7  # следующая неделя
            result = now + timedelta(days=diff)
            return result.strftime("%Y-%m-%d")

    # Fallback: Claude Haiku
    try:
        now_str = now.strftime("%Y-%m-%d %H:%M")
        system = f"Пользователь указывает дату. Верни ТОЛЬКО дату в формате YYYY-MM-DD. Без объяснений.\nСейчас: {now_str} (UTC+{tz_offset})"
        raw = await ask_claude(v, system=system, max_tokens=20, role="parse", temperature=0)
        raw = raw.strip()
        if _re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
            return raw
    except Exception as e:
        logger.error("_human_date_to_iso Claude fallback error: %s", e)

    return None


# ── Relative time parser ───────────────────────────────────────────────────────

import re as _re

from core.date_extract import (  # noqa: E402  общий код Nexus/Arcana
    REL_TIME_RE as _REL_TIME_RE,
    parse_relative_time as _parse_relative_time,
    parse_when as _parse_when,
    merge_when as _merge_when,
    strip_when_tokens,
)


# Ночная логика «завтра» = «сегодня» (до 05:00) — детерминированная страховка
# поверх prompt-инструкции для Haiku, аналогично core/classifier.py
# _BARE_TOMORROW_RE (маленькая модель не гарантированно следует инструкции
# из промпта на каждый запрос). \b исключает «послезавтра».
_NIGHT_OWL_TOMORROW_RE = _re.compile(r"\bзавтра\b", _re.IGNORECASE)


def _correct_night_owl_tomorrow(dt_str: Optional[str], text: str, tz_offset: int) -> Optional[str]:
    """Правит дату на «сегодня», если в тексте голое «завтра», сейчас ночь
    (до 05:00) и Claude всё равно посчитал реальное завтра. Если Claude сам
    уже вернул сегодня — не трогаем (иначе можно откатить верную дату)."""
    if not dt_str or not text or not _NIGHT_OWL_TOMORROW_RE.search(text):
        return dt_str
    now_local = datetime.now(timezone(timedelta(hours=tz_offset)))
    if now_local.hour >= 5:
        return dt_str
    today_str = now_local.strftime("%Y-%m-%d")
    wrong_tomorrow_str = (now_local + timedelta(days=1)).strftime("%Y-%m-%d")
    if dt_str.startswith(wrong_tomorrow_str):
        fixed = today_str + dt_str[len(wrong_tomorrow_str):]
        logger.info("night-owl 'завтра' correction: %s -> %s", dt_str, fixed)
        return fixed
    return dt_str


# ── Явное время в тексте задачи (issues #33, #89) ──────────────────────────────

# Извлекаемое время: «18:30», «13 часов», «в 13». «через N часов» исключено
# (это relative, считается в _parse_relative_time), «в 3 июля» — дата, не время.
_EXPLICIT_CLOCK_RE = _re.compile(
    r"\b(\d{1,2}):(\d{2})\b"
    r"|(?<!через )\b(\d{1,2})\s*час(?:а|ов)?\b"
    r"|\bв\s+(\d{1,2})\b(?!\s*(?:[:.\d]|янв|фев|мар|апр|ма[яе]|июн|июл|авг|сен|окт|ноя|дек))",
    _re.IGNORECASE,
)

# Неизвлекаемые маркеры времени: «утром/вечером» (час знает только Haiku)
# и «13.07» (точка — неоднозначно дата/время, доверяем парсингу Haiku).
_DAYPART_RE = _re.compile(
    r"\b\d{1,2}[:.]\d{2}\b|\bутр\w*\b|\bвечер\w*\b|\bднём\b|\bночь\w*\b",
    _re.IGNORECASE,
)


def _extract_explicit_clock(text: str) -> Optional[str]:
    """Достать явное время «HH:MM» из текста: «18:30», «13 часов», «в 13»."""
    for m in _EXPLICIT_CLOCK_RE.finditer(text):
        if m.group(1) is not None:
            h, mi = int(m.group(1)), int(m.group(2))
        elif m.group(3) is not None:
            h, mi = int(m.group(3)), 0
        else:
            h, mi = int(m.group(4)), 0
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return "%02d:%02d" % (h, mi)
    return None


def _apply_user_time(reminder_time: str, original_text: str) -> str:
    """Сверить время напоминания с тем, что реально написал пользователь.

    - Claude добавил время (T09:00), а в тексте его нет → срезать до даты,
      время переспросим (issue #33).
    - Claude вернул дату без времени, а в тексте время есть («13 часов»)
      → подставить из текста (issue #89).
    """
    user_clock = _extract_explicit_clock(original_text)
    user_specified = bool(user_clock) or bool(_DAYPART_RE.search(original_text))
    if "T" in reminder_time and not user_specified:
        return reminder_time[:10]
    if "T" not in reminder_time and user_clock:
        return "%sT%s" % (reminder_time[:10], user_clock)
    return reminder_time


# ── Follow-up clarification after task creation ────────────────────────────────

_REMINDER_KW_RE = _re.compile(
    # «напоминание» ≠ «напомни…»: без отдельной ветки голое «напоминание 20 числа
    # в 15» не считалось ключевым словом и уходило в создание новой задачи.
    r"напоминалк[уа]?|напомни(?:лку)?|напоминани[ея]",
    _re.IGNORECASE,
)

_CLARIFY_REMINDER_RE = _re.compile(
    r"(?:напоминалк[уа]?|напомни(?:лку)?|поставь\s+напоминани[ея]|добавь\s+напоминани[ея])"
    r"\s+(?:в\s+)?(\d{1,2})(?::(\d{2}))?\s*(?:часов?|ч\.?)?\b",
    _re.IGNORECASE,
)

# «20 числа», «21-го числа» — день месяца. Если это есть в тексте, число
# перед ним НЕ час — _CLARIFY_REMINDER_RE иначе хватает его как час
# ("напомни 20 числа в 18 часов" → регэксп без этой проверки читает
# час=20 и теряет "18", день месяца при этом тоже нигде не учитывается).
_DAY_OF_MONTH_MARK_RE = _re.compile(r"\d{1,2}[\s-]*(?:го\s*)?числ", _re.IGNORECASE)

_CLARIFY_DEADLINE_RE = _re.compile(
    r"^(?:дедлайн|до|срок(?:\s+до)?)\s+(.+)$",
    _re.IGNORECASE,
)

_CLARIFY_CATEGORY_RE = _re.compile(
    r"^(?:категори[яю])(?:\s*[—:\-])?\s+(.+)$",
    _re.IGNORECASE,
)

_CLARIFY_PRIORITY_RE = _re.compile(
    r"^(?:приоритет)(?:\s*[—:\-])?\s+(.+)$",
    _re.IGNORECASE,
)

# Combined: any of these → potential clarification
_CLARIFY_RE = _re.compile(
    r"(?:напоминалк[уа]?|напомни(?:лку)?|напоминани[ея]"
    r"|дедлайн\s+\S|до\s+\S|срок\s+до"
    r"|категори[яю]\s+\S"
    r"|приоритет\s+\S)",
    _re.IGNORECASE,
)


_EDIT_KW_STRIP_RE = _re.compile(
    r"напоминалк\w*|напомни\w*|напоминани\w*|дедлайн\w*|срок\w*", _re.IGNORECASE
)
# Предлоги/цифры, которые остаются после вычёркивания даты и ключевых слов.
_EDIT_FILLER = {"в", "на", "до", "к", "по", "с", "во", "и"}
# Единственное допустимое «лишнее» слово в правке: «поставь напоминание на 15».
_EDIT_SERVICE_WORDS = {
    "поставь", "добавь", "установи", "сделай", "перенеси", "сдвинь", "смени",
    "поменяй", "измени", "поправь", "мне", "пожалуйста", "пж", "плиз", "тоже",
    "ещё", "еще", "это", "его", "её", "ее", "время", "дату", "дата", "задаче",
    "задачу", "там", "тут", "теперь",
}


def _is_clarification_not_new_task(text: str) -> bool:
    """True — сообщение это ПРАВКА последней задачи; False — новая задача.

    Правило: вычёркиваем слова про дату/время и «напоминание|дедлайн|срок»;
    если остаётся пусто или ровно одно служебное слово («поставь», «добавь»…)
    — это правка. Любой другой остаток — заголовок новой задачи
    («доделать X напоминание 20 ноября» → остаётся «доделать X» → новая).
    «категория X» / «приоритет X» целиком — тоже правка.
    """
    t = (text or "").strip()
    if not t or not _CLARIFY_RE.search(t):
        return False
    if _CLARIFY_CATEGORY_RE.match(t) or _CLARIFY_PRIORITY_RE.match(t):
        return True
    rest = _EDIT_KW_STRIP_RE.sub(" ", strip_when_tokens(t))
    words = [
        w for w in _re.findall(r"[^\W\d_]+", rest, flags=_re.UNICODE)
        if w not in _EDIT_FILLER
    ]
    if not words:
        return True
    return len(words) == 1 and words[0] in _EDIT_SERVICE_WORDS


async def _haiku_parse_reminder_dt(text: str, tz_offset: int, tz_label: str = "") -> Optional[str]:
    """Абсолютное время напоминания через Haiku — фолбэк когда
    `_CLARIFY_REMINDER_RE` не подходит (день месяца, дни недели и т.п.).

    Общий парсер для `handle_last_task_clarify` и `handle_reschedule_reminder`
    (issue: одинаковый паттерн, было бы дублирование — #«Параллельная
    реализация = БАГ» из CLAUDE.md).
    """
    now_dt = datetime.now(timezone(timedelta(hours=tz_offset)))
    now_str = now_dt.strftime("%Y-%m-%d %H:%M")
    is_night = now_dt.hour < 5
    tomorrow_note = (
        "ВАЖНО: сейчас ночь (до 05:00) — 'завтра' означает СЕГОДНЯ (тот же календарный день)!"
        if is_night else ""
    )
    system = f"""Пользователь указывает когда напомнить. Парсь и верни ТОЛЬКО JSON без markdown:
{{"reminder_time": "YYYY-MM-DDTHH:MM"}}

Правила:
- Слова "напомни / напоминай / напоминание" — НЕ часть времени, игнорируй их.
- "напомни в 19" / "в 19" → сегодня в 19:00; если 19:00 уже прошло — завтра в 19:00.
- "завтра в 10:00" → завтра в 10:00.
- "в понедельник" → ближайший понедельник в 09:00.
- "20 числа в 18 часов" / "20-го в 18" → 20-е число месяца (текущего, а если
  текущий день месяца уже позже 20 — следующего), время 18:00.
- reminder_time ВСЕГДА строго в будущем относительно "Сейчас".
{tomorrow_note}

Сейчас: {now_str} ({tz_label or f"UTC{tz_offset:+d}"})"""
    try:
        raw = await ask_claude(text, system=system, max_tokens=100,
                               role="parse", temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        parsed = json.loads(raw)
        val = parsed.get("reminder_time")
        if val and _re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$", val):
            return _correct_night_owl_tomorrow(val, text, tz_offset)
    except Exception as e:
        logger.error("_haiku_parse_reminder_dt error: %s", e)
    return None


async def handle_last_task_clarify(
    message: Message,
    text: str,
    uid: int,
    user_id: str = "",
) -> bool:
    """Обработать правку последней задачи (скользящее окно 10 мин, потолок 30).

    Парсит напоминание/дедлайн/категорию/приоритет и применяет к последней задаче.
    Дата/время — детерминированно (core.date_extract.parse_when), недостающую
    часть берём из существующей задачи (merge_when).
    Возвращает True если уточнение обработано.
    """
    page_id = _last_task_get(uid)
    if not page_id:
        return False

    # Защита: «отдать подушки … напомни завтра в 14» — новая задача, а не
    # уточнение предыдущей (см. _is_clarification_not_new_task).
    if not _is_clarification_not_new_task(text):
        return False

    tz_offset, tz_label = await _get_effective_tz(uid, text)
    now = datetime.now(timezone(timedelta(hours=tz_offset)))

    update_props: dict = {}
    response_text = ""
    reschedule_reminder: Optional[tuple] = None
    shift_reminder: Optional[str] = None   # новое напоминание, которое тащит за собой дедлайн
    shift_fired_wall = ""                  # время сработавшего напоминания (если в PG его уже нет)

    # Существующие значения задачи — недостающую часть (дату или время)
    # правка берёт оттуда, а не из «сегодня» (иначе «напоминание на 15 часов»
    # теряет дату задачи).
    page = None
    try:
        page = await _repo.retrieve_page(page_id)
    except Exception as e:
        logger.warning("handle_last_task_clarify: retrieve_page failed: %s", e)
    old_rem_wall = _to_local_wall(page.reminder, tz_offset) if page and page.reminder else ""
    old_dl_wall = _deadline_wall(page, tz_offset) if page else ""

    # ── Напоминание ──────────────────────────────────────────────────────────────
    if _REMINDER_KW_RE.search(text):
        when = _parse_when(text, tz_offset, now)
        dt_str = None
        if when["date"] or when["time"]:
            no_date_source = not when["date"] and not (old_rem_wall or old_dl_wall)
            if no_date_source:
                when["date"] = now.strftime("%Y-%m-%d")  # только время, дату взять неоткуда
            dt_str = _merge_when(
                when, old_rem_wall, old_dl_wall,
                default_time=f"{DEFAULT_ALLDAY_REMINDER_HOUR:02d}:00",
            )
            if no_date_source and dt_str:
                run_dt = datetime.strptime(dt_str, "%Y-%m-%dT%H:%M")
                if run_dt <= now.replace(tzinfo=None):  # прошло → ближайшее будущее
                    dt_str = (run_dt + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        else:
            # Детерминированно не разобрали — последний fallback на Haiku.
            dt_str = await _haiku_parse_reminder_dt(text, tz_offset, tz_label)
        if dt_str:
            run_dt = datetime.strptime(dt_str[:16], "%Y-%m-%dT%H:%M") if "T" in dt_str \
                else datetime.strptime(dt_str, "%Y-%m-%d")
            fired_wall = await _fired_reminder_wall(page_id, page, tz_offset)
            if _deadline_shift_for_reminder(page, tz_offset, dt_str, fired_wall):
                # есть (или только что сработало) напоминание и дедлайн со временем → двигаем оба
                # (и бронь) через _move_deadline
                shift_reminder, shift_fired_wall = dt_str, fired_wall
            else:
                update_props["Напоминание"] = _date_with_tz(dt_str, tz_offset)
                reschedule_reminder = (dt_str, page_id)
                response_text = f"🔔 Напоминание: {_say(dt_str)}"

    # ── Дедлайн ──────────────────────────────────────────────────────────────────
    elif _CLARIFY_DEADLINE_RE.search(text):
        m_dl = _CLARIFY_DEADLINE_RE.search(text)
        dl_raw = m_dl.group(1).strip()
        when = _parse_when(dl_raw, tz_offset, now)
        iso_date = None
        if when["date"] or when["time"]:
            iso_date = _merge_when(when, old_dl_wall)
        else:
            iso_date = await _human_date_to_iso(dl_raw, uid)
        if iso_date:
            update_props["Дедлайн"] = _date_with_tz(iso_date, tz_offset)
            response_text = f"📅 Дедлайн: {iso_date.replace('T', ' ')}"

    # ── Категория ─────────────────────────────────────────────────────────────────
    elif _CLARIFY_CATEGORY_RE.search(text):
        m_cat = _CLARIFY_CATEGORY_RE.search(text)
        cat_raw = m_cat.group(1).strip()
        # match_select-правило (NEXUS_CAPABILITIES.md): категория НЕ пишется
        # без реального совпадения. Тот же класс бага, что чинили в
        # handle_edit_record ("измени категорию на X") — примитивный
        # substring-цикл писал в Notion/PG целое предложение как категорию
        # и отвечал успехом на непонятое значение.
        from nexus.repos.pg_tasks_repo import _match_code, _category_id, _ensure_lookups
        await asyncio.to_thread(_ensure_lookups)
        real_cat = _match_code(_category_id, cat_raw, default=None)
        suggestions: list = []
        if not real_cat:
            real_cat, suggestions = resolve_task_category(cat_raw)
        if not real_cat:
            hint = f" Похожие: {', '.join(suggestions)}" if suggestions else ""
            await message.answer(f"❓ Не нашла «{cat_raw}».{hint} — уточни?")
            return True  # сообщение обработано, но в update_props ничего не пишем
        update_props["Категория"] = _select(real_cat)
        response_text = f"🏷 Категория: {real_cat}"

    # ── Приоритет ─────────────────────────────────────────────────────────────────
    elif _CLARIFY_PRIORITY_RE.search(text):
        m_pri = _CLARIFY_PRIORITY_RE.search(text)
        pri_raw = m_pri.group(1).strip().lower()
        _pri_map = {
            "срочно": "Срочно", "важно": "Важно",
            "можно потом": "Можно потом", "потом": "Можно потом",
        }
        real_pri = _pri_map.get(pri_raw, pri_raw.capitalize())
        update_props["Приоритет"] = _select(real_pri)
        response_text = f"🎯 Приоритет: {real_pri}"

    if not update_props and not shift_reminder:
        return False

    try:
        title_str = ""
        if shift_reminder:
            title_str = (page.title if page else "") or "задача"
            response_text = await _reschedule_reminder_with_deadline(
                message.chat.id, page_id, title_str, shift_reminder, tz_offset, page=page,
                old_rem_wall=shift_fired_wall) or ""
            if not response_text:
                return False
            reschedule_reminder = (shift_reminder, page_id)   # плашку регистрируем как «живое напоминание»
        else:
            await _repo.set_props(page_id, update_props)
        if reschedule_reminder and not shift_reminder:
            dt_str, tid = reschedule_reminder
            if _scheduler:
                try:
                    _scheduler.remove_job(f"reminder_{tid}")
                except Exception:
                    pass
            # Получить название задачи для нового job
            title_str = "задача"
            try:
                pg = await _repo.retrieve_page(tid)
                title_str = pg.title if pg else "задача"
            except Exception:
                pass
            await _schedule_reminder(message.chat.id, title_str, dt_str, tid, tz_offset)

        _last_task_touch(uid)  # правка применилась → продлеваем окно (потолок 30 мин)
        sent = await message.answer(response_text if shift_reminder else f"✏️ {response_text}")
        if reschedule_reminder:
            # Зарегистрировать эту плашку как «живое напоминание» задачи —
            # иначе reply-исправление на неё не находит task_id и уходит
            # в общий классификатор, создавая отдельную новую задачу.
            _, tid = reschedule_reminder
            try:
                await save_task_reminder(tid, message.chat.id, sent.message_id, title_str)
            except Exception:
                pass
        return True
    except Exception as e:
        logger.error("handle_last_task_clarify error: %s", e)
        return False


# _parse_repeat_time / _interval_label / _next_cycle_date вынесены в
# core/recurrence.py (общий код с Arcana works, см. ADR-0023) — импортируются
# вверху файла под теми же приватными именами.


@dataclass
class RecurringDone:
    """Итог «Сделано» на повторяющейся задаче — одинаковый для бота и Mini App.

    outcome: ``shifted`` — серия сдвинута на следующий цикл; ``marked`` — напоминание уже на
    один из следующих дней, дату не трогали, только отметили; ``already_done`` — сегодня уже
    отмечено (повторный тап: ни сдвига, ни записи в журнал и стрик)."""
    outcome: str
    next_wall: str = ""        # ближайший следующий срок: 'YYYY-MM-DD[THH:MM]' или ''
    new_reminder: str = ""
    new_deadline: str = ""
    status: str = "In progress"

    @property
    def next_date(self) -> str:
        return self.next_wall[:10]


def _next_wall_of(reminder_wall: str, deadline_wall: str) -> str:
    """Ближайший следующий срок серии для показа: дедлайн, иначе напоминание."""
    return deadline_wall or reminder_wall or ""


def is_recurring_task(task) -> bool:
    """Повторяющаяся ли задача: есть «Повтор» ИЛИ «Время повтора». ЕДИНЫЙ признак для всех мест,
    которые закрывают задачу (кнопка, reply, текст, чеклист, трата, Mini App): повтор никогда не
    получает Done — серия идёт дальше (#374, #376)."""
    if not task:
        return False
    repeat = getattr(task, "repeat", "") or ""
    return repeat not in ("", "Нет") or bool((getattr(task, "repeat_time", "") or "").strip())


async def shift_recurring_task(
    task_id: str,
    task,
    repeat: str,
    title: str,
    *,
    tz_offset: int,
    chat_id: int,
    now: Optional[datetime] = None,
) -> RecurringDone:
    """Сдвиг повторяющейся задачи после «Сделано» — ОДНА реализация для бота и Mini App.

    Правило (#374): напоминание (нет его — дедлайн) в прошлом или сегодня → следующий цикл
    СТРОГО после сегодняшнего дня (``shift_cycle``); в один из следующих дней → даты не
    трогаем, только отмечаем. Статус всегда «In progress» (повтор никогда не Done), «Время
    завершения» = сейчас по поясу пользователя — маркер «выполнено сегодня». Сдвиг сразу
    перепланирует jobs. Журнал и стрики здесь не пишутся — см. ``complete_recurring_task``."""
    tz = timezone(timedelta(hours=tz_offset))
    now_local = (now or datetime.now(timezone.utc)).astimezone(tz)

    current_deadline = task.deadline if task else ""
    current_reminder = task.reminder if task else ""
    # Даты — локальные настенные, «весь день» остаётся датой (см. _deadline_wall).
    deadline_wall = _deadline_wall(task, tz_offset) if task else ""
    reminder_wall = _to_local_wall(current_reminder, tz_offset) if current_reminder else ""

    # Правило сдвига — общее для Задач и Работ (core.reminder_scheduler.plan_done_shift).
    outcome, new_reminder, new_deadline = plan_done_shift(
        repeat, task.repeat_time if task else "", reminder_wall, deadline_wall,
        tz_offset, now=now_local)

    # v1.2.5 (bug #1): повтор после «Сделано» остаётся «In progress» (никогда не Done);
    # «Время завершения» по поясу пользователя — маркер «выполнено сегодня».
    completed_now = now_local.strftime("%Y-%m-%dT%H:%M:%S") + "{:+03d}:00".format(tz_offset)
    update_props = {
        "Статус": _status("In progress"),
        "Время завершения": _date(completed_now),
    }
    if outcome == "shifted":
        if current_deadline and new_deadline:
            update_props["Дедлайн"] = _date_with_tz(new_deadline, tz_offset)
        if new_reminder:
            update_props["Напоминание"] = _date_with_tz(new_reminder, tz_offset)
    await _repo.set_props(task_id, update_props)

    if outcome == "shifted" and _scheduler:
        # Пересоздать scheduler jobs с новыми датами
        if new_reminder:
            try:
                _scheduler.remove_job(f"reminder_{task_id}")
            except Exception:
                pass
            await _schedule_reminder(chat_id, title, new_reminder, task_id, tz_offset)
        # Дедлайн: если есть напоминалка — пинг по дедлайну не нужен (issue #69)
        if current_deadline and new_deadline:
            try:
                _scheduler.remove_job(f"deadline_{task_id}")
            except Exception:
                pass
            if not new_reminder:
                await _schedule_deadline_check(chat_id, title, new_deadline, task_id, tz_offset,
                                                duration_min=task.duration_min if task else None)

    return RecurringDone(outcome, _next_wall_of(new_reminder, new_deadline),
                         new_reminder, new_deadline)


async def complete_recurring_task(
    task_id: str,
    task,
    repeat: str,
    title: str,
    *,
    uid: int,
    chat_id: int,
    tz_offset: int,
    source: str,
    now: Optional[datetime] = None,
) -> RecurringDone:
    """«Сделано» на повторяющейся задаче: журнал + стрики + сдвиг. Общий путь бота и Mini App (#374).

    Повторный тап в тот же день по поясу пользователя (``completed_at`` уже сегодня) → ``already_done``:
    без второго сдвига и без записи в журнал и стрики."""
    tz = timezone(timedelta(hours=tz_offset))
    now_local = (now or datetime.now(timezone.utc)).astimezone(tz)
    today = now_local.strftime("%Y-%m-%d")

    done_raw = getattr(task, "completed_at", "") if task else ""
    if done_raw and _to_local_wall(done_raw, tz_offset)[:10] == today:
        return RecurringDone(
            "already_done",
            _next_wall_of(
                _to_local_wall(task.reminder, tz_offset) if task.reminder else "",
                _deadline_wall(task, tz_offset)),
        )

    try:
        await _repo.set_in_progress(task_id)
        await _repo.record_completion(task_id, done_by=str(uid or ""), source=source)
    except Exception as e:
        logger.warning("complete_recurring_task: journal/status failed: %s", e)

    # #38 per TASKS_SPEC: дневной стрик — от ЛЮБОЙ «Сделано», включая повторяющиеся.
    if uid:
        try:
            from nexus.handlers.streaks import update_streak
            await update_streak(uid, tz_offset, source=f"{source}_recurring_done", task_id=task_id)
        except Exception as e:
            logger.debug("recurring streak update error: %s", e)
        # per-task стрик (core/task_streaks.py) — один и тот же из бота и из Mini App.
        try:
            from core.task_streaks import update_task_streak
            update_task_streak(
                user_id=uid,
                task_id=task_id,
                task_title=title,
                repeat_kind=repeat or "Ежедневно",
                today_local=today,
                interval_days=_parse_repeat_time(getattr(task, "repeat_time", "") or "")[1],
            )
        except Exception as e:
            logger.debug("per-task streak update error: %s", e)

    return await shift_recurring_task(
        task_id, task, repeat, title, tz_offset=tz_offset, chat_id=chat_id, now=now_local)


async def _handle_recurring_task_reset(
    message: Message,
    task_id: str,
    task,
    repeat: str,
    title: str,
    uid: int = 0,
) -> None:
    """Сдвинуть повторяющуюся задачу (без журнала и стриков) и ответить в чат."""
    tz_offset = await _get_user_tz(uid)
    try:
        res = await shift_recurring_task(
            task_id, task, repeat, title, tz_offset=tz_offset, chat_id=message.chat.id)
    except Exception as e:
        logger.error("_handle_recurring_task_reset error: %s", e)
        await message.answer("⚠️ Ошибка обновления повторяющейся задачи.")
        return
    await _answer_recurring_done(message, res)


async def _answer_recurring_done(message: Message, res: RecurringDone) -> None:
    nxt = res.next_date or "?"
    if res.outcome == "already_done":
        await message.answer(f"✓ Сегодня уже отмечено. Следующий раз: {nxt}")
    elif res.outcome == "marked":
        await message.answer(f"✓ Отмечено. Следующий раз: {nxt}")
    else:
        await message.answer(f"🔄 Повторяющаяся задача сброшена. Следующий раз: {nxt}")


async def _handle_recurring_reminder_done(
    message: Message,
    task_id: str,
    title: str,
    uid: int = 0,
) -> None:
    """Повторяющаяся задача: напоминание выполнено → статус 'In progress', ждём дедлайн."""
    try:
        await _repo.set_in_progress(task_id)
        await message.answer(f"👍 {title} — в процессе. Жду выполнения к дедлайну.")
    except Exception as e:
        logger.error("_handle_recurring_reminder_done error: %s", e)
        await message.answer("⚠️ Ошибка обновления статуса.")
    # Глобальный дневной стрик засчитывается от ЛЮБОГО «сделано» — включая клик
    # ✅ на НАПОМИНАНИИ повторяющейся задачи (не только на дедлайн-пинге). Без
    # этого день, в который Кай закрыла recurring через reminder, был пустой →
    # reset на 1 (стрик 3→1, streak_calls пуст за день). Отдельный source-тег,
    # чтобы в логе было видно путь. НЕ трогаем per-task core/task_streaks.py —
    # он про дедлайн-цикл, вызывается в _handle_recurring_deadline_done.
    if uid:
        tz = await _get_user_tz(uid) or 3
        try:
            from nexus.handlers.streaks import update_streak
            await update_streak(
                uid, tz, source="bot_recurring_reminder_done", task_id=task_id,
            )
        except Exception as e:
            logger.debug("recurring reminder streak update error: %s", e)


async def _handle_recurring_deadline_done(
    message: Message,
    task_id: str,
    task,
    repeat: str,
    title: str,
    uid: int = 0,
) -> None:
    """Повторяющаяся задача отмечена выполненной (бот): общий путь с Mini App —
    ``complete_recurring_task`` (журнал + стрики + сдвиг), затем ответ в чат."""
    tz_offset = await _get_user_tz(uid) or 3
    try:
        res = await complete_recurring_task(
            task_id, task, repeat, title, uid=uid, chat_id=message.chat.id,
            tz_offset=tz_offset, source="bot")
    except Exception as e:
        logger.error("_handle_recurring_deadline_done error: %s", e)
        await message.answer("⚠️ Ошибка обновления повторяющейся задачи.")
        return
    await _answer_recurring_done(message, res)


# ── Handlers ───────────────────────────────────────────────────────────────────

_REMIND_WORDS = {"напомни", "напоминай", "remind", "напомнить", "напомни мне", "напоминалку", "напоминание"}


def _has_remind_word(text: str) -> bool:
    """Проверить что в тексте есть слово-триггер напоминания."""
    low = text.lower()
    return any(w in low for w in _REMIND_WORDS)


_NUDGE_SYSTEM = """Ты знаешь человека с СДВГ — её зовут Кай, женский род. Обращайся к ней напрямую на «ты». Её паттерны прокрастинации:
- Откладывает задачи без чёткого дедлайна
- Откладывает административные/бюрократические дела
- Откладывает дела требующие длительной концентрации
- Откладывает неприятные но важные дела (врач, документы, звонки)
- Легко забывает задачи без напоминания
Пользователь только что создал задачу. Тебе дан заголовок задачи и явно указано,
задан ли уже дедлайн и/или напоминание (см. блок "Уже задано" в сообщении).
Определи: есть ли риск прокрастинации?
Если ДА — дай ОДИН короткий, не банальный совет (1 предложение, начни с эмодзи).
ЗАПРЕТ: если в блоке "Уже задано" указан дедлайн — не советуй "запишись на
конкретное время/дату", он уже есть. Если указано напоминание — не советуй
его ставить, оно уже есть. Совет должен добавлять что-то новое, а не
повторять то, что уже зафиксировано.
Если риска нет (задача срочная/простая/приятная) — верни пустую строку.
Отвечай ТОЛЬКО советом или пустой строкой. Без объяснений."""


async def _check_procrastination_nudge(title: str, deadline: str = "", reminder_time: str = "") -> str:
    known_bits = []
    if deadline:
        known_bits.append(f"дедлайн: {deadline}")
    if reminder_time:
        known_bits.append(f"напоминание: {reminder_time}")
    known = "; ".join(known_bits) if known_bits else "нет ни дедлайна, ни напоминания"
    prompt = f"Задача: {title}\nУже задано: {known}"
    try:
        result = await ask_claude(
            prompt,
            system=_NUDGE_SYSTEM,
            max_tokens=100,
            role="short_text",
            temperature=0.5,
        )
        result = result.strip()
        if not result or result.lower() in ("нет", "no", ""):
            return ""
        # Haiku иногда возвращает мета-ответы вместо пустой строки
        _skip = ("пустая строка", "пустую строку", "нет риска", "не требуется", "задача простая")
        if any(s in result.lower() for s in _skip):
            return ""
        return result
    except Exception:
        return ""


_WHEN_KW_REM_RE = _re.compile(r"напомни\w*|напоминани\w*|напоминалк\w*", _re.IGNORECASE)
_WHEN_KW_DL_RE = _re.compile(r"дедлайн\w*|срок\w*", _re.IGNORECASE)


def _patch_when(iso: Optional[str], when: dict) -> Optional[str]:
    """Подставить явные дату/время из текста (when) в значение Haiku (iso).
    Что в тексте не названо — остаётся как вернул Haiku."""
    date = when.get("date") or (iso[:10] if iso else None)
    if not date:
        return iso
    time = when.get("time") or (iso[11:16] if iso and "T" in iso else None)
    return f"{date}T{time}" if time else date


def _override_when_from_text(data: dict, text: str, now: datetime) -> None:
    """Детерминированный override: явная дата/время в тексте побеждают Haiku.

    Текст режется по ключевым словам: после «напомни*» — сегмент напоминания,
    после «дедлайн/срок» — дедлайна, до первого ключевого слова — дедлайн.
    Каждый сегмент разбирает parse_when. Недостающее (дату или время)
    оставляем от Haiku: «20 числа» при сегодня=13-е → 20-е ТЕКУЩЕГО месяца,
    а не 2026-12-20, как ошибочно вернул бы Haiku. Меняет data на месте.
    """
    tz_offset = int(now.utcoffset().total_seconds() // 3600) if now.utcoffset() else 3
    kws = sorted(
        [(m.start(), m.end(), "reminder") for m in _WHEN_KW_REM_RE.finditer(text)]
        + [(m.start(), m.end(), "deadline") for m in _WHEN_KW_DL_RE.finditer(text)]
    )
    explicit_deadline_kw = any(k[2] == "deadline" for k in kws)
    segs: dict = {}
    if not kws:
        segs["deadline"] = text
    else:
        for i, (_s, e, kind) in enumerate(kws):
            end = kws[i + 1][0] if i + 1 < len(kws) else len(text)
            segs[kind] = (segs[kind] + " " if kind in segs else "") + text[e:end]
        if kws[0][0] > 0 and not explicit_deadline_kw:
            segs["deadline"] = text[: kws[0][0]]  # «завтра в 10 напомни в 9:30»

    for kind, seg in segs.items():
        when = _parse_when(seg, tz_offset, now)
        if not (when["date"] or when["time"]):
            continue
        if kind == "reminder":
            if data.get("reminder"):
                data["reminder"] = _patch_when(data["reminder"], when)
            elif not explicit_deadline_kw and data.get("deadline"):
                # «напомни <дата>» — Haiku положил её в deadline, дальше он
                # копируется в reminder_time (см. handle_task_parsed).
                data["deadline"] = _patch_when(data["deadline"], when)
            elif when["date"]:
                data["reminder"] = _patch_when(None, when)
        else:  # deadline
            if data.get("deadline") or when["date"]:
                data["deadline"] = _patch_when(data.get("deadline"), when)


async def handle_task_parsed(message: Message, data: dict, original_text: str = "") -> None:
    """Парсим задачу. Если есть 'напомни' — уже знаем reminder, спрашиваем дедлайн.
    Иначе — спрашиваем когда напомнить.

    `original_text` — авторитетный текст юзера от вызывающего (classifier).
    Для голосовых это транскрипт Whisper; `message.text` там пуст, поэтому
    опираться на него нельзя (иначе гвард #33 срежет легитимное напоминание)."""
    uid = message.from_user.id
    logger.info("handle_task_parsed: title=%s deadline=%s", data.get("title"), data.get("deadline"))

    if not data.get("title"):
        await message.answer("⚠️ Не нашёл название задачи.")
        return

    data.setdefault("for_practice", False)

    # #26x: длительность (raw text "2 часа" от classifier, поле "duration"
    # в схеме task) — детерминированный regex-парсинг, а не Haiku, тем же
    # `parse_duration_minutes`, что и в _apply_edit (issue: раньше поля
    # "duration" в схеме создания не было вообще — "длительность 2 часа"
    # молча терялось, не попадая ни в дедлайн, ни в note).
    if data.get("duration"):
        data["duration_min"] = parse_duration_minutes(data["duration"])

    # Авторитетный текст от classifier (транскрипт для голосовых); fallback
    # на message.text для прямых вызовов/текстовых сообщений. Считаем ОДИН
    # эффективный tz для всей функции (включая ветку repeat и итоговый
    # _do_save_task ниже) — явная зона в тексте ("13:00 мск") побеждает
    # сохранённый tz_{uid}, перелёты (#26x). Кладём в data["_tz_offset"], т.к.
    # _do_save_task не видит original_text и иначе переоткрыл бы сохранённый.
    original_text = original_text or message.text or ""
    tz_offset, _tz_label = await _get_effective_tz(uid, original_text)
    data["_tz_offset"] = tz_offset
    has_remind = _has_remind_word(original_text)

    repeat = data.get("repeat") or "Нет"
    if repeat and repeat != "Нет":
        repeat_time_raw = data.get("repeat_time") or "09:00"
        time_str, _ivl = _parse_repeat_time(repeat_time_raw)
        try:
            h, m = map(int, time_str.split(":"))
        except Exception:
            h, m = 9, 0
        user_tz = timezone(timedelta(hours=tz_offset))
        now = datetime.now(user_tz)
        first_run = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if first_run <= now:
            first_run = first_run + timedelta(days=1)
        # Повторяющаяся задача: дедлайн НЕ ставим (только reminder_time для повтора)
        # Дедлайн оставляем только если пользователь задал его явно (напр. "до пт")
        if not data.get("deadline"):
            data["deadline"] = None
        data["reminder_time"] = first_run.strftime("%Y-%m-%dT%H:%M")
        logger.info("handle_task_parsed: repeat=%s ivl=%d → first_run=%s deadline=%s repeat_time_raw=%s",
                     repeat, _ivl, first_run, data["deadline"], repeat_time_raw)
        await _do_save_task(message, data, chat_id=message.chat.id, uid=uid)
        return

    # Явная дата/время в тексте побеждают ISO от Haiku (не повторяющиеся задачи).
    try:
        _override_when_from_text(data, original_text, datetime.now(timezone(timedelta(hours=tz_offset))))
    except Exception as e:  # override — страховка, не должна ронять создание
        logger.warning("handle_task_parsed: when override failed: %s", e)

    # Гвард: если Haiku додумал reminder, но в тексте нет слова «напомни» —
    # отбрасываем галлюцинированное напоминание (issue #33).
    if not has_remind:
        if data.get("reminder"):
            logger.info(
                "handle_task_parsed: drop hallucinated reminder=%s (no remind word in text)",
                data.get("reminder"),
            )
            data.pop("reminder", None)
        if data.get("reminder_time"):
            logger.info(
                "handle_task_parsed: drop hallucinated reminder_time=%s (no remind word in text)",
                data.get("reminder_time"),
            )
            data.pop("reminder_time", None)

    # Если Haiku вернул отдельный reminder (отличается от deadline) — используем его напрямую
    if data.get("reminder") and data["reminder"] != data.get("deadline"):
        data["reminder_time"] = data.pop("reminder")
        logger.info("handle_task_parsed: explicit reminder from Haiku: %s", data["reminder_time"])
        await _do_save_task(message, data, chat_id=message.chat.id, uid=uid)
        return

    # Pre-filter: "через N мин/часов/дней" → вычислить до Claude
    # Баг Claude: "через 2 мин" → "00:02" вместо now+2min
    rel_match = _REL_TIME_RE.search(original_text)
    if rel_match:
        relative_time = _parse_relative_time(original_text, tz_offset)
        unit = rel_match.group(2).lower()
        if unit.startswith("мин") or unit.startswith("ч"):
            # минуты / часы → reminder_time (никогда не дедлайн)
            logger.info("handle_task_parsed: pre-filter relative reminder=%s", relative_time)
            data["reminder_time"] = relative_time
            data["deadline"] = None  # сброс неверного дедлайна от Claude
            if has_remind:
                # reminder уже известен — сразу спрашиваем только дедлайн
                reminder_display = _say(relative_time)
                msg = await message.answer(
                    f"📌 <b>{data.get('title')}</b>\n"
                    f"🏷 {data.get('category', '?')} · {_priority_display(data.get('priority'))}\n"
                    f"🔔 Напомню: {reminder_display}\n\n"
                    f"<b>📅 Дедлайн?</b>",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                        InlineKeyboardButton(text="✅ Тот же день", callback_data="task_deadline_same"),
                        InlineKeyboardButton(text="📅 +1 день", callback_data="task_deadline_plus1"),
                    ], [
                        InlineKeyboardButton(text="📅 +3 дня", callback_data="task_deadline_plus3"),
                        InlineKeyboardButton(text="🚫 Без дедлайна", callback_data="task_save"),
                    ], [
                        cancel_button("❌ Отмена", "task_cancel"),
                    ]])
                )
                data["msg_id"] = msg.message_id
                data["_awaiting_deadline"] = True
                _pending_set(uid, data)
                return
        else:
            # дни → дедлайн
            logger.info("handle_task_parsed: pre-filter relative deadline=%s", relative_time)
            data["deadline"] = relative_time

    # "напомни [дата из Claude]" — reminder_time = deadline, спросить дедлайн
    # Но если пользователь явно написал "дедлайн" — не обнулять его
    _has_explicit_deadline = bool(_re.search(r"\bдедлайн\b|\bдо\s+\d", original_text, _re.IGNORECASE))
    if has_remind and data.get("deadline"):
        data["reminder_time"] = data["deadline"]
        if not _has_explicit_deadline:
            data["deadline"] = None

        # Сверяем время с текстом пользователя: галлюцинацию срезаем (issue #33),
        # «13 часов» при дате без времени — подставляем регексом (issue #89)
        data["reminder_time"] = _apply_user_time(data["reminder_time"], original_text)

        # Если только дата без времени → спрашиваем время
        if "T" not in data["reminder_time"]:
            msg_obj = await message.answer(
                f"📌 <b>{data.get('title')}</b>\n"
                f"🏷 {data.get('category', '?')} · {_priority_display(data.get('priority'))}\n\n"
                f"<b>⏰ В какое время напомнить?</b>\n"
                f"Примеры: <code>в 10:00</code>, <code>в 18:30</code>, <code>через 2 часа</code>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    cancel_button("❌ Отмена", "task_cancel"),
                ]])
            )
            data["msg_id"] = msg_obj.message_id
            data["_awaiting_reminder_time"] = True
            _pending_set(uid, data)
            return

        # Если дедлайн уже задан явно пользователем — сохраняем сразу
        if data.get("deadline"):
            await _do_save_task(message, data, chat_id=message.chat.id, uid=uid)
            return

        reminder_display = _say(data["reminder_time"])
        msg = await message.answer(
            f"📌 <b>{data.get('title')}</b>\n"
            f"🏷 {data.get('category', '?')} · {_priority_display(data.get('priority'))}\n"
            f"🔔 Напомню: {reminder_display}\n\n"
            f"<b>📅 Дедлайн?</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Тот же день", callback_data="task_deadline_same"),
                InlineKeyboardButton(text="📅 +1 день", callback_data="task_deadline_plus1"),
            ], [
                InlineKeyboardButton(text="📅 +3 дня", callback_data="task_deadline_plus3"),
                InlineKeyboardButton(text="🚫 Без дедлайна", callback_data="task_save"),
            ], [
                cancel_button("❌ Отмена", "task_cancel"),
            ]])
        )
        data["msg_id"] = msg.message_id
        data["_awaiting_deadline"] = True
        _pending_set(uid, data)
        return

    # reminder_time уже установлен (pre-filter или classifier) — не спрашивать время, сразу дедлайн
    if data.get("reminder_time"):
        # Если только дата без времени — сначала спрашиваем время
        if "T" not in data["reminder_time"]:
            msg_obj = await message.answer(
                f"📌 <b>{data.get('title')}</b>\n"
                f"🏷 {data.get('category', '?')} · {_priority_display(data.get('priority'))}\n\n"
                f"<b>⏰ В какое время напомнить?</b>\n"
                f"Примеры: <code>в 10:00</code>, <code>в 18:30</code>, <code>через 2 часа</code>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    cancel_button("❌ Отмена", "task_cancel"),
                ]])
            )
            data["msg_id"] = msg_obj.message_id
            data["_awaiting_reminder_time"] = True
            _pending_set(uid, data)
            return
        reminder_display = _say(data["reminder_time"])
        msg = await message.answer(
            f"📌 <b>{data.get('title')}</b>\n"
            f"🏷 {data.get('category', '?')} · {_priority_display(data.get('priority'))}\n"
            f"🔔 Напомню: {reminder_display}\n\n"
            f"<b>📅 Дедлайн?</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Тот же день", callback_data="task_deadline_same"),
                InlineKeyboardButton(text="📅 +1 день", callback_data="task_deadline_plus1"),
            ], [
                InlineKeyboardButton(text="📅 +3 дня", callback_data="task_deadline_plus3"),
                InlineKeyboardButton(text="🚫 Без дедлайна", callback_data="task_save"),
            ], [
                cancel_button("❌ Отмена", "task_cancel"),
            ]])
        )
        data["msg_id"] = msg.message_id
        data["_awaiting_deadline"] = True
        _pending_set(uid, data)
        return

    # Нет "напомни" и нет reminder_time.
    # Дедлайн назван → сохраняем сразу, без «Всё верно?»: дефолтное напоминание
    # (за час / в 10:00 для дедлайна на весь день; прошло → без него). Правка —
    # кнопками на карточке («🔕 Без напоминания», «✏️ Изменить» = старый confirm).
    if data.get("deadline"):
        _rem = _default_reminder(data["deadline"], tz_offset)
        if _rem:
            data["reminder_time"] = _rem
        data["_auto_reminder"] = True
        await _do_save_task(message, data, chat_id=message.chat.id, uid=uid)
        return

    # Дедлайна нет и напоминания нет → один объединённый вопрос.
    msg = await message.answer(
        f"📌 <b>{data.get('title')}</b>\n"
        f"🗂 {data.get('category', '?')} · {_priority_display(data.get('priority'))}\n"
        f"📅 Дедлайн: не указан\n"
        f"🔔 Напоминание: нет\n\n"
        f"❓ Уточни:\n"
        f"— Когда сделать? («завтра», «15 марта», «через 2 дня»)\n"
        f"— Напомнить? («в 10:00», «за час», «завтра в 15»)\n\n"
        f"<i>Или нажми «Сохранить» как есть</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Сохранить", callback_data="task_save"),
            cancel_button("❌ Отмена", "task_cancel"),
        ]])
    )

    data["msg_id"] = msg.message_id
    data["_awaiting_combined"] = True
    _pending_set(uid, data)

async def _show_task_confirm(message: Message, pending: dict, uid: int) -> None:
    """Показать карточку подтверждения задачи (редактируем старое сообщение)."""
    is_practice_cat = pending.get("category", "") in PRACTICE_CATEGORIES
    deadline_display = _say(pending.get("deadline") or "не указана")
    reminder_display = _say(pending.get("reminder_time") or "нет")
    note_val = (pending.get("note") or "").strip()
    note_line = f"📝 Заметка: {note_val}\n" if note_val else ""
    duration_line = f"⏱ Длительность: {format_duration(pending['duration_min'])}\n" if pending.get("duration_min") else ""

    text_content = (
        f"📌 <b>{pending['title']}</b>\n"
        f"🏷 {pending.get('category', '?')} · {_priority_display(pending.get('priority'))}\n"
        f"📅 Дедлайн: {deadline_display}\n"
        f"🔔 Напомню: {reminder_display}\n"
        f"{duration_line}{note_line}\n"
    )
    if is_practice_cat:
        text_content += "🕯️ Это для практики (Arcana) или для себя?"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔮 Да, для практики", callback_data="task_practice"),
            InlineKeyboardButton(text="🏠 Нет, для себя", callback_data="task_personal"),
        ], [
            InlineKeyboardButton(text="✅ Сохранить", callback_data="task_save"),
            cancel_button("❌ Отмена", "task_cancel"),
        ]])
    else:
        text_content += "<i>Всё верно?</i>"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Сохранить", callback_data="task_save"),
            cancel_button("❌ Отмена", "task_cancel"),
        ]])

    msg_id = pending.get("msg_id")
    if msg_id:
        try:
            await message.bot.edit_message_text(
                chat_id=message.chat.id, message_id=msg_id,
                text=text_content, parse_mode="HTML", reply_markup=kb,
            )
        except Exception:
            await message.answer(text_content, parse_mode="HTML", reply_markup=kb)
    else:
        await message.answer(text_content, parse_mode="HTML", reply_markup=kb)


async def handle_task_clarification(message: Message) -> None:
    """Обработка уточнений по задаче - парсим напоминание (и дедлайн в combined-режиме)."""
    uid = message.from_user.id
    pending = _pending_get(uid)
    if not pending:
        return

    text = maybe_convert(message.text.strip())

    # Combined-режим: один вопрос про дедлайн + напоминание
    if pending.get("_awaiting_combined"):
        await _handle_combined_clarification(message, text, pending, uid)
        return

    # _awaiting_reminder_time: бот уже знает дату из «напомни 21 августа» (без
    # времени, data["reminder_time"]="2026-08-21") и ждёт ТОЛЬКО время ответом
    # текстом («в 15:00»). Обрабатываем ОТДЕЛЬНО от общего confirm-режима: если
    # эту ветку пускать через _is_confirm_mode/_handle_task_refinement, дата
    # молча терялась, потому что тот промпт ничего не знает про уже известную
    # дату и пересчитывает reminder_time от «сейчас» — задача сохранялась (или не
    # сохранялась вовсе, если Claude решал что это not_refinement) с сегодняшней
    # датой вместо задуманной (баг: «создаётся напоминание, но не задача»).
    if pending.get("_awaiting_reminder_time"):
        await _handle_awaiting_reminder_time(message, text, pending, uid)
        return

    # Если нет _awaiting_* флагов → задача в режиме подтверждения ("Всё верно?")
    # Любой текст = уточнение задачи (дедлайн, напоминание, категория, приоритет)
    _is_confirm_mode = not pending.get("_awaiting_deadline") and not pending.get("_awaiting_combined")

    if _is_confirm_mode:
        await _handle_task_refinement(message, text, pending, uid)
        return

    try:
        tz_offset, tz_label = await _get_effective_tz(uid, text)
        pending["_tz_offset"] = tz_offset

        # Быстрый парсер для "через N мин/часов/дней" — не доверяем Claude
        relative = _parse_relative_time(text, tz_offset)
        if relative:
            logger.info("handle_task_clarification: relative time parsed locally: %s", relative)
            pending["reminder_time"] = relative
            _pending_set(uid, pending)
            await _show_task_confirm(message, pending, uid)
            return

        now_str = datetime.now(timezone(timedelta(hours=tz_offset))).strftime("%Y-%m-%d %H:%M")
        deadline_str = pending.get("deadline") or "не указана"

        now_dt = datetime.now(timezone(timedelta(hours=tz_offset)))
        is_night = now_dt.hour < 5
        tomorrow_note = "ВАЖНО: сейчас ночь (до 05:00) — 'завтра' означает СЕГОДНЯ (тот же календарный день)!" if is_night else ""

        system = f"""Пользователь указывает когда напомнить. Парсь и верни ТОЛЬКО JSON без markdown:
{{"reminder_time": "YYYY-MM-DDTHH:MM или null"}}

Правила:
- "в 10:00" → в 10:00 (если прошло то завтра)
- "завтра в 15:00" → завтра в 15:00
{tomorrow_note}

Сейчас: {now_str} ({tz_label})
Дедлайн: {deadline_str}"""
        
        raw = await ask_claude(text, system=system, max_tokens=100, role="parse", temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        logger.info("Claude returned: %s", raw)
        parsed = json.loads(raw)

        if parsed.get("reminder_time"):
            pending["reminder_time"] = _correct_night_owl_tomorrow(parsed["reminder_time"], text, tz_offset)
            _pending_set(uid, pending)
            logger.info("parsed reminder_time: %s", pending["reminder_time"])
            await _show_task_confirm(message, pending, uid)
            return
        else:
            logger.warning("Claude returned no reminder_time: %s", parsed)
            await message.answer("⏰ Не понял когда напомнить. Укажи время:\n<code>завтра в 10:00</code>, <code>в 15:00</code>, <code>через 2 часа</code>")
            return

    except Exception as e:
        logger.error("parse reminder error: %s", e)
        await message.answer("❌ Ошибка при обработке. Попробуй ещё раз")


async def _handle_awaiting_reminder_time(message: Message, text: str, pending: dict, uid: int) -> None:
    """Пользователь отвечает временем на «⏰ В какое время напомнить?», когда дата
    уже известна (напр. «напомни 21 августа» → pending['reminder_time']='2026-08-21').

    Комбинируем известную дату с временем из ответа НАПРЯМУЮ (регексом), вместо
    того чтобы заново прогонять весь ответ через Claude без контекста о дате —
    именно там дата пользователя молча терялась и подставлялось «сегодня»."""
    known_date = (pending.get("reminder_time") or "")[:10]
    tz_offset, tz_label = await _get_effective_tz(uid, text)
    pending["_tz_offset"] = tz_offset

    # 1) "через N мин/часов/дней" — самостоятельная точка отсчёта, дата тут не нужна
    relative = _parse_relative_time(text, tz_offset)
    if relative:
        pending["reminder_time"] = relative
        pending.pop("_awaiting_reminder_time", None)
        _pending_set(uid, pending)
        await _show_task_confirm(message, pending, uid)
        return

    # 2) Явное время в тексте ("в 15:00", "15 часов", "в 15") — комбинируем
    #    детерминированно с уже известной датой, без похода к Claude.
    clock = _extract_explicit_clock(text)
    if clock and known_date:
        pending["reminder_time"] = f"{known_date}T{clock}"
        pending.pop("_awaiting_reminder_time", None)
        _pending_set(uid, pending)
        await _show_task_confirm(message, pending, uid)
        return

    # 3) Фоллбек — Claude, но явно передаём уже известную дату, чтобы он не
    #    придумывал сегодняшнюю дату и вернул ТОЛЬКО время.
    try:
        now_str = datetime.now(timezone(timedelta(hours=tz_offset))).strftime("%Y-%m-%d %H:%M")
        system = f"""Пользователь отвечает на вопрос «В какое время напомнить?» — дата
УЖЕ ИЗВЕСТНА ({known_date or "не важно"}), нужно определить ТОЛЬКО время суток.
Верни ТОЛЬКО JSON без markdown: {{"time": "HH:MM или null"}}
Примеры: "в 10 утра"→"10:00", "вечером"→"19:00", "днём"→"13:00", "в 18:30"→"18:30"
Сейчас: {now_str} ({tz_label})"""
        raw = await ask_claude(text, system=system, max_tokens=50, role="parse", temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        parsed = json.loads(raw)
        parsed_time = parsed.get("time")
    except Exception as e:
        logger.error("_handle_awaiting_reminder_time Claude fallback error: %s", e)
        parsed_time = None

    if parsed_time and known_date:
        pending["reminder_time"] = f"{known_date}T{parsed_time}"
        pending.pop("_awaiting_reminder_time", None)
        _pending_set(uid, pending)
        await _show_task_confirm(message, pending, uid)
        return

    logger.warning("_handle_awaiting_reminder_time: could not resolve time for %r (known_date=%r)", text, known_date)
    await message.answer("⏰ Не понял время. Укажи, например:\n<code>в 10:00</code>, <code>в 18:30</code>, <code>через 2 часа</code>")


async def _handle_task_refinement(message: Message, text: str, pending: dict, uid: int) -> None:
    """Уточнение задачи в режиме подтверждения — парсим любые поля через Haiku."""
    try:
        tz_offset, tz_label = await _get_effective_tz(uid, text)
        pending["_tz_offset"] = tz_offset

        # Быстрый парсер для "через N мин/часов/дней" → treat as reminder
        relative = _parse_relative_time(text, tz_offset)
        if relative:
            pending["reminder_time"] = relative
            _pending_set(uid, pending)
            await _show_task_confirm(message, pending, uid)
            return

        from core.classifier import _TASK_CATS

        now_str = datetime.now(timezone(timedelta(hours=tz_offset))).strftime("%Y-%m-%d %H:%M")
        now_dt = datetime.now(timezone(timedelta(hours=tz_offset)))
        is_night = now_dt.hour < 5
        tomorrow_note = "ВАЖНО: сейчас ночь (до 05:00) — 'завтра' означает СЕГОДНЯ (тот же календарный день)!" if is_night else ""

        cats_str = ", ".join(_TASK_CATS)
        system = f"""Пользователь уточняет задачу. Парсь и верни ТОЛЬКО JSON без markdown.
Текущая задача: "{pending.get('title', '')}"

Верни ТОЛЬКО изменённые поля (можно НЕСКОЛЬКО сразу):
{{"deadline": "YYYY-MM-DD или null", "reminder_time": "YYYY-MM-DDTHH:MM или null", "category": "категория или null", "priority": "Срочно|Важно|Можно потом или null", "note": "текст свободной заметки или null", "not_refinement": true/false}}

Правила:
- "дедлайн в воскресенье" → deadline=ближайшее вс
- "напомни в 19" / "напомни в воскресенье в 19" → reminder_time=YYYY-MM-DDTHH:MM
- "срочно" / "это срочно" / "приоритет срочно" → priority="Срочно"
- "важно" / "приоритет важно" → priority="Важно"
- "потом" / "не срочно" / "приоритет потом" → priority="Можно потом"
- "категория коты" → category=ближайшая из: {cats_str}
- "добавь заметку X" / "заметка: X" / "примечание X" → note="X" (с суммами и деталями торга как есть)
- ВАЖНО: если в тексте несколько уточнений ("приоритет срочно дедлайн 13 сентября") — верни ВСЕ поля сразу, не только одно
- Если текст НЕ похож на уточнение задачи (новая задача, вопрос, другая тема) → not_refinement=true
{tomorrow_note}
Сейчас: {now_str} ({tz_label})"""

        raw = await ask_claude(text, system=system, max_tokens=200, role="parse", temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        logger.info("_handle_task_refinement Claude returned: %s", raw)
        parsed = json.loads(raw)

        force = pending.pop("_force_refine", False)
        if force:
            _pending_set(uid, pending)

        if parsed.get("not_refinement") and not force:
            # Не уточнение — спросить пользователя
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                secondary_button("✏️ Уточнение", "task_refine_yes"),
                InlineKeyboardButton(text="💬 Новое сообщение", callback_data="task_refine_no"),
            ]])
            await message.answer(
                "🤔 Это уточнение задачи или новое сообщение?",
                reply_markup=kb,
            )
            # Сохраняем текст в pending для обработки
            pending["_refine_text"] = text
            _pending_set(uid, pending)
            return

        updated = False
        if parsed.get("deadline"):
            pending["deadline"] = _correct_night_owl_tomorrow(parsed["deadline"], text, tz_offset)
            updated = True
        if parsed.get("reminder_time"):
            pending["reminder_time"] = _correct_night_owl_tomorrow(parsed["reminder_time"], text, tz_offset)
            updated = True
        if parsed.get("category"):
            raw_cat = parsed["category"]
            matched, suggestions = resolve_task_category(raw_cat)
            if matched:
                pending["category"] = matched
                updated = True
            else:
                hint = f" Похожие: {', '.join(suggestions)}" if suggestions else ""
                await message.answer(f"❓ Не нашла «{raw_cat}».{hint} — уточни?")
                if not (parsed.get("deadline") or parsed.get("reminder_time") or
                        (parsed.get("priority") in ("Срочно", "Важно", "Можно потом"))):
                    return
        if parsed.get("priority"):
            _pr_norm = {
                "срочно": "Срочно", "важно": "Важно", "можно потом": "Можно потом",
                "потом": "Можно потом", "не срочно": "Можно потом",
            }.get(str(parsed["priority"]).strip().lower())
            if _pr_norm:
                pending["priority"] = _pr_norm
                updated = True
        if parsed.get("note"):
            _note_new = str(parsed["note"]).strip()
            if _note_new:
                _note_old = (pending.get("note") or "").strip()
                pending["note"] = (_note_old + "\n" + _note_new).strip() if _note_old else _note_new
                updated = True

        if updated:
            _pending_set(uid, pending)
            await _show_task_confirm(message, pending, uid)
        else:
            await message.answer("🤔 Не понял уточнение. Попробуй:\n<code>дедлайн завтра</code>, <code>напомни в 19</code>, <code>срочно</code>", parse_mode="HTML")

    except Exception as e:
        logger.error("_handle_task_refinement error: %s", e)
        await message.answer("❌ Ошибка при обработке. Попробуй ещё раз")


async def _handle_combined_clarification(message: Message, text: str, pending: dict, uid: int) -> None:
    """Парсим и дедлайн и напоминание из одного сообщения пользователя."""
    try:
        tz_offset, tz_label = await _get_effective_tz(uid, text)
        pending["_tz_offset"] = tz_offset

        # Быстрый парсер для "через N мин/часов/дней" → treat as reminder
        relative = _parse_relative_time(text, tz_offset)
        if relative:
            logger.info("_handle_combined_clarification: relative time=%s", relative)
            pending["reminder_time"] = relative
            pending.pop("_awaiting_combined", None)
            _pending_set(uid, pending)
            await _show_task_confirm(message, pending, uid)
            return

        now_str = datetime.now(timezone(timedelta(hours=tz_offset))).strftime("%Y-%m-%d %H:%M")
        now_dt = datetime.now(timezone(timedelta(hours=tz_offset)))
        is_night = now_dt.hour < 5
        tomorrow_note = "ВАЖНО: сейчас ночь (до 05:00) — 'завтра' означает СЕГОДНЯ (тот же календарный день)!" if is_night else ""

        system = f"""Пользователь указывает дедлайн и/или напоминание для задачи. Парсь и верни ТОЛЬКО JSON без markdown:
{{"deadline": "YYYY-MM-DD или null", "reminder_time": "YYYY-MM-DDTHH:MM или null"}}

Правила:
- "завтра в 15" → deadline=завтра, reminder_time=завтра в 15:00
- "в пятницу" → deadline=пятница, reminder_time=null
- "в 10:00" → deadline=null, reminder_time=сегодня или завтра в 10:00
- "через 2 дня" → deadline=через 2 дня, reminder_time=null
{tomorrow_note}
Сейчас: {now_str} ({tz_label})"""

        raw = await ask_claude(text, system=system, max_tokens=150, role="parse", temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        logger.info("_handle_combined_clarification Claude returned: %s", raw)
        parsed = json.loads(raw)

        if parsed.get("deadline"):
            pending["deadline"] = _correct_night_owl_tomorrow(parsed["deadline"], text, tz_offset)
        if parsed.get("reminder_time"):
            pending["reminder_time"] = _correct_night_owl_tomorrow(parsed["reminder_time"], text, tz_offset)

        pending.pop("_awaiting_combined", None)
        _pending_set(uid, pending)
        await _show_task_confirm(message, pending, uid)

    except Exception as e:
        logger.error("_handle_combined_clarification error: %s", e)
        await message.answer("❌ Ошибка при обработке. Попробуй ещё раз")


# ── Callbacks ──────────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("task_deadline_"))
async def task_deadline_choice(call: CallbackQuery) -> None:
    """Выбор дедлайна после того как напоминание уже задано (поток 'напомни')."""
    from datetime import timedelta
    uid = call.from_user.id
    d = _pending_get(uid)
    if not d:
        await call.answer("Нет данных.")
        return

    choice = call.data  # task_deadline_same / task_deadline_plus1 / task_deadline_plus3
    reminder_time = d.get("reminder_time", "")
    _tz = timezone(timedelta(hours=await _get_user_tz(uid)))

    if reminder_time and "T" in reminder_time:
        reminder_date = reminder_time.split("T")[0]
    elif reminder_time:
        reminder_date = reminder_time[:10]
    else:
        reminder_date = datetime.now(_tz).strftime("%Y-%m-%d")

    try:
        base_dt = datetime.strptime(reminder_date, "%Y-%m-%d")
    except ValueError:
        base_dt = datetime.now(_tz)

    if choice == "task_deadline_same":
        deadline = base_dt.strftime("%Y-%m-%d")
    elif choice == "task_deadline_plus1":
        deadline = (base_dt + timedelta(days=1)).strftime("%Y-%m-%d")
    elif choice == "task_deadline_plus3":
        deadline = (base_dt + timedelta(days=3)).strftime("%Y-%m-%d")
    else:
        deadline = None

    if deadline:
        d["deadline"] = deadline
    d.pop("_awaiting_deadline", None)
    then_ask_remind = d.pop("_then_ask_remind", False)
    _pending_set(uid, d)

    await call.message.edit_reply_markup()
    await call.answer()

    # Поток "без напомни": после дедлайна → спросить когда напомнить
    if then_ask_remind:
        deadline_display = _say(d.get("deadline") or "без даты")
        msg = await call.message.answer(
            f"📌 <b>{d.get('title')}</b>\n"
            f"🏷 {d.get('category', '?')} · {_priority_display(d.get('priority'))}\n"
            f"📅 Дедлайн: {deadline_display}\n\n"
            f"<b>⏰ Когда напомнить?</b>\n"
            f"Примеры: <code>завтра в 10:00</code>, <code>в 15:00</code>, <code>через 2 часа</code>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🚫 Без напоминания", callback_data="task_save"),
                cancel_button("❌ Отмена", "task_cancel"),
            ]])
        )
        d["msg_id"] = msg.message_id
        _pending_set(uid, d)
        return

    await _do_save_task(call.message, d, chat_id=call.message.chat.id, uid=uid)
    _pending_del(uid)


@router.callback_query(F.data == "task_refine_yes")
async def task_refine_yes(call: CallbackQuery) -> None:
    """Пользователь подтвердил что это уточнение задачи."""
    uid = call.from_user.id
    d = _pending_get(uid)
    if not d or not d.get("_refine_text"):
        await call.answer("⏰ Сессия истекла.")
        return
    text = d.pop("_refine_text")
    d["_force_refine"] = True
    _pending_set(uid, d)
    await call.message.edit_reply_markup()
    await call.answer()
    await _handle_task_refinement(call.message, text, d, uid)


@router.callback_query(F.data == "task_refine_no")
async def task_refine_no(call: CallbackQuery) -> None:
    """Пользователь сказал что это новое сообщение — сбросить pending и обработать."""
    uid = call.from_user.id
    d = _pending_get(uid)
    text = d.get("_refine_text", "") if d else ""
    _pending_del(uid)
    await call.message.edit_reply_markup()
    await call.answer()
    if text:
        from nexus.nexus_bot import process_text
        await process_text(call.message, text)


@router.callback_query(F.data == "task_practice")
async def task_practice(call: CallbackQuery) -> None:
    uid = call.from_user.id
    d = _pending_get(uid)
    if d:
        d["for_practice"] = True
        _pending_set(uid, d)
    await call.message.edit_reply_markup()
    await call.answer("🔮 Для практики")

@router.callback_query(F.data == "task_personal")
async def task_personal(call: CallbackQuery) -> None:
    uid = call.from_user.id
    d = _pending_get(uid)
    if d:
        d["for_practice"] = False
        _pending_set(uid, d)
    await call.message.edit_reply_markup()
    await call.answer("🏠 Для себя")

@router.callback_query(F.data == "task_save")
async def task_save(call: CallbackQuery) -> None:
    uid = call.from_user.id
    data = _pending_pop(uid)
    if not data:
        await call.answer("Нет данных.")
        return
    await call.message.edit_reply_markup()
    await _do_save_task(call.message, data, chat_id=call.message.chat.id, uid=uid)
    await call.answer()

async def _notify_friend_via_zarya(b, text: str, *, cancel_kb: bool = False) -> Optional[bool]:
    """DM другу от имени Зари о том, что Кай сдвинула/отменила его встречу.

    None — уведомлять некого (нет requester_tg_id или это сама Кай);
    True — отправлено; False — не вышло (нет токена / Telegram отказал).
    Никогда не бросает: перенос/отмена от ошибки отправки не откатываются."""
    from core.config import config
    tg = getattr(b, "requester_tg_id", None)
    if not tg or tg in config.allowed_ids:
        return None
    if not config.booking_bot_token:
        logger.warning("notify friend: BOOKING_BOT_TOKEN not set (booking #%s)", b.id)
        return False
    kb = None
    if cancel_kb:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="❌ Отменить бронь", callback_data=f"z:cx:{b.id}"),
        ]])
    bot = Bot(token=config.booking_bot_token)
    try:
        await bot.send_message(tg, text, reply_markup=kb, disable_web_page_preview=True)
        return True
    except Exception as e:
        logger.warning("notify friend via Zarya failed (booking #%s, tg %s): %s", b.id, tg, e)
        return False
    finally:
        try:
            await bot.session.close()
        except Exception:
            pass


def _deadline_wall(task, tz_offset: int) -> str:
    """Дедлайн задачи как локальная настенная строка: дата для «весь день»,
    иначе 'YYYY-MM-DDTHH:MM'. Пусто, если дедлайна нет."""
    if not task or not task.deadline:
        return ""
    if getattr(task, "deadline_all_day", False):
        return task.deadline[:10]
    return _to_local_wall(task.deadline, tz_offset)


@router.callback_query(F.data.startswith("task_noremind_"))
async def task_noremind(call: CallbackQuery) -> None:
    """🔕 на карточке авто-сохранённой задачи: убрать напоминание, оставить
    дедлайн-пинг (без него задача вообще никого не напомнит)."""
    tid = call.data[len("task_noremind_"):]
    tz_offset = await _get_user_tz(call.from_user.id)
    await _repo.clear_reminder(tid)
    _remove_task_jobs(tid)
    task = await _repo.retrieve_page(tid)
    if task and task.deadline:
        await _schedule_deadline_check(
            call.message.chat.id, task.title or "Задача", _deadline_wall(task, tz_offset),
            tid, tz_offset, duration_min=task.duration_min,
        )
    body = call.message.html_text or ""
    body = _re.sub(r"🔔 Напомню:[^\n]*", "🔕 Без напоминания", body)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить", callback_data=f"task_edit_{tid}")],
        [cancel_button("❌ Отмена", f"task_undo_{tid}"),
         InlineKeyboardButton(text="📋 Подзадачи", callback_data=f"task_subtask_task_{tid}"),
         InlineKeyboardButton(text="👌 Ок", callback_data="task_ok")],
    ])
    await call.message.edit_text(body, parse_mode="HTML", reply_markup=kb)
    await call.answer("🔕 Без напоминания")


@router.callback_query(F.data.startswith("task_edit_"))
async def task_edit(call: CallbackQuery) -> None:
    """✏️ Изменить: старый confirm-режим. Сохранённая задача архивируется,
    её данные возвращаются в pending — «✅ Сохранить» создаст её заново."""
    tid = call.data[len("task_edit_"):]
    uid = call.from_user.id
    task = await _repo.retrieve_page(tid)
    if not task:
        await call.answer("Не нашла задачу.", show_alert=True)
        return
    tz_offset = await _get_user_tz(uid)
    pending = {
        "title": task.title, "category": task.category, "priority": task.priority,
        "deadline": _deadline_wall(task, tz_offset) or None,
        "reminder_time": _to_local_wall(task.reminder, tz_offset) if task.reminder else None,
        "duration_min": task.duration_min, "note": task.note, "user_id": task.user_id,
        "for_practice": False, "_tz_offset": tz_offset, "msg_id": call.message.message_id,
    }
    await _repo.set_archived(tid)
    _remove_task_jobs(tid)
    _pending_set(uid, pending)
    await _show_task_confirm(call.message, pending, uid)
    await call.answer()


@router.callback_query(F.data.startswith("task_undo_"))
async def task_undo(call: CallbackQuery) -> None:
    """❌ Отмена на карточке уже сохранённой задачи: убрать задачу и jobs."""
    tid = call.data[len("task_undo_"):]
    await _repo.set_archived(tid)
    _remove_task_jobs(tid)
    await call.message.edit_text("❌ Отмена.")
    await call.answer()


@router.callback_query(F.data == "task_cancel")
async def task_cancel(call: CallbackQuery) -> None:
    _pending_del(call.from_user.id)
    await call.message.edit_text("❌ Отмена.")
    await call.answer()

@router.callback_query(F.data == "task_ok")
async def task_ok_cb(call: CallbackQuery) -> None:
    """Кнопка «👌 Ок» — просто убрать клавиатуру."""
    await call.message.edit_reply_markup()
    await call.answer()


# task_subtask callback вынесен в core/subtasks_handler.py — общий для Nexus
# и Arcana. Регистрируется через include_router в обоих ботах.


async def _update_streak_line(uid: int, task_id: Optional[str] = None) -> str:
    """Update SQLite streak and return a formatted line (or empty string on error)."""
    try:
        from nexus.handlers.streaks import update_streak, format_streak_msg
        tz = await _get_user_tz(uid) or 3
        streak_data = await update_streak(uid, tz, source="bot_task_done", task_id=task_id)
        if streak_data:
            return "\n" + format_streak_msg(
                streak_data["streak"], streak_data["best"], streak_data.get("is_new_best", False))
    except Exception as e:
        logger.debug("streak update error: %s", e)
    return ""


_DONE_PHRASES = [
    "🎉 Кай, ты просто огонь!",
    "✨ Ты просто магия!",
    "🔥 Красавица, сделала!",
    "💅 Готово, как всегда на высоте",
    "⚡ Кай справилась!",
    "🌟 Вот это продуктивность!",
]

_SUPPORT_NOT_DONE = [
    "Ничего страшного, бывает! 💛",
    "Не корю — завтра новый день 🌅",
    "Окей, отложим. Ты всё равно молодец что трекаешь 💪",
    "Без давления — перенесём? 🤗",
    "СДВГ-мозг такой, это нормально 🧠💜",
    "Главное что помнишь о задаче! 🌟",
]

_SUPPORT_POSTPONE = [
    "Разумно! Лучше перенести чем забить 📌",
    "Ок, сдвигаем. Главное — не потерять 👌",
    "Перенесено! Напомню, не переживай 🔔",
    "Иногда отложить = правильное решение ✨",
]

_SUPPORT_WIP = [
    "Огонь, в процессе — напомню! ⚡",
    "Принято, работаем 💪 Когда пнуть снова?",
    "Ок, в процессе. Когда напомнить?",
    "Трекаем! Напомнить через сколько?",
]


@router.callback_query(F.data.startswith("task_complete_"))
async def task_complete(call: CallbackQuery) -> None:
    logger.info("task_complete callback: data=%s uid=%s", call.data, call.from_user.id)
    import random
    task_id = call.data.split("_", 2)[2]
    uid = call.from_user.id
    logger.info("task_complete: task_id=%s", task_id)

    # Проверяем повторяющаяся ли задача
    try:
        pg_task = await _repo.retrieve_page(task_id)
        repeat = pg_task.repeat if pg_task else "Нет"
        task_title = pg_task.title if pg_task else ""
    except Exception as e:
        logger.error("task_complete: failed to fetch task props: %s", e)
        repeat = "Нет"
        pg_task = None
        task_title = ""

    # Fallback: название из текста сообщения
    if not task_title:
        msg_text = call.message.text or ""
        if "Напоминание:" in msg_text:
            task_title = msg_text.split("Напоминание:")[1].strip().split("\n")[0].strip()
        elif "Дедлайн:" in msg_text:
            task_title = msg_text.split("Дедлайн:")[1].strip().split(".")[0].strip()

    await call.message.edit_reply_markup()
    await delete_task_reminder(task_id)

    if is_recurring_task(pg_task) or (repeat and repeat != "Нет"):
        # Повторяющаяся задача: различаем напоминание и дедлайн
        msg_text = call.message.text or ""
        is_deadline = "Дедлайн:" in msg_text
        has_deadline = bool(pg_task.deadline) if pg_task else False
        if is_deadline or not has_deadline:
            # Дедлайн-сообщение ИЛИ задача без дедлайна (напр. interval every_Nd) → Done + reschedule
            await _handle_recurring_deadline_done(call.message, task_id, pg_task, repeat, task_title, uid)
            await call.answer("✅ Выполнено!")
        else:
            await _handle_recurring_reminder_done(call.message, task_id, task_title, uid)
            await call.answer("👍 В процессе")
    else:
        result = await _repo.set_status(task_id, "Done")
        if result:
            _remove_task_jobs(task_id)
            phrase = random.choice(_DONE_PHRASES)
            title_line = f"\n✅ {task_title} — выполнено" if task_title else "\n✅ Выполнено"
            await call.answer("✅ Записано!")
            await react(call, "🔥")
            streak_line = await _update_streak_line(uid, task_id)
            await call.message.reply(f"{phrase}{title_line}{streak_line}")
        else:
            await call.answer("⚠️ Ошибка обновления", show_alert=True)

async def handle_reminder_reply_done(msg: Message, task_id: str, title: str = "") -> None:
    """Reply «сделано/готово/да/✅» на плашку напоминания = отметить задачу выполненной.

    Повторяющаяся задача (#376) идёт тем же путём, что кнопка и Mini App
    (``_handle_recurring_deadline_done`` → ``complete_recurring_task``): серия сдвигается, статус «In progress»,
    повторный ответ в тот же день ничего не пишет. Одноразовая закрывается как раньше (Done)."""
    import random
    from nexus.handlers.utils import react
    from core.task_reminder_msg import delete_task_reminder
    uid = msg.from_user.id
    task = None
    try:
        task = await _repo.retrieve_page(task_id)
    except Exception as e:
        logger.warning("handle_reminder_reply_done: retrieve_page failed: %s", e)
    if is_recurring_task(task):
        await delete_task_reminder(task_id)
        await react(msg, "🔥")
        await _handle_recurring_deadline_done(msg, task_id, task, task.repeat, title or task.title, uid)
        return
    result = await _repo.set_status(task_id, "Done")
    if not result:
        await msg.reply("⚠️ Ошибка обновления задачи.")
        return
    _remove_task_jobs(task_id)
    await delete_task_reminder(task_id)
    phrase = random.choice(_DONE_PHRASES)
    title_line = f"\n✅ {title} — выполнено" if title else "\n✅ Выполнено"
    streak_line = await _update_streak_line(uid, task_id)
    await react(msg, "🔥")
    await msg.reply(f"{phrase}{title_line}{streak_line}")


@router.callback_query(F.data.startswith("task_failed_"))
async def task_failed(call: CallbackQuery) -> None:
    logger.info("task_failed callback: data=%s uid=%s", call.data, call.from_user.id)
    import random
    uid = call.from_user.id
    task_id = call.data.split("_", 2)[2]
    logger.info("task_failed: task_id=%s", task_id)

    # Получаем название из сообщения (если есть)
    msg_text = call.message.text or ""
    task_title = ""
    if "Напоминание:" in msg_text:
        task_title = msg_text.split("Напоминание:")[1].strip().split("\n")[0].strip()

    _pending_set(uid, {"task_id": task_id, "action": "reschedule", "title": task_title})
    await call.message.edit_reply_markup()
    await delete_task_reminder(task_id)
    support = random.choice(_SUPPORT_NOT_DONE)
    await call.message.answer(
        f"{support}\n\n"
        "⏰ <b>Когда напомнить снова?</b>\n"
        "Примеры: <code>завтра в 10:00</code>, <code>через 2 часа</code>, <code>в понедельник</code>"
    )

@router.callback_query(F.data.startswith("task_wip_"))
async def task_wip(call: CallbackQuery) -> None:
    """Задача в процессе — статус остаётся In progress, спрашиваем когда напомнить снова."""
    import random
    uid = call.from_user.id
    task_id = call.data.split("_", 2)[2]
    logger.info("task_wip callback: task_id=%s uid=%s", task_id, uid)

    msg_text = call.message.text or ""
    task_title = ""
    if "Напоминание:" in msg_text:
        task_title = msg_text.split("Напоминание:")[1].strip().split("\n")[0].strip()
    elif "Дедлайн:" in msg_text:
        task_title = msg_text.split("Дедлайн:")[1].strip().split("\n")[0].strip()
    elif "Пропущено" in msg_text:
        # "⏰ Пропущено (25.06 в 20:00): заголовок"
        parts = msg_text.split(":", 1)
        if len(parts) > 1:
            task_title = parts[1].strip().split("\n")[0].strip()

    try:
        await _repo.set_in_progress(task_id)
    except Exception as e:
        logger.warning("task_wip: failed to set In progress: %s", e)

    _pending_set(uid, {"task_id": task_id, "action": "reschedule", "title": task_title})
    await call.message.edit_reply_markup()
    await delete_task_reminder(task_id)
    support = random.choice(_SUPPORT_WIP)
    await call.message.answer(
        f"{support}\n\n"
        "⏰ <b>Когда напомнить снова?</b>\n"
        "Примеры: <code>завтра в 10:00</code>, <code>через 2 часа</code>, <code>в понедельник</code>",
        parse_mode="HTML",
    )
    await call.answer("⏳ В процессе")


@router.callback_query(F.data.startswith("task_reschedule_"))
async def task_reschedule(call: CallbackQuery) -> None:
    logger.info("task_reschedule callback: data=%s uid=%s", call.data, call.from_user.id)
    import random
    uid = call.from_user.id
    task_id = call.data.split("_", 2)[2]
    logger.info("task_reschedule: task_id=%s", task_id)

    # Получаем название из сообщения (если есть)
    msg_text = call.message.text or ""
    task_title = ""
    if "Дедлайн:" in msg_text:
        task_title = msg_text.split("Дедлайн:")[1].strip().split("\n")[0].strip()

    _pending_set(uid, {"task_id": task_id, "action": "reschedule", "title": task_title})
    await call.message.edit_reply_markup()
    support = random.choice(_SUPPORT_POSTPONE)
    await call.message.answer(
        f"{support}\n\n"
        "⏰ <b>Когда напомнить снова?</b>\n"
        "Примеры: <code>завтра в 10:00</code>, <code>через 2 часа</code>, <code>в понедельник</code>"
    )

async def _update_notion_on_reschedule(task_id: str, new_reminder: str, tz_offset: int) -> None:
    """Update Notion reminder (and deadline if needed) when user reschedules.

    If the new reminder date is after the current deadline, push
    the deadline forward to match (otherwise Notion shows overdue).
    """
    try:
        page = await _repo.retrieve_page(task_id)
        if not page:
            logger.warning("_update_notion_on_reschedule: task not found %s", task_id)
            return

        update: dict = {"Напоминание": _date_with_tz(new_reminder, tz_offset)}

        # Если новое напоминание позже текущего дедлайна — сдвигаем дедлайн
        deadline_start = page.deadline
        if deadline_start:
            new_rem_date = new_reminder[:10]
            old_dl_date = deadline_start[:10]
            if new_rem_date > old_dl_date:
                # Сдвигаем дедлайн на дату нового напоминания
                new_dl = new_rem_date
                if "T" in new_reminder:
                    new_dl = new_reminder  # сохраняем время если есть
                update["Дедлайн"] = _date_with_tz(new_dl, tz_offset)
                logger.info("_update_notion_on_reschedule: deadline moved %s → %s", old_dl_date, new_dl)

        await _repo.set_props(task_id, update)
        logger.info("_update_notion_on_reschedule: updated task %s reminder=%s", task_id[:8], new_reminder)
    except Exception as e:
        logger.error("_update_notion_on_reschedule error: %s", e)


async def _fired_reminder_wall(task_id: str, page, tz_offset: int) -> str:
    """Локальное время сработавшего напоминания (из SQLite), если в PG напоминания уже нет; иначе ''.
    Живое напоминание в PG всегда главнее (его могли поставить заново после срабатывания)."""
    if not task_id or (page is not None and getattr(page, "reminder", "")):
        return ""
    try:
        iso = await get_fired_reminder(task_id)
        return _to_local_wall(iso, tz_offset) if iso else ""
    except Exception as e:
        logger.warning("_fired_reminder_wall failed for %s: %s", task_id, e)
        return ""


def _deadline_shift_for_reminder(page, tz_offset: int, new_reminder: str, old_rem_wall: str = "") -> Optional[str]:
    """Новый дедлайн ('YYYY-MM-DDTHH:MM'), если перенос напоминания должен утащить его за собой.

    Правило: у задачи есть И старое напоминание, И дедлайн со временем → дедлайн сдвигается
    на ту же дельту (new_reminder − old_reminder). «Старое» напоминание — живое из PG, а если оно
    уже сработало и очищено — время сработавшего (old_rem_wall, см. _fired_reminder_wall). Дедлайн
    «на весь день» и задача без старого напоминания дедлайн не двигают (там работает только
    _update_notion_on_reschedule: «новое напоминание позже даты дедлайна»). Перенос в прошлое
    дедлайн тоже не двигает."""
    try:
        if not page or not page.deadline or getattr(page, "deadline_all_day", False):
            return None
        old_rem = _to_local_wall(page.reminder, tz_offset) if page.reminder else (old_rem_wall or "")
        old_dl = _deadline_wall(page, tz_offset)
        if not old_rem or "T" not in (old_dl or "") or not _is_future_dt(new_reminder, tz_offset):
            return None
        delta = _wall_dt(new_reminder) - _wall_dt(old_rem)
        if not delta:
            return None
        return (_wall_dt(old_dl) + delta).strftime("%Y-%m-%dT%H:%M")
    except Exception:
        return None


def _reminder_shift_line(mv: "_DeadlineMove", title: str) -> str:
    """«✅ Напоминание → … · 📌 Дедлайн → …» (+ « · 🗓 Бронь тоже перенесена»)."""
    line = f"✅ {_html_escape(title, quote=False)}: напомню {_say(mv.new_rem or '')}, дедлайн {_say(mv.new_iso)}"
    if mv.booking_moved:
        line += " · 🗓 Бронь тоже перенесена"
    if mv.notify_warn:
        line += f"\n{mv.notify_warn}"
    return line


async def _reschedule_reminder_with_deadline(chat_id: int, task_id: str, title: str, new_reminder: str,
                                             tz_offset: int, page=None,
                                             old_rem_wall: Optional[str] = None) -> Optional[str]:
    """Перенос напоминания, который сдвигает и дедлайн (и бронь Зари) на ту же дельту.

    Всё делает _move_deadline (напоминание на ту же дельту = ровно new_reminder, jobs,
    бронь) — поэтому вызывающий в этом случае НЕ зовёт _schedule_reminder и
    _update_notion_on_reschedule (иначе двойной сдвиг/перезапись). Возвращает строку ответа;
    None — условия сдвига не выполнены, вызывающий делает обычный перенос напоминания."""
    if page is None:
        try:
            page = await _repo.retrieve_page(task_id)
        except Exception as e:
            logger.warning("_reschedule_reminder_with_deadline: retrieve_page failed: %s", e)
            return None
    fired = old_rem_wall if old_rem_wall is not None else await _fired_reminder_wall(task_id, page, tz_offset)
    new_dl = _deadline_shift_for_reminder(page, tz_offset, new_reminder, fired)
    if not new_dl:
        return None
    mv = await _move_deadline(chat_id, page, task_id, title, new_dl, tz_offset, old_rem_wall=fired)
    try:
        await delete_fired_reminder(task_id)                  # использована: следующая отложка считает от нового напоминания
    except Exception as e:
        logger.warning("delete_fired_reminder failed for %s: %s", task_id, e)
    return _reminder_shift_line(mv, title)


def _is_future_dt(dt_str: str, tz_offset: int) -> bool:
    """True если dt_str (YYYY-MM-DD[THH:MM]) в будущем относительно now(tz).

    Anti-loop guard: перенос в прошлое заставит _schedule_reminder сработать
    мгновенно (missed ≤ 120с) → напоминание всплывёт снова → петля."""
    try:
        dt_str = _ensure_datetime(dt_str)
        dt = datetime.strptime(dt_str, "%Y-%m-%dT%H:%M").replace(
            tzinfo=timezone(timedelta(hours=tz_offset))
        )
        return dt > datetime.now(timezone(timedelta(hours=tz_offset)))
    except Exception:
        return True  # не блокируем при ошибке парсинга


async def handle_reminder_reply_reschedule(
    message: Message, task_id: str, title: str
) -> None:
    """Reply на плашку напоминания = перенос (как «❌ Не сделал» → время).

    Выставляет pending reschedule и переиспользует общий пайплайн переноса,
    чтобы reply «напомни в 19» / «в 19» парсился так же, как ручной ввод."""
    _pending_set(message.from_user.id, {
        "task_id": task_id, "action": "reschedule", "title": title or "",
    })
    await handle_reschedule_reminder(message)


async def maybe_handle_reschedule_pending(message: Message, text: Optional[str] = None) -> bool:
    """Единая точка входа: если для юзера открыт reschedule-pending («когда
    напомнить снова?» после WIP/Failed/Перенести), обработать ЛЮБОЙ входящий
    текст (набранный, из голосового, из подписи к фото) как ответ на него.

    `text` — переопределить `message.text` (для голосовых, где транскрипт
    лежит отдельно, а `message.text` пустой).

    Раньше эту проверку делал только `handle_text` — голосовые и подписи к
    фото шли прямиком в `process_text`/classify мимо pending, и ответ на
    «когда напомнить?» создавал новую задачу вместо переноса (баг с реплаем,
    #170 и повторы). Общая функция — чтобы не плодить параллельную
    реализацию одной и той же проверки («Параллельная реализация = БАГ»)."""
    pending = _pending_get(message.from_user.id)
    if not pending or pending.get("action") != "reschedule":
        return False
    # Реакцию ставит сама handle_reschedule_reminder (⚡ на перенос, 💔 на
    # отмену, никакой — если дату не удалось распознать и ждём повторный
    # ввод) — дублирующий react() здесь затирал 💔 на ⚡ и подсвечивал ⚡
    # даже на «не смог распарсить дату».
    await handle_reschedule_reminder(message, text=text)
    return True


_CANCEL_INTENT_WORDS = {
    "отмени", "отменить", "отмена", "отменил", "отменила", "отменили", "отмените",
    "удали", "убери", "cancel",
}


def _is_cancel_intent(text: Optional[str]) -> bool:
    """Похоже ли ответ на «когда напомнить снова?» на «отмени задачу», а не на дату."""
    if not text:
        return False
    words = {w.strip(".,!?;:—–\"'").lower() for w in text.split()}
    return bool(words & _CANCEL_INTENT_WORDS)


async def handle_reschedule_reminder(message: Message, text: Optional[str] = None) -> None:
    """Обработка переноса напоминания."""
    from core.config import config
    from core.layout import maybe_convert
    uid = message.from_user.id
    pending = _pending_get(uid)

    if not pending or pending.get("action") != "reschedule":
        return

    task_id = pending.get("task_id")
    if not task_id:
        return

    try:
        # Получить название из PG если нет в pending
        task_title = pending.get("title") or f"Задача #{task_id}"
        if not pending.get("title"):
            try:
                pg_page = await _repo.retrieve_page(task_id)
                if pg_page:
                    task_title = pg_page.title
            except Exception:
                pass

        text = maybe_convert(text if text is not None else message.text)
        tz_offset, tz_label = await _get_effective_tz(uid, text)

        # Вместо даты пользователь просит отменить задачу целиком —
        # не пытаемся парсить это как время, а сразу архивируем.
        if _is_cancel_intent(text):
            await _repo.set_archived(task_id)
            if _scheduler:
                for prefix in ("reminder_", "deadline_"):
                    try:
                        _scheduler.remove_job(f"{prefix}{task_id}")
                        logger.info("Cancelled %s job: %s%s", prefix.rstrip("_"), prefix, task_id)
                    except Exception:
                        pass
            _pending_del(uid)
            await react(message, "💔")
            await message.answer(f"🗑️ Задача «{task_title}» отменена")
            return

        # Быстрый парсер для "через N мин/часов/дней"
        relative = _parse_relative_time(text, tz_offset)
        if relative:
            logger.info("handle_reschedule_reminder: relative time parsed locally: %s", relative)
            shifted = await _reschedule_reminder_with_deadline(message.chat.id, task_id, task_title, relative, tz_offset)
            if shifted is None:
                await _schedule_reminder(message.chat.id, task_title, relative, task_id, tz_offset)
                await _update_notion_on_reschedule(task_id, relative, tz_offset)
            _pending_del(uid)
            await react(message, "⚡")
            await message.answer(shifted or f"✅ {_html_escape(task_title, quote=False)}: напомню {_say(relative)}")
            return

        reminder_time = wall_from_reply(text, tz_offset) or await _haiku_parse_reminder_dt(text, tz_offset, tz_label)

        if reminder_time:
            # Anti-loop: перенос в прошлое сработает мгновенно → петля. Переспросить,
            # pending НЕ удаляем — следующее сообщение повторит попытку.
            if not _is_future_dt(reminder_time, tz_offset):
                await message.answer(
                    "⏰ Это время уже прошло. Укажи будущее:\n"
                    "<code>в 19:00</code>, <code>завтра в 10:00</code>, <code>через 2 часа</code>",
                    parse_mode="HTML",
                )
                return
            shifted = await _reschedule_reminder_with_deadline(message.chat.id, task_id, task_title, reminder_time, tz_offset)
            if shifted is None:
                await _schedule_reminder(message.chat.id, task_title, reminder_time, task_id, tz_offset)
                await _update_notion_on_reschedule(task_id, reminder_time, tz_offset)
            _pending_del(uid)
            await react(message, "⚡")
            await message.answer(shifted or f"✅ {_html_escape(task_title, quote=False)}: напомню {_say(reminder_time)}")
        else:
            await message.answer("❌ Не смог парсить дату. Попробуй ещё раз")
    except Exception as e:
        logger.error("handle_reschedule error: %s", e)
        await message.answer("⚠️ Ошибка при обработке")

# ── Save task ──────────────────────────────────────────────────────────────────

async def _do_save_task(message: Message, data: dict, chat_id: int = None, uid: int = 0) -> None:
    from core.config import config
    from nexus.repos.pg_tasks_repo import (
        _match_code, _priority_id, _category_id, _ensure_lookups,
    )
    # #26x: если дедлайн/напоминание парсились по tz-override из текста
    # сообщения (перелёты — "13:00 мск" пока сама ещё в другом поясе), этот
    # же offset нужно использовать при финальном крепеже tz к времени —
    # иначе повторный запрос СОХРАНЁННОГО tz здесь молча откатит override.
    tz_offset = data.get("_tz_offset")
    if tz_offset is None:
        tz_offset = await _get_user_tz(uid)
    await asyncio.to_thread(_ensure_lookups)
    real_priority = _match_code(_priority_id, data.get("priority") or "Важно", "🟡 Важно")
    real_category = _match_code(_category_id, data.get("category") or "💳 Прочее", "💳 Прочее")
    user_id = data.get("user_id", "")

    props = {
        "Задача":    _title(data["title"]),
        "Статус":    {"status": {"name": "Not started"}},
        "Приоритет": _select(real_priority or "🟡 Важно"),
        "Категория": _select(real_category or "💳 Прочее"),
    }
    if data.get("deadline"):
        props["Дедлайн"] = _date_with_tz(data["deadline"], tz_offset)
    if data.get("reminder_time"):
        props["Напоминание"] = _date_with_tz(data["reminder_time"], tz_offset)
    if data.get("duration_min"):
        props["Длительность"] = _number(data["duration_min"])
    note = (data.get("note") or "").strip()
    if note:
        props["Заметка"] = _text(note)
    if user_id:
        props["🪪 Пользователи"] = _relation(user_id)

    result = await _repo.create(config.nexus.db_tasks, props)
    if not result:
        await message.answer("⚠️ Ошибка записи в PG.")
        return

    # Запоминаем последнюю созданную запись для контекстного редактирования
    last_record_set(uid, "task", result)
    _last_task_set(uid, result)  # окно для уточнений (TTL 10 мин, потолок 30)

    # Сохраняем поля повторения если задача повторяющаяся
    _repeat = data.get("repeat") or "Нет"
    if _repeat and _repeat != "Нет":
        await _repo.set_repeat_fields(result, _repeat, data.get("day_of_week"), data.get("repeat_time"))

    # Планируем напоминание и дедлайн
    cid = chat_id or message.chat.id

    has_reminder = bool(data.get("reminder_time"))
    if has_reminder:
        logger.info("_do_save_task: scheduling reminder task_id=%s repeat=%s reminder=%s",
                     result[:8], data.get("repeat", "Нет"), data["reminder_time"])
        await _schedule_reminder(cid, data["title"], data["reminder_time"], result, tz_offset)

    if data.get("deadline") and not has_reminder:
        deadline = data["deadline"]
        if "T" not in deadline:
            deadline = deadline + "T09:00"
        logger.info("_do_save_task: scheduling deadline task_id=%s deadline=%s", result[:8], deadline)
        await _schedule_deadline_check(cid, data["title"], deadline, result, tz_offset,
                                        duration_min=data.get("duration_min"))

    deadline_display = _say(data.get("deadline") or "без даты")
    reminder_display = _say(data.get("reminder_time") or "")

    repeat_line = ""
    _repeat = data.get("repeat") or "Нет"
    if _repeat and _repeat != "Нет":
        _rtime_raw = data.get("repeat_time") or ""
        _rtime_clean, _ivl = _parse_repeat_time(_rtime_raw)
        if _ivl > 1:
            repeat_parts = [_interval_label(_ivl)]
        else:
            repeat_parts = [_repeat]
        _dow = data.get("day_of_week") or ""
        if _dow:
            repeat_parts.append(_dow)
        if _rtime_clean and _rtime_clean != "09:00":
            repeat_parts.append(f"в {_rtime_clean}")
        elif _rtime_raw and "|" not in _rtime_raw:
            repeat_parts.append(f"в {_rtime_raw}")
        repeat_line = f"\n🔄 Повтор: {' '.join(repeat_parts)}"

    note_line = f"\n📝 Заметка: {note}" if note else ""
    duration_line = f"\n⏱ Длительность: {format_duration(data['duration_min'])}" if data.get("duration_min") else ""

    msg_id = data.get("msg_id")
    _auto = bool(data.get("_auto_reminder"))
    if _auto:
        _rem_line = f"🔔 Напомню: {reminder_display}" if reminder_display else "🔔 Без напоминания"
    else:
        _rem_line = f"🔔 Напоминание: {reminder_display}"
    text_content = (
        f"⚡ <b>Задача создана!</b>\n"
        f"📌 {data['title']}\n"
        f"🏷 {real_category} · {_priority_display(real_priority)}\n"
        f"📅 Дедлайн: {deadline_display}\n"
        f"{_rem_line}{duration_line}{repeat_line}{note_line}"
    )

    # Inline-кнопки: предложить разбить на подзадачи
    _rel = "task"
    _tid = result
    _subtask_btn = InlineKeyboardButton(text="📋 Подзадачи", callback_data=f"task_subtask_{_rel}_{_tid}")
    if _auto:
        _first_row = [InlineKeyboardButton(text="✏️ Изменить", callback_data=f"task_edit_{_tid}")]
        if reminder_display:
            _first_row.insert(0, InlineKeyboardButton(text="🔕 Без напоминания", callback_data=f"task_noremind_{_tid}"))
        _suggest_kb = InlineKeyboardMarkup(inline_keyboard=[
            _first_row,
            [cancel_button("❌ Отмена", f"task_undo_{_tid}"), _subtask_btn,
             InlineKeyboardButton(text="👌 Ок", callback_data="task_ok")],
        ])
    else:
        _suggest_kb = InlineKeyboardMarkup(inline_keyboard=[[
            _subtask_btn,
            InlineKeyboardButton(text="👌 Ок", callback_data="task_ok"),
        ]])

    await react(message, "⚡")

    # Редактируем старое сообщение вместо создания нового
    confirm_msg = None
    if msg_id:
        try:
            confirm_msg = await message.bot.edit_message_text(
                chat_id=message.chat.id,
                message_id=msg_id,
                text=text_content,
                parse_mode="HTML",
                reply_markup=_suggest_kb,
            )
        except Exception as e:
            logger.warning("edit_message error: %s, fallback to answer", e)
            confirm_msg = await message.answer(text_content, parse_mode="HTML", reply_markup=_suggest_kb)
    else:
        confirm_msg = await message.answer(text_content, parse_mode="HTML", reply_markup=_suggest_kb)

    # Регистрируем плашку "Задача создана" в message_pages, чтобы reply на неё
    # ("перенеси на среду", "смени приоритет на срочно" и т.д.) шёл через
    # handle_reply_update вместо того чтобы проваливаться в общий classify(),
    # который не понимает контекст задачи и возвращает {"type":"unknown"}.
    _confirm_msg_id = getattr(confirm_msg, "message_id", None) or msg_id
    if _confirm_msg_id:
        try:
            from core.message_pages import save_message_page
            await save_message_page(
                chat_id=message.chat.id,
                message_id=_confirm_msg_id,
                page_id=result,
                page_type="task",
                bot="nexus",
            )
        except Exception as e:
            logger.warning("save_message_page failed for task %s: %s", result[:8], e)

    try:
        from nexus.handlers.memory import suggest_memory
        import re as _re
        title = data.get("title", "")
        priority = data.get("priority") or ""

        # Smart recall: ищем в памяти по объекту покупки
        _purchase_match = _re.match(
            r"^\s*(купить|купи|заказать|закажи|поесть|съесть|приготовить|покормить)\s+(.+)",
            title, _re.IGNORECASE,
        )
        _recall_shown = False
        if _purchase_match:
            from core.memory import recall_from_memory
            _obj = _purchase_match.group(2).strip()
            _fact = await recall_from_memory(_obj, user_id=data.get("user_id", ""))
            if _fact:
                await message.answer(f"💡 <i>{_fact} — как обычно?</i>")
                _recall_shown = True

        # Auto-suggest: только после 3+ повторений И только для Срочно/Важно
        _is_high_priority = ("Срочно" in priority or "Важно" in priority)
        _is_routine = bool(_re.match(r"^\s*(купить|купи|заказать|закажи|выкинуть|убрать|погладить|помыть|постирать|протереть|вынести|выбросить|поесть|съесть|приготовить|сварить|разогреть|покормить)\s+", title, _re.IGNORECASE))
        _routine_cats = ("🍜 Продукты",)
        _is_routine = _is_routine or data.get("category", "") in _routine_cats
        _uid = uid or message.from_user.id   # у callback-сообщения from_user — бот
        _norm_title = title.strip().lower()
        if _norm_title:
            _autosuggest_counts[_uid][_norm_title] += 1
        _repeat_count = _autosuggest_counts[_uid].get(_norm_title, 0)
        if (title and title.strip() and _is_high_priority and not _is_routine
                and not _recall_shown and _repeat_count >= _AUTOSUGGEST_MIN_REPEATS):
            await suggest_memory(message, title.strip(), data.get("user_id", ""))
        nudge = await _check_procrastination_nudge(
            data.get("title", ""),
            deadline=data.get("deadline") or "",
            reminder_time=data.get("reminder_time") or "",
        )
        if nudge:
            await message.answer(nudge)
    except Exception as e:
        logger.debug("auto_suggest skip: %s", e)

# ── Задача из кнопки («Задача» после неясного текста) ──────────────────────────

_TASK_PICK_DEFAULTS = {"category": "💳 Прочее", "priority": "Важно"}


def _fill_missing_date(when: dict, now: datetime) -> dict:
    """Только время без даты («в 15») → сегодня, если оно ещё впереди, иначе завтра."""
    if when.get("date") or not when.get("time"):
        return when
    hh, mm = int(when["time"][:2]), int(when["time"][3:5])
    run = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    when["date"] = (run if run > now else run + timedelta(days=1)).strftime("%Y-%m-%d")
    return when


async def create_task_from_text(
    message: Message,
    text: str,
    *,
    uid: int,
    user_id: str = "",
) -> None:
    """Создать задачу из сырого текста кнопки «Задача» (``unk_task``, ``arcana_choice_no``) (#373).

    ЕДИНЫЙ путь сохранения (``_do_save_task``): дата и время — из ``parse_when`` без LLM;
    «Напомни …» = напоминание, всё остальное с датой = дедлайн. Из названия убирается только
    распознанный хвост с датой. Молча не теряем ничего:
      * «напомни» + дата без времени → спрашиваем время;
      * «напомни», но дату не поняли или она уже прошла → спрашиваем, когда;
      * дедлайн без времени сохраняется «на весь день» (как в основном потоке).
    ``message`` — сообщение с кнопками (его редактируем), поэтому ``uid`` берётся снаружи:
    у ``query.message.from_user`` это бот."""
    from core.date_extract import apply_daypart, strip_when_text

    text = (text or "").strip()
    tz_offset, _tz_label = await _get_effective_tz(uid, text)
    now = datetime.now(timezone(timedelta(hours=tz_offset)))
    has_remind = _has_remind_word(text)
    when = _parse_when(text, tz_offset, now)
    when["time"] = apply_daypart(text, when["time"])
    recognized = bool(when["date"] or when["time"])
    when = _fill_missing_date(when, now)
    title = (strip_when_text(text) if (recognized or has_remind) else text) or text

    data: dict = {
        "title": title, "category": _TASK_PICK_DEFAULTS["category"],
        "priority": _TASK_PICK_DEFAULTS["priority"], "user_id": user_id,
        "for_practice": False, "_tz_offset": tz_offset, "msg_id": message.message_id,
    }
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[[cancel_button("❌ Отмена", "task_cancel")]])

    async def _ask(body: str, flag: str) -> None:
        data[flag] = True
        await message.edit_text(
            f"📌 <b>{_html_escape(title)}</b>\n\n{body}", parse_mode="HTML", reply_markup=cancel_kb)
        _pending_set(uid, data)

    if has_remind:
        if not when["date"]:
            await _ask("<b>⏰ Когда напомнить?</b>\nПримеры: <code>завтра в 10:00</code>, "
                       "<code>через 2 часа</code>, <code>в пятницу в 15</code>", "_awaiting_combined")
            return
        if not when["time"]:
            data["reminder_time"] = when["date"]
            await _ask("<b>⏰ В какое время напомнить?</b>\nПримеры: <code>в 10:00</code>, "
                       "<code>в 18:30</code>, <code>через 2 часа</code>", "_awaiting_reminder_time")
            return
        reminder = f"{when['date']}T{when['time']}"
        if datetime.strptime(reminder, "%Y-%m-%dT%H:%M").replace(tzinfo=now.tzinfo) <= now:
            await _ask("<b>⏰ Это время уже прошло — когда напомнить?</b>\nПримеры: "
                       "<code>завтра в 10:00</code>, <code>через 2 часа</code>", "_awaiting_combined")
            return
        data["reminder_time"] = reminder
    elif when["date"]:
        deadline = f"{when['date']}T{when['time']}" if when["time"] else when["date"]
        data["deadline"] = deadline
        auto = _default_reminder(deadline, tz_offset)
        if auto:
            data["reminder_time"] = auto
        data["_auto_reminder"] = True
    else:
        data["_auto_reminder"] = True    # без даты: «🔔 Без напоминания», правка — кнопками/ответом

    await _do_save_task(message, data, chat_id=message.chat.id, uid=uid)


# ── Task done (fuzzy) ──────────────────────────────────────────────────────────

_DONE_STOP_WORDS = {
    "сделала", "сделал", "сделано", "выполнила", "выполнил", "выполнено",
    "закончила", "закончил", "завершила", "завершил", "готово", "готова",
    "позвонила", "позвонил", "написала", "написал", "отправила", "отправил",
    "забрала", "забрал", "купила", "купил", "отметь", "выполненным",
    "сходила", "сходил", "съездила", "съездил", "заехала", "заехал",
    "зашла", "зашёл", "зашел", "сгоняла", "смоталась", "сдала", "оплатила",
    "уже", "я", "и", "в", "на", "к", "за",
}


def _hint_words(text: str):
    """Извлечь значимые слова из фразы (без стоп-слов и коротких).

    #94-класс: порог был >2 и ронял двухбуквенные значимые хинты
    ("лу", "1С") в пустой набор → всюду score=0 → «не нашёл» при точном
    совпадении. Предлоги длиной 1-2 буквы уже в _DONE_STOP_WORDS, так что
    >=2 не открывает дорогу мусору.
    """
    result = set()
    for w in text.lower().split():
        w_clean = w.strip(".,!?;:—–\"'")
        if w_clean and w_clean not in _DONE_STOP_WORDS and len(w_clean) >= 2:
            result.add(w_clean)
    return result


def _task_score(task_title: str, hint_words) -> int:
    """Сколько слов из hint_words есть в title задачи."""
    if not hint_words:
        return 0
    title_low = task_title.lower()
    return sum(1 for w in hint_words if w in title_low)


async def find_task_matches_for_finance(text: str, user_id: str, limit: int = 3):
    """Открытые задачи, чьё название пересекается словами с text — линковка
    трата/доход ↔ задача (issue: «продала телевизор 4000» должен предложить
    закрыть задачу «продать телевизор», а не тихо записать деньги отдельно).
    Используется классификатором для kind in (expense, income). Возвращает
    [(task_id, title), ...] по убыванию скора, максимум limit штук."""
    hint_words = _hint_words(text)
    if not hint_words:
        return []
    tasks = await _repo.active(user_id=user_id)
    scored = []
    for t in tasks:
        title = t.title
        if not title:
            continue
        score = _task_score(title, hint_words)
        if score > 0:
            scored.append((score, t.id, title))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [(tid, title) for _, tid, title in scored[:limit]]


_QUESTION_NOISE_RE = _re.compile(
    r"\b(?:а|скажи|подскажи|стоит|есть|была|будет|висит|заведена|создана|поставлена|"
    r"стояла|лежит|ли|у|меня|мне|задач\w*|напоминани\w*|напоминалк\w*|дедлайн\w*|"
    r"про|по|о|об|такая|какая|вообще)\b",
    _re.IGNORECASE,
)


async def handle_task_question(message: Message, text: str, user_id: str = "") -> None:
    """Вопрос «стоит ли у меня задача X» → поиск по активным задачам.

    Ничего не создаёт и не меняет: только отвечает списком найденного."""
    uid = message.from_user.id
    tz_offset = await _get_user_tz(uid)
    query = _QUESTION_NOISE_RE.sub(" ", text or "").strip(" ?!.,")
    hint_words = _hint_words(query)
    if not hint_words:
        await message.answer("🔍 Про какую задачу спрашиваешь? Назови пару слов из названия.")
        return

    tasks = await _repo.active(user_id=user_id)
    scored = []
    for t in tasks:
        if not t.title:
            continue
        score = _task_score(t.title, hint_words)
        if score > 0:
            scored.append((score, t))
    if not scored:
        await message.answer(f"🔍 Среди активных задач не нашла: «{query[:60]}»")
        return

    scored.sort(key=lambda x: x[0], reverse=True)
    lines = ["✅ Да, есть:"]
    for _, t in scored[:5]:
        parts = [f"• {t.title}"]
        dl = _deadline_wall(t, tz_offset)
        if dl:
            parts.append(f"📅 {dl.replace('T', ' ')}")
        if t.reminder:
            parts.append(f"🔔 {_to_local_wall(t.reminder, tz_offset).replace('T', ' ')}")
        lines.append(" · ".join(parts))
    await message.answer("\n".join(lines))


_CANCEL_STOP_WORDS = {
    "отмени", "отменить", "отмена", "отменил", "отменила", "отменили",
    "отмените", "сними", "снять", "удали", "убери", "задачу", "задачи", "задач",
}


async def _cancel_linked_booking(task_id: str) -> str:
    """Задача отменена → слинкованная бронь cancelled_by_owner + DM другу от
    Зари. Возвращает хвост для ответа Кай ('' если брони нет). Не бросает."""
    try:
        from core.booking.repo import get_booking_by_link, set_booking_status
        from core.booking.tables import BLOCKING_BOOKING_STATUSES
        from zarya.formatting import slot_label
        b = await get_booking_by_link(nexus_task_id=task_id)
        if not b or b.status not in BLOCKING_BOOKING_STATUSES:
            return ""
        await set_booking_status(b.id, "cancelled_by_owner")
        when = slot_label(b.start_at, hours=b.hours or 1)
        extra = "\n🗓 Бронь тоже отменена"
        if await _notify_friend_via_zarya(b, f"❌ Кай отменила встречу {when} (МСК). Извини!") is False:
            extra += f"\n⚠️ не смогла уведомить {b.requester_name or 'друга'}"
        return extra
    except Exception as e:
        logger.warning("_cancel_linked_booking failed for task %s: %s", task_id, e)
        return ""


async def handle_task_cancel(message: Message, task_hint: str, user_id: str = "") -> None:
    """Найти активную задачу по ключевым словам и отменить (статус Archived)."""
    # Убираем стоп-слова отмены из hint
    cancel_words = set()
    for w in task_hint.lower().split():
        w_clean = w.strip(".,!?;:—–\"'")
        if w_clean and w_clean not in _CANCEL_STOP_WORDS and len(w_clean) >= 2:
            cancel_words.add(w_clean)

    if not cancel_words:
        await message.answer("⚠️ Укажи какую задачу отменить. Например: «отмени задачу написать Нюше»")
        return

    tasks = await _repo.active(user_id=user_id)
    if not tasks:
        await message.answer("📭 Нет активных задач.")
        return

    scored = []
    for t in tasks:
        title = t.title
        if not title:
            continue
        score = _task_score(title, cancel_words)
        if score > 0:
            scored.append((score, title, t.id))

    if not scored:
        await message.answer(f"🔍 Не нашёл задачу по: «{task_hint[:60]}»\nПроверь активные: /tasks")
        return

    scored.sort(key=lambda x: x[0], reverse=True)

    # Неоднозначность: несколько задач с одинаковым лучшим скором. Отмена
    # деструктивна (Archived) — не отменяем вслепую первую попавшуюся, а просим уточнить.
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        tied = [s for s in scored if s[0] == scored[0][0]][:5]
        listed = "\n".join(f"  • {t}" for _, t, _ in tied)
        await message.answer(
            "🔍 Нашёл несколько подходящих задач — уточни какую отменить:\n"
            f"{listed}"
        )
        return

    _, title, task_id = scored[0]

    try:
        await _repo.set_archived(task_id)
        await delete_task_reminder(task_id)
        # Удаляем scheduler jobs
        if _scheduler:
            for prefix in ("reminder_", "deadline_"):
                try:
                    _scheduler.remove_job(f"{prefix}{task_id}")
                    logger.info("Cancelled %s job: %s%s", prefix.rstrip("_"), prefix, task_id)
                except Exception:
                    pass
        extra = await _cancel_linked_booking(task_id)
        await message.answer(f"🗑️ Задача «{title}» отменена{extra}")
    except Exception as e:
        logger.error("handle_task_cancel error: %s", e)
        await message.answer("⚠️ Ошибка при отмене задачи.")


async def _expense_from_note_on_done(message: Message, task, uid: int,
                                     user_id: str = "") -> None:
    """Отложенная трата: если у выполненной задачи есть заметка с суммой —
    создаём реальную finance-транзакцию (💸 Расход) в день выполнения и явно
    сообщаем об этом. Без суммы в заметке — ничего не делаем, закрытие задачи
    не блокируем.
    """
    note = (getattr(task, "note", "") or "").strip()
    if not note:
        return
    notion_uid = (getattr(task, "user_id", "") or "") or user_id
    try:
        from nexus.handlers.finance import expense_from_task_note
        res = await expense_from_task_note(note, user_id=notion_uid, uid=uid)
    except Exception as e:
        logger.error("_expense_from_note_on_done: %s", e)
        return
    if res:
        desc, amount, _cat = res
        await message.answer(f"📤 Записал расход: {amount:,.0f}₽ — {desc}")


async def handle_task_done(message: Message, task_hint: str, user_id: str = "") -> None:
    """Найти активную задачу по ключевым словам и отметить выполненной."""
    import random
    uid = message.from_user.id
    hint_words = _hint_words(task_hint)
    if not hint_words:
        await message.answer("⚠️ Не понял о какой задаче речь. Напиши точнее.")
        return

    tasks = await _repo.active(user_id=user_id)
    if not tasks:
        await message.answer("📭 Нет активных задач.")
        return

    # Оценить каждую задачу (сохраняем Task для проверки повтора)
    scored = []
    for t in tasks:
        title = t.title
        if not title:
            continue
        score = _task_score(title, hint_words)
        if score > 0:
            scored.append((score, title, t.id, t))

    if not scored:
        await message.answer(
            f"🔍 Не нашёл задачу по: «{task_hint[:60]}»\n"
            f"Проверь активные задачи: /tasks"
        )
        return

    scored.sort(key=lambda x: x[0], reverse=True)

    # Единственный хороший матч — отметить сразу
    if len(scored) == 1 or scored[0][0] > scored[1][0]:
        _, title, task_id, task = scored[0]
        repeat = task.repeat
        repeat_time = task.repeat_time
        if is_recurring_task(task):
            await _handle_recurring_deadline_done(message, task_id, task, repeat, title, uid)
            return
        result = await _repo.set_status(task_id, "Done")
        if result:
            _remove_task_jobs(task_id)
            phrase = random.choice(_DONE_PHRASES)
            streak_line = await _update_streak_line(uid, task_id)
            await message.answer(f"{phrase}\n✅ {title} — выполнено{streak_line}")
            await _expense_from_note_on_done(message, task, uid, user_id)
        else:
            await message.answer("⚠️ Ошибка обновления в Notion.")
        return

    # Несколько одинаковых матчей — мультиселект (до 5)
    top = scored[:5]
    _done_multi_tasks[uid] = top
    _done_multi_selected[uid] = set()
    await message.answer(
        "🔍 Нашёл несколько подходящих задач. Выбери нужные и нажми ✅ Готово:",
        reply_markup=_done_multi_kb(uid),
    )


@router.callback_query(F.data.startswith("task_done_select_"))
async def task_done_select(call: CallbackQuery) -> None:
    logger.info("task_done_select callback: data=%s uid=%s", call.data, call.from_user.id)
    import random
    task_id = call.data[len("task_done_select_"):]
    uid = call.from_user.id
    logger.info("task_done_select: task_id=%s", task_id)

    # Получить Task чтобы проверить повтор
    repeat = "Нет"
    repeat_time = ""
    sel_task = None
    title_text = ""
    try:
        sel_task = await _repo.retrieve_page(task_id)
        if sel_task:
            repeat = sel_task.repeat
            repeat_time = sel_task.repeat_time
            title_text = sel_task.title
    except Exception as e:
        logger.warning("task_done_select: не удалось получить task: %s", e)

    await call.message.edit_reply_markup()

    if is_recurring_task(sel_task) or (repeat and repeat != "Нет") or repeat_time:
        await call.answer("✅ Выполнено!")
        await _handle_recurring_deadline_done(call.message, task_id, sel_task, repeat, title_text, uid)
        return

    result = await _repo.set_status(task_id, "Done")
    if result:
        _remove_task_jobs(task_id)
        phrase = random.choice(_DONE_PHRASES)
        streak_line = await _update_streak_line(uid, task_id)
        await call.answer("✅ Записано!")
        await call.message.reply(phrase + "\n✅ Выполнено" + streak_line)
        if sel_task:
            await _expense_from_note_on_done(call.message, sel_task, uid)
    else:
        await call.answer("⚠️ Ошибка обновления", show_alert=True)


@router.callback_query(F.data.startswith("done_multi_toggle:"))
async def cb_done_multi_toggle(call: CallbackQuery) -> None:
    await call.answer()
    uid = call.from_user.id
    task_id = call.data.split(":", 1)[1]
    selected = _done_multi_selected.setdefault(uid, set())
    selected.discard(task_id) if task_id in selected else selected.add(task_id)
    if not _done_multi_tasks.get(uid):
        await call.message.edit_text("⏱ Сессия истекла.")
        return
    await call.message.edit_reply_markup(reply_markup=_done_multi_kb(uid))


@router.callback_query(F.data == "done_multi_confirm")
async def cb_done_multi_confirm(call: CallbackQuery) -> None:
    import random as _random
    await call.answer()
    uid = call.from_user.id
    selected = _done_multi_selected.pop(uid, set())
    tasks = _done_multi_tasks.pop(uid, [])
    if not selected:
        await call.message.edit_text("☐ Ничего не выбрано.")
        return
    done_titles = []
    last_done_task_id = None
    for _, title, task_id, task in tasks:
        if task_id not in selected:
            continue
        repeat = task.repeat if task else "Нет"
        if is_recurring_task(task):
            await _handle_recurring_deadline_done(call.message, task_id, task, repeat, title, uid)
        else:
            result = await _repo.set_status(task_id, "Done")
            if result:
                _remove_task_jobs(task_id)
                done_titles.append(title)
                last_done_task_id = task_id
                if task:
                    await _expense_from_note_on_done(call.message, task, uid)
    if done_titles:
        phrase = _random.choice(_DONE_PHRASES)
        # #116: раньше сюда попадал task_id — последнее значение цикла ПО
        # ВСЕМ показанным задачам, а не по реально отмеченным. last_done_task_id
        # хранит id последней успешно завершённой (не-повторяющейся) задачи.
        streak_line = await _update_streak_line(uid, last_done_task_id)
        lines = "\n".join(f"✅ {t}" for t in done_titles)
        await call.message.edit_text(f"{phrase}\n{lines}{streak_line}")
    else:
        await call.message.edit_text("⚠️ Ошибка обновления в Notion.")


@router.callback_query(F.data == "done_multi_cancel")
async def cb_done_multi_cancel(call: CallbackQuery) -> None:
    await call.answer("Отменено")
    uid = call.from_user.id
    _done_multi_tasks.pop(uid, None)
    _done_multi_selected.pop(uid, None)
    await call.message.edit_reply_markup()


# ── Трата/доход ↔ задача (find_task_matches_for_finance) ────────────────────

@router.callback_query(F.data.startswith("task_cross_") & (F.data != "task_cross_no"))
async def on_task_cross(query: CallbackQuery) -> None:
    task_id = query.data[len("task_cross_"):]
    uid = query.from_user.id
    task = await _repo.retrieve_page(task_id)
    if not task:
        await query.answer("❓ Уже закрыта или не найдена.")
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return
    if is_recurring_task(task):
        # Трата закрывает «сегодняшний» цикл, а не серию (#376): тот же путь, что у кнопки.
        await query.answer(f"✅ {task.title} отмечена")
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await _handle_recurring_deadline_done(query.message, task_id, task, task.repeat, task.title, uid)
        return
    result = await _repo.set_status(task_id, "Done")
    if not result:
        await query.answer("⚠️ Не получилось.")
        return
    _remove_task_jobs(task_id)
    streak_line = await _update_streak_line(uid, task_id)
    # NB: деньги уже записаны классификатором (это и вызвало кнопку) —
    # _expense_from_note_on_done тут НЕ вызываем, иначе задвоим транзакцию.
    await query.answer(f"✅ {task.title} закрыта")
    try:
        await query.message.edit_text(f"✅ <b>{task.title}</b> — закрыта{streak_line}", parse_mode="HTML")
    except Exception:
        pass


@router.callback_query(F.data == "task_cross_no")
async def on_task_cross_no(query: CallbackQuery) -> None:
    await query.answer("👌")
    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


# ── Edit record (fuzzy) ────────────────────────────────────────────────────────

async def handle_edit_record(
    message: Message,
    record_hint: str,
    field: str = "",
    new_value: str = "",
    edits: list | None = None,
    record_type: str = "task",
    user_id: str = "",
) -> None:
    """Найти запись по ключевым словам (или последнюю) и обновить поле(я)."""

    uid = message.from_user.id

    # Нормализуем к списку edits
    field_map = {
        "name": "title", "имя": "title", "название": "title",
        "категория": "category", "категорию": "category",
        "приоритет": "priority", "дедлайн": "deadline",
        "напоминание": "reminder", "напоминалку": "reminder",
        "напомни": "reminder", "напомнить": "reminder",
        "источник": "source",
        "статус": "status", "status": "status",
        "заметка": "note", "заметку": "note", "примечание": "note",
    }
    if not edits:
        if field and new_value:
            edits = [{"field": field, "new_value": new_value}]
        else:
            await message.answer("⚠️ Не понял что и на что менять. Уточни:\n"
                                 "<code>поменяй категорию [запись] на [новое значение]</code>")
            return

    # Нормализуем field-синонимы во всех edits
    edits = [{"field": field_map.get(e["field"].lower(), e["field"].lower()), "new_value": e["new_value"]} for e in edits]

    hint_words = _hint_words(record_hint)

    # Пустой hint → берём последнюю запись пользователя из SQLite
    if not hint_words:
        last = last_record_get(uid)
        if not last:
            await message.answer("⚠️ Не понял какую запись изменить. Напиши точнее, например:\n"
                                 "<code>поменяй категорию [название] на [новое]</code>")
            return
        db_type_last, page_id_last = last
        # Определяем тип записи из контекста если не задан явно
        if record_type == "task" and db_type_last == "finance":
            record_type = "finance"
        for edit in edits:
            await _apply_edit(message, record_type, page_id_last, None, edit["field"], edit["new_value"],
                              user_id=user_id, from_context=True)
        return

    # Поиск задачи по hint_words
    tasks = await _repo.active(user_id=user_id)
    scored = []
    for t in tasks:
        title = t.title
        if not title:
            continue
        score = _task_score(title, hint_words)
        if score > 0:
            scored.append((score, title, t.id))

    if not scored:
        await message.answer(f"🔍 Не нашёл задачу по: «{record_hint[:60]}»")
        return

    scored.sort(key=lambda x: x[0], reverse=True)
    _, title, task_id = scored[0]
    for edit in edits:
        await _apply_edit(message, "task", task_id, title, edit["field"], edit["new_value"],
                          user_id=user_id)


_MONTHS_RE = r"январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр"
_HHMM_RE = _re.compile(r"(?:\b(?:в|на|к)\s+)?\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", _re.IGNORECASE)
_HOUR_RE = _re.compile(
    r"\b(?:в|на|к)\s+([01]?\d|2[0-3])(?:\s*(?:ч\b|час\w*))?(?![\d:.])|^\s*([01]?\d|2[0-3])\s*(?:ч\b|час\w*)?\s*$",
    _re.IGNORECASE,
)


def _wall_dt(s: str) -> datetime:
    return datetime.strptime(_ensure_datetime(s), "%Y-%m-%dT%H:%M")


async def _resolve_new_deadline(new_value: str, old_wall: str, uid: int, tz_offset: int) -> Optional[str]:
    """«среду» / «18:00» / «в среду в 18» → новый дедлайн ('YYYY-MM-DD[THH:MM]').

    Не названо время — остаётся старое (если у дедлайна оно было); не названа
    дата — остаётся старая («сдвинь на 18» = та же дата, 18:00)."""
    v = (new_value or "").strip()
    if _re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return v
    hm = None
    rest = v
    m = _HHMM_RE.search(rest)
    if m:
        hm = (int(m.group(1)), int(m.group(2)))
    elif not _re.search(rf"\b\d{{1,2}}\s*(?:{_MONTHS_RE})", rest, _re.IGNORECASE):
        m = _HOUR_RE.search(rest)
        if m:
            hm = (int(m.group(1) or m.group(2)), 0)
    if m:
        rest = (rest[:m.start()] + " " + rest[m.end():])
    rest = _re.sub(r"\b(?:в|на|к)\b", " ", rest).strip(" ,.")
    if rest:
        d = await _human_date_to_iso(rest, uid)
        if not d:
            return None
        if "T" in d:
            return d
        day = d[:10]
    elif old_wall:
        day = old_wall[:10]
    elif hm:
        day = datetime.now(timezone(timedelta(hours=tz_offset))).strftime("%Y-%m-%d")
    else:
        return None
    if hm:
        return f"{day}T{hm[0]:02d}:{hm[1]:02d}"
    if old_wall and "T" in old_wall:
        return f"{day}T{old_wall[11:16]}"
    return day


@dataclass
class _DeadlineMove:
    """Итог переноса дедлайна (_move_deadline) — из него собирается ответ."""
    new_iso: str
    new_rem: Optional[str]
    rem_changed: bool
    booking_moved: bool = False
    notify_warn: str = ""


async def _move_deadline(chat_id: int, page, page_id: str, label: str, new_iso: str,
                         tz_offset: int, old_rem_wall: str = "") -> _DeadlineMove:
    """Единая логика переноса дедлайна: двигает напоминание на ту же дельту, пишет в PG,
    пересоздаёт jobs и, если задача слинкована с бронью Зари, двигает бронь (друг получает
    уведомление). Зовут _edit_deadline («перенеси дедлайн») и перенос напоминания
    (_reschedule_reminder_with_deadline) — второй реализации нет."""
    old_wall = _deadline_wall(page, tz_offset)
    new_all_day = "T" not in new_iso
    old_all_day = bool(page and page.deadline_all_day)

    # напоминание — на ту же дельту; тип дедлайна сменился (весь день ↔ время) → дефолт
    # old_rem_wall — время только что сработавшего напоминания (в PG его уже нет): считаем дельту от него
    old_rem = _to_local_wall(page.reminder, tz_offset) if page and page.reminder else (old_rem_wall or "")
    new_rem: Optional[str] = None
    rem_changed = False
    if old_rem and old_wall:
        rem_changed = True
        if new_all_day == old_all_day:
            new_rem = (_wall_dt(old_rem) + (_wall_dt(new_iso) - _wall_dt(old_wall))).strftime("%Y-%m-%dT%H:%M")
        else:
            new_rem = _default_reminder(new_iso, tz_offset)
        if new_rem and not _is_future_dt(new_rem, tz_offset):
            new_rem = None

    await _repo.set_props(page_id, {"Дедлайн": _date_with_tz(new_iso, tz_offset)})
    if rem_changed:
        if new_rem:
            await _repo.set_props(page_id, {"Напоминание": _date_with_tz(new_rem, tz_offset)})
        else:
            await _repo.clear_reminder(page_id)

    # jobs: сперва снять старые, затем как при создании — напоминание, иначе дедлайн-пинг
    _remove_task_jobs(page_id)
    title = (page.title if page else "") or label or "Задача"
    final_rem = new_rem if rem_changed else (old_rem if old_rem and _is_future_dt(old_rem, tz_offset) else "")
    if final_rem:
        await _schedule_reminder(chat_id, title, final_rem, page_id, tz_offset)
    else:
        await _schedule_deadline_check(chat_id, title, new_iso, page_id, tz_offset,
                                       duration_min=page.duration_min if page else None)

    move = _DeadlineMove(new_iso=new_iso, new_rem=new_rem, rem_changed=rem_changed)
    if not new_all_day:
        try:
            from core.booking.repo import get_booking_by_link, reschedule_booking
            from core.booking.tables import BLOCKING_BOOKING_STATUSES
            b = await get_booking_by_link(nexus_task_id=page_id)
            if b and b.status in BLOCKING_BOOKING_STATUSES:
                start = datetime.strptime(new_iso, "%Y-%m-%dT%H:%M").replace(
                    tzinfo=timezone(timedelta(hours=tz_offset)))
                length = b.end_at - b.start_at
                await reschedule_booking(b.id, start, start + length)
                move.booking_moved = True
                from zarya.formatting import slot_label
                hours = b.hours or length.total_seconds() / 3600
                text = (f"⭐ Кай перенесла встречу: {slot_label(b.start_at, hours=hours)} → "
                        f"{slot_label(start, hours=hours)}")
                if (b.note or "").strip():
                    text += f"\n💬 {b.note.strip()}"
                if await _notify_friend_via_zarya(b, text, cancel_kb=True) is False:
                    move.notify_warn = f"⚠️ не смогла уведомить {b.requester_name or 'друга'}"
        except Exception as e:
            logger.warning("_move_deadline: booking sync failed for task %s: %s", page_id, e)
    return move


async def _edit_deadline(message: Message, page, page_id: str, label: str, new_value: str, ctx_label: str) -> None:
    """Перенос дедлайна: двигает напоминание на ту же дельту, перепланирует
    jobs и, если задача слинкована с бронью Зари, двигает и бронь."""
    uid = message.from_user.id if message.from_user else 0
    tz_offset = await _get_user_tz(uid)
    old_wall = _deadline_wall(page, tz_offset)
    new_iso = await _resolve_new_deadline(new_value, old_wall, uid, tz_offset)
    if not new_iso:
        await message.answer(f"⚠️ Не удалось распарсить дату: «{new_value}»")
        return
    mv = await _move_deadline(message.chat.id, page, page_id, label, new_iso, tz_offset)

    lines = [f"✏️ Дедлайн{ctx_label}:", f"📌 {label}", f"📅 → {mv.new_iso.replace('T', ' ')}"]
    if mv.rem_changed:
        lines.append(f"🔔 → {mv.new_rem.replace('T', ' ')}" if mv.new_rem else "🔕 Напоминание сняла (уже в прошлом)")
    if mv.booking_moved:
        lines.append("🗓 Бронь тоже перенесена")
    if mv.notify_warn:
        lines.append(mv.notify_warn)
    await message.answer("\n".join(lines))


async def _apply_edit(
    message: Message,
    record_type: str,
    page_id: str,
    title: Optional[str],
    field: str,
    new_value: str,
    user_id: str = "",
    from_context: bool = False,
) -> None:
    """Применить правку к Notion-странице (задача или финансы)."""
    from core.config import config

    ctx_label = " (последняя запись)" if from_context else ""

    try:
        # Проверяем что страница не архивирована
        page = None
        try:
            page = await _repo.retrieve_page(page_id)
            if page and page.archived:
                await message.answer("⚠️ Эта запись архивирована — редактировать нельзя.")
                return
        except Exception:
            pass  # Если не смогли проверить — пробуем редактировать
        if record_type == "finance":
            from core.repos.finance_repo import _repo as _fin_repo
            if field == "category":
                ok = await _fin_repo.update_field(page_id, "category", new_value)
                label = title or "последняя запись"
                if ok:
                    await message.answer(f"✏️ Категория{ctx_label}:\n🏷 → {new_value}")
                else:
                    await message.answer("⚠️ Не удалось обновить категорию.")
            elif field == "source":
                ok = await _fin_repo.update_field(page_id, "source", new_value)
                if ok:
                    await message.answer(f"✏️ Источник{ctx_label}:\n💳 → {new_value}")
                else:
                    await message.answer("⚠️ Не удалось обновить источник.")
            else:
                await message.answer(f"⚠️ Для финансов могу менять: категорию, источник.")
            return

        # Задача (PG)
        from nexus.repos.pg_tasks_repo import (
            _match_code, _priority_id, _category_id, _ensure_lookups,
        )
        await asyncio.to_thread(_ensure_lookups)
        label = title or "последняя задача"
        if field == "title":
            await _repo.set_props(page_id, {"Задача": _title(new_value)})
            await message.answer(f"✏️ Переименовано{ctx_label}:\n«{label}» → «{new_value}»")
        elif field == "category":
            # match_select-правило (см. NEXUS_CAPABILITIES.md): категория
            # НЕ пишется в Notion без реального совпадения — раньше здесь был
            # silent fallback на "💳 Прочее" для ЛЮБОГО непонятого значения
            # (напр. "работа"), из-за чего пользователь получал успешный
            # ответ, но задача молча улетала в чужую категорию.
            real_cat = _match_code(_category_id, new_value, default=None)
            if not real_cat:
                real_cat, suggestions = resolve_task_category(new_value)
            else:
                suggestions = []
            if not real_cat:
                hint = f" Похожие: {', '.join(suggestions)}" if suggestions else ""
                await message.answer(f"❓ Не нашла «{new_value}».{hint} — уточни?")
                return
            await _repo.set_props(page_id, {"Категория": _select(real_cat)})
            await message.answer(f"✏️ Категория{ctx_label}:\n📌 {label}\n🏷 → {real_cat}")
        elif field == "priority":
            real_pr = _match_code(_priority_id, new_value, "🟡 Важно")
            await _repo.set_props(page_id, {"Приоритет": _select(real_pr)})
            await message.answer(f"✏️ Приоритет{ctx_label}:\n📌 {label}\n⚡ → {_priority_display(real_pr)}")
        elif field == "status":
            _status_map = {
                "не начато": "Not started", "not started": "Not started",
                "в процессе": "In progress", "in progress": "In progress",
                "готово": "Done", "done": "Done", "сделано": "Done",
                "архив": "Archived", "archived": "Archived", "отменено": "Archived",
            }
            real_status = _status_map.get(new_value.lower(), new_value)
            if real_status == "Done" and is_recurring_task(page):
                # «статус = готово» на повторе — это «Сделано» за сегодня, а не конец серии (#376).
                _uid_e = message.from_user.id if message.from_user else 0
                await _handle_recurring_deadline_done(
                    message, page_id, page, page.repeat, page.title or label, _uid_e)
                return
            await _repo.set_props(page_id, {"Статус": _status(real_status)})
            await message.answer(f"✏️ Статус{ctx_label}:\n📌 {label}\n📊 → {real_status}")
        elif field == "deadline":
            await _edit_deadline(message, page, page_id, label, new_value, ctx_label)
        elif field == "reminder":
            # Конвертируем человекочитаемые даты в ISO
            _uid = message.from_user.id if message.from_user else 0
            iso_value = await _human_date_to_iso(new_value, _uid)
            if not iso_value:
                await message.answer(f"⚠️ Не удалось распарсить дату: «{new_value}»")
                return
            # #263: раньше писали голым _date() — datetime-строка без offset'а
            # уходила в PG как naive → _parse_iso трактовал её как UTC вместо
            # локального времени (тот же класс бага, что чинили в
            # _date_with_tz для create/clarify-флоу). Итог: дедлайн/напоминание,
            # поставленные через "поставь X на ...", срабатывали на tz_offset
            # часов раньше — вплоть до "уже в прошлом" → тихо пропускались.
            tz_offset = await _get_user_tz(_uid)
            await _repo.set_props(page_id, {"Напоминание": _date_with_tz(iso_value, tz_offset)})
            await message.answer(f"✏️ Напоминание{ctx_label}:\n📌 {label}\n🔔 → {iso_value}")
        elif field == "duration":
            minutes = parse_duration_minutes(new_value)
            if not minutes:
                await message.answer(f"⚠️ Не поняла длительность: «{new_value}» (например: 2 часа, 30 минут).")
                return
            await _repo.set_props(page_id, {"Длительность": _number(minutes)})
            await message.answer(f"✏️ Длительность{ctx_label}:\n📌 {label}\n⏱ → {format_duration(minutes)}")
        elif field == "shared":
            val = new_value.strip().lower() in ("true", "1", "да", "yes")
            await _repo.set_props(page_id, {"Расшарено": _checkbox(val)})
            verb = "🔗 Теперь видно друзьям" if val else "🔒 Скрыла от друзей"
            await message.answer(f"✏️ {verb}{ctx_label}:\n📌 {label}")
        elif field == "note":
            # "добавь заметку" — дописываем к существующей, как в reply-flow
            # (core/reply_update.py:_TASK_FIELDS["note"]), не затираем старое.
            existing = (page.note if page else "") or ""
            merged = f"{existing}\n{new_value.strip()}" if existing else new_value.strip()
            await _repo.set_props(page_id, {"Заметка": _text(merged)})
            await message.answer(f"✏️ Заметка{ctx_label}:\n📌 {label}\n📝 {new_value.strip()}")
        else:
            await message.answer(f"⚠️ Не знаю поле «{field}». Могу менять: категорию, приоритет, название, дедлайн, длительность, заметку, видимость друзьям.")
    except Exception as e:
        logger.error("_apply_edit error: %s", e)
        await message.answer("⚠️ Ошибка при обновлении.")


async def _build_today_digest(uid: int, user_id: str = "", greeting: str = "") -> str:
    """Build the daily digest text (HTML). Used by /today."""
    tz_offset = await _get_user_tz(uid)
    user_tz = timezone(timedelta(hours=tz_offset))
    today_str = datetime.now(user_tz).strftime("%Y-%m-%d")

    all_tasks = await _repo.active(user_id=user_id)

    _priority_icons = {"Срочно": "🔴", "Важно": "🟡", "Можно потом": "⚪"}
    _repeat_labels = {"Ежедневно": "ежедневно", "Еженедельно": "еженедельно", "Ежемесячно": "ежемесячно"}

    overdue = []
    today_tasks = []
    _priority_rank = {"Срочно": 0, "Важно": 1, "Можно потом": 2}

    for t in all_tasks:
        title = t.title or "—"
        priority_raw = t.priority
        priority = priority_raw
        for _pk in _priority_icons:
            if _pk in priority_raw:
                priority = _pk
                break
        category = t.category
        # issue #143: PG отдаёт reminder/deadline с явным UTC-offset'ом
        # ('...+00:00'). Конвертируем в локальное настенное время ДО извлечения
        # даты/времени, иначе дисплей показывает UTC-часы (16:00 МСК → «13:00»).
        deadline_raw = _to_local_wall(t.deadline, tz_offset) if t.deadline else ""
        reminder_raw = _to_local_wall(t.reminder, tz_offset) if t.reminder else ""
        repeat = t.repeat
        is_repeat = repeat and repeat != "Нет"

        deadline_date = deadline_raw[:10] if deadline_raw else ""
        reminder_date = reminder_raw[:10] if reminder_raw else ""
        cat_icon = category[0] if category else "📌"

        time_str = ""
        if "T" in reminder_raw:
            time_str = reminder_raw.split("T")[1][:5]
        elif "T" in deadline_raw:
            time_str = deadline_raw.split("T")[1][:5]

        _, ivl = _parse_repeat_time(t.repeat_time) if is_repeat else (None, 0)

        item = {
            "cat_icon": cat_icon, "title": title, "priority": priority,
            "pri_icon": _priority_icons.get(priority, "⚪"),
            "time_str": time_str, "is_repeat": is_repeat,
            "repeat": repeat, "interval_days": ivl,
            # issue #169: обе даты раздельно для общего форматтера ⏰/🔔.
            "deadline_raw": deadline_raw, "reminder_raw": reminder_raw,
            "repeat_label": _repeat_labels.get(repeat, (repeat or "").lower()),
            "origin_tz": getattr(t, "tz_offset", None), "tz_offset": tz_offset,
        }

        if is_repeat and repeat == "Ежедневно":
            today_tasks.append(item)
        elif deadline_date and deadline_date < today_str:
            overdue.append(item)
        elif deadline_date == today_str or reminder_date == today_str:
            today_tasks.append(item)

    today_tasks.sort(key=lambda it: (
        0 if it.get("time_str") else 1,
        it.get("time_str") or "",
        _priority_rank.get(it["priority"], 9),
    ))

    total = len(overdue) + len(today_tasks)
    all_today = overdue + today_tasks
    n_urgent = sum(1 for it in all_today if it["priority"] == "Срочно")
    n_overdue = len(overdue)

    hour = datetime.now(user_tz).hour
    if hour < 12:
        time_of_day = "утро"
    elif hour < 18:
        time_of_day = "день"
    else:
        time_of_day = "вечер"

    # Стрик
    streak_line = "🔥 Стрик: 0 — начни сегодня!"
    try:
        from nexus.handlers.streaks import get_streak
        streak_data = get_streak(uid)
        s = streak_data.get("streak", 0) if streak_data else 0
        if s > 0:
            fire = "🔥" * min(s, 5)
            streak_line = f"{fire} {s} дней подряд"
    except Exception as e:
        logger.warning("_build_today_digest streak error: %s", e)

    # Бюджет
    budget_line = ""
    try:
        from nexus.handlers.finance import _calc_free_remaining, _get_limits, _cat_link
        result = await _calc_free_remaining(user_id, tz_offset)
        if result:
            free_left, days_rem = result
            daily_budget = free_left / max(days_rem, 1)
            budget_line = f"💰 Свободных: <b>{free_left:,.0f}₽</b> · {daily_budget:,.0f}₽/день"

            limits = await _get_limits("")
            if limits:
                today_str_b = today_str  # уже посчитан по личному tz пользователя
                month_start = today_str_b[:7] + "-01"
                try:
                    from core.repos.pg_finance_repo import PgNexusBudgetRepo
                    expense_recs = await PgNexusBudgetRepo().query_month(
                        today_str_b[:7], type_filter="expense",
                        user_id=user_id,
                    )
                    by_cat_b: dict[str, float] = {}
                    for e in expense_recs:
                        cat_r = e.category or ""
                        by_cat_b[cat_r] = by_cat_b.get(cat_r, 0) + (e.amount or 0)
                except Exception:
                    by_cat_b = {}

                warns = []
                for lim_key, lim_val in limits.items():
                    if lim_val <= 0:
                        continue
                    spent_b = 0.0
                    for cat_k, cat_s in by_cat_b.items():
                        cl = _cat_link(cat_k)
                        if lim_key in cl or cl in lim_key:
                            spent_b += cat_s
                    pct = int(spent_b / lim_val * 100)
                    if pct >= 50:
                        color = "🔴" if pct >= 90 else "🟡" if pct >= 70 else "🟢"
                        short = lim_key.capitalize()
                        warns.append(f"{short} {pct}% {color}")
                if warns:
                    budget_line += "\n📊 " + " · ".join(warns[:4])
    except Exception as e:
        logger.warning("_build_today_digest budget error: %s", e)

    def _fmt(it: dict) -> str:
        line = f"  {it['pri_icon']} {it['title']} · {it['cat_icon']}"
        # issue #169: дедлайн (⏰) и напоминание (🔔) — раздельно, общий хелпер.
        dates = _format_task_dates(
            it.get("deadline_raw", ""), it.get("reminder_raw", ""),
            it.get("is_repeat", False), it.get("repeat_label", ""),
            tz_offset=it.get("tz_offset"), origin_tz=it.get("origin_tz"),
        )
        if dates:
            line += f" · {dates}"
        return line

    header = greeting or f"📅 <b>Сегодня · ☀️ Nexus</b>"
    lines: list[str] = [header + "\n"]

    if total == 0:
        lines.append("🌟 На сегодня задач нет — свободный день!\nОтдыхай или разбери что-нибудь из бэклога.")
    else:
        if overdue:
            lines.append(f"<b>🔥 ПРОСРОЧЕНО</b>")
            for it in overdue:
                lines.append(_fmt(it))

        if today_tasks:
            lines.append(f"\n<b>📅 СЕГОДНЯ</b>")
            for it in today_tasks:
                lines.append(_fmt(it))

    try:
        from core.list_manager import expiry_lines
        expiring = await expiry_lines(datetime.now(user_tz).date())
        if expiring:
            lines.append("\n<b>📦 СРОКИ ГОДНОСТИ</b>")
            lines.extend(expiring)
    except Exception as e:
        logger.warning("_build_today_digest expiry error: %s", type(e).__name__)

    if streak_line:
        lines.append(f"\n{streak_line}")
    if budget_line:
        lines.append(budget_line)

    # СДВГ-совет
    try:
        _first_item = next(iter(overdue + today_tasks), None)
        _first_title = f"«{_first_item['title']}»" if _first_item else "—"
        prompt = (
            f"Ты — Nexus, СДВГ-ассистент Кай (она). Обращайся на «ты» в женском роде. "
            f"Сейчас {time_of_day}. Задач сегодня: {total} (срочных: {n_urgent}, просроченных: {n_overdue}). "
            f"Первая по списку: {_first_title}.\n"
            f"Дай ОДНО короткое мотивирующее предложение — помочь Кай НАЧАТЬ. "
            f"Не пересказывай список дел, не группируй их по категориям, не используй заголовки. "
            f"ЗАПРЕЩЕНО: markdown (никаких **bold**, ##, -, *, списков), эмодзи в начале, "
            f"перечисление задач, советы поставить таймер/будильник/напоминание (Nexus и есть напоминалка). "
            f"Формат ответа: ровно одно предложение plain text, до 15 слов, заверши мысль целиком."
        )
        advice = await ask_claude(prompt, max_tokens=200, role="short_text", temperature=0.7)
        if advice:
            clean = advice.strip().replace("**", "").replace("__", "")
            clean = clean.split("\n", 1)[0].strip()
            lines.append(f"\n💡 {clean}")
    except Exception as e:
        logger.warning("_build_today_digest ADHD tip error: %s", e)

    return "\n".join(lines)


async def handle_tasks_today(message: Message, user_id: str = "") -> None:
    """Задачи на сегодня: дедлайн сегодня/просрочен, напоминание сегодня, ежедневные."""
    uid = message.from_user.id if message.from_user else 0
    text = await _build_today_digest(uid, user_id)
    try:
        await message.answer(text, parse_mode="HTML")
    except Exception as e:
        logger.error("handle_tasks_today: send error: %s", e)
        try:
            plain = text.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "")
            await message.answer(plain)
        except Exception:
            await message.answer("⚠️ Ошибка формирования дайджеста. Попробуй /tasks.")


# ── /stats — статистика задач ─────────────────────────────────────────────────

async def handle_task_stats(message: Message, user_id: str = "") -> None:
    """Статистика задач: за неделю, месяц, стрики, топ категорий."""
    from collections import Counter

    uid = message.from_user.id if message.from_user else 0
    tz_offset = await _get_user_tz(uid)
    user_tz = timezone(timedelta(hours=tz_offset))
    now = datetime.now(user_tz)
    today = now.date()
    week_start = today - timedelta(days=today.weekday())  # Понедельник
    month_start = today.replace(day=1)

    all_tasks = await _repo.list_all(user_id=user_id)

    done_week = 0
    done_month = 0
    cancelled_week = 0
    cancelled_month = 0
    active = 0
    done_dates: list[str] = []
    cat_done: Counter = Counter()

    for t in all_tasks:
        status = t.status
        category = t.category

        # Дата завершения: completed_at → last_edited
        completion_raw = t.completed_at or t.last_edited
        completion_date_str = completion_raw[:10] if completion_raw else ""

        if status in ("Done", "Complete"):
            if completion_date_str:
                done_dates.append(completion_date_str)
                try:
                    cd = datetime.strptime(completion_date_str, "%Y-%m-%d").date()
                    if cd >= week_start:
                        done_week += 1
                    if cd >= month_start:
                        done_month += 1
                        if category:
                            cat_done[category] += 1
                except ValueError:
                    done_month += 1
        elif status == "Archived":
            if completion_date_str:
                try:
                    cd = datetime.strptime(completion_date_str, "%Y-%m-%d").date()
                    if cd >= week_start:
                        cancelled_week += 1
                    if cd >= month_start:
                        cancelled_month += 1
                except ValueError:
                    cancelled_month += 1
        elif status in ("Not started", "In progress"):
            active += 1

    # Стрик — единственный источник правды: SQLite streaks
    from nexus.handlers.streaks import get_streak
    _streak_data = get_streak(uid)
    streak = _streak_data.get("streak", 0)
    best_streak = _streak_data.get("best", 0)

    # Топ-3 категории
    top_cats = cat_done.most_common(3)

    # Совет от Haiku
    advice = ""
    try:
        advice = await ask_claude(
            f"Кай (женский род, СДВГ). За неделю выполнено {done_week} задач, "
            f"стрик {streak} дней. Дай ОДИН короткий мотивирующий совет. Макс 1 предложение. "
            f"ЗАПРЕТ: не советуй ставить будильник/таймер/напоминание/календарь — бот уже это делает.",
            max_tokens=80, role="short_text",
            temperature=0.7,
        )
    except Exception:
        pass

    # Формируем вывод
    lines = [
        f"📊 <b>Статистика задач</b>\n",
        f"<b>📅 Эта неделя:</b>",
        f"  ✅ Выполнено: {done_week}",
        f"  ❌ Отменено: {cancelled_week}",
        f"  ⏳ Активных: {active}",
        f"",
        f"<b>📅 Этот месяц:</b>",
        f"  ✅ Выполнено: {done_month}",
        f"  ❌ Отменено: {cancelled_month}",
        f"  ⏳ Активных: {active}",
        f"",
        f"<b>🔥 Стрик:</b> {streak} {'дней' if streak != 1 else 'день'} подряд",
        f"<b>🏆 Лучший стрик:</b> {best_streak} {'дней' if best_streak != 1 else 'день'}",
    ]

    if top_cats:
        lines.append(f"\n<b>📈 Топ категорий (месяц):</b>")
        for cat, count in top_cats:
            lines.append(f"  {cat} — {count}")

    if advice:
        lines.append(f"\n💡 {advice.strip()}")

    await message.answer("\n".join(lines))
