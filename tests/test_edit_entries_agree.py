"""ADR-0079 — every entry that edits a task writes the same, and refuses what it does not know. Real database."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import nexus.handlers.tasks as tm  # first: it imports its parts
from core import deeds
from core.db import get_engine
from core.repos.tasks_tables import task_priority, tasks
from miniapp.backend.app import app
from nexus.handlers import reply_update, tasks_edit
from test_done_entries_agree import MARK, OTHER, TG, TITLE, _msg, make, world  # noqa: F401 — the harness


def _row(tid):
    with get_engine().connect() as c:
        return c.execute(select(tasks.c.title, tasks.c.note, tasks.c.user_id, task_priority.c.code.label("priority"))
                         .select_from(tasks.outerjoin(task_priority, task_priority.c.id == tasks.c.priority_id))
                         .where(tasks.c.id == int(tid))).first()


async def _words(tid, value):
    await tasks_edit._apply_edit(_msg(), "task", tid, TITLE, "priority", value)


async def _reply(tid, value):
    message = _msg()
    message.text, message.caption = f"приоритет {value}", None
    with patch.object(reply_update, "get_message_page",
                      AsyncMock(return_value={"page_id": tid, "page_type": "task", "bot": "nexus"})), \
         patch.object(reply_update, "parse_reply", AsyncMock(return_value={"priority": value})):
        await reply_update.handle_reply_update(message, user_id=MARK)


async def _clarify(tid, value):
    with patch.object(tm, "_last_task_get", return_value=tid), patch.object(tm, "_last_task_touch"), \
         patch.object(tm, "_is_clarification_not_new_task", return_value=True), \
         patch.object(tm, "_get_effective_tz", AsyncMock(return_value=(3, "UTC+3"))):
        await tm.handle_last_task_clarify(_msg(), f"приоритет {value}", TG, user_id=MARK)


async def _app(tid, value):
    TestClient(app).post(f"/api/tasks/{tid}/edit", json={"prio": value})


ENTRIES = {"words": _words, "reply": _reply, "clarify": _clarify, "app": _app}


@pytest.mark.parametrize("entry", ENTRIES)
async def test_every_entry_writes_the_same_priority(world, entry):
    tid = make()
    await ENTRIES[entry](tid, "срочно")
    assert _row(tid).priority.endswith("Срочно")


@pytest.mark.parametrize("entry", ENTRIES)
async def test_an_unknown_priority_changes_nothing(world, entry):
    tid = make()
    before = _row(tid).priority
    await ENTRIES[entry](tid, "сверхважнейше")
    assert _row(tid).priority == before


@pytest.mark.parametrize("value", ["🔴", "⚪", "Можно потом", "потом"])
async def test_the_app_and_the_words_name_a_priority_alike(world, value):
    tid = make()
    res = await deeds.edit(tid, user_id=MARK, priority=value)
    assert res.ok and not res.rejected and _row(tid).priority == res.values["priority"]


async def test_the_app_refuses_the_whole_edit_with_an_unknown_value(world):
    tid = make()
    refused = TestClient(app).post(f"/api/tasks/{tid}/edit", json={"title": "другое", "cat": "чепуха-ерунда"})
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "unknown"
    assert _row(tid).title == TITLE


async def test_a_note_is_appended(world):
    tid = make()
    await deeds.edit(tid, user_id=MARK, note_add="первое")
    await deeds.edit(tid, user_id=MARK, note_add="второе")
    assert _row(tid).note == "первое\nвторое"


async def test_a_new_title_reaches_the_scheduled_job(world):
    tid = make(deadline=datetime.now(timezone.utc) + timedelta(days=2))
    await deeds.edit(tid, user_id=MARK, tg_id=TG, title="новое имя", tz_offset=3)
    assert _row(tid).title == "новое имя" and world.jobs.armed


@pytest.mark.parametrize("who", [OTHER, ""])
async def test_a_foreign_or_ownerless_edit_is_not_found(world, who):
    tid = make()
    res = await deeds.edit(tid, user_id=who, title="чужое")
    assert res.outcome == deeds.NOT_FOUND and _row(tid).title == TITLE


async def test_a_cancelled_task_is_not_edited(world):
    tid = make(status="Archived")
    res = await deeds.edit(tid, user_id=MARK, title="поздно")
    assert res.outcome == deeds.CLOSED and _row(tid).title == TITLE


async def test_a_rename_with_nobody_to_send_to_leaves_the_jobs(world):
    tid = make(deadline=datetime.now(timezone.utc) - timedelta(minutes=30), duration_min=120)
    res = await deeds.edit(tid, user_id=MARK, title="повод встречи")
    assert res.ok and world.jobs.removed == [] and world.jobs.armed == []


async def test_a_new_duration_sets_the_jobs_again(world):
    tid = make(deadline=datetime.now(timezone.utc) - timedelta(minutes=30), duration_min=60)
    await deeds.edit(tid, user_id=MARK, tg_id=TG, duration=120, tz_offset=3)
    assert world.jobs.armed


async def test_a_reply_to_a_cancelled_task_does_not_say_it_was_added(world):
    from core import reply_update as ru
    tid = make(status="Archived")
    applied = await ru.apply_updates(tid, "task", None, {"priority": "срочно"}, user_id=MARK)
    said = ru.reply_head(applied) + await ru.format_applied(applied)
    assert "отменена" in said and "Дополнено" not in said


@pytest.mark.parametrize("value,known", [("домофон", False), ("ра", False), ("прочее или что там", True),
                                         ("Хобби", True), ("документы", True), ("кот", True), ("здоров", True),
                                         ("дорога", True), ("домашние дела и коты", True)])
async def test_a_category_is_not_half_matched(world, value, known):
    _, refused = await deeds.editing.check(category=value)
    assert (not refused) is known


async def test_a_cat_that_could_not_be_linked_is_not_ok(world):
    tid = make()
    with patch.object(deeds._repo, "set_cat", AsyncMock(return_value=False)):
        res = await deeds.edit(tid, user_id=MARK, cat_id=1)
    assert not res.ok


async def _stretched(rings_after: int, was, minutes: int):
    """A task that starts tomorrow at noon, its reminder ``rings_after`` minutes later; its length becomes ``minutes``."""
    tid = make()
    start = (datetime.now(timezone(timedelta(hours=3))) + timedelta(days=1)).replace(hour=12, minute=0)
    rings = start + timedelta(minutes=rings_after)
    await deeds.edit(tid, user_id=MARK, duration=was)
    await deeds.move(tid, user_id=MARK, tg_id=0, tz_offset=3, deadline=start.strftime("%Y-%m-%dT%H:%M"),
                     reminder=rings.strftime("%Y-%m-%dT%H:%M"))
    jobs = AsyncMock()
    with patch.object(deeds.ports, "jobs", jobs):
        await deeds.edit(tid, user_id=MARK, tg_id=TG, tz_offset=3, duration=minutes)
    task = await deeds._repo.retrieve_page(tid, MARK)
    return task.reminder, jobs.arm.await_args.kwargs


async def test_a_put_off_reminder_does_not_ring_inside_the_stretched_task(world):
    reminder, armed = await _stretched(105, None, 240)
    assert not reminder
    assert not armed["reminder_wall"] and armed["deadline_wall"][11:16] == "12:00" and armed["duration_min"] == 240


@pytest.mark.parametrize("rings_after, was, minutes", [
    (-60, None, 240),       # before the start
    (0, None, 240),         # at the start
    (30, 60, 240),          # inside the task on purpose
    (300, None, 240),       # after its new end
])
async def test_any_other_reminder_survives_a_new_length(world, rings_after, was, minutes):
    reminder, armed = await _stretched(rings_after, was, minutes)
    assert reminder and armed["reminder_wall"]
