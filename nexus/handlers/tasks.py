"""nexus/handlers/tasks.py — Новый флоу с напоминаниями и дедлайнами"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import sqlite3 as _sqlite3
import time as _time
from datetime import datetime, timezone, timedelta
from typing import Optional

from aiogram import Router, Bot
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from core import categories
from core.task_categories import resolve_task_category  # noqa: F401  (бот и тесты берут отсюда)
from core.date_extract import day_words
from core.follow_up_rules import wall_from_reply, when_words
from core.claude_client import ask_claude
from core.props import _select, _date, _status
from core import care as _care
from core import deeds
from core.deeds import ports as deed_ports
from core.deeds import is_recurring as is_recurring_task  # noqa: F401  (один признак повтора на все входы)
from core.user_manager import get_user_id
from core.recurrence import parse_repeat_time as _parse_repeat_time, next_cycle_date as _next_cycle_date
from nexus.repos.tasks_repo import _repo
from nexus.handlers.utils import react
from core.layout import maybe_convert
from core.utils import cancel_button, secondary_button
from core.task_reminder_msg import (
    save_task_reminder, delete_task_reminder, save_fired_reminder, get_fired_reminder, delete_fired_reminder,
)
from core.reminder_scheduler import (
    ReminderAdapter, ReminderItem, ReminderScheduler, shift_cycle,
)
from core.duration import parse_duration_minutes, format_duration
from core.tz_change import change_user_tz, tz_change_reply
from core.tz_display import wall_origin_note
from core.location import (
    get_user_tz as _location_get_user_tz,
    resolve_offset as _resolve_offset,
    _tz_offsets as _user_tz_offset,
)

logger = logging.getLogger("nexus.tasks")
MOSCOW_TZ = timezone(timedelta(hours=3))

# Дефолтное напоминание для задачи с дедлайном, но без явного «напомни»:
# дедлайн со временем → за DEFAULT_REMINDER_LEAD_MIN минут; дедлайн на весь
# день → в DEFAULT_ALLDAY_REMINDER_HOUR:00 дня дедлайна. Уже прошло → без.
from core.deeds.moving import ALLDAY_HOUR as DEFAULT_ALLDAY_REMINDER_HOUR, LEAD_MIN as DEFAULT_REMINDER_LEAD_MIN  # noqa: E402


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

CATEGORIES = categories.task_names()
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


from core.date_extract import to_local_wall as _to_local_wall  # noqa: E402  общий код Nexus/Arcana (#143, #267)
from core.date_extract import (  # общий код Nexus/Arcana
    HUMAN_DATE_MAP as _HUMAN_DATE_MAP,
    WEEKDAY_MAP as _WEEKDAY_MAP,
)
import re as _re
from core.date_extract import (  # noqa: E402  общий код Nexus/Arcana
    REL_TIME_RE as _REL_TIME_RE,
    parse_relative_time as _parse_relative_time,
    parse_when as _parse_when,
    merge_when as _merge_when,
    strip_when_tokens,
)
from nexus.handlers.tasks_reminders import (  # noqa: E402,F401
    _DAYPART_RE,
    _EXPLICIT_CLOCK_RE,
    _NIGHT_OWL_TOMORROW_RE,
    _NexusReminderAdapter,
    _apply_user_time,
    _correct_night_owl_tomorrow,
    _default_reminder,
    _ensure_datetime,
    _extract_explicit_clock,
    _flow,
    _format_task_dates,
    _get_effective_tz,
    _get_user_tz,
    _human_date_to_iso,
    _now,
    _say,
    _schedule_deadline_check,
    _schedule_reminder,
    _update_user_tz,
    restore_reminders_on_startup,
)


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
    new_reminder: Optional[str] = None
    new_deadline: Optional[str] = None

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
            new_reminder = dt_str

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
            new_deadline = iso_date

    # ── Категория ─────────────────────────────────────────────────────────────────
    elif _CLARIFY_CATEGORY_RE.search(text):
        m_cat = _CLARIFY_CATEGORY_RE.search(text)
        cat_raw = m_cat.group(1).strip()
        codes, refused = await deeds.editing.check(category=cat_raw)
        if refused:
            await message.answer(edit_refusal(deeds.editing.Edited("", rejected=refused)))
            return True  # сообщение обработано, ничего не пишем
        update_props["category"] = codes["category"]
        response_text = f"🏷 Категория: {codes['category']}"

    # ── Приоритет ─────────────────────────────────────────────────────────────────
    elif _CLARIFY_PRIORITY_RE.search(text):
        m_pri = _CLARIFY_PRIORITY_RE.search(text)
        pri_raw = m_pri.group(1).strip().rstrip(".!")
        codes, refused = await deeds.editing.check(priority=pri_raw)
        if refused:
            await message.answer(edit_refusal(deeds.editing.Edited("", rejected=refused)))
            return True
        update_props["priority"] = codes["priority"]
        response_text = f"🎯 Приоритет: {_priority_display(codes['priority'])}"

    if not update_props and not new_reminder and not new_deadline:
        return False

    try:
        title_str = (page.title if page else "") or "задача"
        shifted = ""
        if new_reminder:
            res, shifted = await _postpone_reminder(message.chat.id, page_id, title_str, new_reminder, uid,
                                                    tz_offset, page=page)
            if not res.ok:
                await message.answer(move_refusal(res))
                return True
            response_text = shifted or f"🔔 Напоминание: {_say(new_reminder)}"
        elif new_deadline:
            res = await move_task(page_id, uid, chat_id=message.chat.id, tz_offset=tz_offset, deadline=new_deadline)
            if not res.ok:
                await message.answer(move_refusal(res))
                return True
            response_text = "\n".join([f"📅 Дедлайн: {res.deadline.replace('T', ' ')}", *moved_lines(res)])
        else:
            res = await edit_task(page_id, uid, chat_id=message.chat.id, **update_props)
            if not res.ok:
                await message.answer(edit_refusal(res))
                return True

        _last_task_touch(uid)  # правка применилась → продлеваем окно (потолок 30 мин)
        sent = await message.answer(response_text if shifted else f"✏️ {response_text}")
        if new_reminder:
            # Зарегистрировать эту плашку как «живое напоминание» задачи —
            # иначе reply-исправление на неё не находит task_id и уходит
            # в общий классификатор, создавая отдельную новую задачу.
            try:
                await save_task_reminder(page_id, message.chat.id, sent.message_id, title_str)
            except Exception:
                pass
        return True
    except Exception as e:
        logger.error("handle_last_task_clarify error: %s", e)
        return False


# _parse_repeat_time / _interval_label / _next_cycle_date вынесены в
# core/recurrence.py (общий код с Arcana works, см. ADR-0023) — импортируются
# вверху файла под теми же приватными именами.


# ── «Сделано»: само действие в core/deeds (ADR-0079), здесь только слова бота ──

async def mark_done(task_id: str, uid: int, *, chat_id: Optional[int] = None, spend: bool = True) -> deeds.Done:
    """«Сделано» из бота. Никогда не бросает: сбой записи — исход «failed»."""
    try:
        user_id = await get_user_id(uid) or ""
        return await deeds.done(task_id, user_id=user_id, tg_id=uid, source="bot", chat_id=chat_id,
                                tz_offset=await _get_user_tz(uid), spend=spend)
    except Exception as e:  # noqa: BLE001
        logger.error("mark_done: %s", type(e).__name__)
        return deeds.Done(deeds.FAILED)


def streak_line(res: deeds.Done) -> str:
    if not res.streak:
        return ""
    from core.day_streak import format_streak_msg
    return "\n" + format_streak_msg(res.streak["streak"], res.streak["best"], res.streak.get("is_new_best", False))


def done_text(res: deeds.Done, title: str = "") -> str:
    shown = title or res.title
    if res.outcome == deeds.CLOSED:
        return "Это дело отменено — не отмечаю."
    if res.outcome == deeds.NOT_FOUND:
        return "⚠️ Не нашла эту задачу."
    if res.outcome == deeds.FAILED:
        return "⚠️ Ошибка обновления задачи."
    if res.recurring:
        nxt = res.next_date or "?"
        if res.outcome == deeds.ALREADY:
            return f"✓ Сегодня уже отмечено. Следующий раз: {nxt}"
        if res.outcome == deeds.MARKED:
            return f"✓ Отмечено. Следующий раз: {nxt}"
        return f"🔄 Повторяющаяся задача сброшена. Следующий раз: {nxt}"
    title_line = f"\n✅ {shown} — выполнено" if shown else "\n✅ Выполнено"
    if res.outcome == deeds.ALREADY:
        return "✓ Уже отмечено." + title_line
    return f"{random.choice(_DONE_PHRASES)}{title_line}{streak_line(res)}"


async def toast(call, text: str) -> None:
    """The popup over the button. «Сделано» may take long (the expense asks a model) and Telegram drops an old
    query: that must not cost the reply in the chat."""
    try:
        await call.answer(text)
    except Exception as e:  # noqa: BLE001
        logger.info("toast skipped: %s", type(e).__name__)


async def say_expense(message: Message, res: deeds.Done) -> None:
    """Что «Сделано» сделало с деньгами: записанный расход или вопрос о нём."""
    if res.expense:
        await message.answer(f"📤 Записал расход: {res.expense.amount:,.0f}₽ — {res.expense.description}")
    if res.ask:
        await ask_expense(message.answer, res)


def money(amount: float) -> str:
    return f"{amount:,.{0 if amount == int(amount) else 2}f}".replace(",", " ")


async def ask_expense(send, res: deeds.Done) -> None:
    """«Записать расход 500 ₽?» под «Да» и «Нет»; пока ответа нет, ничего не записано."""
    ask = res.ask
    buttons = [InlineKeyboardButton(text=label, callback_data=f"texp:{code}:{ask.task_id}:{ask.cycle}")
               for code, label in (("y", "Да"), ("n", "Нет"))]
    await send(f"💸 Записать расход {money(ask.amount)} ₽?", reply_markup=InlineKeyboardMarkup(inline_keyboard=[buttons]))


class _Jobs:
    """Порт планировщика для core/deeds: те же jobs, что ставят создание и правка."""

    def remove(self, task_id: str) -> None:
        _remove_task_jobs(task_id)

    async def arm(self, task_id: str, title: str, *, chat_id: int, tz_offset: int, reminder_wall: str,
                  deadline_wall: str, duration_min: Optional[int]) -> None:
        _remove_task_jobs(task_id)
        if reminder_wall:
            await _schedule_reminder(chat_id, title, reminder_wall, task_id, tz_offset)
        elif deadline_wall:                       # при наличии reminder пинг по дедлайну не нужен (#69)
            await _schedule_deadline_check(chat_id, title, deadline_wall, task_id, tz_offset,
                                           duration_min=duration_min)


async def _spend_note(note: str, user_id: str, tg_id: int, amount: float = 0):
    from nexus.handlers.finance import expense_from_task_note
    return await expense_from_task_note(note, user_id=user_id, uid=tg_id, amount=amount)


async def _meeting_moved(booking, old_start, new_start) -> str:
    """Порт core/deeds: сообщить другу о переносе встречи; строка-предупреждение, если не вышло."""
    from zarya.formatting import slot_label
    hours = booking.hours or (booking.end_at - booking.start_at).total_seconds() / 3600
    text = f"⭐ Кай перенесла встречу: {slot_label(old_start, hours=hours)} → {slot_label(new_start, hours=hours)}"
    if (booking.note or "").strip():
        text += f"\n💬 {booking.note.strip()}"
    sent = await _notify_friend_via_zarya(booking, text, cancel_kb=True)
    if sent or (sent is None and booking.requester_tg_id):      # sent, or the «friend» is the owner: nothing to say
        return ""
    who = booking.requester_name or "друга"
    if sent is None:                                      # no telegram of theirs: there is nowhere to write
        return f"⚠️ сообщение не отправил: написать некуда: предупреди {who}"
    return f"⚠️ не смог уведомить {who}"


async def move_task(task_id: str, uid: int, *, chat_id: int, tz_offset: int, **what) -> deeds.moving.Moved:
    """Перенос из бота: core/deeds.move с владельцем этого чата."""
    try:
        return await deeds.move(task_id, user_id=await get_user_id(uid) or "", tg_id=uid, chat_id=chat_id,
                                tz_offset=tz_offset, now=datetime.now(timezone(timedelta(hours=tz_offset))), **what)
    except Exception as e:  # noqa: BLE001
        logger.error("move_task failed: %s", type(e).__name__)
        return deeds.moving.Moved(deeds.FAILED)


def moved_lines(res: deeds.moving.Moved) -> list:
    """Что перенос сделал сверх названного: напоминание и встреча."""
    lines = []
    if res.reminder_dropped:
        lines.append("🔕 Напоминание сняла (уже в прошлом)")
    elif res.reminder_changed and res.deadline_changed and res.reminder:
        lines.append(f"🔔 → {res.reminder.replace('T', ' ')}")
    if res.meeting_moved:
        lines.append("🗓 Бронь тоже перенесена")
    if res.notify_warn:
        lines.append(res.notify_warn)
    return lines


async def edit_task(task_id: str, uid: int, *, chat_id: int, **what) -> deeds.editing.Edited:
    return await deeds.edit(task_id, user_id=await get_user_id(uid) or "", tg_id=uid, chat_id=chat_id, **what)


def edit_refusal(res: deeds.editing.Edited) -> str:
    """Почему правка не записана."""
    if res.rejected:
        r = res.rejected[0]
        hint = f" Похожие: {', '.join(r.known)}" if r.known else ""
        return f"❓ Не нашёл «{r.value}».{hint} — уточни?"
    return {deeds.NOT_FOUND: "🔍 Не нашёл задачу.",
            deeds.CLOSED: "Задача отменена, править нечего."}.get(res.outcome, "⚠️ Ошибка при обновлении.")


def meeting_kept_lines(res: deeds.moving.Moved) -> list:
    """Отложенное напоминание у дела со встречей: встреча на месте."""
    if res.meeting_unchecked:
        return ["🗓 Не смог проверить, есть ли встреча: срок не трогал."]
    line = f"🗓 Встреча осталась на своём времени: {_say(res.meeting_stays)}."
    if res.reminder_after_meeting:
        line += " Напоминание позже её начала."
    return [line]


def move_refusal(res: deeds.moving.Moved) -> str:
    if res.outcome == deeds.moving.PAST_REMINDER:
        return "⏰ Это время уже прошло. Напиши будущее."
    if res.outcome == deeds.NOT_FOUND:
        return "❓ Не нашла эту задачу."
    if res.outcome == deeds.CLOSED:
        return "❓ Задача отменена, переносить нечего."
    return "⚠️ Не получилось перенести."


async def _owner_zone(tg_id: int) -> int:
    return await _get_user_tz(tg_id)


async def _unspend_note(finance_id: str) -> None:
    from core.repos.finance_repo import FinanceRepo
    await FinanceRepo().delete(finance_id, "☀️ Nexus")


deed_ports.register(jobs_port=_Jobs(), spend_port=_spend_note, meeting_port=_meeting_moved, tz_port=_owner_zone,
                    unspend_port=_unspend_note)


from nexus.handlers.tasks_create import (  # noqa: E402,F401
    _NUDGE_SYSTEM,
    _REMIND_WORDS,
    _WHEN_KW_DL_RE,
    _WHEN_KW_REM_RE,
    _check_procrastination_nudge,
    _handle_awaiting_reminder_time,
    _handle_combined_clarification,
    _handle_task_refinement,
    _has_remind_word,
    _override_when_from_text,
    _patch_when,
    _show_task_confirm,
    handle_task_clarification,
    handle_task_parsed,
)


from nexus.handlers.tasks_buttons import (  # noqa: E402,F401
    _CANCEL_INTENT_WORDS,
    _DONE_PHRASES,
    _SUPPORT_NOT_DONE,
    _SUPPORT_POSTPONE,
    _SUPPORT_WIP,
    _deadline_wall,
    _fired_reminder_wall,
    _is_cancel_intent,
    _is_future_dt,
    _notify_friend_via_zarya,
    _postpone_reminder,
    handle_reminder_reply_done,
    handle_reminder_reply_reschedule,
    handle_reschedule_reminder,
    maybe_handle_reschedule_pending,
    task_cancel,
    task_complete,
    task_deadline_choice,
    task_edit,
    task_failed,
    task_noremind,
    task_ok_cb,
    task_personal,
    task_practice,
    task_refine_no,
    task_refine_yes,
    task_reschedule,
    task_save,
    task_undo,
    task_wip,
)


# ── Save task ──────────────────────────────────────────────────────────────────

from nexus.handlers.tasks_done import (  # noqa: E402,F401
    _do_save_task,
    _hint_words,
    _task_score,
    create_task_from_text,
    drop_task,
    find_task_matches_for_finance,
    handle_task_cancel,
    handle_task_done,
    handle_task_question,
)


from nexus.handlers.tasks_edit import (  # noqa: E402,F401
    _wall_dt,
    handle_edit_record,
    handle_task_stats,
    handle_tasks_today,
)

