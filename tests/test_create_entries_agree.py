"""ADR-0079 — every entry that creates a task writes the same record and arms the same ping. Real database."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import select

import nexus.handlers.tasks as tm  # first: it imports its parts
from core import deeds
from core.db import get_engine
from core.repos.tasks_tables import task_status, tasks
from miniapp.backend.app import app
from miniapp.backend.mcp_write_auth import mcp_write_gate
from miniapp.backend.routes import mcp_tasks as mcp_route
from miniapp.backend.routes import writes
from nexus.agent import act
from test_done_entries_agree import MARK, TG, _msg, world  # noqa: F401 — the harness

TZ = 3
NAME = "полить тестовый фикус"
NOW = "2026-11-18 09:00:00+00:00"
TODAY = date(2026, 11, 18)
DAY = TODAY + timedelta(days=3)


def _rows():
    with get_engine().connect() as c:
        return c.execute(select(tasks.c.id, tasks.c.deadline, tasks.c.deadline_all_day, tasks.c.reminder,
                                task_status.c.code.label("status"))
                         .select_from(tasks.join(task_status, task_status.c.id == tasks.c.status_id))
                         .where(tasks.c.user_id == MARK, tasks.c.title == NAME)).all()


async def _bot(hhmm):
    data = {"title": NAME, "user_id": MARK, "_tz_offset": TZ,
            "deadline": f"{DAY.isoformat()}T{hhmm}" if hhmm else DAY.isoformat()}
    with patch.object(tm, "last_record_set"), patch.object(tm, "_last_task_set"), \
         patch("core.message_pages.save_message_page", AsyncMock()):
        await tm._do_save_task(_msg(), data, chat_id=TG, uid=TG)


async def _app(hhmm):
    with patch.object(writes, "get_user_id", AsyncMock(return_value=MARK)), \
         patch.object(writes, "today_user_tz", AsyncMock(return_value=(TODAY, TZ))):
        app.dependency_overrides[writes.current_user_id] = lambda: TG
        try:
            answer = TestClient(app).post("/api/tasks", json={
                "title": NAME, "date": f"{DAY.isoformat()}T{hhmm}:00" if hhmm else DAY.isoformat()})
        finally:
            app.dependency_overrides.pop(writes.current_user_id, None)
    assert answer.status_code == 200, answer.text


async def _agent(hhmm):
    ctx = SimpleNamespace(user_id=MARK, tg_id=TG, tz_offset=TZ, text=NAME, said_at=None, heard="", sole_task=False)
    args = {"title": NAME, "when_words": "21 ноября" + (f" в {hhmm}" if hhmm else "")}
    with patch.object(act, "_said", lambda ctx, words: words or ""), patch.object(act, "_wrote", AsyncMock()), \
         patch.object(act, "_small_call", lambda ctx: nullcontext()), \
         patch.object(act, "_haiku_task_category", AsyncMock(return_value="💳 Прочее")):
        await act.add_task(ctx, args)


async def _mcp(hhmm):
    body = {"title": NAME, "deadline_date": DAY.isoformat(), "category": "Прочее"}
    if hhmm:
        body["deadline_time"] = hhmm
    with patch.object(mcp_route, "get_user_id", AsyncMock(return_value=MARK)), \
         patch.object(mcp_route, "today_user_tz", AsyncMock(return_value=(TODAY, TZ))), \
         patch.object(mcp_route, "notify_log_group", AsyncMock()), \
         patch.object(mcp_route.config, "mcp_write_owner_tg_id", TG, create=True):
        app.dependency_overrides[mcp_write_gate] = lambda: None
        try:
            answer = TestClient(app).post("/api/mcp/tasks", json=body)
        finally:
            app.dependency_overrides.pop(mcp_write_gate, None)
    assert answer.status_code == 201, answer.text


ENTRIES = {"bot": _bot, "app": _app, "agent": _agent, "mcp": _mcp}


@freeze_time(NOW)
@pytest.mark.parametrize("hhmm", ["15:00", None])
@pytest.mark.parametrize("entry", ENTRIES)
async def test_every_entry_writes_the_same_dated_task(world, entry, hhmm):
    await ENTRIES[entry](hhmm)
    (row,) = _rows()
    assert row.status == "Not started" and row.reminder is None and bool(row.deadline_all_day) is (hhmm is None)
    local = row.deadline if row.deadline.tzinfo else row.deadline.replace(tzinfo=timezone.utc)
    if hhmm:
        assert local.astimezone(timezone(timedelta(hours=TZ))).strftime("%d %H:%M") == f"{DAY:%d} {hhmm}"
    else:
        assert local.strftime("%d") == f"{DAY:%d}"
    assert len(world.jobs.armed) == 1


async def test_a_task_with_no_owner_is_not_created(world):
    res = await deeds.create(user_id="", title=NAME, tg_id=TG)
    assert res.outcome == deeds.creating.NO_OWNER and not _rows() and not world.jobs.armed


async def test_a_failed_scheduler_keeps_the_task(world):
    with patch.object(deeds.ports.jobs, "arm", AsyncMock(side_effect=RuntimeError("down"))):
        res = await deeds.create(user_id=MARK, title=NAME, deadline=DAY.isoformat(), tg_id=TG, tz_offset=TZ)
    assert res.ok and len(_rows()) == 1


async def test_a_quiet_task_is_not_pinged(world):
    await deeds.create(user_id=MARK, title=NAME, deadline=DAY.isoformat(), tg_id=TG, tz_offset=TZ, ping=False)
    assert not world.jobs.armed
