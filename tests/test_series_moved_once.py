"""A repeating task is moved in the plan for this one time, its series stays where it was (#751). Real database, invented tasks."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import insert, select, text

import nexus.handlers.tasks as bot      # first: it registers the ports that the fixture then takes away
from core import deeds
from core.db import get_engine
from core.repos.pg_tasks_repo import PgTasksRepo
from core.repos.tasks_tables import tasks
from core.reminder_scheduler import next_cycle_due, next_in_series
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes import shell, writes

TG = 700000751
MSK = timezone(timedelta(hours=3))
WED = datetime(2026, 12, 16, 9, 0, tzinfo=MSK)


def _msk(wall: str) -> datetime:
    return datetime.fromisoformat(wall).replace(tzinfo=MSK)


@pytest.fixture
def owner():
    uid = f"once-{uuid.uuid4()}"
    app.dependency_overrides[current_user_id] = lambda: TG
    tz = AsyncMock(side_effect=lambda _: (datetime.now(MSK).date(), 3))
    with patch.object(shell, "get_user_id", AsyncMock(return_value=uid)), patch.object(writes, "get_user_id", AsyncMock(return_value=uid)), \
         patch("miniapp.backend.undo.get_user_id", AsyncMock(return_value=uid)), patch("core.bot_notify.clear_task_reminder", AsyncMock()), \
         patch.object(shell, "today_user_tz", tz), patch.object(writes, "today_user_tz", tz), patch.object(writes, "_register_deed_ports"), \
         patch("core.deeds.ports.jobs", None), patch("core.day_streak.update_streak", AsyncMock(return_value=None)), \
         patch("core.task_streaks.update_task_streak"):
        yield uid
    app.dependency_overrides.clear()


def _make(uid: str, repeat: str, *, reminder: str = "", deadline: str = "", all_day: bool = False, repeat_time: str = "") -> str:
    with get_engine().begin() as c:
        one = lambda table, code: c.execute(text(f"SELECT id FROM {table} WHERE code = :c"), {"c": code}).scalar()  # noqa: E731
        return str(c.execute(insert(tasks).values(
            title="Полить фикус", user_id=uid, status_id=one("task_status", "Not started"), repeat_id=one("task_repeat", repeat),
            repeat_time=repeat_time or None, reminder=_msk(reminder) if reminder else None, deadline_all_day=all_day,
            deadline=(datetime.fromisoformat(deadline).replace(tzinfo=timezone.utc) if all_day else _msk(deadline)) if deadline else None,
        ).returning(tasks.c.id)).scalar())


async def _at(task_id: str) -> tuple:
    task = await PgTasksRepo().retrieve_for_job(task_id)
    return deeds._reminder_wall(task, 3), deeds.deadline_wall(task, 3), deeds.series_place(task)


def _edit(task_id: str, **body):
    res = TestClient(app).post(f"/api/tasks/{task_id}/edit", json=body)
    assert res.status_code == 200, res.text
    return res.json()


async def _done(task_id: str, uid: str):
    return await deeds.done(task_id, user_id=uid, tg_id=TG, source="miniapp", tz_offset=3, spend=False)


SERIES = [
    # repeat, repeat_time, reminder, deadline, moved to, the next place in the series
    ("Ежедневно", "10:00", "2026-12-16T10:00", "", "2026-12-16T22:00", ("2026-12-17T10:00", "")),
    ("Ежедневно", "", "2026-12-16T10:00", "2026-12-16T11:00", "2026-12-16T22:00", ("2026-12-17T10:00", "2026-12-17T11:00")),
    ("Ежедневно", "10:00|every_3d", "2026-12-16T10:00", "", "2026-12-17T12:00", ("2026-12-19T10:00", "")),
    ("Еженедельно", "", "2026-12-16T18:00", "2026-12-16T19:00", "2026-12-18T20:00", ("2026-12-23T18:00", "2026-12-23T19:00")),
    ("Еженедельно", "", "", "2026-12-16", "2026-12-17T20:00", ("", "2026-12-23")),
    ("Ежемесячно", "16:00", "2026-12-16T16:00", "2026-12-16T16:00", "2026-12-20T12:00", ("2027-01-16T16:00", "2027-01-16T16:00")),
]


@pytest.mark.parametrize("repeat, repeat_time, reminder, deadline, moved, after", SERIES)
async def test_the_cycle_after_a_move_stands_where_the_series_has_it(owner, repeat, repeat_time, reminder, deadline, moved, after):
    with freeze_time(WED) as clock:
        task = _make(owner, repeat, repeat_time=repeat_time, reminder=reminder, deadline=deadline, all_day=len(deadline) == 10)
        day, hour = moved.split("T")
        _edit(task, once=True, **({"date": day, "deadline_time": hour} if deadline else {}),
              **({"time": hour, "reminder_date": day} if reminder else {}))
        assert await _at(task) == (moved if reminder else "", moved if deadline else "", (reminder, deadline))
        clock.move_to(_msk(moved) + timedelta(minutes=5))
        assert (await _done(task, owner)).outcome == "shifted"
        assert await _at(task) == (*after, ("", ""))
        assert (await _done(task, owner)).outcome == deeds.ALREADY
        assert await _at(task) == (*after, ("", ""))


async def test_a_move_to_an_earlier_day_and_twice_and_back(owner):
    with freeze_time(WED):
        task = _make(owner, "Еженедельно", reminder="2026-12-18T18:00", deadline="2026-12-18T19:00")
        _edit(task, once=True, date="2026-12-17")
        _edit(task, once=True, date="2026-12-16", deadline_time="20:00", time="20:00", reminder_date="2026-12-16")
        assert (await _at(task))[2] == ("2026-12-18T18:00", "2026-12-18T19:00")                # the first place, not the last one
        _edit(task, once=True, date="2026-12-18", deadline_time="19:00", time="18:00", reminder_date="2026-12-18")
        assert await _at(task) == ("2026-12-18T18:00", "2026-12-18T19:00", ("", ""))
        _edit(task, once=True, date="2026-12-16", deadline_time="20:00", time="20:00", reminder_date="2026-12-16")
        assert (await _done(task, owner)).outcome == "shifted"
        assert (await _at(task))[:2] == ("2026-12-25T18:00", "2026-12-25T19:00")


async def test_postpone_moves_one_time_and_undo_puts_all_back(owner):
    with freeze_time(WED):
        task = _make(owner, "Еженедельно", reminder="2026-12-16T18:00", deadline="2026-12-16T19:00")
        res = TestClient(app).post(f"/api/tasks/{task}/postpone", json={"date": "2026-12-17"}).json()
        assert await _at(task) == ("2026-12-17T18:00", "2026-12-17T19:00", ("2026-12-16T18:00", "2026-12-16T19:00"))
        assert TestClient(app).post("/api/undo", json={"token": res["undo"]}).status_code == 200
        assert await _at(task) == ("2026-12-16T18:00", "2026-12-16T19:00", ("", ""))


async def test_a_postponed_reminder_keeps_the_place_and_an_exact_move_takes_the_series_along(owner):
    with freeze_time(WED):
        task = _make(owner, "Ежедневно", repeat_time="10:00|every_2d", reminder="2026-12-16T10:00")
        _edit(task, once=True, time="12:00", reminder_date="2026-12-16")
        await deeds.move(task, user_id=owner, tg_id=TG, reminder="2026-12-16T13:00", drag_deadline=True, tz_offset=3)
        assert await _at(task) == ("2026-12-16T13:00", "", ("2026-12-16T10:00", ""))
        _edit(task, time="15:00", reminder_date="2026-12-17")
        assert await _at(task) == ("2026-12-17T15:00", "", ("", ""))
        assert (await PgTasksRepo().retrieve_for_job(task)).repeat_time == "15:00|every_2d"


@pytest.mark.parametrize("repeat_time, stands, after", [("10:00", "2026-12-17T10:00", "2026-12-17T10:00"),
                                                         ("10:00|every_3d", "2026-12-19T10:00", "2026-12-19T10:00")])
async def test_the_open_cycle_of_today_is_moved_when_the_row_is_ahead(owner, repeat_time, stands, after):
    with freeze_time(WED) as clock:
        task = _make(owner, "Ежедневно", repeat_time=repeat_time, reminder=stands)      # yesterday's was not answered: it rang today
        _edit(task, once=True, time="22:00", reminder_date="2026-12-16")
        assert await _at(task) == ("2026-12-16T22:00", "", ("2026-12-16T10:00", ""))
        clock.move_to(_msk("2026-12-16T22:05"))
        await _done(task, owner)
        assert (await _at(task))[0] == after


@pytest.mark.parametrize("repeat, repeat_time, now, stands, moved, after", [
    ("Еженедельно", "", "2026-12-17T09:00", "2026-12-25T18:00", "2026-12-24", "2027-01-01T18:00"),
    ("Ежемесячно", "", "2026-12-16T09:00", "2027-01-20T18:00", "2027-01-19", "2027-02-20T18:00"),
    ("Ежедневно", "10:00|every_3d", "2026-12-16T09:00", "2026-12-19T10:00", "2026-12-18", "2026-12-22T10:00"),
])
async def test_a_far_cycle_moved_earlier_does_not_come_back(owner, repeat, repeat_time, now, stands, moved, after):
    with freeze_time(_msk(now)) as clock:
        task = _make(owner, repeat, repeat_time=repeat_time, reminder=stands)
        _edit(task, once=True, time=stands[11:], reminder_date=moved, cycle_day=stands[:10])
        assert (await _at(task))[2] == (stands, "")
        clock.move_to(_msk(f"{moved}T20:00"))
        await _done(task, owner)
        assert (await _at(task))[0] == after


async def test_the_next_cycle_is_moved_when_the_one_of_today_is_done(owner):
    with freeze_time(WED):
        task = _make(owner, "Еженедельно", reminder="2026-12-16T18:00")
        await _done(task, owner)
        _edit(task, once=True, time="18:00", reminder_date="2026-12-18")
        assert (await _at(task))[2] == ("2026-12-23T18:00", "")


async def test_the_hour_of_the_series_changes_though_it_has_passed_today(owner):
    with freeze_time(WED.replace(hour=14)):
        task = _make(owner, "Ежедневно", repeat_time="10:00", reminder="2026-12-16T10:00", deadline="2026-12-16T10:00")
        _edit(task, date="2026-12-16", deadline_time="09:00")
        assert (await PgTasksRepo().retrieve_for_job(task)).repeat_time == "09:00"


async def test_a_one_off_has_no_place_in_a_series(owner):
    with freeze_time(WED):
        task = _make(owner, "Нет", deadline="2026-12-16T19:00")
        _edit(task, once=True, date="2026-12-17")
        assert await _at(task) == ("", "2026-12-17T19:00", ("", ""))


async def test_without_an_answer_the_series_goes_on_from_its_place(owner):
    with freeze_time(WED) as clock:
        task = _make(owner, "Еженедельно", reminder="2026-12-16T18:00", deadline="2026-12-16T19:00")
        _edit(task, once=True, date="2026-12-18")
        adapter = bot._flow.adapter
        item = adapter.to_item(await PgTasksRepo().retrieve_for_job(task), 3)
        due = lambda: next_cycle_due(item.repeat, item.repeat_time, item.reminder_wall, 3, series=item.series)  # noqa: E731
        clock.move_to(_msk("2026-12-23T17:59"))
        assert not due()
        clock.move_to(_msk("2026-12-23T18:01"))
        assert due()
        reminder, deadline = next_in_series(item.repeat, item.repeat_time, item.series, datetime(2026, 12, 23, 18, 1))
        await adapter.shift_series(item, reminder, deadline, 3)
        assert await _at(task) == ("2026-12-30T18:00", "2026-12-30T19:00", ("", ""))


async def test_the_sitter_steps_from_the_place_too(owner):
    with freeze_time(WED):
        task = _make(owner, "Ежедневно", repeat_time="10:00|every_2d", reminder="2026-12-16T08:00", deadline="2026-12-16T11:00")
        _edit(task, once=True, date="2026-12-16", deadline_time="22:00", time="22:00", reminder_date="2026-12-16")
        row = await PgTasksRepo().retrieve_for_job(task)
        await deeds.sitter_advance(row, owner_tg=TG, tz_offset=3, cycle=_msk("2026-12-16T22:00"))
        assert await _at(task) == ("2026-12-18T08:00", "2026-12-18T11:00", ("", ""))
    for hour in ("12:00", "08:00"):
        with freeze_time(WED + timedelta(days=1)):                # moved to tomorrow, marked there before its usual hour
            task = _make(owner, "Ежедневно", repeat_time="10:00", reminder=f"2026-12-17T{hour}")
            with get_engine().begin() as c:
                c.execute(tasks.update().where(tasks.c.id == int(task)).values(series_reminder="2026-12-16T10:00"))
            row = await PgTasksRepo().retrieve_for_job(task)
            await deeds.sitter_advance(row, owner_tg=TG, tz_offset=3, cycle=_msk(f"2026-12-17T{hour}"))
            assert (await _at(task))[0] == "2026-12-18T10:00"


async def test_the_screen_shows_the_new_place_once_and_the_rest_by_the_series(owner):
    with freeze_time(WED):
        daily = _make(owner, "Ежедневно", repeat_time="10:00", reminder="2026-12-16T10:00")
        client = TestClient(app)
        assert [x["time"] for x in client.get("/api/day?mode=nexus").json()["plan"]] == ["10:00"]
        _edit(daily, once=True, time="22:00", reminder_date="2026-12-16")
        assert [x["time"] for x in client.get("/api/day?mode=nexus").json()["plan"]] == ["22:00"]
        with get_engine().begin() as c:
            c.execute(tasks.delete().where(tasks.c.id == int(daily)))
        two = _make(owner, "Ежедневно", repeat_time="10:00|every_2d", reminder="2026-12-16T10:00")
        _edit(two, once=True, time="12:00", reminder_date="2026-12-17")
        week = {d["date"]: [(x["time"], x["ahead"] if "ahead" in x else False) for x in d["items"]]
                for d in client.get("/api/week?mode=nexus").json()["days"]}
        assert week["2026-12-16"] == [] and week["2026-12-17"] == [("12:00", False)]
        assert week["2026-12-18"] == [("10:00", True)] and week["2026-12-19"] == [] and week["2026-12-20"] == [("10:00", True)]


def test_the_columns_are_empty_for_a_task_that_was_never_moved(owner):
    task = _make(owner, "Ежедневно", reminder="2026-12-16T10:00")
    with get_engine().connect() as c:
        row = c.execute(select(tasks.c.series_reminder, tasks.c.series_deadline).where(tasks.c.id == int(task))).one()
    assert tuple(row) == (None, None)
