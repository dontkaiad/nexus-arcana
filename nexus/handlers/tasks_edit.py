"""Editing a task on record, the digest of the day, the statistics.

Moved out of nexus/handlers/tasks.py (#475)."""
from __future__ import annotations

import re as _re
import asyncio
from aiogram.types import Message
from core import deeds
from core.claude_client import ask_claude
from core.date_extract import to_local_wall as _to_local_wall
from core.duration import format_duration, parse_duration_minutes
from core.props import _checkbox, _number, _select, _status, _text, _title
from core.recurrence import parse_repeat_time as _parse_repeat_time
from core.task_categories import resolve_task_category
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from nexus.repos.tasks_repo import _repo
from typing import Optional
from nexus.handlers import tasks as _tasks

logger = _tasks.logger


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

    hint_words = _tasks._hint_words(record_hint)

    # Пустой hint → берём последнюю запись пользователя из SQLite
    if not hint_words:
        last = _tasks.last_record_get(uid)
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
        score = _tasks._task_score(title, hint_words)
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
    return datetime.strptime(_tasks._ensure_datetime(s), "%Y-%m-%dT%H:%M")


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
        d = await _tasks._human_date_to_iso(rest, uid)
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
    old_wall = _tasks._deadline_wall(page, tz_offset)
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
            new_rem = _tasks._default_reminder(new_iso, tz_offset)
        if new_rem and not _tasks._is_future_dt(new_rem, tz_offset):
            new_rem = None

    await _repo.set_props(page_id, {"Дедлайн": _tasks._date_with_tz(new_iso, tz_offset)})
    if rem_changed:
        if new_rem:
            await _repo.set_props(page_id, {"Напоминание": _tasks._date_with_tz(new_rem, tz_offset)})
        else:
            await _repo.clear_reminder(page_id)

    # jobs: сперва снять старые, затем как при создании — напоминание, иначе дедлайн-пинг
    _tasks._remove_task_jobs(page_id)
    title = (page.title if page else "") or label or "Задача"
    final_rem = new_rem if rem_changed else (old_rem if old_rem and _tasks._is_future_dt(old_rem, tz_offset) else "")
    if final_rem:
        await _tasks._schedule_reminder(chat_id, title, final_rem, page_id, tz_offset)
    else:
        await _tasks._schedule_deadline_check(chat_id, title, new_iso, page_id, tz_offset,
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
                if await _tasks._notify_friend_via_zarya(b, text, cancel_kb=True) is False:
                    move.notify_warn = f"⚠️ не смогла уведомить {b.requester_name or 'друга'}"
        except Exception as e:
            logger.warning("_move_deadline: booking sync failed for task %s: %s", page_id, e)
    return move


async def _edit_deadline(message: Message, page, page_id: str, label: str, new_value: str, ctx_label: str) -> None:
    """Перенос дедлайна: двигает напоминание на ту же дельту, перепланирует
    jobs и, если задача слинкована с бронью Зари, двигает и бронь."""
    uid = message.from_user.id if message.from_user else 0
    tz_offset = await _tasks._get_user_tz(uid)
    old_wall = _tasks._deadline_wall(page, tz_offset)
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
        from core.repos.pg_tasks_repo import (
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
            await message.answer(f"✏️ Приоритет{ctx_label}:\n📌 {label}\n⚡ → {_tasks._priority_display(real_pr)}")
        elif field == "status":
            _status_map = {
                "не начато": "Not started", "not started": "Not started",
                "в процессе": "In progress", "in progress": "In progress",
                "готово": "Done", "done": "Done", "сделано": "Done",
                "архив": "Archived", "archived": "Archived", "отменено": "Archived",
            }
            real_status = _status_map.get(new_value.lower(), new_value)
            _uid_e = message.from_user.id if message.from_user else 0
            if real_status == "Done":
                # «статус = готово» — это «Сделано», со всем, что за ним идёт.
                res = await _tasks.mark_done(page_id, _uid_e, chat_id=message.chat.id)
                await message.answer(_tasks.done_text(res, page.title or label))
                await _tasks.say_expense(message, res)
                return
            if real_status == "Not started" and page.status == "Done":
                res = await deeds.reopen(page_id, user_id=await _tasks.get_user_id(_uid_e) or "", tg_id=_uid_e,
                                         chat_id=message.chat.id, tz_offset=await _tasks._get_user_tz(_uid_e))
                if not res.ok:
                    await message.answer(_tasks.done_text(res))
                    return
            else:
                await _repo.set_props(page_id, {"Статус": _status(real_status)})
            await message.answer(f"✏️ Статус{ctx_label}:\n📌 {label}\n📊 → {real_status}")
        elif field == "deadline":
            await _edit_deadline(message, page, page_id, label, new_value, ctx_label)
        elif field == "reminder":
            # Конвертируем человекочитаемые даты в ISO
            _uid = message.from_user.id if message.from_user else 0
            iso_value = await _tasks._human_date_to_iso(new_value, _uid)
            if not iso_value:
                await message.answer(f"⚠️ Не удалось распарсить дату: «{new_value}»")
                return
            # #263: раньше писали голым _date() — datetime-строка без offset'а
            # уходила в PG как naive → _parse_iso трактовал её как UTC вместо
            # локального времени (тот же класс бага, что чинили в
            # _date_with_tz для create/clarify-флоу). Итог: дедлайн/напоминание,
            # поставленные через "поставь X на ...", срабатывали на tz_offset
            # часов раньше — вплоть до "уже в прошлом" → тихо пропускались.
            tz_offset = await _tasks._get_user_tz(_uid)
            await _repo.set_props(page_id, {"Напоминание": _tasks._date_with_tz(iso_value, tz_offset)})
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
    tz_offset = await _tasks._get_user_tz(uid)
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
        from core.day_streak import get_streak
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

            limits = await _get_limits(user_id)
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
        dates = _tasks._format_task_dates(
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
        expiring = await expiry_lines(datetime.now(user_tz).date(), user_id)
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
    tz_offset = await _tasks._get_user_tz(uid)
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
    from core.day_streak import get_streak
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
