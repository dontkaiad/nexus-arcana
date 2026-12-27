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
