"""ADR-0079 — every entry of «done» leaves the same rows, log, jobs and expense behind.

Entries: the Mini App, the ✅ button, a reply «сделано» to the reminder, the text «сделала …», the choice from a list,
the multiple choice, «this expense closes the task», the checklist, the status edit, the grouped reminder message and
a cat's health record. Real database; the scheduler, streaks and finance are recorders. Names are made up.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import delete, insert, select, text

import nexus.handlers.tasks as tm  # first: it imports its parts
from core import cat_health, deeds
from core.db import get_engine
from core.deeds import ports
from core.deeds.money import note_amount
from core.repos.tasks_tables import task_completions, tasks
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes import writes
from nexus.handlers import lists, tasks_done, tasks_edit

MARK, OTHER = "test-deeds-owner", "test-deeds-other"
TG = 700000648
NOW = "2026-12-17 09:00:00"          # 12:00 in UTC+3
TITLE = "полить фикус"


class Jobs:
    def __init__(self):
        self.armed: list = []
        self.removed: list = []

    def remove(self, task_id):
        self.removed.append(str(task_id))

    async def arm(self, task_id, title, *, chat_id, tz_offset, reminder_wall, deadline_wall, duration_min):
        self.armed.append((reminder_wall, deadline_wall))


class World:
    def __init__(self, tz: int):
        self.tz = tz
        self.jobs = Jobs()
        self.spent: list = []
        self.deleted: list = []
        self.daily = AsyncMock(return_value=None)
        self.series = MagicMock()

    async def spend(self, note, user_id, tg_id):
        self.spent.append((note, user_id))
        return note, 100.0, "💳 Прочее", f"fin-{len(self.spent)}"


@pytest.fixture
def world(request):
    w = World(getattr(request, "param", 3))
    ps = [
        patch.object(ports, "jobs", w.jobs), patch.object(ports, "spend", w.spend),
        patch.object(deeds, "_delete_expense", AsyncMock(side_effect=lambda f: w.deleted.append(f))),
        patch("core.day_streak.update_streak", w.daily),
        patch("core.task_streaks.update_task_streak", w.series),
        patch("core.bot_notify.clear_task_reminder", AsyncMock(return_value=False)),
        patch.object(tm, "get_user_id", AsyncMock(return_value=MARK)),
        patch.object(tm, "_get_user_tz", AsyncMock(return_value=w.tz)),
        patch.object(tm, "delete_task_reminder", AsyncMock()),
        patch.object(writes, "get_user_id", AsyncMock(return_value=MARK)),
        patch.object(writes, "today_user_tz", AsyncMock(return_value=(date(2026, 12, 17), w.tz))),
        patch("miniapp.backend.undo.get_user_id", AsyncMock(return_value=MARK)),
        patch("miniapp.backend.undo.rearm_task", AsyncMock()),
        patch("nexus.handlers.utils.react", AsyncMock()),
    ]
    for p in ps:
        p.start()
    app.dependency_overrides[current_user_id] = lambda: TG
    yield w
    for p in ps:
        p.stop()
    app.dependency_overrides.pop(current_user_id, None)
    with get_engine().begin() as c:
        c.execute(delete(tasks).where(tasks.c.user_id.in_([MARK, OTHER])
                                      | ((tasks.c.user_id == "") & (tasks.c.title == TITLE))))


def _code(table: str, code: str) -> int:
    with get_engine().connect() as c:
        return c.execute(text(f"SELECT id FROM {table} WHERE code = :c"), {"c": code}).scalar()


def make(*, user=MARK, repeat="Нет", status="Not started", **kw) -> str:
    with get_engine().begin() as c:
        return str(c.execute(insert(tasks).values(
            title=TITLE, user_id=user, status_id=_code("task_status", status),
            repeat_id=_code("task_repeat", repeat), **kw).returning(tasks.c.id)).scalar())


def state(task_id: str, w: World) -> dict:
    with get_engine().connect() as c:
        r = c.execute(select(tasks).where(tasks.c.id == int(task_id))).first()
        journal = len(c.execute(select(task_completions.c.id)
                                .where(task_completions.c.task_id == int(task_id))).all())
    return {"status": r.status_id, "completed": r.completed_at, "reminder": r.reminder, "deadline": r.deadline,
            "journal": journal, "daily": w.daily.await_count, "series": w.series.call_count,
            "armed": list(w.jobs.armed), "removed": len(w.jobs.removed), "spent": len(w.spent)}


def _call(data: str) -> MagicMock:
    c = MagicMock()
    c.data, c.from_user, c.answer = data, SimpleNamespace(id=TG), AsyncMock()
    c.message = MagicMock()
    c.message.text = f"Напоминание: {TITLE}"
    c.message.chat.id = TG
    for name in ("answer", "reply", "edit_text", "edit_reply_markup"):
        setattr(c.message, name, AsyncMock())
    return c


def _msg() -> MagicMock:
    m = MagicMock()
    m.from_user, m.chat.id = SimpleNamespace(id=TG), TG
    m.answer, m.reply = AsyncMock(), AsyncMock()
    return m


async def _miniapp(tid):
    assert TestClient(app).post(f"/api/tasks/{tid}/done").status_code == 200


async def _button(tid):
    await tm.task_complete(_call(f"task_complete_{tid}"))


async def _reply(tid):
    await tm.handle_reminder_reply_done(_msg(), tid, TITLE)


async def _text(tid):
    await tasks_done.handle_task_done(_msg(), TITLE, MARK)


async def _select(tid):
    await tasks_done.task_done_select(_call(f"task_done_select_{tid}"))


async def _multi(tid):
    tm._done_multi_tasks[TG] = [(1, TITLE, tid, None)]
    tm._done_multi_selected[TG] = {tid}
    await tasks_done.cb_done_multi_confirm(_call("done_multi_confirm"))


async def _cross(tid):
    await tasks_done.on_task_cross(_call(f"task_cross_{tid}"))


async def _checklist(tid):
    with patch.object(lists._repo, "find_task", AsyncMock(return_value=[{"id": tid}])):
        await lists.on_complete_task(_call(f"list_complete_task_{tid}"), user_id=MARK)


async def _edit(tid):
    await tasks_edit._apply_edit(_msg(), "task", tid, TITLE, "status", "готово", MARK)


async def _grouped(tid):
    await tm._flow.adapter.complete(tid, TITLE, tg_id=TG, chat_id=TG, tz_offset=3)


ENTRIES = {"miniapp": _miniapp, "button": _button, "reply": _reply, "text": _text, "select": _select, "multi": _multi,
           "cross": _cross, "checklist": _checklist, "edit": _edit, "grouped": _grouped}


def _utc(*a) -> datetime:
    return datetime(*a, tzinfo=timezone.utc)


SCENARIOS = {
    "one-off": dict(),
    "one-off with a note about money": dict(note="оплата 100 ₽"),
    "overdue one-off": dict(reminder=_utc(2026, 12, 9, 7), deadline=_utc(2026, 12, 9, 15)),
    "a series with a time": dict(repeat="Ежедневно", repeat_time="10:00", reminder=_utc(2026, 12, 9, 7)),
    "a series without a time, with a deadline": dict(repeat="Еженедельно", reminder=_utc(2026, 12, 9, 7),
                                                     deadline=_utc(2026, 12, 9, 15), note="оплата 100 ₽"),
    "a series with only a repeat time": dict(repeat_time="every_3d", reminder=_utc(2026, 12, 9, 7)),
}


@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("entry", [e for e in ENTRIES if e != "miniapp"])
async def test_every_entry_ends_where_the_app_does(world, scenario, entry):
    with freeze_time(NOW):
        ids, states = [], []
        for name in ("miniapp", entry):
            tid = make(**SCENARIOS[scenario])
            await ENTRIES[name](tid)
            ids.append(tid)
            states.append(state(tid, world))
            world.jobs.armed.clear(), world.jobs.removed.clear(), world.spent.clear()
            world.daily.reset_mock(), world.series.reset_mock()
            with get_engine().begin() as c:          # the next entry finds its task alone by the title
                c.execute(tasks.update().where(tasks.c.id == int(tid)).values(title="отработано"))
    app_state, other = states
    if entry == "cross":                             # the expense itself closed it: no second one
        assert other.pop("spent") == 0
        app_state.pop("spent")
    assert other == app_state


@pytest.mark.parametrize("entry", ENTRIES)
async def test_a_second_press_changes_nothing(world, entry):
    with freeze_time(NOW):
        tid = make(**SCENARIOS["a series without a time, with a deadline"])
        await ENTRIES[entry](tid)
        first = state(tid, world)
        await ENTRIES[entry](tid)
        assert state(tid, world) == first
    assert first["journal"] == 1 and first["spent"] == (0 if entry == "cross" else 1)


async def test_a_one_off_is_closed_with_every_effect(world):
    with freeze_time(NOW):
        tid = make(note="оплата 100 ₽", reminder=_utc(2026, 12, 17, 15))
        res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    st = state(tid, world)
    assert res.outcome == deeds.DONE and st["status"] == _code("task_status", "Done") and st["completed"]
    assert (st["journal"], st["daily"], st["removed"], st["spent"]) == (1, 1, 1, 1)


async def test_two_presses_at_once_claim_one(world):
    tid = make(note="оплата 100 ₽")
    both = await asyncio.gather(*[deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
                                  for _ in range(2)])
    assert sorted(r.outcome for r in both) == [deeds.ALREADY, deeds.DONE]
    assert state(tid, world)["journal"] == 1 and len(world.spent) == 1


async def test_a_series_spends_once_in_each_cycle(world):
    tid = make(**SCENARIOS["a series without a time, with a deadline"])
    for day in ("2026-12-17 09:00:00", "2026-12-17 15:00:00", "2026-12-30 09:00:00"):
        with freeze_time(day):
            await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    assert len(world.spent) == 2


@pytest.mark.parametrize("world", [0, 9], indirect=True)
async def test_the_day_is_the_owners(world):
    """23:30 UTC is still the 17th in UTC and already the 18th in UTC+9."""
    with freeze_time("2026-12-17 23:30:00"):
        tid = make(repeat="Ежедневно", reminder=_utc(2026, 12, 18, 1), completed_at=_utc(2026, 12, 17, 2))
        res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=world.tz)
    assert res.outcome == (deeds.ALREADY if world.tz == 0 else deeds.SHIFTED)


async def test_undo_takes_the_expense_back_and_the_next_done_writes_it_again(world):
    tid = make(note="оплата 100 ₽")
    client = TestClient(app)
    answer = client.post(f"/api/tasks/{tid}/done").json()
    assert answer["expense"] == {"amount": 100.0, "description": "оплата 100 ₽"} and answer["undo"]
    assert client.post("/api/undo", json={"token": answer["undo"]}).status_code == 200
    assert world.deleted == ["fin-1"] and state(tid, world)["journal"] == 0
    assert client.post(f"/api/tasks/{tid}/done").json()["finance_id"] == "fin-2"


async def test_reopen_clears_the_completion_sets_the_jobs_and_removes_the_expense(world):
    tid = make(note="оплата 100 ₽", reminder=_utc(2026, 12, 20, 7))
    with freeze_time(NOW):
        client = TestClient(app)
        client.post(f"/api/tasks/{tid}/done")
        assert client.post(f"/api/tasks/{tid}/reopen").status_code == 200
    st = state(tid, world)
    assert st["status"] == _code("task_status", "Not started") and st["completed"] is None
    assert world.deleted == ["fin-1"] and st["armed"] == [("2026-12-20T10:00", "")]


@pytest.mark.parametrize("owner", [OTHER, ""])
@pytest.mark.parametrize("entry", ["miniapp", "button", "reply", "select", "cross", "grouped"])
async def test_a_task_of_nobody_or_of_another_owner_is_not_touched(world, owner, entry):
    tid = make(user=owner, note="оплата 100 ₽")
    before = state(tid, world)
    if entry == "miniapp":
        assert TestClient(app).post(f"/api/tasks/{tid}/done").status_code == 404
        assert TestClient(app).post(f"/api/tasks/{tid}/reopen").status_code == 404
    else:
        await ENTRIES[entry](tid)
    assert state(tid, world) == before


async def test_a_cancelled_task_is_not_revived(world):
    tid = make(status="Archived")
    res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    assert res.outcome == deeds.CLOSED and state(tid, world)["status"] == _code("task_status", "Archived")


async def test_a_failed_effect_keeps_the_record_and_the_others(world):
    tid = make(note="оплата 100 ₽")
    with patch.object(ports, "spend", AsyncMock(side_effect=RuntimeError)), \
         patch.object(world.jobs, "remove", MagicMock(side_effect=RuntimeError)):
        res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    assert res.ok and res.expense is None and state(tid, world)["journal"] == 1
    assert world.daily.await_count == 1


async def test_the_cats_close_a_whole_course_and_it_is_not_the_owners_done(world):
    tid = make(repeat="Ежедневно", note="по 100 мг", reminder=_utc(2026, 12, 20, 7))
    await cat_health._close_task(int(tid), done=True, user_id=MARK)
    st = state(tid, world)
    assert st["status"] == _code("task_status", "Done") and (st["journal"], st["removed"]) == (1, 1)
    assert (st["daily"], st["spent"]) == (0, 0)


@pytest.mark.parametrize("note", [
    "с Ваня · бронь #87 · 2 ч · web", "букинг-блок #5 · 01.07 – 03.07", "отъезд 01.07.2026 – 05.07.2026 · бронь #5",
    "курс до 31.07", "вход 2, этаж 3", "позвонить в 10:30", "квартира 128", "платье 44 размера", "100 раз повторить",
    "дом 3 к 2", "в 9 к врачу", "вход 2 к лифту", "пить 2 р в день", "оплатить до 15 числа",
    "заплатить за свет до 10", "паспорт, 2 фото, оплата на месте", "залог, этаж 3",
    "оплата 500", "оплата 100", "взнос: 300", "оплатить заказ 45123", "оплата по договору 5544332",
    "оплатить счёт 40817810", "оплатить в 2027 году", "оплатить квартиру 128",
    "купить 2 рубашки", "серьги, 3 рубина", "5 р-н, администрация"])
def test_a_number_without_a_currency_is_not_money(note):
    assert note_amount(note) == 0


@pytest.mark.parametrize("note,amount", [
    ("оплата 100 ₽", 100), ("прийти в среду, оплата 1 250 рублей", 1250), ("вход 2, оплата 500 руб.", 500),
    ("500р", 500), ("500 р", 500), ("корм 20к", 20000), ("1,5к курьеру", 1500), ("20 тыс за ремонт", 20000),
    ("₽ 700 курьеру", 700), ("12 к 5, оплата 500 р", 500), ("заказ 45123, 900 ₽", 900)])
def test_money_is_a_number_with_a_currency(note, amount):
    assert note_amount(note) == amount


async def test_a_series_done_ahead_and_on_the_day_pays_once(world):
    tid = make(repeat="Еженедельно", note="оплата 100 ₽", reminder=_utc(2026, 12, 20, 7))
    for day in ("2026-12-19 09:00:00", "2026-12-20 09:00:00"):
        with freeze_time(day):
            await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    assert len(world.spent) == 1


async def test_a_task_closed_by_its_expense_does_not_pay_again_after_reopen(world):
    tid = make(note="оплата 100 ₽")
    await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3, spend=False)
    await deeds.reopen(tid, user_id=MARK, tg_id=TG, tz_offset=3)      # releases the taken cycle, nothing to delete
    assert world.deleted == [] and world.spent == []
    await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    assert len(world.spent) == 1


async def test_a_failed_shift_leaves_the_series_for_the_next_press(world):
    tid = make(**SCENARIOS["a series with a time"])
    with freeze_time(NOW):
        with patch("core.repos.pg_tasks_repo._claim_sync", side_effect=RuntimeError):
            with pytest.raises(RuntimeError):
                await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
        res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    assert res.outcome == deeds.SHIFTED and state(tid, world)["journal"] == 1


async def test_an_old_done_of_a_series_keeps_its_expense_on_reopen(world):
    tid = make(repeat="Ежедневно", note="оплата 100 ₽", reminder=_utc(2026, 12, 9, 7))
    with freeze_time("2026-12-10 09:00:00"):
        await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    with freeze_time("2026-12-12 09:00:00"):
        await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
        await deeds.reopen(tid, user_id=MARK, tg_id=TG, tz_offset=3)
    assert world.deleted == ["fin-2"]
