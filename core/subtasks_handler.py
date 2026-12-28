"""core/subtasks_handler.py — общий handler для кнопки «📋 Подзадачи».

Сёстры: Nexus (задачи) и Arcana (работы) одинаково разбиваются на чеклист
из 🗒️ Списки с relation на родительскую задачу/работу. Раньше callback жил
в nexus/handlers/tasks.py и в Arcana не работал. Теперь — общий handler,
оба бота создают свой router через ``make_subtasks_router()``.

Callback data: ``task_subtask_{rel_type}_{page_id}``
- rel_type ∈ {"task", "work"} — какое relation писать
- page_id — PG BigInteger id родительской задачи/работы (например "59"),
  который кнопка получает напрямую из ``pg_tasks_repo.create`` /
  ``pg_works_repo`` при создании записи. Если формат не распознан —
  выдаём ошибку и NOT создаём сироту (fixes #109).
"""
from __future__ import annotations

import logging
import re
from html import escape

from aiogram import F, Router
from aiogram.types import CallbackQuery

logger = logging.getLogger("core.subtasks_handler")

# PG BigInteger id ✅ Задачи / 🔮 Работы (str(pid) из pg_*_repo.create)
_PG_ID_RE = re.compile(r'^\d+$')


async def _own_record(rel_type: str, record_id: str, user_id: str):
    """Дело или работа по id, только своя. Без владельца, чужая или пропавшая — None."""
    if not user_id:
        return None
    try:
        if rel_type == "work":
            from arcana.repos.pg_works_repo import PgWorksRepo
            record = await PgWorksRepo().find_by_id(record_id, user_id)
        else:
            from core.repos.pg_tasks_repo import PgTasksRepo
            record = await PgTasksRepo().retrieve_page(record_id, user_id)
    except Exception as e:  # noqa: BLE001 — a press is never silent
        logger.error("task_subtask: read failed rel=%s (%s)", rel_type, type(e).__name__)
        return None
    return record if record is not None and record.user_id == user_id else None


async def task_subtask_cb(call: CallbackQuery) -> None:
    from core.list_manager import pending_set as list_pending_set
    from core.user_manager import get_user_id

    parts = call.data.split("_", 3)
    rel_type = parts[2] if len(parts) > 2 else "task"
    raw_id = parts[3] if len(parts) > 3 else ""

    # Resolve the parent id for the relation.
    # Buttons store the PG BigInteger id directly. Legacy truncated Notion
    # callbacks used to be resolved by scanning Notion; Notion is gone, so a
    # non-numeric id no longer resolves — NEVER fall through to a partial id
    # (orphan subtasks).
    task_id = None
    if _PG_ID_RE.match(raw_id):
        task_id = raw_id
    else:
        logger.error(
            "task_subtask: could not resolve id for raw_id=%r rel=%s",
            raw_id, rel_type,
        )

    user_id = await get_user_id(call.from_user.id) or ""
    record = await _own_record(rel_type, task_id, user_id) if task_id else None
    if record is None:
        await call.message.answer("Не нашла эту работу. Открой /works." if rel_type == "work"
                                  else "Не нашёл это дело. Открой /tasks.")
        await call.answer()
        return
    task_name = record.title or "Подзадачи"
    bot_name = "arcana" if rel_type == "work" else "nexus"
    list_pending_set(call.from_user.id, {
        "action": "subtask_items",
        "task_id": task_id,
        "task_name": task_name,
        "rel_type": rel_type,
        "user_id": user_id,
        "bot": bot_name,
    })

    try:
        await call.message.edit_reply_markup()
    except Exception:
        pass
    await call.message.answer(
        f"📋 Разбиваю «{escape(task_name[:200], quote=False)}» на подзадачи\n"
        f"Напиши пункты (каждый с новой строки или через запятую):",
        parse_mode="HTML",
    )
    await call.answer()


def make_subtasks_router() -> Router:
    """Создаёт свежий router instance для конкретного бота.

    Aiogram запрещает подключать один Router к нескольким Dispatcher'ам,
    поэтому Nexus и Arcana должны вызвать factory каждый сам.
    """
    r = Router()
    r.callback_query.register(task_subtask_cb, F.data.startswith("task_subtask_"))
    return r
