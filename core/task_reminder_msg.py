"""core/task_reminder_msg.py — какое сообщение в чате является живым
напоминанием задачи.

При отправке плашки «… Сделано?» с кнопками task_complete_{id} сохраняем
её (chat_id, message_id). Когда задачу отмечают где-то ещё (Mini App),
по task_id находим плашку и гасим её (см. core.bot_notify.clear_task_reminder).

TTL 47ч: Telegram не даёт редактировать сообщения старше 48ч — после этого
строка бесполезна.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Optional

import aiosqlite

logger = logging.getLogger("core.task_reminder_msg")

from core.data_paths import data_db_path as _data_db_path  # volume /app/data, не корень
DB_PATH = _data_db_path("task_reminder_msg.db")

_TABLE_DDL = """
    CREATE TABLE IF NOT EXISTS task_reminder_msg (
        task_id    TEXT    NOT NULL PRIMARY KEY,
        chat_id    INTEGER NOT NULL,
        message_id INTEGER NOT NULL,
        title      TEXT    NOT NULL,
        created_at REAL    NOT NULL
    )
"""

# Telegram запрещает editMessageText для сообщений старше 48ч.
_TTL = 47 * 3600

# Время только что СРАБОТАВШЕГО напоминания. Одноразовое напоминание после отправки
# очищается в PG, и «⏳ Отложить» уже не знает, от чего считать дельту переноса (дедлайн и
# бронь должны уехать на ту же дельту). Отдельная таблица (не task_reminder_msg): плашку
# гасят/удаляют при «❌ Не сделал» ДО того, как приходит ответ с новым временем.
_FIRED_DDL = """
    CREATE TABLE IF NOT EXISTS task_fired_reminder (
        task_id      TEXT NOT NULL PRIMARY KEY,
        reminder_iso TEXT NOT NULL,
        fired_at     REAL NOT NULL
    )
"""


async def _ensure_table() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(_TABLE_DDL)
        await db.commit()


async def save_task_reminder(task_id: str, chat_id: int, message_id: int, title: str) -> None:
    """Запомнить живую плашку задачи. Перезаписывает прошлую (одна на task)."""
    if not task_id or not message_id:
        return
    await _ensure_table()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO task_reminder_msg "
            "(task_id, chat_id, message_id, title, created_at) VALUES (?, ?, ?, ?, ?)",
            (task_id, chat_id, message_id, title or "", time.time()),
        )
        await db.commit()


async def get_task_reminder(task_id: str) -> Optional[dict]:
    """Живая плашка задачи или None (None если строки нет или старше 47ч)."""
    if not task_id:
        return None
    await _ensure_table()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT chat_id, message_id, title, created_at "
            "FROM task_reminder_msg WHERE task_id=?",
            (task_id,),
        ) as cursor:
            row = await cursor.fetchone()
    if not row:
        return None
    chat_id, message_id, title, created_at = row
    if time.time() - created_at > _TTL:
        await delete_task_reminder(task_id)
        return None
    return {
        "chat_id": chat_id,
        "message_id": message_id,
        "title": title,
        "created_at": created_at,
    }


async def get_task_reminder_by_message(chat_id: int, message_id: int) -> Optional[dict]:
    """Найти задачу по плашке (chat_id, message_id) — для reply-переноса.

    Reply на «🔔 Напоминание: …» / «⏰ Дедлайн: …» = перенос этого
    напоминания. Возвращает {task_id, title, ...} или None (нет строки /
    старше 47ч)."""
    if not message_id:
        return None
    await _ensure_table()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT task_id, title, created_at "
            "FROM task_reminder_msg WHERE chat_id=? AND message_id=?",
            (chat_id, message_id),
        ) as cursor:
            row = await cursor.fetchone()
    if not row:
        return None
    task_id, title, created_at = row
    if time.time() - created_at > _TTL:
        await delete_task_reminder(task_id)
        return None
    return {"task_id": task_id, "title": title, "created_at": created_at}


async def delete_task_reminder(task_id: str) -> None:
    if not task_id:
        return
    await _ensure_table()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM task_reminder_msg WHERE task_id=?", (task_id,))
        await db.commit()


async def save_fired_reminder(task_id: str, reminder_iso: str) -> None:
    """Запомнить, на какое время было назначено сработавшее напоминание (ISO как в PG)."""
    if not task_id or not reminder_iso:
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(_FIRED_DDL)
        await db.execute(
            "INSERT OR REPLACE INTO task_fired_reminder (task_id, reminder_iso, fired_at) VALUES (?, ?, ?)",
            (task_id, reminder_iso, time.time()),
        )
        await db.commit()


async def get_fired_reminder(task_id: str) -> Optional[str]:
    """Время сработавшего напоминания или None (нет записи / старше 47ч)."""
    if not task_id:
        return None
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(_FIRED_DDL)
        async with db.execute(
            "SELECT reminder_iso, fired_at FROM task_fired_reminder WHERE task_id=?", (task_id,),
        ) as cursor:
            row = await cursor.fetchone()
    if not row:
        return None
    reminder_iso, fired_at = row
    if time.time() - fired_at > _TTL:
        await delete_fired_reminder(task_id)
        return None
    return reminder_iso


async def delete_fired_reminder(task_id: str) -> None:
    if not task_id:
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(_FIRED_DDL)
        await db.execute("DELETE FROM task_fired_reminder WHERE task_id=?", (task_id,))
        await db.commit()
