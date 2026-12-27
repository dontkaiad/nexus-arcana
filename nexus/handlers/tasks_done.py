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
    from core.repos.pg_tasks_repo import (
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

    cid = chat_id or message.chat.id
    note = (data.get("note") or "").strip()
    created = await _tasks.deeds.create(
        user_id=user_id, title=data["title"], priority=real_priority or "🟡 Важно",
        category=real_category or "💳 Прочее", deadline=data.get("deadline") or "",
        reminder=data.get("reminder_time") or "", tz_offset=tz_offset, tg_id=uid, chat_id=cid,
        duration=data.get("duration_min"), note=note, repeat=data.get("repeat") or "",
        day_of_week=data.get("day_of_week"), repeat_time=data.get("repeat_time"))
    if not created.ok:
        await message.answer("⚠️ Ошибка записи в PG.")
        return
    result = created.task_id

    # Запоминаем последнюю созданную запись для контекстного редактирования
    _tasks.last_record_set(uid, "task", result)
    _tasks._last_task_set(uid, result)  # окно для уточнений (TTL 10 мин, потолок 30)

    deadline_display = _tasks._say(data.get("deadline") or "")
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
        _rem_line = f"\n🔔 Напомню: {reminder_display}" if reminder_display else "\n🔔 Без напоминания"
    else:
        _rem_line = f"\n🔔 Напоминание: {reminder_display}" if reminder_display else ""
    # only what is set is said: no «без даты», no empty «Напоминание»
    _deadline_line = f"\n📅 Дедлайн: {deadline_display}" if deadline_display else ""
    text_content = (
        f"⚡ <b>Задача создана!</b>\n"
        f"📌 {data['title']}\n"
        f"🏷 {real_category} · {_tasks._priority_display(real_priority)}"
        f"{_deadline_line}{_rem_line}{duration_line}{repeat_line}{note_line}"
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
            from core.message_pages import link_own_message, save_message_page
            await save_message_page(
                chat_id=message.chat.id,
                message_id=_confirm_msg_id,
                page_id=result,
                page_type="task",
                bot="nexus",
            )
            if not getattr(message.from_user, "is_bot", False) and message.message_id != _confirm_msg_id:
                await link_own_message(message.chat.id, message.message_id, result, "task", "nexus")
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


async def drop_task(task_id: str, tg_id: int, *, meeting: str = "ask"):
    """Отменить дело из чата. → (результат, что ответить, кнопки вопроса про встречу или None)."""
    res = await _tasks.deeds.cancel(task_id, user_id=await _tasks.get_user_id(tg_id) or "", tg_id=tg_id,
                                    source="bot", meeting=meeting, notify=_tasks._notify_friend_via_zarya)
    title = _html_escape(res.title, quote=False)
    if res.ok:
        extra = res.meeting_note
        if res.meeting_stays:
            extra += f"\n🗓 Встреча осталась: {_tasks._say(res.meeting_stays)}."
        return res, f"🗑️ Задача «{title}» отменена{extra}", None
    if res.outcome == "ask_meeting":
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Да, отменить и встречу", callback_data=f"task_drop_yes_{task_id}"),
            InlineKeyboardButton(text="Нет", callback_data="task_drop_no"),
        ]])
        return res, f"🗓 У задачи «{title}» есть встреча. Отменить и встречу? Друг получит сообщение.", kb
    return res, {
        _tasks.deeds.NOT_FOUND: "🔍 Не нашёл задачу.",
        _tasks.deeds.ALREADY: f"Задача «{title}» уже отменена.",
        "meeting_failed": "⚠️ Не получилось отменить запись, задачу оставил.",
    }.get(res.outcome, "⚠️ Ошибка при отмене задачи."), None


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

    _, text, kb = await drop_task(task_id, message.from_user.id)
    await message.answer(text, reply_markup=kb)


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
        res = await _tasks.mark_done(task_id, uid, chat_id=message.chat.id)
        await message.answer(_tasks.done_text(res, title))
        await _tasks.say_expense(message, res)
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
    task_id = call.data[len("task_done_select_"):]
    await call.message.edit_reply_markup()
    res = await _tasks.mark_done(task_id, call.from_user.id, chat_id=call.message.chat.id)
    if not res.ok and res.outcome != _tasks.deeds.ALREADY:
        await call.answer(_tasks.done_text(res), show_alert=True)
        return
    if res.recurring:
        await call.message.answer(_tasks.done_text(res))
    else:
        await call.message.reply(_tasks.done_text(res))
    await _tasks.say_expense(call.message, res)
    await _tasks.toast(call, "✅ Выполнено!" if res.recurring else "✅ Записано!")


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
    done_titles, extra, streak = [], [], ""
    for _, title, task_id, _task in tasks:
        if task_id not in selected:
            continue
        res = await _tasks.mark_done(task_id, uid, chat_id=call.message.chat.id)
        if res.recurring and (res.ok or res.outcome == _tasks.deeds.ALREADY):
            await call.message.answer(_tasks.done_text(res))
        elif res.ok:
            done_titles.append(title)
            streak = _tasks.streak_line(res) or streak
        elif res.outcome != _tasks.deeds.ALREADY:
            await call.message.answer(f"{title}: {_tasks.done_text(res)}")
        extra.append(res)
    if done_titles:
        lines = "\n".join(f"✅ {t}" for t in done_titles)
        await call.message.edit_text(f"{_random.choice(_tasks._DONE_PHRASES)}\n{lines}{streak}")
    else:
        await call.message.edit_text("✓ Отмечено." if any(r.ok for r in extra) else "Новых отметок нет.")
    for res in extra:
        await _tasks.say_expense(call.message, res)


@router.callback_query(F.data == "done_multi_cancel")
async def cb_done_multi_cancel(call: CallbackQuery) -> None:
    await call.answer("Отменено")
    uid = call.from_user.id
    _tasks._done_multi_tasks.pop(uid, None)
    _tasks._done_multi_selected.pop(uid, None)
    await call.message.edit_reply_markup()


@router.callback_query(F.data.startswith("texp:"))
async def on_task_expense(call: CallbackQuery) -> None:
    """«Да» / «Нет» под «Записать расход?»; само действие в core/deeds."""
    _, answer, task_id, cycle = call.data.split(":", 3)
    uid = call.from_user.id
    user_id = await _tasks.get_user_id(uid) or ""
    if answer == "y":
        res = await _tasks.deeds.confirm_expense(task_id, cycle, user_id=user_id, tg_id=uid)
    else:
        res = await _tasks.deeds.decline_expense(task_id, cycle, user_id=user_id)
    if res.outcome == _tasks.deeds.NOT_FOUND:
        await call.answer("⚠️ Не нашёл эту задачу.", show_alert=True)
        return
    if res.outcome == _tasks.deeds.FAILED:
        await call.answer("⚠️ Не записал расход. Нажми «Да» ещё раз.", show_alert=True)
        return
    if res.outcome == _tasks.deeds.ALREADY:             # a second press: the message already says what was done
        await _tasks.toast(call, "Этот вопрос уже закрыт")
        return
    if res.expense:
        said = f"📤 Записал расход: {_tasks.money(res.expense.amount)} ₽ — {res.expense.description}"
    else:
        said = "Расход не записываю."
    try:
        await call.message.edit_text(said, parse_mode=None)
    except Exception as e:  # noqa: BLE001
        logger.info("expense answer not shown: %s", type(e).__name__)
    await _tasks.toast(call, "✅" if res.expense else "Ок")


# ── Трата/доход ↔ задача (find_task_matches_for_finance) ────────────────────

@router.callback_query(F.data.startswith("task_cross_") & (F.data != "task_cross_no"))
async def on_task_cross(query: CallbackQuery) -> None:
    task_id = query.data[len("task_cross_"):]
    uid = query.from_user.id
    # Деньги уже записаны классификатором (это и вызвало кнопку): расход из заметки не пишем.
    res = await _tasks.mark_done(task_id, uid, chat_id=query.message.chat.id, spend=False)
    if not res.ok:
        await query.answer("❓ Уже закрыта или не найдена." if res.outcome != _tasks.deeds.FAILED else "⚠️ Не получилось.")
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return
    if res.recurring:
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await query.message.answer(_tasks.done_text(res))
        await _tasks.toast(query, f"✅ {res.title} отмечена")
        return
    await _tasks.toast(query, f"✅ {res.title} закрыта")
    try:
        await query.message.edit_text(f"✅ <b>{res.title}</b> — закрыта{_tasks.streak_line(res)}", parse_mode="HTML")
    except Exception:
        pass


@router.callback_query(F.data == "task_cross_no")
async def on_task_cross_no(query: CallbackQuery) -> None:
    await query.answer("👌")
    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
