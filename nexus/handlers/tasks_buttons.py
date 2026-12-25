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
    await tasks._repo.clear_reminder(tid)
    tasks._remove_task_jobs(tid)
    task = await tasks._repo.retrieve_page(tid)
    if task and task.deadline:
        await tasks._schedule_deadline_check(
            call.message.chat.id, task.title or "Задача", tasks._deadline_wall(task, tz_offset),
            tid, tz_offset, duration_min=task.duration_min,
        )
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
    await tasks._repo.set_archived(tid)
    tasks._remove_task_jobs(tid)
    tasks._pending_set(uid, pending)
    await tasks._show_task_confirm(call.message, pending, uid)
    await call.answer()


@router.callback_query(F.data.startswith("task_undo_"))
async def task_undo(call: CallbackQuery) -> None:
    """❌ Отмена на карточке уже сохранённой задачи: убрать задачу и jobs."""
    tid = call.data[len("task_undo_"):]
    await tasks._repo.set_archived(tid)
    tasks._remove_task_jobs(tid)
    await call.message.edit_text("❌ Отмена.")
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


async def _update_streak_line(uid: int, task_id: Optional[str] = None) -> str:
    """Update SQLite streak and return a formatted line (or empty string on error)."""
    try:
        from nexus.handlers.streaks import update_streak, format_streak_msg
        tz = await tasks._get_user_tz(uid) or 3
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
        pg_task = await tasks._repo.retrieve_page(task_id)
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
    await tasks.delete_task_reminder(task_id)

    if tasks.is_recurring_task(pg_task) or (repeat and repeat != "Нет"):
        # Повторяющаяся задача: различаем напоминание и дедлайн
        msg_text = call.message.text or ""
        is_deadline = "Дедлайн:" in msg_text
        has_deadline = bool(pg_task.deadline) if pg_task else False
        if is_deadline or not has_deadline:
            # Дедлайн-сообщение ИЛИ задача без дедлайна (напр. interval every_Nd) → Done + reschedule
            await tasks._handle_recurring_deadline_done(call.message, task_id, pg_task, repeat, task_title, uid)
            await call.answer("✅ Выполнено!")
        else:
            await tasks._handle_recurring_reminder_done(call.message, task_id, task_title, uid)
            await call.answer("👍 В процессе")
    else:
        result = await tasks._repo.set_status(task_id, "Done")
        if result:
            tasks._remove_task_jobs(task_id)
            phrase = random.choice(tasks._DONE_PHRASES)
            title_line = f"\n✅ {task_title} — выполнено" if task_title else "\n✅ Выполнено"
            await call.answer("✅ Записано!")
            await tasks.react(call, "🔥")
            streak_line = await tasks._update_streak_line(uid, task_id)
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
        task = await tasks._repo.retrieve_page(task_id)
    except Exception as e:
        logger.warning("handle_reminder_reply_done: retrieve_page failed: %s", e)
    if tasks.is_recurring_task(task):
        await tasks.delete_task_reminder(task_id)
        await tasks._handle_recurring_deadline_done(msg, task_id, task, task.repeat, title or task.title, uid)
        await tasks.react(msg, "🔥")
        return
    result = await tasks._repo.set_status(task_id, "Done")
    if not result:
        await msg.reply("⚠️ Ошибка обновления задачи.")
        return
    tasks._remove_task_jobs(task_id)
    await tasks.delete_task_reminder(task_id)
    phrase = random.choice(tasks._DONE_PHRASES)
    title_line = f"\n✅ {title} — выполнено" if title else "\n✅ Выполнено"
    streak_line = await tasks._update_streak_line(uid, task_id)
    await tasks.react(msg, "🔥")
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
        await tasks._repo.set_in_progress(task_id)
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

async def _update_notion_on_reschedule(task_id: str, new_reminder: str, tz_offset: int) -> None:
    """Update Notion reminder (and deadline if needed) when user reschedules.

    If the new reminder date is after the current deadline, push
    the deadline forward to match (otherwise Notion shows overdue).
    """
    try:
        page = await tasks._repo.retrieve_page(task_id)
        if not page:
            logger.warning("_update_notion_on_reschedule: task not found %s", task_id)
            return

        update: dict = {"Напоминание": tasks._date_with_tz(new_reminder, tz_offset)}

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
                update["Дедлайн"] = tasks._date_with_tz(new_dl, tz_offset)
                logger.info("_update_notion_on_reschedule: deadline moved %s → %s", old_dl_date, new_dl)

        await tasks._repo.set_props(task_id, update)
        logger.info("_update_notion_on_reschedule: updated task %s reminder=%s", task_id[:8], new_reminder)
    except Exception as e:
        logger.error("_update_notion_on_reschedule error: %s", e)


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
        old_rem = tasks._to_local_wall(page.reminder, tz_offset) if page.reminder else (old_rem_wall or "")
        old_dl = tasks._deadline_wall(page, tz_offset)
        if not old_rem or "T" not in (old_dl or "") or not tasks._is_future_dt(new_reminder, tz_offset):
            return None
        delta = tasks._wall_dt(new_reminder) - tasks._wall_dt(old_rem)
        if not delta:
            return None
        return (tasks._wall_dt(old_dl) + delta).strftime("%Y-%m-%dT%H:%M")
    except Exception:
        return None


def _reminder_shift_line(mv: "_DeadlineMove", title: str) -> str:
    """«✅ Напоминание → … · 📌 Дедлайн → …» (+ « · 🗓 Бронь тоже перенесена»)."""
    line = f"✅ {_html_escape(title, quote=False)}: напомню {tasks._say(mv.new_rem or '')}, дедлайн {tasks._say(mv.new_iso)}"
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
            page = await tasks._repo.retrieve_page(task_id)
        except Exception as e:
            logger.warning("_reschedule_reminder_with_deadline: retrieve_page failed: %s", e)
            return None
    fired = old_rem_wall if old_rem_wall is not None else await tasks._fired_reminder_wall(task_id, page, tz_offset)
    new_dl = tasks._deadline_shift_for_reminder(page, tz_offset, new_reminder, fired)
    if not new_dl:
        return None
    mv = await tasks._move_deadline(chat_id, page, task_id, title, new_dl, tz_offset, old_rem_wall=fired)
    try:
        await tasks.delete_fired_reminder(task_id)                  # использована: следующая отложка считает от нового напоминания
    except Exception as e:
        logger.warning("delete_fired_reminder failed for %s: %s", task_id, e)
    return tasks._reminder_shift_line(mv, title)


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
            await tasks._repo.set_archived(task_id)
            if tasks._scheduler:
                for prefix in ("reminder_", "deadline_"):
                    try:
                        tasks._scheduler.remove_job(f"{prefix}{task_id}")
                        logger.info("Cancelled %s job: %s%s", prefix.rstrip("_"), prefix, task_id)
                    except Exception:
                        pass
            tasks._pending_del(uid)
            await tasks.react(message, "💔")
            await message.answer(f"🗑️ Задача «{task_title}» отменена")
            return

        # Быстрый парсер для "через N мин/часов/дней"
        relative = tasks._parse_relative_time(text, tz_offset)
        if relative:
            logger.info("handle_reschedule_reminder: relative time parsed locally: %s", relative)
            shifted = await tasks._reschedule_reminder_with_deadline(message.chat.id, task_id, task_title, relative, tz_offset)
            if shifted is None:
                await tasks._schedule_reminder(message.chat.id, task_title, relative, task_id, tz_offset)
                await tasks._update_notion_on_reschedule(task_id, relative, tz_offset)
            tasks._pending_del(uid)
            await tasks.react(message, "⚡")
            await message.answer(shifted or f"✅ {_html_escape(task_title, quote=False)}: напомню {tasks._say(relative)}")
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
            shifted = await tasks._reschedule_reminder_with_deadline(message.chat.id, task_id, task_title, reminder_time, tz_offset)
            if shifted is None:
                await tasks._schedule_reminder(message.chat.id, task_title, reminder_time, task_id, tz_offset)
                await tasks._update_notion_on_reschedule(task_id, reminder_time, tz_offset)
            tasks._pending_del(uid)
            await tasks.react(message, "⚡")
            await message.answer(shifted or f"✅ {_html_escape(task_title, quote=False)}: напомню {tasks._say(reminder_time)}")
        else:
            await message.answer("❌ Не смог парсить дату. Попробуй ещё раз")
    except Exception as e:
        logger.error("handle_reschedule error: %s", e)
        await message.answer("⚠️ Ошибка при обработке")
