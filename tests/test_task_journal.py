"""#661: task writes of an assistant are journalled, shown in the feed of #495 and undone through core/deeds. All made up."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from core import task_journal
from core.db import get_engine
from core.repos.pg_tasks_repo import PgTasksRepo
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes import assistants as route
from miniapp.backend.routes import mcp_tasks
from miniapp.backend.mcp_write_auth import mcp_write_gate

MARK, OTHER = "test-task-journal", "test-task-journal-other"
TITLE = "полить тучкин фикус"


def _sql(query, **params):
    with get_engine().begin() as c:
        return c.execute(text(query), params)


@pytest.fixture(autouse=True)
def _world(monkeypatch):
    async def user_id(tg_id):
        return {1: MARK, 2: OTHER}.get(tg_id)

    async def today(tg_id):
        return (datetime.now(timezone.utc) + timedelta(hours=3)).date(), 3

    for module in (route, mcp_tasks):
        monkeypatch.setattr(module, "get_user_id", user_id)
    monkeypatch.setattr(mcp_tasks, "today_user_tz", today)
    monkeypatch.setattr(mcp_tasks, "_alert", AsyncMock())
    monkeypatch.setattr(mcp_tasks, "_find_conflicts", AsyncMock(return_value=[]))
    monkeypatch.setattr(task_journal.deeds, "_tz", AsyncMock(return_value=3))
    app.dependency_overrides[mcp_write_gate] = lambda: None
    yield
    for table in ("task_mcp_writes", "tasks"):
        _sql(f"DELETE FROM {table} WHERE user_id IN (:a, :b)", a=MARK, b=OTHER)
    app.dependency_overrides.pop(current_user_id, None)
    app.dependency_overrides.pop(mcp_write_gate, None)


def client(tg_id=1) -> TestClient:
    app.dependency_overrides[current_user_id] = lambda: tg_id
    return TestClient(app)


def day(n: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=3, days=n)).date().isoformat()


def create(deadline=2) -> str:
    r = client().post("/api/mcp/tasks", json={"title": TITLE, "deadline_date": day(deadline), "category": "💳 Прочее"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def move(task_id, to: int):
    r = client().post(f"/api/mcp/tasks/{task_id}/reschedule", json={"deadline_date": day(to), "deadline_time": "15:00"})
    assert r.status_code == 200, r.text


def rows(tg_id=1):
    return [r for r in client(tg_id).get("/api/assistants/writes").json()["rows"] if r["source"] == "tasks"]


def undo(key, tg_id=1):
    r = client(tg_id).post("/api/assistants/undo", json={"keys": [key]})
    assert r.status_code == 200, r.text
    return r.json()["results"][0]


async def task(task_id):
    return await PgTasksRepo().retrieve_for_job(task_id)


async def test_a_created_task_is_shown_and_its_undo_cancels_it():
    task_id = create()
    [row] = rows()
    assert (row["action"], row["title"], row["state"]) == ("Создал задачу", TITLE, "open")
    assert [c["label"] for c in row["changes"]] == ["срок"]
    assert _sql("SELECT client FROM task_mcp_writes WHERE user_id = :u", u=MARK).scalar_one() == "kai-mcp"
    assert undo(row["key"])["outcome"] == "undone"
    assert (await task(task_id)).status == "Archived"
    assert rows()[0]["state"] == "undone" and undo(row["key"])["outcome"] == "already_undone"


async def test_a_move_is_taken_back_with_the_old_term():
    task_id = create()
    move(task_id, 5)
    moved, made = rows()
    assert moved["action"] == "Перенёс задачу" and moved["changes"][0]["label"] == "срок"
    assert undo(moved["key"])["outcome"] == "undone"
    back = task_journal.values(await task(task_id), 3)
    assert back["deadline"] == day(2)
    assert rows()[1]["state"] == "open"                       # the creation can be undone after it


async def test_her_change_after_the_write_is_kept():
    task_id = create()
    _sql("UPDATE tasks SET title = 'другое' WHERE id = :i", i=int(task_id))
    [row] = rows()
    assert row["state"] == "changed"
    assert undo(row["key"])["outcome"] == "changed"
    assert (await task(task_id)).status != "Archived"


async def test_another_owner_sees_and_undoes_nothing():
    task_id = create()
    key = rows()[0]["key"]
    assert rows(tg_id=2) == [] and undo(key, tg_id=2)["outcome"] == "not_found"
    assert (await task(task_id)).status != "Archived"


async def test_after_seven_days_there_is_no_undo():
    task_id = create()
    long_ago = datetime.now(timezone.utc) - timedelta(days=8)      # the tests' clock, not the database's
    _sql("UPDATE task_mcp_writes SET created_at = :t WHERE user_id = :u", t=long_ago, u=MARK)
    [row] = rows()
    assert row["state"] == "expired" and undo(row["key"])["outcome"] == "expired"
    assert (await task(task_id)).status != "Archived"


async def test_a_journal_that_cannot_be_written_does_not_lose_the_task(monkeypatch):
    monkeypatch.setattr(task_journal.repo, "add", lambda *a: (_ for _ in ()).throw(RuntimeError()))
    assert (await task(create())).title == TITLE and rows() == []


def _reminder_only() -> str:
    task_id = create()
    _sql("UPDATE tasks SET deadline = NULL, reminder = :r WHERE id = :i",
         r=datetime.now(timezone.utc) + timedelta(days=1), i=int(task_id))
    return task_id


async def test_undo_of_a_move_keeps_the_reminder_of_a_task_that_had_no_term():
    task_id = _reminder_only()
    was = (await task(task_id)).reminder
    move(task_id, 5)
    assert undo(rows()[0]["key"])["outcome"] == "undone"
    back = await task(task_id)
    assert not back.deadline and back.reminder[:16] == was[:16]


async def test_undo_after_a_change_of_the_zone_keeps_the_moment(monkeypatch):
    task_id = create()
    move(task_id, 3)
    move(task_id, 5)
    was = datetime.fromisoformat(rows() and _sql(
        "SELECT before->>'at_deadline' FROM task_mcp_writes WHERE user_id = :u ORDER BY id DESC LIMIT 1", u=MARK
    ).scalar_one().replace("Z", "+00:00"))
    monkeypatch.setattr(task_journal.deeds, "_tz", AsyncMock(return_value=5))
    assert undo(rows()[0]["key"])["outcome"] == "undone"
    assert datetime.fromisoformat((await task(task_id)).deadline.replace("Z", "+00:00")) == was


@pytest.mark.parametrize("change", ["note = 'купить грунт'", "duration_min = 40"])
async def test_what_she_added_keeps_the_created_task(change):
    task_id = create()
    _sql(f"UPDATE tasks SET {change} WHERE id = :i", i=int(task_id))
    [row] = rows()
    assert row["state"] == "changed" and undo(row["key"])["outcome"] == "changed"


async def test_a_repeated_move_leaves_no_second_row():
    task_id = create()
    move(task_id, 5)
    move(task_id, 5)
    assert [r["action"] for r in rows()] == ["Перенёс задачу", "Создал задачу"]
