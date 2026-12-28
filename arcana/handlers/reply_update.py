"""arcana/handlers/reply_update.py — reply на сообщение бота = дополнение записи."""
from __future__ import annotations

import logging
import traceback as tb

from aiogram.types import Message

from arcana.handlers import practice_undo
from core.arcana_gate import works as works_gate
from core import memory_secrets
from core.message_pages import get_message_page
from core.reply_update import (
    asks_to_clear_date,
    clear_dates,
    apply_updates,
    format_applied,
    reply_head,
    get_db_id_for_type,
    parse_reply,
)
from core.utils import react

logger = logging.getLogger("arcana.reply_update")


async def handle_reply_update(message: Message, user_id: str = "") -> bool:
    """Если reply на сообщение бота — попытаться обновить Notion-запись.

    Возвращает True если reply был обработан (отвечаем пользователю),
    False — если не наш reply (пусть идёт в общий route_message).
    """
    orig = message.reply_to_message
    if not orig:
        return False

    mapping = await get_message_page(message.chat.id, orig.message_id)
    if not mapping or mapping.get("bot") != "arcana":
        return False

    page_type = mapping["page_type"]
    page_id = mapping["page_id"]
    reply_text = (message.text or message.caption or "").strip()
    if not reply_text:
        return False

    # Reply на карточку триплета = правка свободным текстом (карта/трактовка),
    # как кнопка «Поправить» и как reply-правка в Nexus. Раньше session-reply шёл
    # в ограниченный _apply_session (только тема/область) → смена карты не
    # работала, а «королева мечей не король жезлов» свободным текстом улетала в
    # НОВЫЙ расклад. Теперь reply → полный триплет-correction (#B8 #B9).
    if page_type == "session":
        from arcana.handlers.sessions import correct_triplet_by_id
        try:
            ok = await correct_triplet_by_id(message, reply_text, page_id, user_id)
        except Exception as e:
            logger.error("session reply correction failed: %s", tb.format_exc())
            ok = False
        if not ok:
            await message.answer("⚠️ Триплет не найден для правки.")
        await react(message, "✍️")
        return True

    try:
        before = None
        if page_type == "work":
            before = await works_gate.snapshot(user_id, page_id)
            if before is None:
                await message.answer("✏️ Не нашла эту работу.")
                return True
        if page_type == "work" and asks_to_clear_date(reply_text):
            outcome = await clear_dates("work", page_id)
            if outcome == "cleared":
                from arcana.bot import arcana_reminder_flow
                arcana_reminder_flow.remove_jobs(page_id)
                write_id = await works_gate.moved(user_id, page_id, before)
                await message.answer("✏️ Убрала дату и напоминание.",
                                     reply_markup=practice_undo.keyboard("work_undo", write_id))
                await react(message, "✍️")
            else:
                await message.answer("✏️ Работа повторяется, дата у неё остаётся." if outcome == "repeating"
                                     else "✏️ Не нашла эту работу.")
                await react(message, "🤔")
            return True

        from core.shared_handlers import get_user_tz
        tz_offset = int(await get_user_tz(message.from_user.id))
        secret = memory_secrets.find(reply_text) if page_type == "memory" else None
        if secret:                                   # said before the model reads it (#554)
            await message.answer(memory_secrets.reply(secret))
            return True
        updates = await parse_reply(page_type, reply_text, tz_offset=tz_offset)

        # #188: в Arcana нет 📝 Заметок (Nexus-специфичная фича) — move_to_notes
        # игнорируем graceful, не даём улететь в "не поняла что дополнить".
        if page_type == "memory" and updates.pop("move_to_notes", False):
            await message.answer("📝 В Arcana заметок нет — могу поправить только сам факт/категорию.")
            await react(message, "🤔")
            return True

        if not updates:
            await message.answer("✏️ Не поняла что дополнить.")
            await react(message, "🤔")
            return True

        card = None
        if page_type == "client":
            from core.arcana_gate import clients as clients_gate
            card = await clients_gate.snapshot(user_id, page_id)
        db_id = get_db_id_for_type(page_type)
        applied = await apply_updates(
            page_id, page_type, db_id, updates,
            user_id=user_id, tz_offset=tz_offset,
        )
        summary = await format_applied(applied)

        if card is not None:
            write_id = await clients_gate.changed(user_id, page_id, card)
            if write_id:
                from arcana.handlers import practice_undo
                await message.answer(reply_head(applied) + summary,
                                     reply_markup=practice_undo.keyboard("client_undo", write_id))
                await react(message, "✍️" if reply_head(applied) else "🤔")
                return True

        # Спец-кейс: reply на работу выставил дедлайн → авто-напоминание
        # (deadline - 1 день), как в новом preview-flow.
        if page_type == "work" and "Дедлайн" in applied:
            try:
                import asyncio as _asyncio
                from datetime import datetime, timedelta, timezone as _tz
                from core.shared_handlers import get_user_tz
                from arcana.bot import arcana_reminder_flow
                from arcana.repos.works_tables import works as t_works
                from core.db import get_engine
                from core.user_manager import get_tg_ids_for_user

                deadline = applied.get("Дедлайн") or ""
                iso = deadline if "T" in deadline else f"{deadline[:10]}T09:00"
                dt = datetime.strptime(iso[:16], "%Y-%m-%dT%H:%M")
                reminder = (dt - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
                reminder_tz_offset = await get_user_tz(message.from_user.id)
                # #306: рассылаем во все чаты владельца, не только в тот,
                # откуда пришёл reply (см. work_preview.cb_work_save).
                recipients = await get_tg_ids_for_user(user_id or "")
                reminder_tz = _tz(timedelta(hours=int(reminder_tz_offset)))
                arcana_reminder_flow.remove_jobs(page_id)   # старые reminder/deadline-jobs — под новую дату
                if datetime.strptime(reminder, "%Y-%m-%dT%H:%M").replace(tzinfo=reminder_tz) <= datetime.now(_tz.utc):
                    # «Дедлайн − 1 день» уже в прошлом (дедлайн скоро). Как у Nexus
                    # (_default_reminder → None): напоминания нет, пингуем в сам дедлайн.
                    await arcana_reminder_flow.schedule_deadline_check(
                        chat_id=message.chat.id,
                        title=applied.get("Работа") or "Работа",
                        deadline_dt=iso,
                        page_id=page_id,
                        tz_offset=int(reminder_tz_offset),
                        recipients=recipients or None,
                    )
                    summary += f"\n⏰ Пингану в дедлайн: {iso.replace('T', ' ')}"
                else:
                    await arcana_reminder_flow.schedule_reminder(
                        chat_id=message.chat.id,
                        title=applied.get("Работа") or "Работа",
                        reminder_dt=reminder,
                        page_id=page_id,
                        tz_offset=int(reminder_tz_offset),
                        recipients=recipients or None,
                    )

                    def _set_reminder():
                        # `reminder` — наивная строка ЛОКАЛЬНОГО времени юзера.
                        # Вставка naive datetime в timestamptz без явного tzinfo
                        # молча трактуется как UTC (тот же баг, см. правку
                        # PgWorksRepo._set_props_sync выше).
                        rd = datetime.strptime(reminder, "%Y-%m-%dT%H:%M").replace(tzinfo=reminder_tz)
                        with get_engine().begin() as conn:
                            conn.execute(
                                t_works.update()
                                .where(t_works.c.id == int(page_id))
                                .values(reminder=rd)
                            )
                    await _asyncio.to_thread(_set_reminder)
                    summary += f"\n🔔 Напомню: {reminder.replace('T', ' ')}"
            except Exception as e:
                logger.warning("auto-reminder on reply failed: %s", e)

        write_id = await works_gate.moved(user_id, page_id, before) if before and applied else 0
        await message.answer(reply_head(applied) + summary,
                             reply_markup=practice_undo.keyboard("work_undo", write_id))
        await react(message, "✍️" if reply_head(applied) else "🤔")
        return True

    except Exception as e:
        trace = tb.format_exc()
        logger.error("handle_reply_update error: %s", trace)
        await message.answer("❌ Не удалось дополнить запись.")
        await react(message, "🤡")
        return True
