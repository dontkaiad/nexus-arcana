"""Saving a task and marking it: from a button, done and cancelled by words, the match with money.

Moved out of nexus/handlers/tasks.py (#475)."""
from __future__ import annotations

import re as _re
import asyncio
import random
from aiogram import F
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from core.date_extract import parse_when as _parse_when, to_local_wall as _to_local_wall
from core.duration import format_duration
from core.props import _number, _relation, _select, _text, _title
from core.recurrence import interval_label as _interval_label, parse_repeat_time as _parse_repeat_time
from core.task_reminder_msg import delete_task_reminder
from core.utils import cancel_button
from datetime import datetime, timedelta, timezone
from html import escape as _html_escape
from nexus.handlers.utils import react
from nexus.repos.tasks_repo import _repo
from nexus.handlers import tasks as _tasks

router = _tasks.router
logger = _tasks.logger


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
        tz_offset = await _tasks._get_user_tz(uid)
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
        props["Дедлайн"] = _tasks._date_with_tz(data["deadline"], tz_offset)
    if data.get("reminder_time"):
        props["Напоминание"] = _tasks._date_with_tz(data["reminder_time"], tz_offset)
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
    _tasks.last_record_set(uid, "task", result)
    _tasks._last_task_set(uid, result)  # окно для уточнений (TTL 10 мин, потолок 30)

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
        await _tasks._schedule_reminder(cid, data["title"], data["reminder_time"], result, tz_offset)

    if data.get("deadline") and not has_reminder:
        deadline = data["deadline"]
        if "T" not in deadline:
            deadline = deadline + "T09:00"
        logger.info("_do_save_task: scheduling deadline task_id=%s deadline=%s", result[:8], deadline)
        await _tasks._schedule_deadline_check(cid, data["title"], deadline, result, tz_offset,
                                        duration_min=data.get("duration_min"))

    deadline_display = _tasks._say(data.get("deadline") or "без даты")
    reminder_display = _tasks._say(data.get("reminder_time") or "")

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
        f"🏷 {real_category} · {_tasks._priority_display(real_priority)}\n"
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
        _routine_cats = ("Дом",)              # сюда же относятся продукты домой
        _is_routine = _is_routine or data.get("category", "") in _routine_cats
        _uid = uid or message.from_user.id   # у callback-сообщения from_user — бот
        _norm_title = title.strip().lower()
        if _norm_title:
            _tasks._autosuggest_counts[_uid][_norm_title] += 1
        _repeat_count = _tasks._autosuggest_counts[_uid].get(_norm_title, 0)
        if (title and title.strip() and _is_high_priority and not _is_routine
                and not _recall_shown and _repeat_count >= _tasks._AUTOSUGGEST_MIN_REPEATS):
            await suggest_memory(message, title.strip(), data.get("user_id", ""))
        nudge = await _tasks._check_procrastination_nudge(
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
    tz_offset, _tz_label = await _tasks._get_effective_tz(uid, text)
    now = datetime.now(timezone(timedelta(hours=tz_offset)))
    has_remind = _tasks._has_remind_word(text)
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
        _tasks._pending_set(uid, data)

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
        auto = _tasks._default_reminder(deadline, tz_offset)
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
    tz_offset = await _tasks._get_user_tz(uid)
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
        dl = _tasks._deadline_wall(t, tz_offset)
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
    from core.booking.owner_cancel import cancel_linked
    return await cancel_linked(nexus_task_id=task_id, notify=_tasks._notify_friend_via_zarya) or ""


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
        if _tasks._scheduler:
            for prefix in ("reminder_", "deadline_"):
                try:
                    _tasks._scheduler.remove_job(f"{prefix}{task_id}")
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
        if _tasks.is_recurring_task(task):
            await _tasks._handle_recurring_deadline_done(message, task_id, task, repeat, title, uid)
            return
        result = await _repo.set_status(task_id, "Done")
        if result:
            _tasks._remove_task_jobs(task_id)
            phrase = random.choice(_tasks._DONE_PHRASES)
            streak_line = await _tasks._update_streak_line(uid, task_id)
            await message.answer(f"{phrase}\n✅ {title} — выполнено{streak_line}")
            await _expense_from_note_on_done(message, task, uid, user_id)
        else:
            await message.answer("⚠️ Ошибка обновления в Notion.")
        return

    # Несколько одинаковых матчей — мультиселект (до 5)
    top = scored[:5]
    _tasks._done_multi_tasks[uid] = top
    _tasks._done_multi_selected[uid] = set()
    await message.answer(
        "🔍 Нашёл несколько подходящих задач. Выбери нужные и нажми ✅ Готово:",
        reply_markup=_tasks._done_multi_kb(uid),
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

    if _tasks.is_recurring_task(sel_task) or (repeat and repeat != "Нет") or repeat_time:
        await call.answer("✅ Выполнено!")
        await _tasks._handle_recurring_deadline_done(call.message, task_id, sel_task, repeat, title_text, uid)
        return

    result = await _repo.set_status(task_id, "Done")
    if result:
        _tasks._remove_task_jobs(task_id)
        phrase = random.choice(_tasks._DONE_PHRASES)
        streak_line = await _tasks._update_streak_line(uid, task_id)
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
    selected = _tasks._done_multi_selected.setdefault(uid, set())
    selected.discard(task_id) if task_id in selected else selected.add(task_id)
    if not _tasks._done_multi_tasks.get(uid):
        await call.message.edit_text("⏱ Сессия истекла.")
        return
    await call.message.edit_reply_markup(reply_markup=_tasks._done_multi_kb(uid))


@router.callback_query(F.data == "done_multi_confirm")
async def cb_done_multi_confirm(call: CallbackQuery) -> None:
    import random as _random
    await call.answer()
    uid = call.from_user.id
    selected = _tasks._done_multi_selected.pop(uid, set())
    tasks = _tasks._done_multi_tasks.pop(uid, [])
    if not selected:
        await call.message.edit_text("☐ Ничего не выбрано.")
        return
    done_titles = []
    last_done_task_id = None
    for _, title, task_id, task in tasks:
        if task_id not in selected:
            continue
        repeat = task.repeat if task else "Нет"
        if _tasks.is_recurring_task(task):
            await _tasks._handle_recurring_deadline_done(call.message, task_id, task, repeat, title, uid)
        else:
            result = await _repo.set_status(task_id, "Done")
            if result:
                _tasks._remove_task_jobs(task_id)
                done_titles.append(title)
                last_done_task_id = task_id
                if task:
                    await _expense_from_note_on_done(call.message, task, uid)
    if done_titles:
        phrase = _random.choice(_tasks._DONE_PHRASES)
        # #116: раньше сюда попадал task_id — последнее значение цикла ПО
        # ВСЕМ показанным задачам, а не по реально отмеченным. last_done_task_id
        # хранит id последней успешно завершённой (не-повторяющейся) задачи.
        streak_line = await _tasks._update_streak_line(uid, last_done_task_id)
        lines = "\n".join(f"✅ {t}" for t in done_titles)
        await call.message.edit_text(f"{phrase}\n{lines}{streak_line}")
    else:
        await call.message.edit_text("⚠️ Ошибка обновления в Notion.")


@router.callback_query(F.data == "done_multi_cancel")
async def cb_done_multi_cancel(call: CallbackQuery) -> None:
    await call.answer("Отменено")
    uid = call.from_user.id
    _tasks._done_multi_tasks.pop(uid, None)
    _tasks._done_multi_selected.pop(uid, None)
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
    if _tasks.is_recurring_task(task):
        # Трата закрывает «сегодняшний» цикл, а не серию (#376): тот же путь, что у кнопки.
        await query.answer(f"✅ {task.title} отмечена")
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await _tasks._handle_recurring_deadline_done(query.message, task_id, task, task.repeat, task.title, uid)
        return
    result = await _repo.set_status(task_id, "Done")
    if not result:
        await query.answer("⚠️ Не получилось.")
        return
    _tasks._remove_task_jobs(task_id)
    streak_line = await _tasks._update_streak_line(uid, task_id)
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
