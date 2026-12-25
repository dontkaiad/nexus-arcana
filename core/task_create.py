"""One way to create a task of the owner, for the outside agents' route and the agent inside the bot: the same record, then
the same scheduling as the bot's own (`_do_save_task`). Checks of the input stay with the caller."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from core.props import _date, _relation, _select, _status, _title

logger = logging.getLogger("core.task_create")


def aware(naive: datetime, tz_offset: int) -> str:
    return naive.replace(tzinfo=timezone(timedelta(hours=tz_offset))).isoformat()


async def create(repo, user_id: str, *, title: str, priority: str, category: str, d: Optional[date],
                 hhmm: Optional[str], reminder: Optional[datetime], tz_offset: int) -> Optional[str]:
    """`reminder` is the owner's wall time. Returns the id of the task, None when nothing was written."""
    props: dict = {
        "Задача": _title(title),
        "Статус": _status("Not started"),
        "Приоритет": _select(priority),
        "Категория": _select(category),
        "🪪 Пользователи": _relation(user_id),
    }
    if d is not None:
        props["Дедлайн"] = _date(aware(datetime(d.year, d.month, d.day, int(hhmm[:2]), int(hhmm[3:])), tz_offset)
                                 if hhmm else d.isoformat())
    if reminder is not None:
        props["Напоминание"] = _date(aware(reminder, tz_offset))
    return await repo.create("", props)


async def schedule(tg_id: int, title: str, task_id: str, tz_offset: int, *, reminder_local: Optional[str],
                   deadline_local: Optional[str], duration_min: Optional[int] = None) -> None:
    """Как бот: снять старые jobs, затем напоминание, а если его нет, дедлайн-пинг. Сбой планирования не валит запись:
    колонки в БД первичны, restore_reminders_on_startup пересоберёт jobs. Никогда не бросает."""
    try:
        from nexus.handlers.tasks import _remove_task_jobs, _schedule_deadline_check, _schedule_reminder
        _remove_task_jobs(task_id)
        if reminder_local:
            await _schedule_reminder(tg_id, title, reminder_local, task_id, tz_offset)
        elif deadline_local:
            await _schedule_deadline_check(tg_id, title, deadline_local, task_id, tz_offset, duration_min=duration_min)
    except Exception as e:  # noqa: BLE001
        logger.warning("task scheduling failed for %s: %s", (task_id or "?")[:8], type(e).__name__)
