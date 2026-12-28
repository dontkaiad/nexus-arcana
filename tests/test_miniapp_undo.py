"""«Отменить» after a one-press action, and «Без даты» (#512). Invented data."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from core.repos.pg_nexus_lists_repo import PgNexusListsRepo
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes import writes
from miniapp.backend import undo as undo_module
from sqlalchemy import text
from core.db import get_engine
from core import day_streak as streaks
from nexus.handlers import tasks as bot_tasks
from core.repos.pg_tasks_repo import PgTasksRepo

TG = 515151
_TZ = timezone(timedelta(hours=3))


def _now() -> datetime:
    return datetime.now(_TZ)


def _day(offset: int = 0) -> str:
    return (_now() + timedelta(days=offset)).strftime("%Y-%m-%d")


class _Jobs:
    """The scheduler as far as the engine uses it."""
    def __init__(self):
        self.jobs: dict = {}

    def add_job(self, func, trigger=None, id=None, **kw):
        self.jobs[id] = kw.get("run_date") or getattr(trigger, "run_date", None)

    def remove_job(self, job_id):
        del self.jobs[job_id]


@pytest.fixture
def owner():
    uid = f"undo-{uuid.uuid4()}"
    app.dependency_overrides[current_user_id] = lambda: TG
    today = AsyncMock(side_effect=lambda _: (_now().date(), 3))
    who = AsyncMock(return_value=uid)
    with patch.object(writes, "get_user_id", who), patch.object(undo_module, "get_user_id", who), \
         patch.object(writes, "today_user_tz", today), patch("miniapp.backend._helpers.today_user_tz", today), \
         patch("core.bot_notify.clear_task_reminder", AsyncMock()):
        yield uid
    app.dependency_overrides.clear()


@pytest.fixture
def jobs():
    fake = _Jobs()
    with patch.object(bot_tasks, "_scheduler", fake), patch.object(bot_tasks, "_bot", MagicMock()):
        streaks.restore_streak(TG, {})
        yield fake


@pytest.fixture
def client():
    return TestClient(app)


async def _task(uid: str, deadline: str = "", reminder: str = "", repeat: str = "") -> str:
    props = {"Задача": {"title": [{"text": {"content": "Полить цветы"}}]}, "🪪 Пользователи": {"relation": [{"id": uid}]}}
    if deadline:
        props["Дедлайн"] = {"date": {"start": deadline}}
    if reminder:
        props["Напоминание"] = {"date": {"start": reminder}}
    task_id = await PgTasksRepo().create("", props)
    if repeat:
        await PgTasksRepo().set_repeat_fields(task_id, repeat, repeat_time="10:00", user_id=uid)
    return task_id


async def _state(task_id: str):
    t = await PgTasksRepo().retrieve_for_job(task_id)
    return (t.status, t.deadline, t.deadline_all_day, t.reminder, t.completed_at)


def _undo(client, answer):
    return client.post("/api/undo", json={"token": answer.json()["undo"]})


@pytest.mark.asyncio
async def test_put_on_today_and_take_it_back(owner, jobs, client):
    task = await _task(owner)
    before = await _state(task)

    answer = client.post(f"/api/tasks/{task}/edit", json={"date": _day()})
    assert (await _state(task))[1]
    assert _undo(client, answer).status_code == 200

    assert await _state(task) == before
    assert jobs.jobs == {}


@pytest.mark.asyncio
async def test_no_date_drops_the_reminder_for_good_and_undo_brings_it_back(owner, jobs, client):
    when = "2031-03-01T12:00:00+03:00"      # the database clock is not frozen: far ahead for both clocks
    task = await _task(owner, deadline=when, reminder=when)
    await bot_tasks._schedule_reminder(TG, "Полить цветы", when[:16], task)
    before = await _state(task)

    answer = client.post(f"/api/tasks/{task}/edit", json={"no_date": True})
    assert (await _state(task))[1:4] == ("", False, "")
    assert jobs.jobs == {}
    with patch.object(bot_tasks._flow.adapter, "owner_groups", AsyncMock(return_value=({owner: [TG]}, {TG: 3}))):
        await bot_tasks.restore_reminders_on_startup()      # a restart: jobs come only from the database
    assert jobs.jobs == {}

    assert _undo(client, answer).status_code == 200
    assert await _state(task) == before
    jobs.jobs.clear()
    with patch.object(bot_tasks._flow.adapter, "owner_groups", AsyncMock(return_value=({owner: [TG]}, {TG: 3}))):
        await bot_tasks.restore_reminders_on_startup()
    assert f"reminder_{task}" in jobs.jobs              # the same restart does bring back a reminder that exists


@pytest.mark.asyncio
async def test_a_work_loses_its_date_gets_it_back_and_a_cleared_one_is_not_reminded(owner, client):
    from arcana.reminder_adapter import ArcanaReminderAdapter
    from arcana.repos.pg_works_repo import PgWorksRepo
    repo = PgWorksRepo()
    work = await repo.create("Подготовить свечи", deadline=_now() + timedelta(days=2), user_id=owner)
    work_id = str(getattr(work, "id", work))
    before = await repo.snapshot(work_id, owner)

    with patch.object(writes, "require_own", AsyncMock()):
        answer = client.post(f"/api/arcana/works/{work_id}/edit", json={"no_date": True})
    cleared = await repo.find_by_id(work_id, owner)
    assert cleared.deadline_dt is None and ArcanaReminderAdapter().is_cleared(cleared)

    assert _undo(client, answer).status_code == 200
    assert await repo.snapshot(work_id, owner) == before


@pytest.mark.asyncio
async def test_a_repeating_thing_keeps_its_date(owner, jobs, client):
    task = await _task(owner, deadline=_day(), repeat="Ежедневно")
    assert client.post(f"/api/tasks/{task}/edit", json={"no_date": True}).status_code == 400
    assert (await _state(task))[1]


@pytest.mark.asyncio
async def test_undone_done_of_a_repeating_task_leaves_cycle_and_streaks_as_before(owner, jobs, client):
    task = await _task(owner, deadline=_day(), reminder=f"{_day()}T10:00:00+03:00", repeat="Ежедневно")
    before = await _state(task)
    snapshot = await PgTasksRepo().snapshot(task, owner)

    answer = client.post(f"/api/tasks/{task}/done", json={})
    assert answer.json()["outcome"] == "shifted" and streaks.get_streak(TG)["streak"] == 1
    assert _undo(client, answer).status_code == 200

    assert await _state(task) == before
    assert await PgTasksRepo().snapshot(task, owner) == snapshot           # the journal line is gone too
    assert streaks.snapshot_streak(TG) == {}
    from core.task_streaks import snapshot_task_streak
    assert snapshot_task_streak(TG, task) == {}


@pytest.mark.asyncio
async def test_two_actions_only_the_last_is_taken_back(owner, jobs, client):
    first, second = await _task(owner), await _task(owner)
    old = client.post(f"/api/tasks/{first}/done", json={})
    new = client.post(f"/api/tasks/{second}/done", json={})

    assert _undo(client, old).status_code == 409
    assert _undo(client, new).status_code == 200
    assert (await _state(first))[0] == "Done" and (await _state(second))[0] == "Not started"
    assert _undo(client, new).status_code == 200                    # a repeated press changes nothing


@pytest.mark.asyncio
async def test_a_failed_undo_can_be_tried_again(owner, jobs, client):
    task = await _task(owner)
    answer = client.post(f"/api/tasks/{task}/done", json={})

    with patch.object(writes._tasks_pg_repo, "restore", AsyncMock(side_effect=RuntimeError("db"))):
        with pytest.raises(RuntimeError):
            _undo(client, answer)
    assert (await _state(task))[0] == "Done"
    assert _undo(client, answer).status_code == 200
    assert (await _state(task))[0] == "Not started"


@pytest.mark.asyncio
async def test_an_undone_purchase_is_open_again_and_its_expense_is_gone(owner, client):
    repo = PgNexusListsRepo()
    await repo.add_item(name="Корм", list_type="🛒 Покупки", user_id=owner)
    item = (await repo.get_summary_items(owner, list_type="🛒 Покупки"))[0]

    answer = client.post(f"/api/lists/{item.id}/checkout", json={"price": 100})
    assert answer.json()["finance_created"]
    assert _undo(client, answer).status_code == 200

    assert (await repo.get_by_id(item.id, owner)).status != "done"
    from core.repos.finance_table import nexus_budget
    from core.repos.pg_finance_repo import _get_engine
    from sqlalchemy import select
    with _get_engine().connect() as conn:
        assert conn.execute(select(nexus_budget).where(nexus_budget.c.user_id == owner)).fetchall() == []


@pytest.mark.asyncio
async def test_someone_elses_record_gives_no_token(owner, jobs, client):
    foreign = await _task(f"other-{owner}")
    answer = client.post(f"/api/tasks/{foreign}/done", json={})
    assert answer.status_code == 404 and "undo" not in answer.json()


@pytest.mark.asyncio
async def test_an_edit_of_a_thing_is_taken_back_with_its_date(owner, client):
    repo = writes._nexus_lists_repo
    await repo.add_item(name="Корм", list_type="🛒 Покупки", user_id=owner)
    with get_engine().connect() as conn:
        item_id = str(conn.execute(text("SELECT id FROM nexus_lists WHERE user_id = :u"), {"u": owner}).scalar_one())
    before = await repo.snapshot(item_id, owner)

    answer = client.patch(f"/api/lists/{item_id}", json={"name": "Корм котам", "expires": "2031-03-01", "price_plan": 7})
    assert await repo.snapshot(item_id, owner) != before
    assert _undo(client, answer).status_code == 200

    assert await repo.snapshot(item_id, owner) == before
