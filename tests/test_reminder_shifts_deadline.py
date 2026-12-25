"""tests/test_reminder_shifts_deadline.py — «⏳ Отложить» / правка последней задачи двигают
напоминание И дедлайн на ту же дельту (+ бронь Зари).

Баг: перенос напоминания оставлял дедлайн и его job на старом времени → пинг «Дедлайн» приходил
по старому часу. Правило: есть старое напоминание и дедлайн со временем → дедлайн на ту же дельту
(через _move_deadline — общую с «перенеси дедлайн»); дедлайн «на весь день» и задача без
напоминания дедлайн не двигают.

Privacy: синтетические названия и id.
"""
from __future__ import annotations

import nexus.handlers.tasks  # noqa: F401 — first: it imports its parts
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nexus.handlers import tasks as T
from nexus.repos.pg_tasks_repo import Task
from nexus.handlers import tasks_edit

TZ = 3
UID = 880_001
FIRED_ISO = "2030-01-01T16:00:00+03:00"
OLD_REM = "2030-01-01T16:00"
NEW_REM = "2030-01-01T17:00"                       # +1 час
LINE = "✅ созвон: напомню 1 января 2030 в 17:00, дедлайн 1 января 2030 в 18:00"


@pytest.fixture(autouse=True)
def _isolated_sqlite(tmp_path):
    """Время сработавшего напоминания живёт в SQLite — каждому тесту своя база."""
    with patch("core.task_reminder_msg.DB_PATH", str(tmp_path / "task_reminder_msg.db")):
        yield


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
    with patch.object(tasks_edit, "_repo", repo), patch.object(T, "_repo", repo), patch.object(T, "_get_user_tz", AsyncMock(return_value=TZ)), \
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
    assert msg.answer.await_args.args[0] == "✅ созвон: напомню 1 января 2030 в 17:00"


@pytest.mark.asyncio
async def test_no_old_reminder_leaves_deadline_alone():
    msg, repo, upd, _, _, m = await _postpone(_task(reminder=""))
    assert not any("Дедлайн" in c.args[1] for c in repo.set_props.await_args_list)
    m["sr"].assert_awaited_once()
    upd.assert_awaited_once()
    assert msg.answer.await_args.args[0] == "✅ созвон: напомню 1 января 2030 в 17:00"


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
    with patch.object(tasks_edit, "_repo", repo), patch.object(T, "_repo", repo), patch.object(T, "_get_user_tz", AsyncMock(return_value=TZ)), \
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


# ── напоминание уже СРАБОТАЛО и очищено в PG: «⏳ Отложить» считает дельту от него ────────────────

async def _fire(task):
    """Срабатывание напоминания как в движке: on_fire (запоминает время) → отправка → clear_reminder."""
    repo = MagicMock(retrieve_page=AsyncMock(return_value=task), set_in_progress=AsyncMock())
    with patch.object(tasks_edit, "_repo", repo), patch.object(T, "_repo", repo):
        await T._NexusReminderAdapter().on_fire(task.id)


def _after_fire(task):
    """Задача такой, какой её видит «Отложить» после срабатывания: напоминание очищено."""
    return _task(id=task.id, deadline=task.deadline, reminder="", deadline_all_day=task.deadline_all_day)


@pytest.mark.asyncio
async def test_fired_reminder_postpone_one_hour_shifts_deadline_and_stale_ping_is_gone():
    """Основной сценарий: напоминание сработало (в PG его уже нет) → «отложить на час» →
    дедлайн +1ч, пинг «Дедлайн» по старому часу не придёт, reminder_ стоит на новом времени."""
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    task = _task()
    await _fire(task)
    sched = AsyncIOScheduler()
    old = datetime(2029, 12, 31, tzinfo=timezone.utc)
    sched.add_job(lambda: None, "date", run_date=old, id="deadline_9")          # пинг по старому дедлайну (17:00)
    with patch.object(T, "_scheduler", sched), patch.object(T, "_bot", MagicMock()):
        msg, repo, upd, rb, _, _ = await _postpone(_after_fire(task), fake_jobs=True)
    props = [c.args[1] for c in repo.set_props.await_args_list]
    assert "2030-01-01T18:00" in str(props[0]["Дедлайн"])                         # 17:00 + 1ч
    assert "2030-01-01T17:00" in str(props[1]["Напоминание"])
    assert msg.answer.await_args.args[0] == LINE
    assert sched.get_job("deadline_9") is None
    job = sched.get_job("reminder_9")
    assert job is not None and job.trigger.run_date == datetime(2030, 1, 1, 14, tzinfo=timezone.utc)
    upd.assert_not_awaited()
    from core.task_reminder_msg import get_fired_reminder
    assert await get_fired_reminder("9") is None                                  # использована


@pytest.mark.asyncio
async def test_fired_reminder_postpone_moves_linked_booking_and_notifies_friend():
    task = _task()
    await _fire(task)
    msg, _, _, rb, notify, _ = await _postpone(_after_fire(task), booking=_booking())
    rb.assert_awaited_once()
    assert rb.await_args.args[1] == datetime(2030, 1, 1, 15, tzinfo=timezone.utc)   # 18:00 МСК
    notify.assert_awaited_once()
    assert msg.answer.await_args.args[0] == LINE + " · 🗓 Бронь тоже перенесена"


@pytest.mark.asyncio
async def test_fired_reminder_postpone_is_measured_from_the_fired_time_not_from_now():
    """Отложила не сразу: дельта — от времени сработавшего напоминания (зазор напоминание→дедлайн сохраняется)."""
    task = _task()
    await _fire(task)
    msg, repo, _, _, _, _ = await _postpone(_after_fire(task), new_rem="2030-01-01T18:30")   # 16:00 → 18:30 = +2ч30
    assert "2030-01-01T19:30" in str(repo.set_props.await_args_list[0].args[1]["Дедлайн"])   # 17:00 + 2ч30
    assert msg.answer.await_args.args[0] == "✅ созвон: напомню 1 января 2030 в 18:30, дедлайн 1 января 2030 в 19:30"


@pytest.mark.asyncio
async def test_fired_all_day_deadline_is_still_not_shifted():
    task = _task(deadline="2030-01-01T00:00:00+03:00", deadline_all_day=True)
    await _fire(task)
    msg, repo, upd, _, _, m = await _postpone(_after_fire(task))
    assert not any("Дедлайн" in c.args[1] for c in repo.set_props.await_args_list)
    upd.assert_awaited_once()
    assert msg.answer.await_args.args[0] == "✅ созвон: напомню 1 января 2030 в 17:00"


@pytest.mark.asyncio
async def test_live_reminder_in_pg_beats_the_fired_record():
    """Напоминание поставили заново после срабатывания — дельта от живого, а не от старого сработавшего."""
    await _fire(_task(reminder="2030-01-01T10:00:00+03:00"))                      # сработало в 10:00
    _, repo, _, _, _, _ = await _postpone(_task())                                # в PG живое 16:00
    assert "2030-01-01T18:00" in str(repo.set_props.await_args_list[0].args[1]["Дедлайн"])   # +1ч от 16:00


@pytest.mark.asyncio
async def test_deadline_ping_drops_the_fired_record():
    """Плашка «⏰ Дедлайн» — не отложка напоминания: сработавшее время забываем (иначе дедлайн уедет на часы)."""
    from core.task_reminder_msg import get_fired_reminder
    task = _task()
    await _fire(task)
    assert await get_fired_reminder("9") == FIRED_ISO
    reminder_plaque = MagicMock(text="🔔 Напоминание: созвон\n\nСделано?")
    reminder_plaque.chat.id, reminder_plaque.message_id = UID, 1
    deadline_plaque = MagicMock(text="⏰ Дедлайн: созвон\n\nСделал?")
    deadline_plaque.chat.id, deadline_plaque.message_id = UID, 2
    ad = T._NexusReminderAdapter()
    await ad.after_sent("9", reminder_plaque, "созвон")
    assert await get_fired_reminder("9") == FIRED_ISO                             # плашка напоминания запись не трогает
    await ad.after_sent("9", deadline_plaque, "созвон")
    assert await get_fired_reminder("9") is None
    _, repo, upd, _, _, _ = await _postpone(_after_fire(task))                    # без записи — дедлайн не двигаем
    assert not any("Дедлайн" in c.args[1] for c in repo.set_props.await_args_list)


@pytest.mark.asyncio
async def test_fired_record_survives_restart_and_expires():
    """Запись в SQLite (не in-memory): читается свежим соединением, а старше TTL — не используется."""
    from core import task_reminder_msg as trm
    await trm.save_fired_reminder("9", FIRED_ISO)
    assert await trm.get_fired_reminder("9") == FIRED_ISO
    with patch("core.task_reminder_msg.time.time", return_value=datetime(2031, 1, 1).timestamp()):
        assert await trm.get_fired_reminder("9") is None
    assert await trm.get_fired_reminder("9") is None                              # просроченная удалена


@pytest.mark.asyncio
async def test_last_task_clarify_after_fire_shifts_deadline_too():
    task = _task()
    await _fire(task)
    msg = _msg("напомни в 17:00")
    after = _after_fire(task)
    repo = MagicMock(retrieve_page=AsyncMock(return_value=after), set_props=AsyncMock(), clear_reminder=AsyncMock())
    with patch.object(tasks_edit, "_repo", repo), patch.object(T, "_repo", repo), patch.object(T, "_get_user_tz", AsyncMock(return_value=TZ)), \
         patch.object(T, "_get_effective_tz", AsyncMock(return_value=(TZ, "UTC+3"))), \
         patch.object(T, "_last_task_get", return_value="9"), patch.object(T, "_last_task_touch"), \
         patch.object(T, "_is_clarification_not_new_task", return_value=True), \
         patch.object(T, "_remove_task_jobs"), patch.object(T, "_schedule_reminder", AsyncMock()), \
         patch.object(T, "save_task_reminder", AsyncMock()), \
         patch("core.booking.repo.get_booking_by_link", AsyncMock(return_value=None)):
        ok = await T.handle_last_task_clarify(msg, "напомни в 17:00", UID)
    assert ok is True
    assert "2030-01-01T18:00" in str(repo.set_props.await_args_list[0].args[1]["Дедлайн"])
    assert msg.answer.await_args.args[0] == LINE
