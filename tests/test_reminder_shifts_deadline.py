"""tests/test_reminder_shifts_deadline.py — «⏳ Отложить» / правка последней задачи двигают
напоминание И дедлайн на ту же дельту (+ бронь Зари).

Баг: перенос напоминания оставлял дедлайн и его job на старом времени → пинг «Дедлайн» приходил
по старому часу. Правило: есть старое напоминание и дедлайн со временем → дедлайн на ту же дельту
(через _move_deadline — общую с «перенеси дедлайн»); дедлайн «на весь день» и задача без
напоминания дедлайн не двигают.

Privacy: синтетические названия и id.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nexus.handlers import tasks as T
from nexus.repos.pg_tasks_repo import Task

TZ = 3
UID = 880_001
OLD_REM = "2030-01-01T16:00"
NEW_REM = "2030-01-01T17:00"                       # +1 час
LINE = "✅ Напоминание → 2030-01-01 17:00 · 📌 Дедлайн → 2030-01-01 18:00"


def _task(**kw):
    base = dict(id="9", title="созвон", deadline="2030-01-01T17:00:00+03:00",
                reminder="2030-01-01T16:00:00+03:00")
    base.update(kw)
    return Task(**base)


def _msg(text="через час"):
    m = MagicMock()
    m.from_user = MagicMock(id=UID)
    m.chat = MagicMock(id=UID)
    m.text = text
    m.answer = AsyncMock(return_value=MagicMock(message_id=1))
    return m


def _booking():
    from core.booking.repo import Booking
    return Booking(id=5, context="friends", meeting_type_id=None, requester_tg_id=4242, requester_name="Рома",
                   requester_contact="", start_at=datetime(2030, 1, 1, 14, tzinfo=timezone.utc),
                   end_at=datetime(2030, 1, 1, 16, tzinfo=timezone.utc), hours=2.0, status="confirmed",
                   note="шашлыки", source="tg_dm", token="t", nexus_task_id="9", arcana_work_id=None,
                   created_at=None, decided_at=None)


async def _postpone(task, *, booking=None, new_rem=NEW_REM, fake_jobs=False):
    """«⏳ Отложить» → ответ «через час» (парсер подменён на +1ч от старого напоминания)."""
    msg = _msg()
    repo = MagicMock(retrieve_page=AsyncMock(return_value=task), set_props=AsyncMock(), clear_reminder=AsyncMock())
    T._pending_set(UID, {"task_id": task.id, "action": "reschedule", "title": task.title})
    rb, notify = AsyncMock(), AsyncMock(return_value=True)
    mocks = {}
    with patch.object(T, "_repo", repo), patch.object(T, "_get_user_tz", AsyncMock(return_value=TZ)), \
         patch.object(T, "_parse_relative_time", return_value=new_rem), \
         patch.object(T, "react", AsyncMock()), \
         patch.object(T, "_update_notion_on_reschedule", AsyncMock()) as upd, \
         patch("core.booking.repo.get_booking_by_link", AsyncMock(return_value=booking)), \
         patch("core.booking.repo.reschedule_booking", rb), \
         patch.object(T, "_notify_friend_via_zarya", notify):
        if fake_jobs:
            await T.handle_reschedule_reminder(msg)
        else:
            with patch.object(T, "_remove_task_jobs") as rm, \
                 patch.object(T, "_schedule_reminder", AsyncMock()) as sr, \
                 patch.object(T, "_schedule_deadline_check", AsyncMock()) as sd:
                mocks.update(rm=rm, sr=sr, sd=sd)
                await T.handle_reschedule_reminder(msg)
    return msg, repo, upd, rb, notify, mocks


@pytest.mark.asyncio
async def test_plus_one_hour_shifts_deadline_by_one_hour_once():
    msg, repo, upd, rb, _, m = await _postpone(_task())
    props = [c.args[1] for c in repo.set_props.await_args_list]
    assert "2030-01-01T18:00" in str(props[0]["Дедлайн"])           # 17:00 + 1ч
    assert "2030-01-01T17:00" in str(props[1]["Напоминание"])
    assert len(props) == 2                                          # напоминание записано один раз
    m["sr"].assert_awaited_once()                                   # и не запланировано дважды
    assert m["sr"].await_args.args[2] == NEW_REM
    m["rm"].assert_called_once_with("9")
    upd.assert_not_awaited()                                        # _update_notion_on_reschedule не конфликтует
    rb.assert_not_awaited()                                         # брони нет
    assert msg.answer.await_args.args[0] == LINE


@pytest.mark.asyncio
async def test_all_day_deadline_is_not_shifted():
    msg, repo, upd, rb, _, m = await _postpone(_task(deadline="2030-01-01T00:00:00+03:00", deadline_all_day=True))
    assert not any("Дедлайн" in c.args[1] for c in repo.set_props.await_args_list)
    m["sr"].assert_awaited_once()
    assert m["sr"].await_args.args[2] == NEW_REM
    upd.assert_awaited_once()                                       # остаётся только правило «позже даты дедлайна»
    rb.assert_not_awaited()
    assert msg.answer.await_args.args[0] == "✅ Напоминание перенесено на 2030-01-01 17:00"


@pytest.mark.asyncio
async def test_no_old_reminder_leaves_deadline_alone():
    msg, repo, upd, _, _, m = await _postpone(_task(reminder=""))
    assert not any("Дедлайн" in c.args[1] for c in repo.set_props.await_args_list)
    m["sr"].assert_awaited_once()
    upd.assert_awaited_once()
    assert msg.answer.await_args.args[0] == "✅ Напоминание перенесено на 2030-01-01 17:00"


@pytest.mark.asyncio
async def test_linked_booking_moves_with_deadline_and_friend_is_notified():
    msg, _, upd, rb, notify, _ = await _postpone(_task(), booking=_booking())
    rb.assert_awaited_once()
    bid, start, end = rb.await_args.args
    assert bid == 5
    assert start == datetime(2030, 1, 1, 15, tzinfo=timezone.utc)   # 18:00 МСК: на ту же дельту (+1ч)
    assert end - start == timedelta(hours=2)                        # длина сохранена
    notify.assert_awaited_once()
    assert "Кай перенесла встречу" in notify.await_args.args[1]
    assert notify.await_args.kwargs == {"cancel_kb": True}
    out = msg.answer.await_args.args[0]
    assert out == LINE + " · 🗓 Бронь тоже перенесена" and "\n" not in out
    upd.assert_not_awaited()


@pytest.mark.asyncio
async def test_jobs_are_recreated_stale_deadline_job_is_gone():
    """Настоящий планировщик: старые reminder_/deadline_ сняты, reminder_ стоит на новом времени
    (при наличии напоминания пинг по дедлайну не нужен, issue #69 — как в «перенеси дедлайн»)."""
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    sched = AsyncIOScheduler()
    old = datetime(2029, 12, 31, tzinfo=timezone.utc)
    sched.add_job(lambda: None, "date", run_date=old, id="reminder_9")
    sched.add_job(lambda: None, "date", run_date=old, id="deadline_9")
    with patch.object(T, "_scheduler", sched), patch.object(T, "_bot", MagicMock()):
        await _postpone(_task(), fake_jobs=True)
    assert sched.get_job("deadline_9") is None                      # пинг по старому дедлайну не придёт
    job = sched.get_job("reminder_9")
    assert job is not None and job.trigger.run_date == datetime(2030, 1, 1, 14, tzinfo=timezone.utc)  # 17:00 МСК


@pytest.mark.asyncio
async def test_last_task_clarify_shifts_deadline_too():
    """«напомни в 17» на последнюю задачу: то же правило, одна строка ответа, плашка зарегистрирована."""
    msg = _msg("напомни в 17:00")
    task = _task()
    repo = MagicMock(retrieve_page=AsyncMock(return_value=task), set_props=AsyncMock(), clear_reminder=AsyncMock())
    with patch.object(T, "_repo", repo), patch.object(T, "_get_user_tz", AsyncMock(return_value=TZ)), \
         patch.object(T, "_get_effective_tz", AsyncMock(return_value=(TZ, "UTC+3"))), \
         patch.object(T, "_last_task_get", return_value="9"), patch.object(T, "_last_task_touch"), \
         patch.object(T, "_is_clarification_not_new_task", return_value=True), \
         patch.object(T, "_remove_task_jobs") as rm, \
         patch.object(T, "_schedule_reminder", AsyncMock()) as sr, \
         patch.object(T, "save_task_reminder", AsyncMock()) as save, \
         patch("core.booking.repo.get_booking_by_link", AsyncMock(return_value=None)):
        ok = await T.handle_last_task_clarify(msg, "напомни в 17:00", UID)
    assert ok is True
    props = [c.args[1] for c in repo.set_props.await_args_list]
    assert "2030-01-01T18:00" in str(props[0]["Дедлайн"]) and "2030-01-01T17:00" in str(props[1]["Напоминание"])
    sr.assert_awaited_once()
    rm.assert_called_once_with("9")
    assert msg.answer.await_args.args[0] == LINE
    save.assert_awaited_once()
