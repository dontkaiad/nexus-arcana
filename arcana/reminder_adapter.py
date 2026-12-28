"""arcana/reminder_adapter.py — Работа Arcana для общего движка напоминаний.

Вся механика (jobs, «⏰ Пропущено», restore-проходы 1–4, periodic re-arm, проверка
Done/Archived перед отправкой) живёт в core/reminder_scheduler.py и общая с Nexus.
Здесь — только то, чем Работа отличается от Задачи:

  * репозиторий — PgWorksRepo (статусы open/done/archived, «In progress» нет →
    ``on_fire`` — no-op), callback-префикс ``work_`` и его клавиатуры;
  * даты в PG — настоящий UTC (соглашение Nexus, #267) → локальное настенное время;
  * «весь день» у Работы — полночь локального дня: дедлайн-пинг в 09:00;
  * владельцы — по праву ``arcana``; два TG-аккаунта одного user_id — одна группа.

Процессы: бот Arcana (``python -m arcana.bot``) владеет scheduler'ом; Mini App-бэкенд
живёт в процессе Nexus и свой flow не инициализирует. Всё, что Mini App/MCP пишут в PG
(создание/перенос Работы), в Arcana подхватывает periodic re-arm (≤90 с) — отдельных
вызовов планировщика оттуда не нужно.
"""
from __future__ import annotations

import logging

from typing import Optional

from core.date_extract import day_words, dt_to_local_wall, wall_to_aware
from core.reminder_scheduler import ReminderAdapter, ReminderItem, ReminderScheduler


_PRAISE = ("💅 Готово!", "✨ Красиво.", "🔥 Есть!")


def work_deadline_wall(deadline_dt, tz_offset: int) -> str:
    """Дедлайн Работы (aware-datetime из PG) → локальная настенная строка: дата без
    времени для «весь день» (полночь локального дня), иначе 'YYYY-MM-DDTHH:MM'."""
    wall = dt_to_local_wall(deadline_dt, tz_offset) if deadline_dt else ""
    return wall[:10] if wall[11:16] == "00:00" else wall


def _repo():
    from arcana.repos.pg_works_repo import PgWorksRepo
    return PgWorksRepo()


logger = logging.getLogger("arcana.reminders")


class ArcanaReminderAdapter(ReminderAdapter):
    name = "work"
    feminine = True
    callback_prefix = "work"
    default_title = "Работа"
    ask_reminder = "Сделано?"
    ask_deadline = "Сделала?"

    def is_cleared(self, raw) -> bool:
        return not (raw.reminder_dt or raw.deadline_dt)

    async def complete(self, item_id: str, title: str, *, tg_id: int, chat_id: int, tz_offset: int) -> str:
        import html
        import random
        from datetime import date, datetime, timedelta, timezone

        from core import deeds
        from core.deeds import works as work_actions
        from core.user_manager import get_user_id
        shown = html.escape(title, quote=False)
        res = await work_actions.done(item_id, user_id=(await get_user_id(tg_id)) or "", tg_id=tg_id, chat_id=chat_id,
                                      tz_offset=tz_offset)
        if res.outcome == deeds.CLOSED:
            return f"🗑 {shown} — уже отменено"
        if not res.ok and res.outcome != deeds.ALREADY:
            raise RuntimeError("work not done")
        if res.recurring:
            today = datetime.now(timezone(timedelta(hours=tz_offset))).date()
            tail = f" Следующий раз: {day_words(date.fromisoformat(res.next_date), today)}." if res.next_date else ""
            return f"✅ {shown} — сделано.{tail}"
        return f"✅ {shown} — сделано. {random.choice(_PRAISE)}"

    async def snooze(self, item_id: str, title: str, wall: str, *, tg_id: int, chat_id: int,
                     tz_offset: int) -> str:
        from core.user_manager import get_tg_ids_for_user, get_user_id
        user_id = await get_user_id(tg_id) or ""
        if not user_id or not await _repo().find_by_id(item_id, user_id):
            raise RuntimeError("work not found")
        recipients = await get_tg_ids_for_user(user_id)
        await arcana_reminder_flow.schedule_reminder(chat_id=chat_id, title=title, reminder_dt=wall,
                                                     page_id=item_id, tz_offset=tz_offset,
                                                     recipients=recipients or None)
        await _repo().reschedule_cycle(item_id, user_id, reminder=wall_to_aware(wall, int(tz_offset)))
        return ""

    async def move(self, item: ReminderItem, reminder_wall: Optional[str], deadline_wall: Optional[str],
                   tz_offset: int) -> None:
        await _repo().reschedule_cycle(
            item.id, await self._owner_of(item.id),
            deadline=wall_to_aware(deadline_wall, int(tz_offset)) if deadline_wall else None,
            reminder=wall_to_aware(reminder_wall, int(tz_offset)) if reminder_wall else None,
        )

    async def archive(self, item_id: str, *, tg_id: int = 0) -> dict:
        """Убрать работу. Запись к ней не трогает (про неё спрашивают отдельно). → чем вернуть."""
        user_id = await self._owner_of(item_id)
        before = await _repo().snapshot(item_id, user_id) if user_id else None
        if before:
            await _repo().set_status(item_id, "archived", user_id)
        after = await _repo().snapshot(item_id, user_id) if before else None
        if not before or not after:
            raise RuntimeError("work not found")
        return {"row": {k: v for k, v in before.items() if after.get(k) != v}}

    async def unarchive(self, item_id: str, undo: dict, *, tg_id: int = 0) -> None:
        await _repo().restore(item_id, undo["row"], await self._owner_of(item_id))

    async def _owner_of(self, item_id: str) -> str:
        """Whose work a job or a stored thread is about: the scheduler knows the number only."""
        work = await _repo().find_for_job(item_id)
        return getattr(work, "user_id", "") or ""

    async def booking_ahead(self, item_id: str) -> bool:
        from core.booking.owner_cancel import booking_ahead
        user_id = await self._owner_of(item_id)
        return bool(user_id and await booking_ahead(user_id=user_id, arcana_work_id=str(item_id)))

    async def cancel_booking(self, item_id: str) -> Optional[str]:
        from core.booking.owner_cancel import cancel_linked
        try:
            user_id = await self._owner_of(item_id)
        except Exception as e:  # noqa: BLE001 — «не получилось отменить запись», а не тишина
            logger.warning("cancel_booking: %s", type(e).__name__)
            return None
        if not user_id:
            return None
        note = await cancel_linked(user_id=user_id, arcana_work_id=str(item_id))
        return None if note is None else note.strip()

    def ask_time(self, tg_id: int, item_id: str, title: str) -> None:
        from arcana.handlers.work_reminder_kb import _pending_set
        _pending_set(tg_id, item_id, title)

    async def current_tz(self, tg_id: int):
        from core.shared_handlers import get_user_tz
        return int(await get_user_tz(tg_id))

    async def get(self, item_id: str):
        return await _repo().find_for_job(item_id)

    async def clear_reminder(self, item_id: str) -> None:
        user_id = await self._owner_of(item_id)
        if user_id:
            await _repo().clear_reminder(item_id, user_id)

    async def set_reminder(self, item_id: str, wall: str, tz_offset: int) -> None:
        user_id = await self._owner_of(item_id)
        if user_id:
            await _repo().set_reminder(item_id, wall_to_aware(wall, int(tz_offset)), user_id)

    async def shift_series(self, item: ReminderItem, new_reminder_wall: str,
                           new_deadline_wall: Optional[str], tz_offset: int) -> None:
        # reschedule_cycle: новые deadline/reminder + статус обратно в 'open'
        await _repo().reschedule_cycle(
            item.id, await self._owner_of(item.id),
            deadline=wall_to_aware(new_deadline_wall, int(tz_offset)) if new_deadline_wall else None,
            reminder=wall_to_aware(new_reminder_wall, int(tz_offset)),
        )

    async def owner_groups(self):
        # Группируем allowed_ids по user_id: два TG-аккаунта Кай делят один user_id
        # (#202/#306) — один проход на user_id, рассылка во все его чаты.
        from core.config import config as _cfg
        from core.shared_handlers import get_user_tz
        from core.user_manager import get_user
        groups: dict = {}
        tz_by_tg: dict = {}
        for tg_id in _cfg.allowed_ids:
            user_data = await get_user(tg_id)
            if not user_data or not user_data.get("permissions", {}).get("arcana", False):
                continue
            user_id = user_data.get("user_id", "")
            if not user_id:
                continue
            groups.setdefault(user_id, []).append(tg_id)
            try:
                tz_by_tg[tg_id] = int(await get_user_tz(tg_id))
            except Exception:
                tz_by_tg[tg_id] = 3
        return groups, tz_by_tg

    async def fetch_future_reminder(self, user_id: str):
        return await _repo().active_with_future_reminder(user_id)

    async def fetch_past_reminder(self, user_id: str):
        return await _repo().active_with_past_reminder(user_id)

    async def fetch_recurring_no_reminder(self, user_id: str):
        return await _repo().active_recurring_without_reminder(user_id)

    async def fetch_future_deadline_no_reminder(self, user_id: str):
        return await _repo().active_with_future_deadline_no_reminder(user_id)

    async def keeps_its_time(self, raw) -> bool:
        from core.booking.repo import get_booking_by_link
        from core.booking.tables import BLOCKING_BOOKING_STATUSES
        try:
            booking = await get_booking_by_link(user_id=raw.user_id, arcana_work_id=str(raw.id))
        except Exception as e:
            logger.warning("keeps_its_time: %s", type(e).__name__)
            return True                                  # не знаем — не переносим сами
        return bool(booking) and booking.status in BLOCKING_BOOKING_STATUSES

    def deadline_removed(self, w) -> bool:
        return not w.deadline_dt

    def to_item(self, w, tz_offset: int) -> ReminderItem:
        return ReminderItem(
            id=str(w.id),
            title=w.title or self.default_title,
            repeat=w.repeat or "Нет",
            repeat_time=w.repeat_time or "",
            reminder_wall=dt_to_local_wall(w.reminder_dt, tz_offset) if w.reminder_dt else "",
            deadline_wall=work_deadline_wall(w.deadline_dt, tz_offset),   # «весь день» → пинг в 09:00
            # Пинг дедлайна — на конец дела ТОЛЬКО для длительности, заданной пользователем ('user'). works.duration_min
            # пишет и авто-слот Зари (_slot_fields, всегда 60); он занимает время в busy-калькуляторе, но не говорит,
            # сколько длится дело, а по значению от пользовательского «1 час» не отличить (ADR-0043, п. 8).
            duration_min=(w.duration_min if getattr(w, "duration_source", "auto") == "user" else None),
            raw=w,
        )


# Один flow на процесс Arcana; bot/scheduler привязываются в arcana.bot.main() через init().
arcana_reminder_flow = ReminderScheduler(adapter=ArcanaReminderAdapter())
