"""nexus/handlers/tasks.py — Новый флоу с напоминаниями и дедлайнами"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3 as _sqlite3
import time as _time
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass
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
from core.recurrence import parse_repeat_time as _parse_repeat_time, next_cycle_date as _next_cycle_date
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
    _deadline_shift_for_reminder,
    _deadline_wall,
    _fired_reminder_wall,
    _is_cancel_intent,
    _is_future_dt,
    _notify_friend_via_zarya,
    _reminder_shift_line,
    _reschedule_reminder_with_deadline,
    _update_notion_on_reschedule,
    _update_streak_line,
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
    find_task_matches_for_finance,
    handle_task_cancel,
    handle_task_done,
    handle_task_question,
)


from nexus.handlers.tasks_edit import (  # noqa: E402,F401
    _move_deadline,
    _wall_dt,
    handle_edit_record,
    handle_task_stats,
    handle_tasks_today,
)

