"""core/booking/tasks_feed.py — отдельный .ics-фид ТОЛЬКО с задачами Nexus (ADR-0047).

Apple Календарь подписывается на фид и показывает уведомления (VALARM) задач на телефоне. Это второй фид рядом
с общим (`core/booking/ics.py` + `/feed/<token>.ics`, его состав не менялся): другой токен, другой путь, другой набор.

Что в фиде: открытые задачи владельца с дедлайном ИЛИ напоминанием. Чего нет — по построению:
  * работ Arcana, броней, ручных блоков и имён клиентов: читается только таблица `tasks`; задачи практики
    («Практика», «Расходники», фильтр передаёт вызывающий) и задачи, привязанные к брони, отброшены;
  * закрытых и отменённых (Done/Archived), просроченных (событие целиком в прошлом; «весь день» — дата раньше сегодня),
    задач ситтера в период ухода (как у напоминаний, `core.care`);
  * чужих: `user_id` сравнивается строго (в отличие от `busy.py` строки с пустым `user_id` не берутся).

Сигнал: в момент напоминания, а если его нет — в момент дедлайна; у «весь день» без напоминания — в 10:00 по поясу
пользователя. Сигнал в прошлом не пишем (Календарь его всё равно не покажет). Задача без дедлайна, но с напоминанием,
идёт событием на 15 минут в момент напоминания.

Пока браузер владелицы сам показывает напоминания (ADR-0082), сигналов в фиде нет (``alarms=False``): одно дело звонит
один раз. Выключила их в браузере — сигналы возвращаются с ближайшим обновлением подписки.

Повторяющаяся задача хранит в строке только ближайший цикл (дедлайн/напоминание двигаются при «Сделано»), поэтому она
уходит ОДНИМ событием, без RRULE. UID стабилен (`nexus-task-<id>@heylark`): при сдвиге цикла Календарь двигает то же событие.

Занятость слотов Зари (`busy.py`) этот модуль не читает и не меняет: напоминание без дедлайна по-прежнему слот не режет.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, List, Optional

import sqlalchemy as sa

from core import care as _care
from core.booking.busy import DEFAULT_BUSY_MINUTES, _as_utc as _utc, done_status_ids
from core.booking.ics import IcsEvent
from core.booking.tables import booking
from core.repos.tasks_tables import task_category, task_status, tasks

FEED_WINDOW_FWD = timedelta(days=120)
REMINDER_ONLY_MINUTES = 15          # задача только с напоминанием: событие-«тычок», не встреча
ALL_DAY_ALARM_HOUR = 10             # «весь день» без напоминания: сигнал в 10:00 по поясу пользователя

_MSK = timezone(timedelta(hours=3))  # конвенция писателя ics для VALUE=DATE (см. IcsEvent all_day в ics.py)


def _all_day_event_bounds(day: date) -> tuple:
    """Писатель ics берёт дату `VALUE=DATE` в МСК (`ev.start.astimezone(MSK)`), поэтому «весь день» задаём
    МСК-полуночью ИМЕННО этой даты; сама дата (UTC-дата дедлайна, как в `_deadline_wall` бота) от пояса не зависит."""
    start = datetime(day.year, day.month, day.day, tzinfo=_MSK)
    return start, start + timedelta(days=1)


def _feed_sync(engine, user_id: str, tz_offset: int, now: datetime,
               hide_category: Callable[[str], bool], alarms: bool = True) -> List[IcsEvent]:
    if not user_id:                                   # fail-closed: пустой владелец = пустой фид, не «все»
        return []
    tz = timezone(timedelta(hours=tz_offset))
    today = now.astimezone(tz).date()
    horizon = now + FEED_WINDOW_FWD

    # Привязанные к брони задачи — это чужая встреча (имя друга, повод); в личный фид задач они не идут.
    linked = sa.select(booking.c.nexus_task_id).where(booking.c.nexus_task_id.isnot(None))
    q = (
        sa.select(tasks.c.id, tasks.c.title, tasks.c.deadline, tasks.c.deadline_all_day, tasks.c.reminder,
                  tasks.c.duration_min, tasks.c.for_sitter, task_category.c.code.label("category"))
        .select_from(tasks.outerjoin(task_category, tasks.c.category_id == task_category.c.id))
        .where(tasks.c.user_id == user_id)
        .where(tasks.c.status_id.notin_(done_status_ids(task_status)))
        .where(sa.or_(tasks.c.deadline.isnot(None), tasks.c.reminder.isnot(None)))
        .where(sa.cast(tasks.c.id, sa.Text).notin_(linked))
        .order_by(tasks.c.id)
    )
    with engine.connect() as conn:
        rows = conn.execute(q).fetchall()
    on_leave = _care.is_active(user_id, tz_offset) if any(r.for_sitter for r in rows) else False

    events: List[IcsEvent] = []
    for r in rows:
        if hide_category(r.category or ""):
            continue
        if r.for_sitter and on_leave:
            continue
        deadline, reminder = _utc(r.deadline), _utc(r.reminder)
        title = (r.title or "").strip() or "Задача"
        uid = f"nexus-task-{r.id}@heylark"

        if deadline is not None and r.deadline_all_day:
            day = deadline.date()                                  # UTC-дата, как хранит бот (_deadline_wall)
            if day < today or deadline > horizon:
                continue
            start, end = _all_day_event_bounds(day)
            alarm = reminder if reminder is not None else datetime.combine(
                day, time(ALL_DAY_ALARM_HOUR), tzinfo=tz).astimezone(timezone.utc)
            all_day = True
        elif deadline is not None:
            start = deadline
            end = start + timedelta(minutes=r.duration_min or DEFAULT_BUSY_MINUTES)
            if end < now or start > horizon:
                continue
            alarm = reminder if reminder is not None else deadline
            all_day = False
        else:                                                      # только напоминание
            start = reminder
            end = start + timedelta(minutes=REMINDER_ONLY_MINUTES)
            if end < now or start > horizon:
                continue
            alarm = reminder
            all_day = False

        events.append(IcsEvent(
            uid=uid, start=start, end=end, summary=title, all_day=all_day,
            alarm_at=alarm if alarms and alarm > now else None,
        ))
    return events


async def tasks_feed_events(user_id: str, tz_offset: int, *, hide_category: Callable[[str], bool],
                            now: Optional[datetime] = None, engine=None, alarms: bool = True) -> List[IcsEvent]:
    """События фида задач Nexus для одного владельца. ``hide_category`` обязателен (без значения по умолчанию):
    какие категории считаются практикой, решает единственное место — `routes/tasks.py:hidden_from_mcp`."""
    if engine is None:
        from core.db import get_engine
        engine = get_engine()
    return await asyncio.to_thread(_feed_sync, engine, user_id, tz_offset,
                                   now or datetime.now(timezone.utc), hide_category, alarms)
