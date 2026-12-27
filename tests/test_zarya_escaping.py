"""A name, a purpose and a contact come from whoever books; Zarya writes them in HTML (#584).

A bare «<» makes Telegram refuse the whole message, so every text below is checked for the escaped form, and approving
a request must not depend on the owner's own message being edited.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from zarya import handlers, scheduler

UTC = timezone.utc
OWNER, FRIEND = 111, 555001


@pytest.fixture(autouse=True)
def _calendar_owner():
    with patch.object(handlers, "_owner_user_id", AsyncMock(return_value="uid-1")):
        yield


def _booking(**over):
    data = dict(id=7, status="confirmed", context="friends", start_at=datetime.now(UTC) + timedelta(days=3), hours=1,
                requester_tg_id=FRIEND, requester_name="<3 Тучка", note="чай <тихо>", requester_contact="<tuchka>")
    data.update(over)
    return SimpleNamespace(**data)


def _clean(text: str) -> bool:
    return "<3" not in text and "<тихо>" not in text and "<tuchka>" not in text


def _call(data: str):
    message = SimpleNamespace(edit_text=AsyncMock(side_effect=RuntimeError("message is too old")))
    return SimpleNamespace(data=data, message=message, bot=SimpleNamespace(send_message=AsyncMock()), answer=AsyncMock())


@pytest.mark.asyncio
@pytest.mark.parametrize("handler, name, marks", [
    (handlers.cmd_requests, "/requests", ("&lt;3 Тучка", "чай &lt;тихо&gt;", "&lt;tuchka&gt;")),
    (handlers.cmd_bookings, "/bookings", ("&lt;3 Тучка", "чай &lt;тихо&gt;")),
])
async def test_the_owners_lists_are_escaped(handler, name, marks):
    msg = SimpleNamespace(answer=AsyncMock(), text=name)
    with patch.object(handlers, "_owner_user_id", AsyncMock(return_value="uid-1")), \
         patch.object(handlers, "list_bookings", AsyncMock(return_value=[_booking()])), \
         patch.object(handlers, "_heard"), patch.object(handlers, "_did"):
        await handler(msg, role="admin")
    said = msg.answer.await_args.args[0]
    assert _clean(said) and all(mark in said for mark in marks)


@pytest.mark.asyncio
async def test_approving_makes_the_work_and_answers_even_when_the_message_cannot_be_edited():
    call = _call("z:ok:7")
    with patch.object(handlers, "set_booking_status", AsyncMock(return_value=_booking())), \
         patch.object(handlers, "_confirm_flow", AsyncMock()) as confirmed, patch.object(handlers, "_did_on_button"):
        await handlers.on_approve(call, role="admin")
    confirmed.assert_awaited_once()
    assert call.bot.send_message.await_args.args[0] == FRIEND
    assert _clean(call.message.edit_text.await_args.args[0])
    call.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_rejecting_answers_even_when_the_message_cannot_be_edited():
    call = _call("z:no:7")
    with patch.object(handlers, "set_booking_status", AsyncMock(return_value=_booking(status="declined"))), \
         patch.object(handlers, "_did_on_button"):
        await handlers.on_reject(call, role="admin")
    assert call.bot.send_message.await_args.args[0] == FRIEND
    assert _clean(call.message.edit_text.await_args.args[0])


@pytest.mark.asyncio
async def test_a_cancellation_names_the_requester_escaped():
    call = _call("z:cx:7")
    with patch.object(handlers, "get_booking", AsyncMock(return_value=_booking())), \
         patch.object(handlers, "set_booking_status", AsyncMock(return_value=_booking())), \
         patch.object(handlers, "unlink_booking", AsyncMock()), patch.object(handlers.scheduler, "cancel"), \
         patch.object(handlers, "_notify_owner", AsyncMock()) as told, patch.object(handlers, "_did_on_button"):
        await handlers.on_cancel(call, role="friend", tg_id=FRIEND)
    assert "&lt;3 Тучка" in told.await_args.args[0] and _clean(told.await_args.args[0])


@pytest.mark.asyncio
@pytest.mark.parametrize("context", ["friends", "arcana"])
async def test_a_new_booking_from_the_chat_is_escaped_everywhere(context):
    reply, told, dm = AsyncMock(), AsyncMock(), AsyncMock()
    start = datetime.now(UTC) + timedelta(days=3)
    with patch.object(handlers, "_owner_user_id", AsyncMock(return_value="uid-1")), \
         patch.object(handlers, "busy_intervals", AsyncMock(return_value=[])), \
         patch.object(handlers, "create_booking", AsyncMock(return_value=_booking())), \
         patch("core.auth_grants.get_display_name", AsyncMock(return_value="<3 Тучка")), \
         patch.object(handlers, "_confirm_flow", AsyncMock()), patch.object(handlers, "_notify_owner", told), \
         patch.object(handlers, "_dm", dm), patch.object(handlers.history, "add"):
        await handlers._do_book(context, str(handlers.epoch(start)), 1.0, "friend", from_user=SimpleNamespace(id=FRIEND, full_name="x"),
                                chat_type="group", reply=reply, bot=None, purpose="чай <тихо>")
    texts = [reply.await_args.args[0], told.await_args.args[0], *[c.args[2] for c in dm.await_args_list]]
    assert all(_clean(t) for t in texts)
    assert "&lt;3 Тучка" in told.await_args.args[0]


@pytest.mark.asyncio
async def test_the_owners_reminder_is_escaped():
    b = _booking(start_at=datetime.now(UTC) + timedelta(hours=2))
    send = AsyncMock()
    with patch("core.booking.repo.get_booking_for_job", AsyncMock(return_value=b)), \
         patch.object(scheduler, "get_booking_for_job", AsyncMock(return_value=b), create=True), \
         patch.object(scheduler, "_send", send), patch("core.config.config.allowed_ids", [OWNER]):
        await scheduler._fire(b.id, "через 2 часа", 2, (b.start_at - timedelta(hours=2)).isoformat())
    said = [c.args[1] for c in send.await_args_list if c.args[0] == OWNER]
    assert said and _clean(said[0]) and "&lt;3 Тучка" in said[0]


@pytest.mark.asyncio
async def test_a_web_booking_tells_the_owner_escaped():
    from fastapi.testclient import TestClient

    from miniapp.backend.app import app
    from miniapp.backend.routes import booking as bk

    made = _booking(status="pending", context="arcana", token="tok", end_at=datetime.now(UTC) + timedelta(days=3, hours=1))
    told = AsyncMock(return_value=True)
    with patch.object(bk, "_owner_user_id", AsyncMock(return_value="uid-1")), patch.object(bk, "busy_intervals", AsyncMock(return_value=[])), \
         patch.object(bk, "free_slots", AsyncMock(return_value=[])), patch.object(bk, "covers", return_value=True), \
         patch.object(bk, "create_booking", AsyncMock(return_value=made)), patch("core.config.config.allowed_ids", [OWNER]), \
         patch("core.bot_notify.notify_user", told), patch("core.bot_notify.notify_booking_log_background"):
        r = TestClient(app).post("/api/booking/book", json={"context": "arcana", "start": made.start_at.isoformat(),
                                                            "requester_name": "<3 Тучка", "note": "чай <тихо>",
                                                            "requester_contact": "<tuchka>"})
    assert r.status_code == 200, r.text
    assert _clean(told.await_args.args[1]) and "&lt;3 Тучка" in told.await_args.args[1]
