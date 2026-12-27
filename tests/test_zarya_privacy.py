"""tests/test_zarya_privacy.py — a group chat is read by strangers (zarya/privacy.py).

The real dispatcher, the real Bot and its session middleware; only the Telegram transport, the database and the model
are fake, so what is checked is exactly what would reach Telegram. Every router handler has a scenario: a handler
without one, or without an `audience` flag, fails. Names and data are fictional."""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import EditMessageText, SendMessage
from aiogram.types import (
    CallbackQuery, Chat, ChatMemberLeft, ChatMemberMember, ChatMemberUpdated, InlineKeyboardButton,
    InlineKeyboardMarkup, Message, MessageEntity, Update, User,
)

from core.booking.agenda import AgendaItem
from core.booking.busy import BusyInterval
from zarya import handlers as H
from zarya import privacy
from zarya.bot import build_dispatcher

KAI, FRIEND, BOT_ID = 1001, 555, 123456
MENTION = "@heylark_booking_bot"
MARK = "метка"                       # sits in every piece of private data below
_CHATS = itertools.count(-50000, -1)
_IDS = itertools.count(1)


class Wire(BaseSession):
    """Records every Bot API call; a DM can be made to fail."""

    def __init__(self):
        super().__init__()
        self.calls = []
        self.closed_dms = set()

    async def make_request(self, bot, method, timeout=None):
        if getattr(method, "chat_id", None) in self.closed_dms:
            raise RuntimeError("chat not found")
        self.calls.append(method)
        if isinstance(method, (SendMessage, EditMessageText)):
            return Message(message_id=next(_IDS), date=datetime.now(timezone.utc), text=method.text,
                           chat=Chat(id=method.chat_id, type="private"))
        return True

    async def close(self):
        pass

    async def stream_content(self, *a, **k):
        yield b""

    def said(self, chat_id) -> str:
        """Texts and button labels delivered to a chat, lowercased."""
        out = []
        for m in self.calls:
            if getattr(m, "chat_id", None) != chat_id:
                continue
            out.append(getattr(m, "text", None) or "")
            for row in getattr(getattr(m, "reply_markup", None), "inline_keyboard", None) or []:
                out += [b.text for b in row]
        return "\n".join(out).lower()


def _booking(status="confirmed", **over):
    start = datetime.now(timezone.utc) + timedelta(days=3)
    data = dict(id=7, status=status, start_at=start, hours=2, requester_tg_id=FRIEND,
                requester_name="МеткаИмя", note="меткацель", requester_contact="меткаконтакт")
    data.update(over)
    return SimpleNamespace(**data)


@dataclass
class Case:
    handler: str
    text: str = ""                       # a message …
    data: str = ""                       # … or a button
    role: str = "admin"
    secret: tuple = ()                   # must never be in the group; a PERSONAL case delivers it to the DM
    moved: bool = False                  # the answer goes to Kai's private chat
    reply_to_booking: bool = False
    pending: dict = field(default_factory=dict)
    model: str = ""                      # what the model answers
    free: bool = True                    # are there free windows
    booking: str = "confirmed"
    member: bool = False
    label: str = ""

    def __str__(self):
        return f"{self.handler}-{self.label or self.role}"


def _says(intent, reply=""):
    return json.dumps({"intent": intent, "reply": reply, "day": ""}, ensure_ascii=False)


CASES = [
    # 1. plans and tasks, by the rules and by the model
    Case("nl_agenda", text="что у меня сегодня", moved=True, secret=("меткадело",)),
    Case("on_unrecognized", text="ну что там у меня", model=_says("agenda"), moved=True, secret=("меткадело",),
         label="agenda"),
    Case("on_unrecognized", text="расскажи что-нибудь", model=_says("chat", "болтовня"), label="chat"),
    Case("on_unrecognized", text="ну как там", model=_says("slots"), role="friend", free=False, secret=("занято ",),
         label="slots"),
    # 2. requests and bookings
    Case("cmd_requests", text="/requests", moved=True, booking="pending", secret=("меткаимя", "меткацель", "меткаконтакт", "подтвердить")),
    Case("cmd_bookings", text="/bookings", moved=True, secret=("меткаимя", "меткацель", "отменить бронь")),
    Case("on_approve", data="z:ok:7", moved=True, secret=("меткаимя",)),
    Case("on_reject", data="z:no:7", moved=True, secret=("меткаимя",)),
    Case("cmd_requests", text="/requests", role="friend"),
    Case("cmd_bookings", text="/bookings", role="guest"),
    # 3. the trip
    Case("on_trip", text="уезжаю с 23 по 27 ноября", moved=True, secret=("23.11", "27.11", "ситтер", "отменить")),
    Case("on_trip_cancel", data="z:trip_cx:3:4", moved=True, secret=("ситтер",)),
    # 4. Kai's quick booking
    Case("on_quick_booking", text="завтра в 19 меткаужин", secret=("меткаужин", "меткаклэш", "пересекается")),
    Case("on_quick_booking", text="завтра в 19 меткаужин", role="friend", secret=("меткаужин",)),
    # friends book in a group as before, the purpose is not repeated
    Case("on_purpose_text", text="меткаповод", role="friend",
         pending={"ctx": "friends", "hours": 2.0, "role": "friend"}, secret=("меткаповод",)),
    Case("on_purpose_text", text="меткаповод", role="guest",
         pending={"ctx": "arcana", "hours": 1.0, "role": "guest"}, secret=("меткаповод",)),
    # 6. edits by replies and buttons
    Case("on_booking_reply", text="меткаповод", role="friend", reply_to_booking=True, secret=("меткаповод",)),
    Case("on_booking_reply", text="меткаповод", reply_to_booking=True, secret=("меткаповод",)),
    Case("on_cancel", data="z:cx:7"),
    Case("on_cancel", data="z:cx:7", role="friend"),
    # free windows and the rest
    Case("cmd_slots", text="/slots"),
    Case("cmd_slots", text="/slots", free=False, secret=("занято ",), label="busy"),
    Case("nl_slots", text="когда свободна", role="friend", free=False, secret=("занято ",)),
    Case("on_slot", data="z:slot:friends:{ep}", role="friend"),
    Case("on_slot", data="z:slot:arcana:{ep}", role="guest"),
    Case("on_book", data="z:book:friends:{ep}:2", role="friend"),
    Case("on_book", data="z:book:arcana:{ep}:1", role="guest"),
    Case("cmd_start", text="/start"),
    Case("cmd_help", text="/help"),
    Case("on_login_confirm", data="z:login_ok:abc"),
    Case("on_login_deny", data="z:login_no:abc"),
    Case("on_membership_changed", member=True, role="guest"),
]


@pytest.fixture
def stand():
    s = SimpleNamespace(wire=Wire(), chat=next(_CHATS), ran=[], case=None,
                        pending_chat=None, llm=AsyncMock(), shared=AsyncMock(return_value="меткаплан (завтра)"))
    s.bot = Bot(token=f"{BOT_ID}:TESTTOKENNOTREAL_abcdefghijklmnopqrstuv", session=s.wire)

    async def role(tg_id):
        return s.case.role

    async def bookings(*a, **k):
        return [_booking(s.case.booking)]

    async def get_booking(**k):
        return _booking(s.case.booking)

    async def set_status(bid, status, **k):
        return _booking(status)

    async def set_note(bid, note, **k):
        return _booking(note=note)

    async def create(**k):
        return _booking(k["status"], note=k.get("note"), requester_name=k["requester_name"])

    async def free(uid, ctx, *, day_from, day_to):
        start = datetime.now(timezone.utc) + timedelta(days=1)
        return [SimpleNamespace(start=start, end=start + timedelta(hours=1))] if s.case.free else []

    async def busy(uid, start, end):
        if s.case.handler == "on_quick_booking":
            return [BusyInterval(start, end, "task", "меткаклэш", "1")] if s.case.role == "admin" else []
        if s.case.handler in ("on_purpose_text", "on_slot", "on_book"):
            return []
        return [BusyInterval(start, start + timedelta(hours=1), "task", "меткаклэш", "1")]

    async def agenda(uid, day_from, day_to):
        now = datetime.now(timezone.utc)
        return [AgendaItem(day_from, "task", "меткадело", now, None, False)]

    async def trip(*a, **k):
        return SimpleNamespace(block_created=True, task_created=True, block_id=3, task_id=4,
                               reminder=datetime.now(timezone.utc) + timedelta(days=1))

    async def pending(uid):
        if not s.case.pending:
            return None
        ep = int((datetime.now(timezone.utc) + timedelta(days=2)).timestamp())
        return {**s.case.pending, "ep": str(ep), "chat_id": s.pending_chat}

    patches = [
        patch.object(H.config, "allowed_ids", [KAI]),
        patch.object(H.config, "zarya_kai_context", "меткаконтекст"),
        patch("zarya.handlers.booking_role", role),
        patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")),
        patch("core.auth_grants.get_display_name", AsyncMock(return_value=None)),
        patch("zarya.handlers.list_bookings", bookings),
        patch("zarya.handlers.get_booking", get_booking),
        patch("zarya.handlers.set_booking_status", set_status),
        patch("zarya.handlers.set_booking_note", set_note),
        patch("zarya.handlers.create_booking", create),
        patch("zarya.handlers.free_slots", free),
        patch("zarya.handlers.busy_intervals", busy),
        patch("core.booking.agenda.day_agenda", agenda),
        patch("zarya.handlers.trip_mod.create_trip", trip),
        patch("zarya.handlers.trip_mod.cancel_trip", AsyncMock(return_value=(True, True))),
        patch("zarya.handlers.get_pending", pending),
        patch("zarya.handlers.pop_pending", pending),
        patch("zarya.handlers.set_pending", AsyncMock()),
        patch("zarya.handlers.link_booking", AsyncMock(side_effect=lambda b: b)),
        patch("zarya.handlers.unlink_booking", AsyncMock()),
        patch("zarya.handlers.update_linked_title", AsyncMock()),
        patch("zarya.handlers.scheduler", SimpleNamespace(schedule=lambda b: None, cancel=lambda i: None)),
        patch("core.bot_notify.notify_booking_log_background", lambda t: None),
        patch("zarya.handlers.login_tokens_mod.approve", AsyncMock(return_value=True)),
        patch("zarya.handlers.login_tokens_mod.deny", AsyncMock()),
        patch("zarya.classifier.ask_claude", s.llm),
        patch("zarya.classifier._friend_shared_summary", s.shared),
    ]
    for p in patches:
        p.start()
    yield s
    for p in reversed(patches):
        p.stop()


async def feed(s, case: Case, *, group: bool = True):
    """Run one case; returns the chat it happened in."""
    s.case = case
    s.pending_chat = s.chat if group else (KAI if case.role == "admin" else FRIEND)
    s.llm.return_value = case.model or _says("chat", "болтовня")
    user_id = KAI if case.role == "admin" else FRIEND
    user = User(id=user_id, is_bot=False, first_name="Тест")
    chat = Chat(id=s.chat if group else user_id, type="group" if group else "private")
    now = datetime.now(timezone.utc)
    if case.member:
        me = User(id=BOT_ID, is_bot=True, first_name="Заря")
        update = Update(update_id=next(_IDS), my_chat_member=ChatMemberUpdated(
            chat=chat, from_user=user, date=now,
            old_chat_member=ChatMemberLeft(user=me), new_chat_member=ChatMemberMember(user=me)))
    elif case.data:
        ep = int((now + timedelta(days=2)).timestamp())
        message = Message(message_id=next(_IDS), date=now, chat=chat, text="старое")
        update = Update(update_id=next(_IDS), callback_query=CallbackQuery(
            id="1", from_user=user, chat_instance="1", data=case.data.format(ep=ep), message=message))
    else:
        text, entities, reply = case.text, None, None
        if group and not text.startswith("/") and not case.reply_to_booking:
            text = f"{MENTION} {text}"
            entities = [MessageEntity(type="mention", offset=0, length=len(MENTION))]
        if case.reply_to_booking:
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="x", callback_data="z:cx:7")]])
            reply = Message(message_id=next(_IDS), date=now, chat=chat, text="бронь", reply_markup=kb,
                            from_user=User(id=BOT_ID, is_bot=True, first_name="Заря"))
        update = Update(update_id=next(_IDS), message=Message(
            message_id=next(_IDS), date=now, chat=chat, from_user=user, text=text, entities=entities,
            reply_to_message=reply))

    dp = build_dispatcher()

    async def spy(handler, event, data):
        s.ran.append(data["handler"].callback.__name__)
        return await handler(event, data)

    for observer in (dp.message, dp.callback_query, dp.my_chat_member):
        observer.middleware(spy)
    try:
        await dp.feed_update(s.bot, update)
    finally:
        H.router._parent_router = None       # the module router can be attached to one dispatcher at a time
    if not case.member:
        assert s.ran and s.ran[-1] == case.handler, s.ran
    return chat.id


def _all_handlers():
    observers = (H.router.message, H.router.callback_query, H.router.my_chat_member)
    return [h for o in observers for h in o.handlers]


def test_every_handler_declares_its_audience():
    for h in _all_handlers():
        assert h.flags.get("audience") in (privacy.PUBLIC, privacy.PERSONAL), h.callback.__name__


def test_no_handlers_outside_the_guarded_observers():
    """The privacy middleware sits on messages and buttons; a handler of another update type needs it too."""
    used = {name for name, o in H.router.observers.items() if o.handlers}
    assert used == {"message", "callback_query", "my_chat_member"}, used


def test_every_handler_has_a_case():
    names = {h.callback.__name__ for h in _all_handlers()}
    assert names == {c.handler for c in CASES}


@pytest.mark.parametrize("case", CASES, ids=str)
async def test_group_never_sees_private_data(stand, case):
    await feed(stand, case)
    group = stand.wire.said(stand.chat)
    for secret in (MARK, *case.secret):
        assert secret not in group, group
    if case.moved:
        dm = stand.wire.said(KAI)
        assert all(x in dm for x in case.secret), dm
        assert group == privacy.SENT_TO_DM.lower()


@pytest.mark.parametrize("case", [c for c in CASES if c.moved], ids=str)
async def test_closed_dm_leaves_one_line_without_data(stand, case):
    stand.wire.closed_dms.add(KAI)
    await feed(stand, case)
    assert stand.wire.said(stand.chat) == privacy.DM_CLOSED.lower()


@pytest.mark.parametrize("case", [c for c in CASES if c.secret], ids=str)
async def test_private_chat_still_gets_everything(stand, case):
    chat = await feed(stand, case, group=False)
    said = stand.wire.said(chat)
    assert all(x in said for x in case.secret), said
    assert privacy.SENT_TO_DM.lower() not in said


async def test_quick_booking_in_group_says_only_written_down(stand):
    case = next(c for c in CASES if c.handler == "on_quick_booking" and c.role == "admin")
    await feed(stand, case)
    assert stand.wire.said(stand.chat) == "записала 💅"
    dm = stand.wire.said(KAI)
    assert "меткаужин" in dm and "меткаклэш" in dm


async def test_friend_booking_in_group_works_and_purpose_goes_to_dm(stand):
    case = next(c for c in CASES if c.handler == "on_purpose_text" and c.role == "friend")
    await feed(stand, case)
    assert "записала" in stand.wire.said(stand.chat)
    assert "меткаповод" in stand.wire.said(FRIEND)


@pytest.mark.parametrize("role", ["admin", "friend"])
async def test_model_in_group_gets_no_private_context(stand, role):
    await feed(stand, Case("on_unrecognized", text="как дела", role=role))
    sent = stand.llm.await_args.args[0] + stand.llm.await_args.kwargs["system"]
    assert "меткаконтекст" not in sent and "меткаплан" not in sent
    stand.shared.assert_not_awaited()


async def test_model_in_private_chat_keeps_the_context(stand):
    await feed(stand, Case("on_unrecognized", text="как дела", role="friend"), group=False)
    system = stand.llm.await_args.kwargs["system"]
    assert "меткаконтекст" in system and "меткаплан" in system


async def test_private_history_does_not_reach_the_group(stand):
    await feed(stand, Case("on_unrecognized", text="меткаличное", model=_says("chat", "меткаответ")), group=False)
    await feed(stand, Case("nl_agenda", text="что у меня сегодня"), group=False)
    await feed(stand, Case("on_unrecognized", text="и что"))
    assert "метка" not in stand.llm.await_args.args[0]


async def test_moved_answers_leave_no_trace_in_group_history(stand):
    await feed(stand, next(c for c in CASES if c.handler == "on_trip"))
    await feed(stand, Case("on_unrecognized", text="и что"))
    prompt = stand.llm.await_args.args[0]
    assert "отъезд" not in prompt and "23.11" not in prompt


async def test_handler_without_a_flag_is_treated_as_personal(stand):
    async def handler(event, data):
        await stand.bot.send_message(event.chat.id, "меткадело")

    event = SimpleNamespace(chat=Chat(id=stand.chat, type="supergroup"), from_user=SimpleNamespace(id=FRIEND))
    await privacy.PrivacyMiddleware()(handler, event, {"role": "guest", "bot": stand.bot, "handler": None})
    assert stand.wire.said(stand.chat) == privacy.SENT_TO_DM.lower()
    assert "меткадело" in stand.wire.said(FRIEND)
