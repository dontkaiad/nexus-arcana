"""ADR-0079 — every entry that cancels a task leaves it in the same state. Real database; names are made up."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import nexus.handlers.tasks as tm  # first: it imports its parts
from core import deeds, deleter
from core.db import get_engine
from core.deeds import cancelling
from core.repos.tasks_tables import task_status, tasks
from miniapp.backend.app import app
from nexus.agent import act
from nexus.handlers import tasks_buttons
from test_done_entries_agree import MARK, OTHER, TG, TITLE, _call, _msg, make, state, world  # noqa: F401 — the harness


async def _words(tid):
    await tm.handle_task_cancel(_msg(), TITLE, user_id=MARK)


async def _reminder_answer(tid):
    message = _msg()
    message.text = "отмени"
    tm._pending_set(TG, {"task_id": tid, "action": "reschedule", "title": TITLE})
    with patch.object(tm, "react", AsyncMock()), \
         patch.object(tm, "_get_effective_tz", AsyncMock(return_value=(3, "UTC+3"))):
        await tm.handle_reschedule_reminder(message)


async def _card(tid):
    await tasks_buttons.task_undo(_call(f"task_undo_{tid}"))


async def _app(tid):
    assert TestClient(app).post(f"/api/tasks/{tid}/cancel").status_code == 200


async def _menu(tid):
    await tm._NexusReminderAdapter().archive(tid, tg_id=TG)


async def _delete(tid):
    assert await deleter.archive_records("tasks", [tid], MARK) == 1


async def _agent(tid):
    await act._take_back(MARK, "task", tid, datetime.now(timezone.utc))


ENTRIES = {"words": _words, "answer": _reminder_answer, "card": _card, "app": _app, "menu": _menu,
           "delete": _delete, "agent": _agent}


def _status(tid):
    with get_engine().connect() as c:
        return c.execute(select(task_status.c.code).select_from(tasks.join(task_status, task_status.c.id == tasks.c.status_id))
                         .where(tasks.c.id == int(tid))).scalar()


def _later(hours=30):
    return datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=hours)


@pytest.mark.parametrize("entry", ENTRIES)
async def test_every_entry_archives_and_removes_the_jobs(world, entry):
    tid = make(deadline=_later(), reminder=_later(29))
    await ENTRIES[entry](tid)
    now = state(tid, world)
    assert _status(tid) == "Archived" and now["journal"] == 0 and now["armed"] == []
    assert tid in world.jobs.removed


async def test_twice_is_once(world):
    tid = make(deadline=_later())
    first = await deeds.cancel(tid, user_id=MARK, tg_id=TG, source="bot")
    second = await deeds.cancel(tid, user_id=MARK, tg_id=TG, source="bot")
    assert first.outcome == cancelling.CANCELLED and second.outcome == deeds.ALREADY
    assert world.jobs.removed == [tid]


@pytest.mark.parametrize("who", [OTHER, ""])
async def test_a_foreign_or_ownerless_cancel_is_not_found(world, who):
    tid = make(deadline=_later())
    res = await deeds.cancel(tid, user_id=who, tg_id=TG, source="bot")
    assert res.outcome == deeds.NOT_FOUND and _status(tid) == "Not started"


async def test_the_way_back_restores_the_row(world):
    tid = make(status="In progress", deadline=_later())
    res = await deeds.cancel(tid, user_id=MARK, tg_id=TG, source="reminder")
    assert not await deeds.restore(tid, user_id=OTHER, undo=res.undo)
    assert await deeds.restore(tid, user_id=MARK, undo=res.undo)
    assert _status(tid) == "In progress"


# ── the linked meeting ───────────────────────────────────────────────────────

@pytest.fixture
def meeting(world):
    booking = SimpleNamespace(id=1, user_id=MARK, status="confirmed", start_at=_later(), hours=1.0,
                              requester_name="Ника", requester_tg_id=555)
    cancel = AsyncMock(return_value="\n🗓 Бронь тоже отменена")
    with patch("core.booking.owner_cancel.booking_ahead", AsyncMock(return_value=booking)), \
         patch("core.booking.owner_cancel.cancel_linked", cancel):
        yield cancel


@pytest.mark.parametrize("entry", ["words", "answer", "card"])
async def test_the_bot_asks_before_the_meeting(world, meeting, entry):
    tid = make(deadline=_later())
    await ENTRIES[entry](tid)
    assert _status(tid) == "Not started"
    meeting.assert_not_awaited()


async def test_the_app_asks_and_cancels_both_only_on_yes(world, meeting):
    tid = make(deadline=_later())
    client = TestClient(app)
    asked = client.post(f"/api/tasks/{tid}/cancel")
    assert asked.status_code == 409 and asked.json()["detail"]["code"] == "meeting"
    assert _status(tid) == "Not started"
    meeting.assert_not_awaited()
    done = client.post(f"/api/tasks/{tid}/cancel", json={"meeting": True})
    assert done.json()["meeting_cancelled"] and "undo" not in done.json()
    assert _status(tid) == "Archived"
    meeting.assert_awaited_once()


@pytest.mark.parametrize("entry", ["delete", "agent"])
async def test_without_buttons_the_meeting_stays(world, meeting, entry):
    tid = make(deadline=_later())
    if entry == "agent":
        with pytest.raises(act.Stays, match="встреча осталась"):
            await ENTRIES[entry](tid)
    else:
        left: list = []
        assert await deleter.archive_records("tasks", [tid], MARK, left) == 1
        assert left == [TITLE]
    assert _status(tid) == "Archived"
    meeting.assert_not_awaited()


async def test_a_meeting_that_could_not_be_cancelled_keeps_the_task(world, meeting):
    tid = make(deadline=_later())
    meeting.return_value = None
    res = await deeds.cancel(tid, user_id=MARK, tg_id=TG, source="bot", meeting=cancelling.CANCEL)
    assert res.outcome == cancelling.MEETING_FAILED and _status(tid) == "Not started"
    assert world.jobs.removed == []


async def test_a_failed_lookup_does_not_cancel_where_a_question_is_due(world):
    tid = make(deadline=_later())
    with patch("core.booking.owner_cancel.booking_ahead", AsyncMock(side_effect=RuntimeError)):
        res = await deeds.cancel(tid, user_id=MARK, tg_id=TG, source="bot", meeting=cancelling.ASK)
    assert res.outcome == deeds.FAILED and _status(tid) == "Not started"


@pytest.mark.parametrize("tg,sent,warning", [(None, None, "написать некуда"), (555, None, ""), (555, False, "не смог уведомить"),
                                             (555, True, "")])
async def test_the_answer_says_when_the_friend_was_not_told(tg, sent, warning):
    from core.booking import owner_cancel
    b = SimpleNamespace(id=1, user_id=MARK, status="confirmed", start_at=_later(), hours=1.0, requester_name="Ника",
                        requester_tg_id=tg)
    with patch("core.booking.repo.get_booking_by_link", AsyncMock(return_value=b)), \
         patch("core.booking.repo.set_booking_status", AsyncMock()):
        note = await owner_cancel.cancel_linked(user_id=MARK, nexus_task_id="1", notify=AsyncMock(return_value=sent))
    assert ("⚠️" in note) is bool(warning) and warning in note
