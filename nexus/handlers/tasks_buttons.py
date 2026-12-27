"""The buttons of a task and of its reminder, and moving a reminder by words.

Moved out of nexus/handlers/tasks.py (#475)."""
from __future__ import annotations

import re as _re
import random
from aiogram import F
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from datetime import datetime, timedelta, timezone
from html import escape as _html_escape
from typing import Optional
from nexus.handlers import tasks

router = tasks.router
logger = tasks.logger


# ── Callbacks ──────────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("task_deadline_"))
async def task_deadline_choice(call: CallbackQuery) -> None:
    """Выбор дедлайна после того как напоминание уже задано (поток 'напомни')."""
    from datetime import timedelta
    uid = call.from_user.id
    d = tasks._pending_get(uid)
    if not d:
        await call.answer("Нет данных.")
        return

    choice = call.data  # task_deadline_same / task_deadline_plus1 / task_deadline_plus3
    reminder_time = d.get("reminder_time", "")
    _tz = timezone(timedelta(hours=await tasks._get_user_tz(uid)))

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
    tasks._pending_set(uid, d)

    await call.message.edit_reply_markup()
    await call.answer()

    # Поток "без напомни": после дедлайна → спросить когда напомнить
    if then_ask_remind:
        deadline_display = tasks._say(d.get("deadline") or "без даты")
        msg = await call.message.answer(
            f"📌 <b>{d.get('title')}</b>\n"
            f"🏷 {d.get('category', '?')} · {tasks._priority_display(d.get('priority'))}\n"
            f"📅 Дедлайн: {deadline_display}\n\n"
            f"<b>⏰ Когда напомнить?</b>\n"
            f"Примеры: <code>завтра в 10:00</code>, <code>в 15:00</code>, <code>через 2 часа</code>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🚫 Без напоминания", callback_data="task_save"),
                tasks.cancel_button("❌ Отмена", "task_cancel"),
            ]])
        )
        d["msg_id"] = msg.message_id
        tasks._pending_set(uid, d)
        return

    await tasks._do_save_task(call.message, d, chat_id=call.message.chat.id, uid=uid)
    tasks._pending_del(uid)


@router.callback_query(F.data == "task_refine_yes")
async def task_refine_yes(call: CallbackQuery) -> None:
    """Пользователь подтвердил что это уточнение задачи."""
    uid = call.from_user.id
    d = tasks._pending_get(uid)
    if not d or not d.get("_refine_text"):
        await call.answer("⏰ Сессия истекла.")
        return
    text = d.pop("_refine_text")
    d["_force_refine"] = True
    tasks._pending_set(uid, d)
    await call.message.edit_reply_markup()
    await call.answer()
    await tasks._handle_task_refinement(call.message, text, d, uid)


@router.callback_query(F.data == "task_refine_no")
async def task_refine_no(call: CallbackQuery, user_id: str = "") -> None:
    """Пользователь сказал что это новое сообщение — сбросить pending и обработать."""
    uid = call.from_user.id
    d = tasks._pending_get(uid)
    text = d.get("_refine_text", "") if d else ""
    tasks._pending_del(uid)
    await call.message.edit_reply_markup()
    await call.answer()
    if text:
        from nexus.nexus_bot import process_text
        from core.utils import message_as_actor
        await process_text(message_as_actor(call, text), text, user_id=user_id, agent=False)


@router.callback_query(F.data == "task_practice")
async def task_practice(call: CallbackQuery) -> None:
    uid = call.from_user.id
    d = tasks._pending_get(uid)
    if d:
        d["for_practice"] = True
        tasks._pending_set(uid, d)
    await call.message.edit_reply_markup()
    await call.answer("🔮 Для практики")

@router.callback_query(F.data == "task_personal")
async def task_personal(call: CallbackQuery) -> None:
    uid = call.from_user.id
    d = tasks._pending_get(uid)
    if d:
        d["for_practice"] = False
        tasks._pending_set(uid, d)
    await call.message.edit_reply_markup()
    await call.answer("🏠 Для себя")

@router.callback_query(F.data == "task_save")
async def task_save(call: CallbackQuery) -> None:
    uid = call.from_user.id
    data = tasks._pending_pop(uid)
    if not data:
        await call.answer("Нет данных.")
        return
    await call.message.edit_reply_markup()
    await tasks._do_save_task(call.message, data, chat_id=call.message.chat.id, uid=uid)
    await call.answer()

async def _notify_friend_via_zarya(b, text: str, *, cancel_kb: bool = False) -> Optional[bool]:
    """DM другу от имени Зари: общий код в core.booking.owner_cancel."""
    from core.booking.owner_cancel import notify_friend
    return await notify_friend(b, text, cancel_kb=cancel_kb, bot_cls=tasks.Bot)


def _deadline_wall(task, tz_offset: int) -> str:
    """Дедлайн задачи как локальная настенная строка: дата для «весь день»,
    иначе 'YYYY-MM-DDTHH:MM'. Пусто, если дедлайна нет."""
    if not task or not task.deadline:
        return ""
    if getattr(task, "deadline_all_day", False):
        return task.deadline[:10]
    return tasks._to_local_wall(task.deadline, tz_offset)


@router.callback_query(F.data.startswith("task_noremind_"))
async def task_noremind(call: CallbackQuery) -> None:
    """🔕 на карточке авто-сохранённой задачи: убрать напоминание, оставить
    дедлайн-пинг (без него задача вообще никого не напомнит)."""
    tid = call.data[len("task_noremind_"):]
    tz_offset = await tasks._get_user_tz(call.from_user.id)
    res = await tasks.move_task(tid, call.from_user.id, chat_id=call.message.chat.id, tz_offset=tz_offset, reminder="")
    if not res.ok:
        await call.answer(tasks.move_refusal(res))
        return
    body = call.message.html_text or ""
    body = _re.sub(r"🔔 Напомню:[^\n]*", "🔕 Без напоминания", body)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить", callback_data=f"task_edit_{tid}")],
        [tasks.cancel_button("❌ Отмена", f"task_undo_{tid}"),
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
    task = await tasks._repo.retrieve_page(tid)
    if not task:
        await call.answer("Не нашла задачу.", show_alert=True)
        return
    tz_offset = await tasks._get_user_tz(uid)
    pending = {
        "title": task.title, "category": task.category, "priority": task.priority,
        "deadline": tasks._deadline_wall(task, tz_offset) or None,
        "reminder_time": tasks._to_local_wall(task.reminder, tz_offset) if task.reminder else None,
        "duration_min": task.duration_min, "note": task.note, "user_id": task.user_id,
        "for_practice": False, "_tz_offset": tz_offset, "msg_id": call.message.message_id,
    }
    res, text, _ = await tasks.drop_task(tid, uid, meeting="stay")     # «изменить» = убрать и собрать заново
    if not res.ok:
        await call.answer(text, show_alert=True)
        return
    tasks._pending_set(uid, pending)
    await tasks._show_task_confirm(call.message, pending, uid)
    await call.answer()


@router.callback_query(F.data.startswith("task_undo_"))
async def task_undo(call: CallbackQuery) -> None:
    """❌ Отмена на карточке уже сохранённой задачи: убрать задачу и jobs."""
    tid = call.data[len("task_undo_"):]
    res, text, kb = await tasks.drop_task(tid, call.from_user.id)
    await call.message.edit_text("❌ Отмена." if res.ok and not res.meeting_stays else text, reply_markup=kb)
    await call.answer()


@router.callback_query(F.data.startswith("task_drop_yes_"))
async def task_drop_yes(call: CallbackQuery) -> None:
    _, text, _ = await tasks.drop_task(call.data[len("task_drop_yes_"):], call.from_user.id, meeting="cancel")
    await call.message.edit_text(text)
    await call.answer()


@router.callback_query(F.data == "task_drop_no")
async def task_drop_no(call: CallbackQuery) -> None:
    await call.message.edit_text("Оставил, ничего не менял.")
    await call.answer()


@router.callback_query(F.data == "task_cancel")
async def task_cancel(call: CallbackQuery) -> None:
    tasks._pending_del(call.from_user.id)
    await call.message.edit_text("❌ Отмена.")
    await call.answer()

@router.callback_query(F.data == "task_ok")
async def task_ok_cb(call: CallbackQuery) -> None:
    """Кнопка «👌 Ок» — просто убрать клавиатуру."""
    await call.message.edit_reply_markup()
    await call.answer()


# task_subtask callback вынесен в core/subtasks_handler.py — общий для Nexus
# и Arcana. Регистрируется через include_router в обоих ботах.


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
    task_id = call.data.split("_", 2)[2]
    # Нажатая плашка остаётся как есть: снимаем кнопки и забываем её до того, как действие «погасит» остальные.
    await call.message.edit_reply_markup()
    await tasks.delete_task_reminder(task_id)
    res = await tasks.mark_done(task_id, call.from_user.id, chat_id=call.message.chat.id)
    if not res.ok and res.outcome != tasks.deeds.ALREADY:
        await call.answer(tasks.done_text(res), show_alert=True)
        return
    if res.recurring:
        await call.message.answer(tasks.done_text(res))
    else:
        await tasks.react(call, "🔥")
        await call.message.reply(tasks.done_text(res))
    await tasks.say_expense(call.message, res)
    await tasks.toast(call, "✅ Выполнено!" if res.recurring else "✅ Записано!")


async def handle_reminder_reply_done(msg: Message, task_id: str, title: str = "") -> None:
    """Reply «сделано/готово/да/✅» на плашку напоминания = то же «Сделано», что и кнопка."""
    from nexus.handlers.utils import react
    await tasks.delete_task_reminder(task_id)
    res = await tasks.mark_done(task_id, msg.from_user.id, chat_id=msg.chat.id)
    if not res.ok and res.outcome != tasks.deeds.ALREADY:
        await msg.reply(tasks.done_text(res))
        return
    await react(msg, "🔥")
    if res.recurring:
        await msg.answer(tasks.done_text(res))
    else:
        await msg.reply(tasks.done_text(res, title))
    await tasks.say_expense(msg, res)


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

    tasks._pending_set(uid, {"task_id": task_id, "action": "reschedule", "title": task_title})
    await call.message.edit_reply_markup()
    await tasks.delete_task_reminder(task_id)
    support = random.choice(tasks._SUPPORT_NOT_DONE)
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
        await tasks.edit_task(task_id, call.from_user.id, chat_id=call.message.chat.id, status="In progress")
    except Exception as e:
        logger.warning("task_wip: failed to set In progress: %s", e)

    tasks._pending_set(uid, {"task_id": task_id, "action": "reschedule", "title": task_title})
    await call.message.edit_reply_markup()
    await tasks.delete_task_reminder(task_id)
    support = random.choice(tasks._SUPPORT_WIP)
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

    tasks._pending_set(uid, {"task_id": task_id, "action": "reschedule", "title": task_title})
    await call.message.edit_reply_markup()
    support = random.choice(tasks._SUPPORT_POSTPONE)
    await call.message.answer(
        f"{support}\n\n"
        "⏰ <b>Когда напомнить снова?</b>\n"
        "Примеры: <code>завтра в 10:00</code>, <code>через 2 часа</code>, <code>в понедельник</code>"
    )

async def _fired_reminder_wall(task_id: str, page, tz_offset: int) -> str:
    """Локальное время сработавшего напоминания (из SQLite), если в PG напоминания уже нет; иначе ''.
    Живое напоминание в PG всегда главнее (его могли поставить заново после срабатывания)."""
    if not task_id or (page is not None and getattr(page, "reminder", "")):
        return ""
    try:
        iso = await tasks.get_fired_reminder(task_id)
        return tasks._to_local_wall(iso, tz_offset) if iso else ""
    except Exception as e:
        logger.warning("_fired_reminder_wall failed for %s: %s", task_id, e)
        return ""


def _reminder_shift_line(res, title: str) -> str:
    """«✅ напомню …, дедлайн …» (+ « · 🗓 Бронь тоже перенесена»)."""
    line = (f"✅ {_html_escape(title, quote=False)}: напомню {tasks._say(res.reminder)}, "
            f"дедлайн {tasks._say(res.deadline)}")
    if res.meeting_moved:
        line += " · 🗓 Бронь тоже перенесена"
    if res.notify_warn:
        line += f"\n{res.notify_warn}"
    return line


async def _postpone_reminder(chat_id: int, task_id: str, title: str, new_reminder: str, tg_id: int,
                             tz_offset: int, page=None):
    """Отложить напоминание. Без встречи дедлайн едет за ним; у дела со встречей двигается только напоминание.
    → (результат, ответ, когда сказать есть что сверх «напомню», иначе "")."""
    fired = await tasks._fired_reminder_wall(task_id, page, tz_offset)
    res = await tasks.move_task(task_id, tg_id, chat_id=chat_id, tz_offset=tz_offset, reminder=new_reminder,
                                drag_deadline=True, fired_wall=fired)
    if res.ok and (res.meeting_stays or res.meeting_unchecked):
        return res, "\n".join([f"✅ {_html_escape(title, quote=False)}: напомню {tasks._say(res.reminder)}",
                               *tasks.meeting_kept_lines(res)])
    if not res.ok or not res.deadline_changed:
        return res, ""
    try:
        await tasks.delete_fired_reminder(task_id)                  # использована: следующая отложка считает от нового напоминания
    except Exception as e:
        logger.warning("delete_fired_reminder failed for %s: %s", task_id, e)
    return res, _reminder_shift_line(res, title)


def _is_future_dt(dt_str: str, tz_offset: int) -> bool:
    """True если dt_str (YYYY-MM-DD[THH:MM]) в будущем относительно now(tz).

    Anti-loop guard: перенос в прошлое заставит _schedule_reminder сработать
    мгновенно (missed ≤ 120с) → напоминание всплывёт снова → петля."""
    try:
        dt_str = tasks._ensure_datetime(dt_str)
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
    tasks._pending_set(message.from_user.id, {
        "task_id": task_id, "action": "reschedule", "title": title or "",
    })
    await tasks.handle_reschedule_reminder(message)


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
    pending = tasks._pending_get(message.from_user.id)
    if not pending or pending.get("action") != "reschedule":
        return False
    # Реакцию ставит сама handle_reschedule_reminder (⚡ на перенос, 💔 на
    # отмену, никакой — если дату не удалось распознать и ждём повторный
    # ввод) — дублирующий react() здесь затирал 💔 на ⚡ и подсвечивал ⚡
    # даже на «не смог распарсить дату».
    await tasks.handle_reschedule_reminder(message, text=text)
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
    return bool(words & tasks._CANCEL_INTENT_WORDS)


async def _answer_new_time(message: Message, uid: int, task_id: str, title: str, when: str, tz_offset: int) -> None:
    res, shifted = await _postpone_reminder(message.chat.id, task_id, title, when, uid, tz_offset)
    if not res.ok:
        if res.outcome in (tasks.deeds.NOT_FOUND, tasks.deeds.CLOSED):      # after anything else they answer again
            tasks._pending_del(uid)
        await message.answer(tasks.move_refusal(res))
        return
    tasks._pending_del(uid)
    await tasks.react(message, "⚡")
    await message.answer(shifted or f"✅ {_html_escape(title, quote=False)}: напомню {tasks._say(when)}")


async def handle_reschedule_reminder(message: Message, text: Optional[str] = None) -> None:
    """Обработка переноса напоминания."""
    from core.config import config
    from core.layout import maybe_convert
    uid = message.from_user.id
    pending = tasks._pending_get(uid)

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
                pg_page = await tasks._repo.retrieve_page(task_id)
                if pg_page:
                    task_title = pg_page.title
            except Exception:
                pass

        text = tasks.maybe_convert(text if text is not None else message.text)
        tz_offset, tz_label = await tasks._get_effective_tz(uid, text)

        # Вместо даты пользователь просит отменить задачу целиком —
        # не пытаемся парсить это как время, а сразу архивируем.
        if tasks._is_cancel_intent(text):
            res, answer, kb = await tasks.drop_task(task_id, uid)
            tasks._pending_del(uid)
            if res.ok:
                await tasks.react(message, "💔")
            await message.answer(answer, reply_markup=kb)
            return

        # Быстрый парсер для "через N мин/часов/дней"
        relative = tasks._parse_relative_time(text, tz_offset)
        if relative:
            logger.info("handle_reschedule_reminder: relative time parsed locally: %s", relative)
            await _answer_new_time(message, uid, task_id, task_title, relative, tz_offset)
            return

        reminder_time = tasks.wall_from_reply(text, tz_offset) or await tasks._haiku_parse_reminder_dt(text, tz_offset, tz_label)

        if reminder_time:
            # Anti-loop: перенос в прошлое сработает мгновенно → петля. Переспросить,
            # pending НЕ удаляем — следующее сообщение повторит попытку.
            if not tasks._is_future_dt(reminder_time, tz_offset):
                await message.answer(
                    "⏰ Это время уже прошло. Укажи будущее:\n"
                    "<code>в 19:00</code>, <code>завтра в 10:00</code>, <code>через 2 часа</code>",
                    parse_mode="HTML",
                )
                return
            await _answer_new_time(message, uid, task_id, task_title, reminder_time, tz_offset)
        else:
            await message.answer("❌ Не смог парсить дату. Попробуй ещё раз")
    except Exception as e:
        logger.error("handle_reschedule error: %s", e)
        await message.answer("⚠️ Ошибка при обработке")
