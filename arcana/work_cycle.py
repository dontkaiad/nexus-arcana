"""arcana/work_cycle.py — завершение повторяющейся Работы: следующий цикл вместо Done (#375, #378).

Единственная реализация для всех входов: кнопка ✅ на напоминании, текст «сделала …», завершение из чеклиста,
Mini App, запись ритуала/расклада, привязанная к Работе клиента. Лежит вне handlers/, чтобы её мог звать и
``core.work_relation``, не завися от aiogram-хендлеров.
"""
from __future__ import annotations

import logging

logger = logging.getLogger("arcana.work_cycle")


async def finish_work(work_id: str) -> bool:
    """Работа выполнена: ``done`` и закрытая бронь, заведённая вместе с ней (#686). ОДНА функция для всех входов.

    Повторяющаяся Работа сюда не приходит: она сдвигается (``complete_recurring_work``), и бронь остаётся.
    Уже закрытая → True и ничего не меняем. Бронь не получилась → Работа всё равно выполнена.
    True — Работа выполнена."""
    from arcana.repos.pg_works_repo import PgWorksRepo
    from core.booking.linkage import complete_linked_booking

    repo = PgWorksRepo()
    if not await repo.mark_done(work_id):
        work = await repo.find_by_id(work_id)
        return bool(work) and work.status == "done"
    try:
        work = await repo.find_by_id(work_id)
        owner = getattr(work, "user_id", "")
        if owner:
            await complete_linked_booking(user_id=owner, arcana_work_id=str(work_id))
        else:
            logger.warning("finish_work: a work without an owner, its booking is left as it is")
    except Exception as e:  # noqa: BLE001
        logger.warning("finish_work: booking sync failed: %s", type(e).__name__)
    return True


async def complete_recurring_work(
    work_id: str, work, title: str, *, tz_offset: int, chat_id: int, tg_id: int,
) -> tuple:
    """Повторяющаяся Работа завершена → следующий цикл, НЕ mark_done. ОДНА реализация для бота и Mini App (#375).

    Правило сдвига — то же, что у задач Nexus (``core.reminder_scheduler.plan_done_shift``): якорь (напоминание,
    иначе дедлайн) в прошлом или сегодня → следующий цикл строго после сегодняшнего дня; в один из следующих дней →
    ``marked``, ничего не пишем. Повторный тап в тот же день попадает во второй случай, поэтому второго сдвига нет.
    БЕЗ ``update_task_streak``: стрики у Работ сознательно исключены (ADR-0023); без промежуточного «In progress»:
    у Работ статусы open/done/archived, сдвинутая работа возвращается в 'open'.

    Возвращает (``'shifted'`` | ``'marked'``, дата следующего вхождения 'YYYY-MM-DD' или '')."""
    from core.date_extract import dt_to_local_wall, wall_to_aware
    from core.reminder_scheduler import plan_done_shift
    from arcana.reminder_adapter import work_deadline_wall
    from arcana.repos.pg_works_repo import PgWorksRepo

    repeat = (work.repeat if work else "") or "Ежедневно"
    cur_deadline = work_deadline_wall(work.deadline_dt, tz_offset) if (work and work.deadline_dt) else ""
    cur_reminder = dt_to_local_wall(work.reminder_dt, tz_offset) if (work and work.reminder_dt) else ""
    outcome, new_reminder, new_deadline = plan_done_shift(
        repeat, (work.repeat_time if work else "") or "", cur_reminder, cur_deadline, tz_offset)
    next_date = (new_deadline or new_reminder or "")[:10]
    if outcome == "marked":
        return outcome, next_date

    await PgWorksRepo().reschedule_cycle(
        work_id,
        deadline=wall_to_aware(new_deadline, tz_offset) if new_deadline else None,
        reminder=wall_to_aware(new_reminder, tz_offset) if new_reminder else None,
    )

    # Jobs. В процессе Nexus (Mini App) flow Arcana не инициализирован: вызовы ниже там no-op, а job поставит
    # periodic re-arm процесса Arcana (≤90 с, проход 4) — см. arcana/reminder_adapter.py.
    try:
        from arcana.bot import arcana_reminder_flow
        try:
            arcana_reminder_flow.remove_jobs(work_id)
        except Exception:
            pass
        if new_reminder or new_deadline:
            # #306: рассылаем во все чаты владельца, не только в чат, где нажали «Сделала».
            from core.user_manager import get_user_id, get_tg_ids_for_user
            owner_user_id = await get_user_id(tg_id)
            recipients = await get_tg_ids_for_user(owner_user_id or "")
            if new_reminder:
                await arcana_reminder_flow.schedule_reminder(
                    chat_id=chat_id, title=title, reminder_dt=new_reminder,
                    page_id=work_id, tz_offset=tz_offset, recipients=recipients or None,
                )
            else:
                # Напоминания нет → дедлайн-пинг нового цикла (как Nexus, #69).
                await arcana_reminder_flow.schedule_deadline_check(
                    chat_id=chat_id, title=title, deadline_dt=new_deadline,
                    page_id=work_id, tz_offset=tz_offset, recipients=recipients or None,
                )
    except Exception as e:
        logger.warning("complete_recurring_work: schedule failed: %s", e)
    return outcome, next_date
