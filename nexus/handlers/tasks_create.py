"""Creating a task: what was parsed, the questions about it, the confirmation.

Moved out of nexus/handlers/tasks.py (#475)."""
from __future__ import annotations

import re as _re
import json
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from nexus.handlers import tasks

logger = tasks.logger


# ── Handlers ───────────────────────────────────────────────────────────────────

_REMIND_WORDS = {"напомни", "напоминай", "remind", "напомнить", "напомни мне", "напоминалку", "напоминание"}


def _has_remind_word(text: str) -> bool:
    """Проверить что в тексте есть слово-триггер напоминания."""
    low = text.lower()
    return any(w in low for w in tasks._REMIND_WORDS)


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
        result = await tasks.ask_claude(
            prompt,
            system=tasks._NUDGE_SYSTEM,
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
        [(m.start(), m.end(), "reminder") for m in tasks._WHEN_KW_REM_RE.finditer(text)]
        + [(m.start(), m.end(), "deadline") for m in tasks._WHEN_KW_DL_RE.finditer(text)]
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
        when = tasks._parse_when(seg, tz_offset, now)
        if not (when["date"] or when["time"]):
            continue
        if kind == "reminder":
            if data.get("reminder"):
                data["reminder"] = tasks._patch_when(data["reminder"], when)
            elif not explicit_deadline_kw and data.get("deadline"):
                # «напомни <дата>» — Haiku положил её в deadline, дальше он
                # копируется в reminder_time (см. handle_task_parsed).
                data["deadline"] = tasks._patch_when(data["deadline"], when)
            elif when["date"]:
                data["reminder"] = tasks._patch_when(None, when)
        else:  # deadline
            if data.get("deadline") or when["date"]:
                data["deadline"] = tasks._patch_when(data.get("deadline"), when)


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

    said = data.get("category") or ""          # на карточке та же категория, что ляжет в базу
    # «Расходники» не трогаем: по ним карточка спрашивает «для практики или для себя?», в базу всё равно ляжет «Прочее»
    if said not in tasks.PRACTICE_CATEGORIES and tasks.categories.find(said):
        data["category"] = (tasks.categories.find(said, tasks.categories.TASKS) or tasks.categories.get("other")).name
    data.setdefault("for_practice", False)

    # #26x: длительность (raw text "2 часа" от classifier, поле "duration"
    # в схеме task) — детерминированный regex-парсинг, а не Haiku, тем же
    # `parse_duration_minutes`, что и в _apply_edit (issue: раньше поля
    # "duration" в схеме создания не было вообще — "длительность 2 часа"
    # молча терялось, не попадая ни в дедлайн, ни в note).
    if data.get("duration"):
        data["duration_min"] = tasks.parse_duration_minutes(data["duration"])

    # Авторитетный текст от classifier (транскрипт для голосовых); fallback
    # на message.text для прямых вызовов/текстовых сообщений. Считаем ОДИН
    # эффективный tz для всей функции (включая ветку repeat и итоговый
    # _do_save_task ниже) — явная зона в тексте ("13:00 мск") побеждает
    # сохранённый tz_{uid}, перелёты (#26x). Кладём в data["_tz_offset"], т.к.
    # _do_save_task не видит original_text и иначе переоткрыл бы сохранённый.
    original_text = original_text or message.text or ""
    tz_offset, _tz_label = await tasks._get_effective_tz(uid, original_text)
    data["_tz_offset"] = tz_offset
    has_remind = tasks._has_remind_word(original_text)

    repeat = data.get("repeat") or "Нет"
    if repeat and repeat != "Нет":
        repeat_time_raw = data.get("repeat_time") or "09:00"
        time_str, _ivl = tasks._parse_repeat_time(repeat_time_raw)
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
        await tasks._do_save_task(message, data, chat_id=message.chat.id, uid=uid)
        return

    # Явная дата/время в тексте побеждают ISO от Haiku (не повторяющиеся задачи).
    try:
        tasks._override_when_from_text(data, original_text, datetime.now(timezone(timedelta(hours=tz_offset))))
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
        await tasks._do_save_task(message, data, chat_id=message.chat.id, uid=uid)
        return

    # Pre-filter: "через N мин/часов/дней" → вычислить до Claude
    # Баг Claude: "через 2 мин" → "00:02" вместо now+2min
    rel_match = tasks._REL_TIME_RE.search(original_text)
    if rel_match:
        relative_time = tasks._parse_relative_time(original_text, tz_offset)
        unit = rel_match.group(2).lower()
        if unit.startswith("мин") or unit.startswith("ч"):
            # минуты / часы → reminder_time (никогда не дедлайн)
            logger.info("handle_task_parsed: pre-filter relative reminder=%s", relative_time)
            data["reminder_time"] = relative_time
            data["deadline"] = None  # сброс неверного дедлайна от Claude
            if has_remind:
                # reminder уже известен — сразу спрашиваем только дедлайн
                reminder_display = tasks._say(relative_time)
                msg = await message.answer(
                    f"📌 <b>{data.get('title')}</b>\n"
                    f"🏷 {data.get('category', '?')} · {tasks._priority_display(data.get('priority'))}\n"
                    f"🔔 Напомню: {reminder_display}\n\n"
                    f"<b>📅 Дедлайн?</b>",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                        InlineKeyboardButton(text="✅ Тот же день", callback_data="task_deadline_same"),
                        InlineKeyboardButton(text="📅 +1 день", callback_data="task_deadline_plus1"),
                    ], [
                        InlineKeyboardButton(text="📅 +3 дня", callback_data="task_deadline_plus3"),
                        InlineKeyboardButton(text="🚫 Без дедлайна", callback_data="task_save"),
                    ], [
                        tasks.cancel_button("❌ Отмена", "task_cancel"),
                    ]])
                )
                data["msg_id"] = msg.message_id
                data["_awaiting_deadline"] = True
                tasks._pending_set(uid, data)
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
        data["reminder_time"] = tasks._apply_user_time(data["reminder_time"], original_text)

        # Если только дата без времени → спрашиваем время
        if "T" not in data["reminder_time"]:
            msg_obj = await message.answer(
                f"📌 <b>{data.get('title')}</b>\n"
                f"🏷 {data.get('category', '?')} · {tasks._priority_display(data.get('priority'))}\n\n"
                f"<b>⏰ В какое время напомнить?</b>\n"
                f"Примеры: <code>в 10:00</code>, <code>в 18:30</code>, <code>через 2 часа</code>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    tasks.cancel_button("❌ Отмена", "task_cancel"),
                ]])
            )
            data["msg_id"] = msg_obj.message_id
            data["_awaiting_reminder_time"] = True
            tasks._pending_set(uid, data)
            return

        # Если дедлайн уже задан явно пользователем — сохраняем сразу
        if data.get("deadline"):
            await tasks._do_save_task(message, data, chat_id=message.chat.id, uid=uid)
            return

        reminder_display = tasks._say(data["reminder_time"])
        msg = await message.answer(
            f"📌 <b>{data.get('title')}</b>\n"
            f"🏷 {data.get('category', '?')} · {tasks._priority_display(data.get('priority'))}\n"
            f"🔔 Напомню: {reminder_display}\n\n"
            f"<b>📅 Дедлайн?</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Тот же день", callback_data="task_deadline_same"),
                InlineKeyboardButton(text="📅 +1 день", callback_data="task_deadline_plus1"),
            ], [
                InlineKeyboardButton(text="📅 +3 дня", callback_data="task_deadline_plus3"),
                InlineKeyboardButton(text="🚫 Без дедлайна", callback_data="task_save"),
            ], [
                tasks.cancel_button("❌ Отмена", "task_cancel"),
            ]])
        )
        data["msg_id"] = msg.message_id
        data["_awaiting_deadline"] = True
        tasks._pending_set(uid, data)
        return

    # reminder_time уже установлен (pre-filter или classifier) — не спрашивать время, сразу дедлайн
    if data.get("reminder_time"):
        # Если только дата без времени — сначала спрашиваем время
        if "T" not in data["reminder_time"]:
            msg_obj = await message.answer(
                f"📌 <b>{data.get('title')}</b>\n"
                f"🏷 {data.get('category', '?')} · {tasks._priority_display(data.get('priority'))}\n\n"
                f"<b>⏰ В какое время напомнить?</b>\n"
                f"Примеры: <code>в 10:00</code>, <code>в 18:30</code>, <code>через 2 часа</code>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    tasks.cancel_button("❌ Отмена", "task_cancel"),
                ]])
            )
            data["msg_id"] = msg_obj.message_id
            data["_awaiting_reminder_time"] = True
            tasks._pending_set(uid, data)
            return
        reminder_display = tasks._say(data["reminder_time"])
        msg = await message.answer(
            f"📌 <b>{data.get('title')}</b>\n"
            f"🏷 {data.get('category', '?')} · {tasks._priority_display(data.get('priority'))}\n"
            f"🔔 Напомню: {reminder_display}\n\n"
            f"<b>📅 Дедлайн?</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Тот же день", callback_data="task_deadline_same"),
                InlineKeyboardButton(text="📅 +1 день", callback_data="task_deadline_plus1"),
            ], [
                InlineKeyboardButton(text="📅 +3 дня", callback_data="task_deadline_plus3"),
                InlineKeyboardButton(text="🚫 Без дедлайна", callback_data="task_save"),
            ], [
                tasks.cancel_button("❌ Отмена", "task_cancel"),
            ]])
        )
        data["msg_id"] = msg.message_id
        data["_awaiting_deadline"] = True
        tasks._pending_set(uid, data)
        return

    # Нет "напомни" и нет reminder_time.
    # Дедлайн назван → сохраняем сразу, без «Всё верно?»: дефолтное напоминание
    # (за час / в 10:00 для дедлайна на весь день; прошло → без него). Правка —
    # кнопками на карточке («🔕 Без напоминания», «✏️ Изменить» = старый confirm).
    if data.get("deadline"):
        _rem = tasks._default_reminder(data["deadline"], tz_offset)
        if _rem:
            data["reminder_time"] = _rem
        data["_auto_reminder"] = True
        await tasks._do_save_task(message, data, chat_id=message.chat.id, uid=uid)
        return

    # Дедлайна нет и напоминания нет → один объединённый вопрос.
    msg = await message.answer(
        f"📌 <b>{data.get('title')}</b>\n"
        f"🗂 {data.get('category', '?')} · {tasks._priority_display(data.get('priority'))}\n"
        f"📅 Дедлайн: не указан\n"
        f"🔔 Напоминание: нет\n\n"
        f"❓ Уточни:\n"
        f"— Когда сделать? («завтра», «15 марта», «через 2 дня»)\n"
        f"— Напомнить? («в 10:00», «за час», «завтра в 15»)\n\n"
        f"<i>Или нажми «Сохранить» как есть</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Сохранить", callback_data="task_save"),
            tasks.cancel_button("❌ Отмена", "task_cancel"),
        ]])
    )

    data["msg_id"] = msg.message_id
    data["_awaiting_combined"] = True
    tasks._pending_set(uid, data)

async def _show_task_confirm(message: Message, pending: dict, uid: int) -> None:
    """Показать карточку подтверждения задачи (редактируем старое сообщение)."""
    is_practice_cat = pending.get("category", "") in tasks.PRACTICE_CATEGORIES
    deadline_display = tasks._say(pending.get("deadline") or "не указана")
    reminder_display = tasks._say(pending.get("reminder_time") or "нет")
    note_val = (pending.get("note") or "").strip()
    note_line = f"📝 Заметка: {note_val}\n" if note_val else ""
    duration_line = f"⏱ Длительность: {tasks.format_duration(pending['duration_min'])}\n" if pending.get("duration_min") else ""

    text_content = (
        f"📌 <b>{pending['title']}</b>\n"
        f"🏷 {pending.get('category', '?')} · {tasks._priority_display(pending.get('priority'))}\n"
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
            tasks.cancel_button("❌ Отмена", "task_cancel"),
        ]])
    else:
        text_content += "<i>Всё верно?</i>"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Сохранить", callback_data="task_save"),
            tasks.cancel_button("❌ Отмена", "task_cancel"),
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
    pending = tasks._pending_get(uid)
    if not pending:
        return

    text = tasks.maybe_convert(message.text.strip())

    # Combined-режим: один вопрос про дедлайн + напоминание
    if pending.get("_awaiting_combined"):
        await tasks._handle_combined_clarification(message, text, pending, uid)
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
        await tasks._handle_awaiting_reminder_time(message, text, pending, uid)
        return

    # Если нет _awaiting_* флагов → задача в режиме подтверждения ("Всё верно?")
    # Любой текст = уточнение задачи (дедлайн, напоминание, категория, приоритет)
    _is_confirm_mode = not pending.get("_awaiting_deadline") and not pending.get("_awaiting_combined")

    if _is_confirm_mode:
        await tasks._handle_task_refinement(message, text, pending, uid)
        return

    try:
        tz_offset, tz_label = await tasks._get_effective_tz(uid, text)
        pending["_tz_offset"] = tz_offset

        # Быстрый парсер для "через N мин/часов/дней" — не доверяем Claude
        relative = tasks._parse_relative_time(text, tz_offset)
        if relative:
            logger.info("handle_task_clarification: relative time parsed locally: %s", relative)
            pending["reminder_time"] = relative
            tasks._pending_set(uid, pending)
            await tasks._show_task_confirm(message, pending, uid)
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
        
        raw = await tasks.ask_claude(text, system=system, max_tokens=100, role="parse", temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        logger.info("Claude returned: %s", raw)
        parsed = json.loads(raw)

        if parsed.get("reminder_time"):
            pending["reminder_time"] = tasks._correct_night_owl_tomorrow(parsed["reminder_time"], text, tz_offset)
            tasks._pending_set(uid, pending)
            logger.info("parsed reminder_time: %s", pending["reminder_time"])
            await tasks._show_task_confirm(message, pending, uid)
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
    tz_offset, tz_label = await tasks._get_effective_tz(uid, text)
    pending["_tz_offset"] = tz_offset

    # 1) "через N мин/часов/дней" — самостоятельная точка отсчёта, дата тут не нужна
    relative = tasks._parse_relative_time(text, tz_offset)
    if relative:
        pending["reminder_time"] = relative
        pending.pop("_awaiting_reminder_time", None)
        tasks._pending_set(uid, pending)
        await tasks._show_task_confirm(message, pending, uid)
        return

    # 2) Явное время в тексте ("в 15:00", "15 часов", "в 15") — комбинируем
    #    детерминированно с уже известной датой, без похода к Claude.
    clock = tasks._extract_explicit_clock(text)
    if clock and known_date:
        pending["reminder_time"] = f"{known_date}T{clock}"
        pending.pop("_awaiting_reminder_time", None)
        tasks._pending_set(uid, pending)
        await tasks._show_task_confirm(message, pending, uid)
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
        raw = await tasks.ask_claude(text, system=system, max_tokens=50, role="parse", temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        parsed = json.loads(raw)
        parsed_time = parsed.get("time")
    except Exception as e:
        logger.error("_handle_awaiting_reminder_time Claude fallback error: %s", e)
        parsed_time = None

    if parsed_time and known_date:
        pending["reminder_time"] = f"{known_date}T{parsed_time}"
        pending.pop("_awaiting_reminder_time", None)
        tasks._pending_set(uid, pending)
        await tasks._show_task_confirm(message, pending, uid)
        return

    logger.warning("_handle_awaiting_reminder_time: could not resolve time for %r (known_date=%r)", text, known_date)
    await message.answer("⏰ Не понял время. Укажи, например:\n<code>в 10:00</code>, <code>в 18:30</code>, <code>через 2 часа</code>")


async def _handle_task_refinement(message: Message, text: str, pending: dict, uid: int) -> None:
    """Уточнение задачи в режиме подтверждения — парсим любые поля через Haiku."""
    try:
        tz_offset, tz_label = await tasks._get_effective_tz(uid, text)
        pending["_tz_offset"] = tz_offset

        # Быстрый парсер для "через N мин/часов/дней" → treat as reminder
        relative = tasks._parse_relative_time(text, tz_offset)
        if relative:
            pending["reminder_time"] = relative
            tasks._pending_set(uid, pending)
            await tasks._show_task_confirm(message, pending, uid)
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

        raw = await tasks.ask_claude(text, system=system, max_tokens=200, role="parse", temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        logger.info("_handle_task_refinement Claude returned: %s", raw)
        parsed = json.loads(raw)

        force = pending.pop("_force_refine", False)
        if force:
            tasks._pending_set(uid, pending)

        if parsed.get("not_refinement") and not force:
            # Не уточнение — спросить пользователя
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                tasks.secondary_button("✏️ Уточнение", "task_refine_yes"),
                InlineKeyboardButton(text="💬 Новое сообщение", callback_data="task_refine_no"),
            ]])
            await message.answer(
                "🤔 Это уточнение задачи или новое сообщение?",
                reply_markup=kb,
            )
            # Сохраняем текст в pending для обработки
            pending["_refine_text"] = text
            tasks._pending_set(uid, pending)
            return

        updated = False
        if parsed.get("deadline"):
            pending["deadline"] = tasks._correct_night_owl_tomorrow(parsed["deadline"], text, tz_offset)
            updated = True
        if parsed.get("reminder_time"):
            pending["reminder_time"] = tasks._correct_night_owl_tomorrow(parsed["reminder_time"], text, tz_offset)
            updated = True
        if parsed.get("category"):
            raw_cat = parsed["category"]
            matched, suggestions = tasks.resolve_task_category(raw_cat)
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
            tasks._pending_set(uid, pending)
            await tasks._show_task_confirm(message, pending, uid)
        else:
            await message.answer("🤔 Не понял уточнение. Попробуй:\n<code>дедлайн завтра</code>, <code>напомни в 19</code>, <code>срочно</code>", parse_mode="HTML")

    except Exception as e:
        logger.error("_handle_task_refinement error: %s", e)
        await message.answer("❌ Ошибка при обработке. Попробуй ещё раз")


async def _handle_combined_clarification(message: Message, text: str, pending: dict, uid: int) -> None:
    """Парсим и дедлайн и напоминание из одного сообщения пользователя."""
    try:
        tz_offset, tz_label = await tasks._get_effective_tz(uid, text)
        pending["_tz_offset"] = tz_offset

        # Быстрый парсер для "через N мин/часов/дней" → treat as reminder
        relative = tasks._parse_relative_time(text, tz_offset)
        if relative:
            logger.info("_handle_combined_clarification: relative time=%s", relative)
            pending["reminder_time"] = relative
            pending.pop("_awaiting_combined", None)
            tasks._pending_set(uid, pending)
            await tasks._show_task_confirm(message, pending, uid)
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

        raw = await tasks.ask_claude(text, system=system, max_tokens=150, role="parse", temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        logger.info("_handle_combined_clarification Claude returned: %s", raw)
        parsed = json.loads(raw)

        if parsed.get("deadline"):
            pending["deadline"] = tasks._correct_night_owl_tomorrow(parsed["deadline"], text, tz_offset)
        if parsed.get("reminder_time"):
            pending["reminder_time"] = tasks._correct_night_owl_tomorrow(parsed["reminder_time"], text, tz_offset)

        pending.pop("_awaiting_combined", None)
        tasks._pending_set(uid, pending)
        await tasks._show_task_confirm(message, pending, uid)

    except Exception as e:
        logger.error("_handle_combined_clarification error: %s", e)
        await message.answer("❌ Ошибка при обработке. Попробуй ещё раз")
