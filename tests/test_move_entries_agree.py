"""ADR-0079 — every entry that moves a task leaves the same dates and the same jobs behind.

Entries: the words «перенеси дедлайн», the reply to the card, the Mini App postpone and edit, MCP's action call.
Real database; the scheduler and the friend's message are recorders. Names are made up.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import select, update

import nexus.handlers.tasks as tm  # first: it imports its parts
from core import deeds
from core.db import get_engine
from core.deeds import moving, ports
from core.repos.tasks_tables import tasks
from miniapp.backend.app import app
from nexus.handlers import reply_update, tasks_edit
from test_done_entries_agree import MARK, OTHER, TG, TITLE, _msg, make, state, world  # noqa: F401 — the harness

NOW = "2026-12-17 09:00:00"                     # 12:00 in UTC+3


def _utc(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


def _dates(tid):
    with get_engine().connect() as c:
        r = c.execute(select(tasks.c.deadline, tasks.c.reminder, tasks.c.deadline_all_day)
                      .where(tasks.c.id == int(tid))).first()
    return r.deadline, r.reminder


async def _words(tid):
    page = await tasks_edit._repo.retrieve_for_job(tid)
    with patch.object(tasks_edit, "_resolve_new_deadline", AsyncMock(return_value="2026-12-25T15:00")):
        await tasks_edit._edit_deadline(_msg(), page, tid, TITLE, "25 декабря", "")


async def _reply(tid):
    message = _msg()
    message.text, message.caption = "дедлайн 25 декабря", None
    with patch.object(reply_update, "get_message_page",
                      AsyncMock(return_value={"page_id": tid, "page_type": "task", "bot": "nexus"})), \
         patch.object(reply_update, "parse_reply", AsyncMock(return_value={"deadline": "2026-12-25 15:00"})), \
         patch("core.reply_update.merge_task_when_updates", AsyncMock(side_effect=lambda _p, u, *_a, **_k: u)):
        await reply_update.handle_reply_update(message, user_id=MARK)


async def _postpone(tid):
    assert TestClient(app).post(f"/api/tasks/{tid}/postpone", json={"date": "2026-12-25"}).status_code == 200


async def _edit(tid):
    assert TestClient(app).post(f"/api/tasks/{tid}/edit", json={"date": "2026-12-25"}).status_code == 200


ENTRIES = {"words": _words, "reply": _reply, "postpone": _postpone, "edit": _edit}


@pytest.mark.parametrize("entry", ENTRIES)
async def test_a_moved_deadline_takes_the_reminder_and_the_jobs_along(world, entry):
    tid = make(deadline=_utc(20, 12), reminder=_utc(20, 9))          # 15:00 and 12:00 local
    with freeze_time(NOW):
        await ENTRIES[entry](tid)
    assert _dates(tid) == (_utc(25, 12), _utc(25, 9))
    assert world.jobs.armed[-1] == ("2026-12-25T12:00", "2026-12-25T15:00")


async def test_a_reminder_that_would_be_in_the_past_is_not_set_and_said(world):
    tid = make(deadline=_utc(30, 12), reminder=_utc(20, 9))
    with freeze_time(NOW):
        res = await deeds.move(tid, user_id=MARK, tg_id=TG, tz_offset=3, deadline="2026-12-18")
    assert res.reminder_dropped and _dates(tid) == (_utc(18, 12), None)
    assert world.jobs.armed[-1] == ("", "2026-12-18T15:00")


async def test_a_past_reminder_is_refused_and_nothing_is_written(world):
    tid = make(deadline=_utc(20, 12), reminder=_utc(20, 9))
    with freeze_time(NOW):
        res = await deeds.move(tid, user_id=MARK, tg_id=TG, tz_offset=3, reminder="2026-12-17T11:00",
                               deadline="2026-12-25")
    assert res.outcome == moving.PAST_REMINDER and _dates(tid) == (_utc(20, 12), _utc(20, 9))
    assert world.jobs.armed == []


@pytest.mark.parametrize("who", [OTHER, ""])
async def test_a_foreign_or_ownerless_move_is_not_found(world, who):
    tid = make(deadline=_utc(20, 12))
    res = await deeds.move(tid, user_id=who, tg_id=TG, tz_offset=3, deadline="2026-12-25")
    assert res.outcome == deeds.NOT_FOUND and _dates(tid)[0] == _utc(20, 12)


async def test_a_cancelled_task_is_not_moved(world):
    tid = make(status="Archived", deadline=_utc(20, 12))
    res = await deeds.move(tid, user_id=MARK, tg_id=TG, tz_offset=3, deadline="2026-12-25")
    assert res.outcome == deeds.CLOSED and _dates(tid)[0] == _utc(20, 12)


# ── the linked meeting ───────────────────────────────────────────────────────

@pytest.fixture
def meeting(world):
    booking = SimpleNamespace(id=1, user_id=MARK, status="confirmed", start_at=_utc(20, 12), end_at=_utc(20, 13),
                              hours=1.0, note="", requester_name="Ника")
    told, moved, free = AsyncMock(return_value=""), AsyncMock(), AsyncMock(return_value=True)
    with patch.object(moving, "_meeting", AsyncMock(return_value=booking)), \
         patch.object(moving, "_slot_is_free", free), \
         patch("core.booking.repo.reschedule_booking", moved), \
         patch.object(ports, "meeting_moved", told):
        yield SimpleNamespace(told=told, moved=moved, free=free)


async def test_the_app_asks_about_the_meeting_before_anything_changes(world, meeting):
    tid = make(deadline=_utc(20, 12), reminder=_utc(20, 9))
    client = TestClient(app)
    with freeze_time(NOW):
        asked = client.post(f"/api/tasks/{tid}/postpone", json={"date": "2026-12-25"})
        assert asked.status_code == 409 and asked.json()["detail"]["code"] == "meeting"
        assert _dates(tid) == (_utc(20, 12), _utc(20, 9))
        meeting.told.assert_not_awaited()
        done = client.post(f"/api/tasks/{tid}/postpone", json={"date": "2026-12-25", "meeting": True})
    assert done.json()["meeting_moved"] and "undo" not in done.json()        # the friend is told: no quiet way back
    assert _dates(tid) == (_utc(25, 12), _utc(25, 9))
    meeting.moved.assert_awaited_once()
    meeting.told.assert_awaited_once()


async def test_a_taken_slot_refuses_the_whole_move(world, meeting):
    tid = make(deadline=_utc(20, 12))
    meeting.free.return_value = False
    with freeze_time(NOW):
        refused = TestClient(app).post(f"/api/tasks/{tid}/edit",
                                       json={"date": "2026-12-25", "title": "другое", "meeting": True})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "slot_taken"
    assert _dates(tid)[0] == _utc(20, 12) and state(tid, world)["armed"] == []
    with get_engine().connect() as c:
        assert c.execute(select(tasks.c.title).where(tasks.c.id == int(tid))).scalar() == TITLE
    meeting.told.assert_not_awaited()


async def test_the_bot_moves_the_meeting_by_words(world, meeting):
    tid = make(deadline=_utc(20, 12))
    with freeze_time(NOW):
        await _words(tid)
    meeting.moved.assert_awaited_once()
    meeting.told.assert_awaited_once()


async def test_a_retried_move_by_days_counts_once(world):
    tid = make(deadline=_utc(20, 12))
    client, key = TestClient(app), f"move-{uuid4()}"
    with freeze_time(NOW):
        for _ in range(2):
            assert client.post(f"/api/tasks/{tid}/postpone", json={"days": 2},
                               headers={"Idempotency-Key": key}).status_code == 200
    assert _dates(tid)[0] == _utc(22, 12)


async def test_a_moved_booking_takes_the_task_reminder_along(world):
    tid = make(deadline=_utc(20, 12), reminder=_utc(20, 11))
    from core.booking import linkage
    b = SimpleNamespace(id=1, user_id=MARK, nexus_task_id=int(tid), arcana_work_id=None, start_at=_utc(25, 12),
                        hours=1.0)
    with freeze_time(NOW):
        await linkage.update_linked_time(b)
    assert _dates(tid) == (_utc(25, 12), _utc(25, 11))


async def test_a_move_with_the_time_zone_elsewhere_keeps_the_wall_time(world):
    tid = make(deadline=_utc(20, 6))                                 # 15:00 in UTC+9
    with freeze_time("2026-12-17 16:30:00"):                         # 01:30 of the 18th there
        await deeds.move(tid, user_id=MARK, tg_id=TG, tz_offset=9, deadline="2026-12-25")
    assert _dates(tid)[0] == _utc(25, 6)


async def test_a_moved_booking_drops_the_stale_jobs(world):
    tid = make(deadline=_utc(20, 12), reminder=_utc(20, 11))
    with freeze_time(NOW):
        await deeds.move(tid, user_id=MARK, tg_id=0, tz_offset=0, deadline="2026-12-25T12:00",
                         meeting=moving.MEETING_KEEP)
    assert world.jobs.removed == [tid] and world.jobs.armed == []


async def test_saving_an_all_day_task_after_a_zone_change_keeps_the_reminder(world):
    tid = make(deadline=_utc(19, 19), reminder=_utc(20, 7), deadline_all_day=True)     # the 20th in UTC+5
    with freeze_time(NOW):
        res = await deeds.move(tid, user_id=MARK, tg_id=TG, tz_offset=5, deadline="2026-12-20")
    assert res.outcome == moving.UNCHANGED and _dates(tid) == (_utc(19, 19), _utc(20, 7))


async def test_a_refused_postpone_may_be_sent_again_with_its_key(world, meeting):
    tid = make(deadline=_utc(20, 12))
    client, head = TestClient(app), {"Idempotency-Key": f"ask-{uuid4()}"}
    with freeze_time(NOW):
        assert client.post(f"/api/tasks/{tid}/postpone", json={"days": 2}, headers=head).status_code == 409
        for _ in range(2):
            assert client.post(f"/api/tasks/{tid}/postpone", json={"days": 2, "meeting": True},
                               headers=head).status_code == 200
    assert _dates(tid)[0] == _utc(22, 12)
    meeting.told.assert_awaited_once()


@pytest.mark.parametrize("sent,tg,warning", [(True, 7, ""), (False, 7, "не смог уведомить"),
                                             (None, None, "написать некуда"), (None, 7, "")])
async def test_the_answer_says_whether_the_friend_was_told(sent, tg, warning):
    booking = SimpleNamespace(requester_name="Ника", requester_tg_id=tg, note="", hours=1.0, start_at=_utc(20, 12), end_at=_utc(20, 13))
    with patch.object(tm, "_notify_friend_via_zarya", AsyncMock(return_value=sent)):
        said = await tm._meeting_moved(booking, _utc(20, 12), _utc(25, 12))
    assert warning in said and bool(said) is bool(warning)


# ── a postponed reminder of a task with a meeting: only the reminder moves ────

async def _postpone_to(tid, when):
    return await tm._postpone_reminder(TG, tid, TITLE, when, TG, 3)


def _untouched(meeting):
    meeting.moved.assert_not_awaited()
    meeting.told.assert_not_awaited()


async def test_postponing_twice_leaves_the_deadline_and_the_meeting(world, meeting):
    tid = make(deadline=_utc(20, 12))                                 # 15:00 local; a booking's task has no reminder
    with freeze_time(NOW):
        first, said = await _postpone_to(tid, "2026-12-20T13:00")
        assert first.ok and _dates(tid) == (_utc(20, 12), _utc(20, 10))
        second, again = await _postpone_to(tid, "2026-12-20T14:00")
    assert second.ok and _dates(tid) == (_utc(20, 12), _utc(20, 11))
    assert world.jobs.armed[-1] == ("2026-12-20T14:00", "2026-12-20T15:00")
    for line in (said, again):
        assert "Встреча осталась" in line and "в 15:00" in line and "позже её начала" not in line
    _untouched(meeting)


async def test_a_reminder_on_another_day_is_said_to_be_after_the_meeting(world, meeting):
    tid = make(deadline=_utc(20, 12), reminder=_utc(20, 9))
    with freeze_time(NOW):
        res, said = await _postpone_to(tid, "2026-12-21T12:00")
    assert res.reminder_after_meeting and "позже её начала" in said
    assert _dates(tid) == (_utc(20, 12), _utc(21, 9))
    _untouched(meeting)


async def test_words_in_reply_to_the_reminder_postpone_the_same_way(world, meeting):
    tid = make(deadline=_utc(20, 12), reminder=_utc(20, 9))
    message = _msg()
    message.text = "завтра в 10"
    with freeze_time(NOW), patch.object(tm, "react", AsyncMock()), \
         patch.object(tm, "_get_effective_tz", AsyncMock(return_value=(3, "UTC+3"))):
        await tm.handle_reminder_reply_reschedule(message, tid, TITLE)
    assert _dates(tid) == (_utc(20, 12), _utc(18, 7))
    assert "Встреча осталась" in message.answer.await_args.args[0]
    _untouched(meeting)


async def test_a_failed_meeting_lookup_counts_as_a_meeting(world, meeting):
    tid = make(deadline=_utc(20, 12), reminder=_utc(20, 9))
    with freeze_time(NOW), patch.object(moving, "_meeting", AsyncMock(side_effect=RuntimeError)):
        res, said = await _postpone_to(tid, "2026-12-21T12:00")
    assert res.meeting_unchecked and "Не смог проверить" in said
    assert _dates(tid) == (_utc(20, 12), _utc(21, 9))
    _untouched(meeting)


@pytest.mark.parametrize("when,deadline", [("2026-12-20T13:00", _utc(20, 13)), ("2026-12-21T12:00", _utc(21, 14))])
async def test_without_a_meeting_the_deadline_goes_along(world, when, deadline):
    tid = make(deadline=_utc(20, 12), reminder=_utc(20, 9))
    with freeze_time(NOW), patch.object(ports, "meeting_moved", AsyncMock()) as told:
        res, _ = await _postpone_to(tid, when)
    assert res.ok and _dates(tid)[0] == _utc(20, 12) + (_dates(tid)[1] - _utc(20, 9))
    told.assert_not_awaited()
