"""nexus/handlers/reply_update.py — reply на сообщение бота = дополнение записи."""
from __future__ import annotations

import logging
import re
import traceback as tb
from datetime import datetime, timezone

from aiogram.types import Message

from core import memory_secrets
from core.message_pages import get_message_page
from core.reply_update import (
    apply_updates,
    asks_to_clear_date, _coerce_date,
    clear_dates,
    format_applied,
    reply_head,
    get_db_id_for_type,
    note_of_links,
    parse_reply,
)
from core.utils import react

logger = logging.getLogger("nexus.reply_update")

_MEMORY_PLAQUE_RE = re.compile(r"^🧠 Запомнил(?:\s*\[[^\]]*\])?:\s*(.+)$", re.DOTALL)


async def _move_memory_to_notes(message: Message, orig: Message, page_id: str, user_id: str) -> bool:
    """Перенос факта из 🧠 Память в 📝 Заметки: архивирует memory-строку +
    создаёт note с тем же текстом (#188). Текст факта берём из ТЕКСТА плашки
    (не из БД) — плашка уже содержит канонический fact, лишний round-trip
    в PgMemoryRepo не нужен. Возвращает True если обработано (плашка
    распозналась), False — пусть падает в обычный field-update путь."""
    orig_text = orig.text or orig.caption or ""
    m = _MEMORY_PLAQUE_RE.match(orig_text)
    if not m:
        return False
    fact_text = m.group(1).strip()
    if not fact_text:
        return False
    try:
        from core.repos.memory_repo import _repo as mem_repo
        from nexus.repos.notes_repo import NotesRepo
        today = datetime.now(timezone.utc).date().isoformat()
        note_id = await NotesRepo().add(text=fact_text, tags=[], date=today, user_id=user_id)
        if not note_id:
            await message.answer("Не записал заметку. Ответь ещё раз.")
            return True
        await mem_repo.archive(page_id, user_id=user_id)
        await message.answer(f"📝 Перенесено в заметки: {fact_text}")
        await react(message, "✍️")
    except Exception as e:
        logger.error("_move_memory_to_notes: %s", e)
        await message.answer("Не перенёс в заметки. Ответь ещё раз.")
    return True


async def _move_list_item_to_notes(message: Message, page_id: str, user_id: str) -> bool:
    """Перенос позиции 🛒 Покупки/📋 Чеклист в 📝 Заметки: архивирует
    list-item + создаёт note с тем же текстом (#192, по образцу #188
    _move_memory_to_notes выше). В отличие от memory, текст берём из БД
    (get_by_id), а не из текста плашки — плашка «Добавлено в покупки» может
    перечислять НЕСКОЛЬКО позиций разом, а маппинг (см. handle_list_buy)
    указывает на ОДНУ конкретную (последнюю созданную); вычленять её имя из
    multi-line текста регэкспом ненадёжнее одного PG lookup по уже известному
    page_id. Возвращает True если обработано (item найден), False — пусть
    падает в обычный field-update путь."""
    from core import list_manager as _lm
    if not user_id:
        return False
    item = await _lm._nexus_repo.get_by_id(page_id, user_id)
    if not item:
        item = await _lm._arcana_repo.get_by_id(page_id, user_id)
    if not item or not item.name:
        return False
    try:
        from nexus.repos.notes_repo import NotesRepo
        from core.repos.lists_repo import _repo as lists_repo
        today = datetime.now(timezone.utc).date().isoformat()
        note_id = await NotesRepo().add(
            text=item.name, tags=[], date=today, user_id=user_id,
        )
        if not note_id:
            await message.answer("Не записал заметку. Ответь ещё раз.")
            return True
        await lists_repo.archive([page_id], user_id)
        await message.answer(f"📝 Перенесено в заметки: {item.name}")
        await react(message, "✍️")
    except Exception as e:
        logger.error("_move_list_item_to_notes: %s", e)
        await message.answer("Не перенёс в заметки. Ответь ещё раз.")
    return True


async def handle_reply_update(message: Message, user_id: str = "") -> bool:
    """Если reply на сообщение бота — попытаться обновить Notion-запись.

    Возвращает True если обработано (сообщение уже отправлено пользователю),
    False — если не наш reply.
    """
    orig = message.reply_to_message
    if not orig:
        return False

    mapping = await get_message_page(message.chat.id, orig.message_id)
    if not mapping or mapping.get("bot") != "nexus":
        return False

    page_type = mapping["page_type"]
    page_id = mapping["page_id"]
    reply_text = (message.text or message.caption or "").strip()
    if not reply_text:
        return False

    try:
        if page_type == "task" and asks_to_clear_date(reply_text):
            outcome = await clear_dates("task", page_id, user_id=user_id, tg_id=message.from_user.id,
                                        chat_id=message.chat.id)
            if outcome == "cleared":
                await message.answer("✏️ Убрал дату и напоминание.")
                await react(message, "✍️")
            else:
                await message.answer("✏️ Дело повторяется, дата у него остаётся." if outcome == "repeating"
                                     else "✏️ Не нашёл это дело.")
                await react(message, "🤔")
            return True

        tz_offset = 3
        if page_type == "task":
            from nexus.handlers.tasks import _get_user_tz
            tz_offset = await _get_user_tz(message.from_user.id)
        secret = memory_secrets.find(reply_text) if page_type == "memory" else None
        if secret:                                   # said before the model reads it (#554)
            await message.answer(memory_secrets.reply(secret))
            return True
        links = note_of_links(reply_text) if page_type == "task" else ""
        updates = {"note": links} if links else await parse_reply(page_type, reply_text, tz_offset=tz_offset)
        if page_type == "task" and not links:
            from core.reply_update import merge_task_when_updates
            updates = await merge_task_when_updates(page_id, updates, reply_text, tz_offset, user_id=user_id)

        # #188: «это в заметки» на плашку памяти — не field-апдейт, а перенос
        # в другой домен (архив факта + новая запись в 📝 Заметки). pop() ДО
        # проверки "нечего менять", т.к. move_to_notes=False всегда присутствует
        # ключом в JSON-ответе Haiku (не фильтруется как null/"").
        if page_type == "memory" and updates.pop("move_to_notes", False):
            handled = await _move_memory_to_notes(message, orig, page_id, user_id)
            if handled:
                return True

        # #192: «отправь в заметки» на плашку «Добавлено в покупки» — тот же
        # паттерн, что и #188 для памяти: перенос в другой домен, а не
        # field-апдейт этой строки списка.
        if page_type == "list" and updates.pop("move_to_notes", False):
            handled = await _move_list_item_to_notes(message, page_id, user_id)
            if handled:
                return True

        if not updates:
            await message.answer("✏️ Не понял, что дополнить.")
            await react(message, "🤔")
            return True

        db_id = get_db_id_for_type(page_type)
        dates: dict = {}
        if page_type == "task" and (updates.get("deadline") or updates.get("reminder")):
            from nexus.handlers.tasks import move_task, move_refusal
            asked = {k: _coerce_date(str(updates.pop(k))) or None for k in ("deadline", "reminder") if updates.get(k)}
            res = await move_task(page_id, message.from_user.id, chat_id=message.chat.id, tz_offset=tz_offset, **asked)
            if not res.ok:
                await message.answer(move_refusal(res))
                await react(message, "🤔")
                return True
            if res.deadline_changed or asked.get("deadline"):
                dates["Дедлайн"] = res.deadline
            if res.reminder:
                if asked.get("reminder") or res.reminder_changed:
                    dates["Напоминание"] = res.reminder
            elif res.reminder_dropped:
                await message.answer("🔕 Напоминание снял (уже в прошлом)")
        applied = await apply_updates(
            page_id, page_type, db_id, updates,
            user_id=user_id, tz_offset=tz_offset,
        ) if updates else {}
        applied = {**dates, **applied}
        summary = await format_applied(applied, nothing="ничего не поменялось")

        await message.answer(reply_head(applied) + summary)
        await react(message, "✍️")
        return True

    except Exception as e:
        trace = tb.format_exc()
        logger.error("handle_reply_update error: %s", trace)
        await message.answer("Не дополнил запись. Ответь ещё раз.")
        await react(message, "🤡")
        return True
