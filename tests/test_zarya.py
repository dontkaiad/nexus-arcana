"""tests/test_zarya.py — ⭐ Zarya pure helpers + role middleware (#23 / ADR-0026)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from zarya.formatting import (
    day_phrase, epoch, extract_asked_date, from_epoch, group_slots_by_day,
    slot_label, wants_slots,
)
from zarya.handlers import (
    RoleMiddleware, _bot_addressed, _ctx_for, cmd_help, cmd_start,
    on_login_confirm, on_login_deny, on_membership_changed,
)

UTC = timezone.utc


@pytest.mark.parametrize("t,hit", [
    ("когда у Кай окно на выходных", True),
    ("@zarya свободные слоты?", True),
    ("хочу записаться на пятницу", True),
    ("забронируй меня", True),
    ("есть время в среду?", True),
    ("привет, как дела", False),
    ("", False),
])
def test_wants_slots(t, hit):
    assert wants_slots(t) is hit


# ── extract_asked_date (#235) ────────────────────────────────────────────────

_MON = date(2026, 9, 14)  # Monday, matches NOW's week elsewhere in this file


@pytest.mark.parametrize("t,expected_delta", [
    ("есть слоты на вторник?", 1),
    ("а в среду?", 1 + 1),
    ("что по четвергам", 3),
    ("завтра свободна?", 1),
    ("послезавтра норм?", 2),
    ("сегодня есть окно?", 0),
    ("в понедельник заняты все", 0),  # today IS Monday → nearest = today
])
def test_extract_asked_date(t, expected_delta):
    assert extract_asked_date(t, _MON) == _MON + timedelta(days=expected_delta)


def test_extract_asked_date_none_when_not_mentioned():
    assert extract_asked_date("когда у Кай окно на этой неделе", _MON) is None


def test_extract_asked_date_weekday_wraps_to_next_week():
    # Monday asking about Sunday → +6 days (nearest upcoming Sunday, not -1)
    assert extract_asked_date("а в воскресенье?", _MON) == _MON + timedelta(days=6)


def test_day_phrase_forms():
    assert day_phrase(_MON) == "в понедельник"
    assert day_phrase(_MON + timedelta(days=1)) == "во вторник"
    assert day_phrase(_MON + timedelta(days=6)) == "в воскресенье"


def test_epoch_roundtrip():
    d = datetime(2026, 9, 20, 14, 30, tzinfo=UTC)
    assert from_epoch(epoch(d)) == d


def test_slot_label_msk():
    # 2026-09-14 is a Monday; 11:00 UTC = 14:00 MSK
    d = datetime(2026, 9, 14, 11, 0, tzinfo=UTC)
    assert slot_label(d, hours=2) == "пн 14.09 14:00–16:00"


def test_group_slots_by_day_caps_days():
    base = datetime(2026, 9, 14, 9, 0, tzinfo=UTC)
    slots = [base + timedelta(days=d, hours=h) for d in range(6) for h in (0, 1)]
    grouped = group_slots_by_day(slots, limit_days=3)
    assert len(grouped) == 3
    assert all(len(day) == 2 for _, day in grouped)


@pytest.mark.parametrize("role,ctx", [
    ("admin", "friends"), ("friend", "friends"),
    ("guest", "arcana"), ("", "arcana"),
])
def test_ctx_for(role, ctx):
    assert _ctx_for(role) == ctx


@pytest.mark.asyncio
async def test_role_middleware_attaches_role_and_never_raises():
    mw = RoleMiddleware()
    seen = {}

    async def _handler(event, data):
        seen.update(data)
        return "ok"

    data = {"event_from_user": SimpleNamespace(id=777)}
    with patch("zarya.handlers.booking_role", AsyncMock(return_value="friend")):
        assert await mw(_handler, object(), data) == "ok"
    assert seen["role"] == "friend" and seen["tg_id"] == 777

    # resolver blows up → guest, still calls handler
    data2 = {"event_from_user": SimpleNamespace(id=1)}
    with patch("zarya.handlers.booking_role", AsyncMock(side_effect=RuntimeError("db down"))):
        assert await mw(_handler, object(), data2) == "ok"
    assert seen["role"] == "guest"


# ── /start login_<token> — bot-approval login (#23 follow-up) ───────────────


def _msg():
    m = SimpleNamespace()
    m.answer = AsyncMock()
    m.chat = SimpleNamespace(type="private")  # DM by default — _bot_addressed() always True there
    m.entities = None
    m.reply_to_message = None
    m.text = ""
    return m


def _cmd(args):
    return SimpleNamespace(args=args)


@pytest.mark.asyncio
async def test_start_from_practice_site_logs_only_the_source(caplog):
    plain, tagged = _msg(), _msg()
    await cmd_start(plain, command=_cmd(None), role="guest")
    with caplog.at_level("INFO", logger="zarya.handlers"):
        await cmd_start(tagged, command=_cmd("wip_tg"), role="guest")
    # the same greeting as a plain /start: the dialogue and access do not change
    assert tagged.answer.call_args == plain.answer.call_args
    lines = [r.getMessage() for r in caplog.records if "witchinprod" in r.getMessage()]
    assert lines == ["start from witchinprod: source=tg"]


@pytest.mark.asyncio
async def test_start_source_is_cleaned_before_logging(caplog):
    with caplog.at_level("INFO", logger="zarya.handlers"):
        await cmd_start(_msg(), command=_cmd("wip_a b\nforged line"), role="guest")
    assert "start from witchinprod: source=abforgedline" in [r.getMessage() for r in caplog.records]


@pytest.mark.asyncio
async def test_start_plain_ignores_login_flow():
    m = _msg()
    await cmd_start(m, command=_cmd(None), role="guest")
    m.answer.assert_awaited_once()
    assert "Заря" in m.answer.call_args[0][0]  # normal /start greeting, not the login flow


@pytest.mark.asyncio
async def test_start_login_unknown_token():
    m = _msg()
    with patch("zarya.handlers.login_tokens_mod.get_pending", AsyncMock(return_value=None)):
        await cmd_start(m, command=_cmd("login_bogus"), role="guest")
    assert "не найдена" in m.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_start_login_expired_token():
    m = _msg()
    pending = {"status": "expired", "tg_id": None}
    with patch("zarya.handlers.login_tokens_mod.get_pending", AsyncMock(return_value=pending)):
        await cmd_start(m, command=_cmd("login_tok1"), role="guest")
    assert "устарела" in m.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_start_login_already_used_token():
    m = _msg()
    pending = {"status": "approved", "tg_id": 111}
    with patch("zarya.handlers.login_tokens_mod.get_pending", AsyncMock(return_value=pending)):
        await cmd_start(m, command=_cmd("login_tok1"), role="guest")
    assert "использована" in m.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_start_login_pending_shows_confirm_buttons():
    m = _msg()
    pending = {"status": "pending", "tg_id": None}
    with patch("zarya.handlers.login_tokens_mod.get_pending", AsyncMock(return_value=pending)):
        await cmd_start(m, command=_cmd("login_tok1"), role="guest")
    text, kwargs = m.answer.call_args[0][0], m.answer.call_args[1]
    assert "Я Заря" in text
    kb = kwargs["reply_markup"].inline_keyboard
    assert kb[0][0].callback_data == "z:login_ok:tok1"
    assert kb[0][1].callback_data == "z:login_no:tok1"


def _call(data, tg_id=700000001):
    c = SimpleNamespace()
    c.data = data
    c.message = SimpleNamespace(edit_text=AsyncMock())
    c.answer = AsyncMock()
    return c


@pytest.mark.asyncio
async def test_on_login_confirm_success():
    c = _call("z:login_ok:tok1")
    with patch("zarya.handlers.login_tokens_mod.approve", AsyncMock(return_value=True)):
        await on_login_confirm(c, tg_id=700000001)
    assert "подтверждён" in c.message.edit_text.call_args[0][0]


@pytest.mark.asyncio
async def test_on_login_confirm_stale():
    c = _call("z:login_ok:tok1")
    with patch("zarya.handlers.login_tokens_mod.approve", AsyncMock(return_value=False)):
        await on_login_confirm(c, tg_id=700000001)
    assert "неактуальна" in c.message.edit_text.call_args[0][0]


@pytest.mark.asyncio
async def test_on_login_deny():
    c = _call("z:login_no:tok1")
    with patch("zarya.handlers.login_tokens_mod.deny", AsyncMock(return_value=True)) as deny_mock:
        await on_login_deny(c, tg_id=700000001)
    deny_mock.assert_awaited_once_with("tok1", 700000001)
    assert "отклонён" in c.message.edit_text.call_args[0][0]


# ── /help ────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_help_admin_lists_commands():
    m = _msg()
    await cmd_help(m, role="admin")
    text = m.answer.call_args[0][0]
    assert "/requests" in text and "/bookings" in text and "/slots" in text


@pytest.mark.asyncio
async def test_help_friend_no_admin_commands():
    m = _msg()
    await cmd_help(m, role="friend")
    text = m.answer.call_args[0][0]
    assert "/slots" in text
    assert "/requests" not in text


# ── fallback: unrecognized text никогда не пропадает молча (#226) ───────────

@pytest.mark.asyncio
async def test_unrecognized_text_falls_back_when_classify_fails():
    from zarya.handlers import on_unrecognized
    m = _msg()
    m.text = "какая-то дичь"
    with patch("zarya.classifier.classify_zarya", AsyncMock(return_value={"intent": "chat", "reply": ""})):
        await on_unrecognized(m, role="guest")
    m.answer.assert_awaited_once()
    assert "/help" in m.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_unrecognized_routes_to_slots():
    from zarya.handlers import on_unrecognized
    m = _msg()
    m.text = "и где"
    with patch("zarya.classifier.classify_zarya", AsyncMock(return_value={"intent": "slots", "reply": ""})) as clf, \
         patch("zarya.handlers._show_slots", AsyncMock()) as show_slots:
        await on_unrecognized(m, role="friend")
    show_slots.assert_awaited_once_with(m, "friend", model_day=None)
    clf.assert_awaited_once_with("и где", role="friend", history=[], public=False)  # Заря знает КТО спрашивает


@pytest.mark.asyncio
async def test_unrecognized_routes_to_help():
    from zarya.handlers import on_unrecognized
    m = _msg()
    m.text = "что ты умеешь вообще"
    with patch("zarya.classifier.classify_zarya", AsyncMock(return_value={"intent": "help", "reply": ""})), \
         patch("zarya.handlers.cmd_help", AsyncMock()) as help_mock:
        await on_unrecognized(m, role="guest")
    help_mock.assert_awaited_once_with(m, role="guest")


@pytest.mark.asyncio
async def test_unrecognized_chat_reply_in_character():
    from zarya.handlers import on_unrecognized
    m = _msg()
    m.text = "тупая машина"
    with patch("zarya.classifier.classify_zarya",
               AsyncMock(return_value={"intent": "chat", "reply": "Ауч 🙈 Не машина!"})):
        await on_unrecognized(m, role="guest")
    m.answer.assert_awaited_once_with("Ауч 🙈 Не машина!")


@pytest.mark.asyncio
async def test_unrecognized_swallows_classify_exception():
    from zarya.handlers import on_unrecognized
    m = _msg()
    m.text = "что-нибудь"
    with patch("zarya.classifier.classify_zarya", AsyncMock(side_effect=RuntimeError("api down"))):
        await on_unrecognized(m, role="guest")
    m.answer.assert_awaited_once()
    assert "/help" in m.answer.call_args[0][0]


# ── _bot_addressed: group privacy теперь off → всё видит, но молчит если не
# обратились явно (#226 follow-up — иначе лезла бы с «не поняла» на любую
# реплику между людьми в группе) ────────────────────────────────────────────

def _group_msg(text="", mention=False, reply_to_bot=False):
    m = SimpleNamespace()
    m.answer = AsyncMock()
    m.chat = SimpleNamespace(type="group")
    m.text = text
    m.bot = SimpleNamespace(id=999)
    m.reply_to_message = SimpleNamespace(from_user=SimpleNamespace(id=999)) if reply_to_bot else None
    if mention:
        needle = "@heylark_booking_bot"
        offset = text.find(needle)
        m.entities = [SimpleNamespace(type="mention", offset=offset, length=len(needle))]
    else:
        m.entities = []
    return m


def test_dm_always_addressed():
    assert _bot_addressed(_msg()) is True


def test_group_plain_chatter_not_addressed():
    m = _group_msg("не, я на созвоне в 3")
    assert _bot_addressed(m) is False


def test_group_mention_is_addressed():
    m = _group_msg("@heylark_booking_bot когда у меня свободные окна", mention=True)
    assert _bot_addressed(m) is True


def test_group_reply_to_bot_is_addressed():
    m = _group_msg("и где", reply_to_bot=True)
    assert _bot_addressed(m) is True


@pytest.mark.asyncio
async def test_group_unaddressed_message_gets_no_reply():
    from zarya.handlers import on_unrecognized
    m = _group_msg("го обедать")
    await on_unrecognized(m, role="guest")
    m.answer.assert_not_awaited()


# ── classify_zarya: знает КТО пишет (admin = сама Кай) ───────────────────────

@pytest.mark.asyncio
async def test_classify_zarya_tags_role_in_prompt():
    from zarya.classifier import classify_zarya
    with patch("zarya.classifier.ask_claude",
               AsyncMock(return_value='{"intent":"chat","reply":"ок"}')) as ask:
        await classify_zarya("тупая машина", role="admin")
    prompt = ask.call_args[0][0]
    assert prompt.startswith("Роль пишущего: admin\n")
    assert "тупая машина" in prompt


@pytest.mark.asyncio
async def test_classify_zarya_defaults_to_guest_role():
    from zarya.classifier import classify_zarya
    with patch("zarya.classifier.ask_claude",
               AsyncMock(return_value='{"intent":"chat","reply":"ок"}')) as ask:
        await classify_zarya("привет")
    assert ask.call_args[0][0].startswith("Роль пишущего: guest\n")


# ── nl_slots тоже требует обращения в группе (#228 — та же дыра, что была
# в on_unrecognized: с Privacy off регэксп ловит обычную переписку) ──────────

@pytest.mark.asyncio
async def test_nl_slots_ignores_unaddressed_group_chatter():
    from zarya.handlers import nl_slots
    m = _group_msg("у меня сегодня свободное время вечером")
    with patch("zarya.handlers._show_slots", AsyncMock()) as show_slots:
        await nl_slots(m, role="guest")
    show_slots.assert_not_awaited()


@pytest.mark.asyncio
async def test_nl_slots_fires_when_mentioned():
    from zarya.handlers import nl_slots
    m = _group_msg("@heylark_booking_bot когда у меня свободные окна", mention=True)
    with patch("zarya.handlers._show_slots", AsyncMock()) as show_slots:
        await nl_slots(m, role="admin")
    show_slots.assert_awaited_once_with(m, "admin")


@pytest.mark.asyncio
async def test_nl_slots_always_fires_in_dm():
    from zarya.handlers import nl_slots
    m = _msg()
    with patch("zarya.handlers._show_slots", AsyncMock()) as show_slots:
        await nl_slots(m, role="guest")
    show_slots.assert_awaited_once_with(m, "guest")


# ── on_membership_changed: только Кай может добавлять Зарю в конфы (#228) ───

def _membership_update(adder_id, status="member", chat_type="group"):
    m = SimpleNamespace()
    m.chat = SimpleNamespace(id=-100, type=chat_type)
    m.new_chat_member = SimpleNamespace(status=status)
    m.from_user = SimpleNamespace(id=adder_id)
    m.bot = SimpleNamespace(send_message=AsyncMock(), leave_chat=AsyncMock())
    return m


@pytest.mark.asyncio
async def test_owner_can_add_zarya_to_group():
    u = _membership_update(700000001)
    with patch("zarya.handlers.config.allowed_ids", [700000001, 700000099]):
        await on_membership_changed(u)
    u.bot.leave_chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_stranger_adding_zarya_gets_kicked_out():
    u = _membership_update(999999)
    with patch("zarya.handlers.config.allowed_ids", [700000001, 700000099]):
        await on_membership_changed(u)
    u.bot.send_message.assert_awaited_once()
    u.bot.leave_chat.assert_awaited_once_with(-100)


@pytest.mark.asyncio
async def test_membership_change_ignored_in_dm():
    u = _membership_update(999999, chat_type="private")
    with patch("zarya.handlers.config.allowed_ids", [700000001, 700000099]):
        await on_membership_changed(u)
    u.bot.leave_chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_membership_change_ignored_when_not_a_join():
    u = _membership_update(999999, status="left")
    with patch("zarya.handlers.config.allowed_ids", [700000001, 700000099]):
        await on_membership_changed(u)
    u.bot.leave_chat.assert_not_awaited()


# ── ZARYA_KAI_CONTEXT (.env, никогда в коде — #228) ──────────────────────────

@pytest.mark.asyncio
async def test_kai_context_injected_for_admin():
    from zarya.classifier import classify_zarya
    with patch("zarya.classifier.config.zarya_kai_context", "любит котов"), \
         patch("zarya.classifier.ask_claude",
               AsyncMock(return_value='{"intent":"chat","reply":"ок"}')) as ask:
        await classify_zarya("привет", role="admin")
    assert "любит котов" in ask.call_args.kwargs["system"]


@pytest.mark.asyncio
async def test_kai_context_hidden_from_guest():
    from zarya.classifier import classify_zarya
    with patch("zarya.classifier.config.zarya_kai_context", "любит котов"), \
         patch("zarya.classifier.ask_claude",
               AsyncMock(return_value='{"intent":"chat","reply":"ок"}')) as ask:
        await classify_zarya("привет", role="guest")
    assert "любит котов" not in ask.call_args.kwargs["system"]


@pytest.mark.asyncio
async def test_empty_kai_context_no_crash():
    from zarya.classifier import classify_zarya
    with patch("zarya.classifier.config.zarya_kai_context", ""), \
         patch("zarya.classifier.ask_claude",
               AsyncMock(return_value='{"intent":"chat","reply":"ок"}')):
        result = await classify_zarya("привет", role="admin")
    assert result["intent"] == "chat"


# ── _show_slots regression: free_slots() returns Slot objects, not bare
# datetimes — #229 (AttributeError: 'Slot' object has no attribute
# 'astimezone', masked earlier by the #228 identity_repo bug) ───────────────

@pytest.mark.asyncio
async def test_show_slots_handles_slot_objects():
    from zarya.handlers import _show_slots
    from datetime import date, datetime, timedelta, timezone as tz
    from types import SimpleNamespace as NS

    start = datetime.now(tz.utc) + timedelta(days=1)
    fake_slot = NS(start=start, end=start + timedelta(hours=1))
    m = _msg()
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("zarya.handlers.free_slots", AsyncMock(return_value=[fake_slot])):
        await _show_slots(m, "admin")  # не должно бросить AttributeError
    m.answer.assert_awaited_once()


# ── _show_slots + specific day (#235) — реальный баг: "слоты на вторник"
# отвечала общим дампом на 4 дня, вторник мог туда не попасть ────────────────

@pytest.mark.asyncio
async def test_show_slots_answers_specific_day_directly():
    from zarya.handlers import _show_slots
    from datetime import date as _date, datetime as _dt, timezone as _tz
    from types import SimpleNamespace as NS

    m = _msg()
    m.text = "заря дорогая у меня есть слоты на вторник?"
    fake_start = _dt(2026, 9, 15, 11, 0, tzinfo=_tz.utc)  # a Tuesday
    fake_slot = NS(start=fake_start, end=fake_start)
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("zarya.handlers.date") as fake_date_mod, \
         patch("zarya.handlers.free_slots", AsyncMock(return_value=[fake_slot])) as fs:
        fake_date_mod.today.return_value = _date(2026, 9, 14)  # Monday
        fake_date_mod.side_effect = lambda *a, **k: _date(*a, **k)
        await _show_slots(m, "admin")
    # спросили КОНКРЕТНО вторник → free_slots должен звать day_from=day_to=вторник
    called_kwargs = fs.call_args.kwargs
    assert called_kwargs["day_from"] == called_kwargs["day_to"] == _date(2026, 9, 15)
    text = m.answer.call_args[0][0]
    assert "вторник" in text and "Да!" in text


@pytest.mark.asyncio
async def test_show_slots_specific_day_no_slots_says_no():
    from zarya.handlers import _show_slots
    from datetime import date as _date

    m = _msg()
    m.text = "есть слоты на вторник?"
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("zarya.handlers.date") as fake_date_mod, \
         patch("zarya.handlers.free_slots", AsyncMock(return_value=[])):
        fake_date_mod.today.return_value = _date(2026, 9, 14)  # Monday
        fake_date_mod.side_effect = lambda *a, **k: _date(*a, **k)
        await _show_slots(m, "admin")
    text = m.answer.call_args[0][0]
    assert "вторник" in text and "Не," in text


# ── _do_book: display-name override (#237) ──────────────────────────────────

def _booking_call(tg_id=777, full_name="random_nickname_42"):
    c = SimpleNamespace()
    c.from_user = SimpleNamespace(id=tg_id, full_name=full_name)
    c.message = SimpleNamespace(edit_text=AsyncMock(), chat=SimpleNamespace(type="private"))
    c.bot = SimpleNamespace()
    return c


@pytest.mark.asyncio
async def test_booking_uses_people_display_name_over_telegram_name():
    from zarya.handlers import _do_book
    from zarya.formatting import epoch as _epoch
    future_ep = str(_epoch(datetime.now(timezone.utc) + timedelta(days=1)))
    c = _booking_call()
    fake_booking = SimpleNamespace(id=1)
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("zarya.handlers.busy_intervals", AsyncMock(return_value=[])), \
         patch("core.auth_grants.get_display_name", AsyncMock(return_value="Гоша Тестов")), \
         patch("zarya.handlers.create_booking", AsyncMock(return_value=fake_booking)) as cb, \
         patch("zarya.handlers._confirm_flow", AsyncMock()), \
         patch("zarya.handlers._notify_owner", AsyncMock()):
        await _do_book("friends", future_ep, 1.0, "friend",
                       from_user=c.from_user, chat_type=c.message.chat.type,
                       reply=c.message.edit_text, bot=c.bot, purpose="шашлыки")
    assert cb.call_args.kwargs["requester_name"] == "Гоша Тестов"


@pytest.mark.asyncio
async def test_booking_falls_back_to_telegram_name_without_override():
    from zarya.handlers import _do_book
    from zarya.formatting import epoch as _epoch
    future_ep = str(_epoch(datetime.now(timezone.utc) + timedelta(days=1)))
    c = _booking_call(full_name="Вася с улицы")
    fake_booking = SimpleNamespace(id=1)
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("zarya.handlers.busy_intervals", AsyncMock(return_value=[])), \
         patch("core.auth_grants.get_display_name", AsyncMock(return_value=None)), \
         patch("zarya.handlers.create_booking", AsyncMock(return_value=fake_booking)) as cb, \
         patch("zarya.handlers._confirm_flow", AsyncMock()), \
         patch("zarya.handlers._notify_owner", AsyncMock()):
        await _do_book("friends", future_ep, 1.0, "friend",
                       from_user=c.from_user, chat_type=c.message.chat.type,
                       reply=c.message.edit_text, bot=c.bot, purpose="созвон")
    assert cb.call_args.kwargs["requester_name"] == "Вася с улицы"


# ── #239: обязательный повод встречи (pending-purpose flow, Postgres) ───────

@pytest.fixture
def pp_store():
    """In-memory stand-in for core.booking.pending_purpose (same async API)."""
    store: dict = {}

    async def _set(tg_id, data):
        store[tg_id] = dict(data)

    async def _get(tg_id):
        return store.get(tg_id)

    async def _pop(tg_id):
        return store.pop(tg_id, None)

    with patch("zarya.handlers.set_pending", _set), \
         patch("zarya.handlers.get_pending", _get), \
         patch("zarya.handlers.pop_pending", _pop):
        yield store


@pytest.mark.asyncio
async def test_on_book_friends_asks_for_purpose_instead_of_booking(pp_store):
    from zarya.handlers import on_book
    c = SimpleNamespace()
    c.data = "z:book:friends:1234567890:2"
    c.from_user = SimpleNamespace(id=42, full_name="Кто-то")
    c.message = SimpleNamespace(edit_text=AsyncMock(), chat=SimpleNamespace(type="private", id=42))
    c.bot = SimpleNamespace()
    c.answer = AsyncMock()
    with patch("zarya.handlers.create_booking", AsyncMock()) as cb:
        await on_book(c, role="friend")
    cb.assert_not_awaited()  # бронь ещё не создана — ждём текст повода
    p = dict(pp_store[42])
    assert p.pop("ts") > 0
    assert p == {"ctx": "friends", "ep": "1234567890", "hours": 2.0, "role": "friend", "chat_id": 42}
    assert "На что бронируешь" in c.message.edit_text.call_args[0][0]


@pytest.mark.asyncio
async def test_on_book_arcana_asks_for_the_purpose_too(pp_store):
    from zarya.handlers import on_book
    c = SimpleNamespace()
    c.data = "z:book:arcana:1234567890:1"
    c.from_user = SimpleNamespace(id=42, full_name="Гость")
    c.message = SimpleNamespace(edit_text=AsyncMock(), chat=SimpleNamespace(type="private"))
    c.bot = SimpleNamespace()
    c.answer = AsyncMock()
    with patch("zarya.handlers._do_book", AsyncMock()) as db:
        await on_book(c, role="guest")
    db.assert_not_awaited()
    assert pp_store[42]["ctx"] == "arcana"
    assert "С чем идёшь" in c.message.edit_text.call_args[0][0]


@pytest.mark.asyncio
async def test_purpose_text_completes_the_booking(pp_store):
    from zarya.handlers import on_purpose_text
    pp_store[42] = {"ctx": "friends", "ep": "1234567890", "hours": 2.0, "role": "friend"}
    m = _msg()
    m.text = "шашлыки в парке"
    m.from_user = SimpleNamespace(id=42, full_name="Кто-то")
    m.bot = SimpleNamespace()
    with patch("zarya.handlers._do_book", AsyncMock()) as db:
        await on_purpose_text(m, role="friend")
    db.assert_awaited_once()
    assert db.call_args.kwargs["purpose"] == "шашлыки в парке"
    assert 42 not in pp_store


@pytest.mark.asyncio
async def test_purpose_text_empty_reprompts_and_keeps_pending(pp_store):
    from zarya.handlers import on_purpose_text
    pp_store[42] = {"ctx": "friends", "ep": "1234567890", "hours": 2.0, "role": "friend"}
    m = _msg()
    m.text = "   "
    m.from_user = SimpleNamespace(id=42, full_name="Кто-то")
    with patch("zarya.handlers._do_book", AsyncMock()) as db:
        await on_purpose_text(m, role="friend")
    db.assert_not_awaited()
    assert 42 in pp_store  # осталось ждать текст
    m.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_has_pending_purpose_filter(pp_store):
    from zarya.handlers import _has_pending_purpose
    pp_store[999] = {}
    yes = SimpleNamespace(from_user=SimpleNamespace(id=999))
    no = SimpleNamespace(from_user=SimpleNamespace(id=1))
    assert await _has_pending_purpose(yes) is True
    assert await _has_pending_purpose(no) is False


@pytest.mark.asyncio
async def test_pending_purpose_ignores_other_chats(pp_store):
    """Бронь начата в ЛС, повод не дописан → сообщение в групповом чате,
    где есть Заря, НЕ должно становиться поводом брони."""
    import time
    from zarya.handlers import _has_pending_purpose
    pp_store[42] = {"ctx": "friends", "ep": "1", "hours": 1.0, "role": "friend",
                    "chat_id": 42, "ts": time.time()}
    user = SimpleNamespace(id=42)
    group_msg = SimpleNamespace(from_user=user, chat=SimpleNamespace(id=-100500), text="го в кино")
    dm_msg = SimpleNamespace(from_user=user, chat=SimpleNamespace(id=42), text="кино")
    cmd_msg = SimpleNamespace(from_user=user, chat=SimpleNamespace(id=42), text="/slots")
    assert await _has_pending_purpose(group_msg) is False
    assert await _has_pending_purpose(cmd_msg) is False
    assert await _has_pending_purpose(dm_msg) is True
    assert 42 in pp_store  # в ЛС всё ещё ждём повод


def test_pending_purpose_store_ttl_decode():
    import json, time
    from core.booking.pending_purpose import PURPOSE_TTL_SEC, _decode
    fresh = json.dumps({"ts": time.time(), "ep": "1"})
    stale = json.dumps({"ts": time.time() - PURPOSE_TTL_SEC - 5, "ep": "1"})
    assert _decode(fresh)["ep"] == "1"
    assert _decode(stale) is None
    assert _decode(None) is None
    assert _decode("{not json") is None


# ── one-shot booking parser ─────────────────────────────────────────────────

@pytest.mark.parametrize("t,day_delta,hm,hours,note", [
    ("завтра в 19 шашлыки", 1, (19, 0), None, "шашлыки"),
    ("запиши меня в пятницу с 19 до 23 др у Ромы", 1, (19, 0), 4.0, "др у Ромы"),
    ("послезавтра в 12:30 на 3ч созвон", 2, (12, 30), 3.0, "созвон"),
    ("завтра в 19", 1, (19, 0), None, ""),
    # «с N» без «до» — время начала; «на N часа» — длительность; «займи» — глагол брони
    ("займи меня завтра с 17 часов, встреча с Тучкой на 4 часа", 1, (17, 0), 4.0, "встреча с Тучкой"),
    ("займи завтра с 17, созвон на 2 часа", 1, (17, 0), 2.0, "созвон"),
    ("завтра с 17:30 кино", 1, (17, 30), None, "кино"),
])
def test_parse_quick_booking(t, day_delta, hm, hours, note):
    from zarya.formatting import parse_quick_booking
    today = date(2026, 10, 29)  # Thursday → «пятницу» = +1
    q = parse_quick_booking(t, today)
    assert q.day == today + timedelta(days=day_delta)
    assert (q.hour, q.minute) == hm
    assert q.hours == hours
    assert q.note == note


@pytest.mark.parametrize("t", ["завтра шашлыки", "в 19 шашлыки", "когда у Кай окно", "", "завтра в 25",
                               "завтра шашлыки с 5 друзьями"])
def test_parse_quick_booking_needs_date_and_time(t):
    from zarya.formatting import parse_quick_booking
    assert parse_quick_booking(t, date(2026, 10, 29)) is None


# ── one-shot handler: admin fast-path / friend / partial / no self-notify ───

def _quick_msg(text, tg_id=42):
    m = _msg()
    m.text = text
    m.from_user = SimpleNamespace(id=tg_id, full_name="Кто-то")
    m.chat = SimpleNamespace(type="private", id=tg_id)
    m.bot = SimpleNamespace()
    return m


def _future_text(extra=""):
    # «завтра» всегда в будущем → тест не зависит от текущего времени суток
    return f"завтра в 19 {extra}".strip()


@pytest.mark.asyncio
async def test_admin_fast_path_books_confirmed_without_slots_or_notify(pp_store):
    from zarya.handlers import on_quick_booking
    m = _quick_msg(_future_text("с 19 до 23 шашлыки").replace("в 19 с 19", "с 19"))
    fake = SimpleNamespace(id=7)
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("core.auth_grants.get_display_name", AsyncMock(return_value=None)), \
         patch("zarya.handlers.create_booking", AsyncMock(return_value=fake)) as cb, \
         patch("zarya.handlers.busy_intervals", AsyncMock(return_value=[])), \
         patch("zarya.handlers._confirm_flow", AsyncMock()) as cf, \
         patch("zarya.handlers._notify_owner", AsyncMock()) as no, \
         patch("zarya.handlers.free_slots", AsyncMock()) as fs:
        await on_quick_booking(m, role="admin")
    kw = cb.call_args.kwargs
    assert kw["status"] == "confirmed" and kw["context"] == "friends"
    assert kw["hours"] == 4.0 and kw["note"] == "шашлыки"
    cf.assert_awaited_once()
    no.assert_not_awaited()
    fs.assert_not_awaited()
    text = m.answer.call_args[0][0]
    assert text.startswith("✅ ") and "\n💬 шашлыки" in text
    assert m.answer.call_args.kwargs["reply_markup"] is not None


@pytest.mark.asyncio
async def test_admin_fast_path_overlap_warns_but_still_books(pp_store):
    from zarya.handlers import on_quick_booking
    from core.booking.busy import BusyInterval
    m = _quick_msg("завтра в 19 шашлыки")
    day = datetime.now(timezone.utc) + timedelta(days=1)
    busy = BusyInterval(day - timedelta(days=2), day + timedelta(days=2), "task", "Стоматолог", "1")
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("zarya.handlers.busy_intervals", AsyncMock(return_value=[busy])), \
         patch("core.auth_grants.get_display_name", AsyncMock(return_value=None)), \
         patch("zarya.handlers.create_booking", AsyncMock(return_value=SimpleNamespace(id=1))) as cb, \
         patch("zarya.handlers._confirm_flow", AsyncMock()):
        await on_quick_booking(m, role="admin")
    cb.assert_awaited_once()  # бронь создана несмотря на пересечение
    assert "⚠️ пересекается с: Стоматолог " in m.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_admin_fast_path_default_hours_and_empty_note(pp_store):
    from zarya.handlers import on_quick_booking
    m = _quick_msg("запиши меня завтра в 19")
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("core.auth_grants.get_display_name", AsyncMock(return_value=None)), \
         patch("zarya.handlers.busy_intervals", AsyncMock(return_value=[])), \
         patch("zarya.handlers.create_booking", AsyncMock(return_value=SimpleNamespace(id=1))) as cb, \
         patch("zarya.handlers._confirm_flow", AsyncMock()):
        await on_quick_booking(m, role="admin")
    assert cb.call_args.kwargs["hours"] == 4.0
    assert cb.call_args.kwargs["note"] == ""
    assert "💬" not in m.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_friend_one_shot_books_without_buttons_or_questions(pp_store):
    from zarya.handlers import on_quick_booking
    m = _quick_msg("завтра в 19 на 2ч шашлыки", tg_id=555)
    with patch("zarya.handlers._do_book", AsyncMock()) as db:
        await on_quick_booking(m, role="friend")
    db.assert_awaited_once()
    assert db.call_args.args[0] == "friends"
    assert db.call_args.args[2] == 2.0
    assert db.call_args.kwargs["purpose"] == "шашлыки"
    assert 555 not in pp_store
    m.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_friend_one_shot_busy_slot_is_rejected(pp_store):
    from zarya.handlers import on_quick_booking
    from core.booking.busy import BusyInterval
    m = _quick_msg("завтра в 19 шашлыки", tg_id=555)
    day = datetime.now(timezone.utc) + timedelta(days=1)
    busy = BusyInterval(day - timedelta(days=2), day + timedelta(days=2), "task", "x", "1")
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("zarya.handlers.busy_intervals", AsyncMock(return_value=[busy])), \
         patch("core.auth_grants.get_display_name", AsyncMock(return_value=None)), \
         patch("zarya.handlers.create_booking", AsyncMock()) as cb:
        await on_quick_booking(m, role="friend")
    cb.assert_not_awaited()
    assert "увели" in m.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_friend_partial_input_asks_only_for_purpose(pp_store):
    from zarya.handlers import on_quick_booking
    m = _quick_msg("завтра в 19", tg_id=555)
    with patch("zarya.handlers._do_book", AsyncMock()) as db:
        await on_quick_booking(m, role="friend")
    db.assert_not_awaited()
    assert pp_store[555]["ctx"] == "friends" and pp_store[555]["chat_id"] == 555
    assert "На что бронируешь" in m.answer.call_args[0][0]


def test_quick_filter_only_for_complete_input_and_trusted_roles():
    from zarya.handlers import _is_quick_booking
    ok = _quick_msg("завтра в 19 шашлыки")
    assert _is_quick_booking(ok, role="friend") is True
    assert _is_quick_booking(ok, role="admin") is True
    assert _is_quick_booking(ok, role="guest") is False
    assert _is_quick_booking(_quick_msg("завтра шашлыки"), role="friend") is False  # нет времени
    assert _is_quick_booking(_quick_msg("/slots завтра в 19"), role="friend") is False


@pytest.mark.asyncio
@pytest.mark.parametrize("who,notified", [(700000001, False), (555, True)])
async def test_no_self_notify_for_owner_booking(who, notified):
    from zarya.handlers import _do_book
    from zarya.formatting import epoch as _epoch
    ep = str(_epoch(datetime.now(timezone.utc) + timedelta(days=1)))
    c = _booking_call(tg_id=who)
    with patch("zarya.handlers._owner_user_id", AsyncMock(return_value="uid")), \
         patch("zarya.handlers.busy_intervals", AsyncMock(return_value=[])), \
         patch("core.auth_grants.get_display_name", AsyncMock(return_value="Рома")), \
         patch("zarya.handlers.create_booking", AsyncMock(return_value=SimpleNamespace(id=1))), \
         patch("zarya.handlers._confirm_flow", AsyncMock()), \
         patch("zarya.handlers._notify_owner", AsyncMock()) as no, \
         patch("zarya.handlers.config") as cfg:
        cfg.allowed_ids = [700000001]
        await _do_book("friends", ep, 1.0, "friend", from_user=c.from_user,
                       chat_type="private", reply=c.message.edit_text, bot=c.bot, purpose="кино")
    assert no.await_count == (1 if notified else 0)
    if notified:
        assert no.call_args[0][0].startswith("⭐ Новая бронь: <b>Рома</b>")


# ── reply на бронь задаёт цель встречи ──────────────────────────────────────

_BOT_ID = 999


def _booking_obj(**over):
    from core.booking.repo import Booking
    start = datetime(2026, 9, 14, 11, 0, tzinfo=UTC)
    base = dict(
        id=7, context="friends", meeting_type_id=None, requester_tg_id=42,
        requester_name="Тучка", requester_contact="", start_at=start,
        end_at=start + timedelta(hours=2), hours=2.0, status="confirmed", note="старое",
        source="tg_dm", token="t", nexus_task_id="11", arcana_work_id=None,
        created_at=None, decided_at=None, user_id="uid",
    )
    base.update(over)
    return Booking(**base)


def _reply_msg(text="шашлыки", *, markup="booking", sender_id=_BOT_ID, user_id=42):
    from zarya.handlers import _cancel_kb
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    if markup == "booking":
        markup = _cancel_kb(7)
    elif markup == "other":
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="19:00", callback_data="z:slot:friends:123")]])
    m = _msg()
    m.text = text
    m.from_user = SimpleNamespace(id=user_id, full_name="Кто-то")
    m.bot = SimpleNamespace(id=_BOT_ID)
    m.reply_to_message = SimpleNamespace(
        from_user=SimpleNamespace(id=sender_id), reply_markup=markup, edit_text=AsyncMock())
    return m


def test_booking_reply_filter_extracts_id_from_cancel_button():
    from zarya.handlers import _is_booking_reply
    assert _is_booking_reply(_reply_msg()) == {"booking_id": 7}


@pytest.mark.parametrize("kw", [
    {"markup": "other"},          # reply на сообщение со слотами — не бронь
    {"markup": None},             # reply на обычный ответ бота
    {"sender_id": 5},             # reply на сообщение другого человека
    {"text": "/slots"},           # команда
])
def test_booking_reply_filter_ignores_non_booking_replies(kw):
    from zarya.handlers import _is_booking_reply
    assert _is_booking_reply(_reply_msg(**kw)) is False


def test_booking_reply_filter_ignores_plain_message():
    from zarya.handlers import _is_booking_reply
    m = _reply_msg()
    m.reply_to_message = None
    assert _is_booking_reply(m) is False


def test_booking_reply_handler_registered_right_after_purpose_before_slots():
    from zarya import handlers
    order = [h.callback for h in handlers.router.message.handlers]
    i_purpose = order.index(handlers.on_purpose_text)
    i_reply = order.index(handlers.on_booking_reply)
    assert i_reply == i_purpose + 1
    assert i_reply < order.index(handlers.nl_slots) < order.index(handlers.on_unrecognized)


def _patch_reply_deps(b):
    return (
        patch.multiple("zarya.handlers", get_booking=AsyncMock(return_value=b),
                       _owner_user_id=AsyncMock(return_value="uid")),
        patch("zarya.handlers.set_booking_note", AsyncMock(side_effect=lambda bid, note, user_id: _booking_obj(note=note))),
        patch("zarya.handlers.update_linked_title", AsyncMock()),
        patch("zarya.handlers._notify_owner", AsyncMock()),
    )


@pytest.mark.asyncio
async def test_booking_reply_by_requester_sets_note_and_retitles_task():
    from zarya.handlers import on_booking_reply
    m = _reply_msg("шашлыки на даче")
    g, s, u, n = _patch_reply_deps(_booking_obj())
    with g, s as set_note, u as retitle, n as notify:
        await on_booking_reply(m, booking_id=7, role="friend", tg_id=42)
    set_note.assert_awaited_once_with(7, "шашлыки на даче", user_id="uid")
    retitle.assert_awaited_once()
    assert retitle.call_args[0][0].note == "шашлыки на даче"
    edit = m.reply_to_message.edit_text
    assert edit.call_args[0][0] == "✅ пн 14.09 14:00–16:00\n💬 шашлыки на даче"
    assert edit.call_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "z:cx:7"
    m.answer.assert_awaited_once_with("Дописала 💅")
    notify.assert_awaited_once()  # друг правит цель → Кай в курсе
    assert "шашлыки на даче" in notify.call_args[0][0]


@pytest.mark.asyncio
async def test_booking_reply_by_admin_does_not_notify_owner():
    from zarya.handlers import on_booking_reply
    m = _reply_msg("созвон", user_id=1)
    g, s, u, n = _patch_reply_deps(_booking_obj())  # requester — другой человек (42)
    with g, s as set_note, u, n as notify:
        await on_booking_reply(m, booking_id=7, role="admin", tg_id=1)
    set_note.assert_awaited_once_with(7, "созвон", user_id="uid")
    notify.assert_not_awaited()


@pytest.mark.asyncio
async def test_booking_reply_by_stranger_is_refused():
    from zarya.handlers import on_booking_reply
    m = _reply_msg("взлом", user_id=555)
    g, s, u, n = _patch_reply_deps(_booking_obj())
    with g, s as set_note, u as retitle, n as notify:
        await on_booking_reply(m, booking_id=7, role="friend", tg_id=555)
    set_note.assert_not_awaited()
    retitle.assert_not_awaited()
    notify.assert_not_awaited()
    m.reply_to_message.edit_text.assert_not_awaited()
    assert "не твоя" in m.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_booking_reply_on_cancelled_booking_is_refused():
    from zarya.handlers import on_booking_reply
    m = _reply_msg()
    g, s, u, n = _patch_reply_deps(_booking_obj(status="cancelled_by_owner"))
    with g, s as set_note, u, n:
        await on_booking_reply(m, booking_id=7, role="admin", tg_id=1)
    set_note.assert_not_awaited()
    assert "неактуальна" in m.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_booking_reply_truncates_collapses_whitespace_and_escapes_html():
    from zarya.handlers import on_booking_reply
    m = _reply_msg("<b>я\n  и   ты</b> " + "а" * 300)
    g, s, u, n = _patch_reply_deps(_booking_obj())
    with g, s as set_note, u, n:
        await on_booking_reply(m, booking_id=7, role="friend", tg_id=42)
    saved = set_note.call_args[0][1]
    assert len(saved) == 200 and saved.startswith("<b>я и ты</b> а")
    shown = m.reply_to_message.edit_text.call_args[0][0]
    assert "<b>" not in shown and "&lt;b&gt;я и ты&lt;/b&gt;" in shown


@pytest.mark.asyncio
async def test_booking_reply_survives_edit_failure():
    from zarya.handlers import on_booking_reply
    m = _reply_msg()
    m.reply_to_message.edit_text = AsyncMock(side_effect=RuntimeError("message is not modified"))
    g, s, u, n = _patch_reply_deps(_booking_obj())
    with g, s, u, n:
        await on_booking_reply(m, booking_id=7, role="friend", tg_id=42)
    m.answer.assert_awaited_once_with("Дописала 💅")


@pytest.mark.asyncio
async def test_help_mentions_reply_to_booking_for_every_role():
    for role in ("admin", "friend", "guest"):
        m = _msg()
        await cmd_help(m, role=role)
        assert "Ответь на бронь — допишу цель" in m.answer.call_args[0][0]


@pytest.mark.parametrize("role, longest", [("friend", 4), ("admin", 12)])
async def test_only_the_owner_is_offered_a_meeting_longer_than_four_hours(role, longest):
    from unittest.mock import AsyncMock, MagicMock

    from zarya import handlers
    call = MagicMock(data="z:slot:friends:1893456000", answer=AsyncMock())
    call.message.edit_text = AsyncMock()
    await handlers.on_slot(call, role=role)
    rows = call.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
    assert [b.text for row in rows for b in row][-1] == f"{longest} ч"


@pytest.mark.parametrize("text, day_delta, hm, hours, note", [
    ("встреча с Тучкой завтра с 22 до послезавтра 22", 1, (22, 0), 24.0, "встреча с Тучкой"),
    ("завтра с 22:30 до 10 послезавтра дача", 1, (22, 30), 11.5, "дача"),
    ("завтра в 22 на сутки дача", 1, (22, 0), 24.0, "дача"),
    ("в субботу с 12 до понедельника 12 дача", 2, (12, 0), 48.0, "дача"),
])
def test_the_owner_books_over_days(text, day_delta, hm, hours, note):
    from zarya.formatting import OWNER_MAX_HOURS, parse_quick_booking
    today = date(2026, 10, 29)                 # Thursday
    q = parse_quick_booking(text, today, OWNER_MAX_HOURS)
    assert (q.day, (q.hour, q.minute), q.hours, q.note) == (today + timedelta(days=day_delta), hm, hours, note)
    if hours > 12:
        assert parse_quick_booking(text, today) is None      # a friend cannot take a whole day


_WAS = datetime(2026, 12, 30, 19, 0, tzinfo=UTC)          # Wednesday 22:00 in Moscow, a day long
_TUE = date(2026, 12, 29)


@pytest.mark.parametrize("words, start, hours", [
    ("перенеси на сегодня до завтра", "29.12 22:00", 24),
    ("перенеси на сегодня", "29.12 22:00", 24),
    ("Перенеси на пятницу в 19", "01.01 19:00", 24),
    ("передвинь на 20:00", None, None),                    # «на 20:00» alone is not read: nothing is guessed
    ("передвинь в 20:00", "30.12 20:00", 24),
    ("перенеси на завтра с 18 до 23", "30.12 18:00", 5),
    ("перенеси на сегодня с 21 до завтра до 12", "29.12 21:00", 15),
    ("перенеси на сегодня до завтра до 12", "29.12 22:00", 14),
    ("перенеси на 02.01 в 15", "02.01 15:00", 24),
    ("перенеси", None, None),
    ("перенеси на 5 января в 19", None, None),
    ("перенеси на следующую пятницу", None, None),
])
def test_a_booking_is_moved_by_words(words, start, hours):
    from zarya.formatting import MSK, OWNER_MAX_HOURS, parse_move
    got = parse_move(words, _TUE, _WAS, 24, OWNER_MAX_HOURS)
    assert (got and (got[0].astimezone(MSK).strftime("%d.%m %H:%M"), got[1])) == (start and (start, hours))


@pytest.mark.parametrize("words, move, cancel", [
    ("перенеси на завтра", True, False), ("сдвинь на вечер", True, False), ("отмени", False, True), ("отмени бронь", False, True),
    ("шашлыки", False, False), ("отмена свадьбы, поминки", False, False), ("перенос шкафа", False, False), ("принести торт", False, False),
])
def test_a_command_is_told_from_what_the_meeting_is_for(words, move, cancel):
    from zarya.formatting import wants_cancel, wants_move
    assert (wants_move(words), wants_cancel(words)) == (move, cancel)


@pytest.mark.asyncio
@pytest.mark.parametrize("role, words, moves", [
    ("admin", "перенеси на завтра", True), ("admin", "перенеси", False), ("friend", "перенеси на завтра", False), ("admin", "отмени", False)])
async def test_a_command_under_a_booking_never_becomes_its_note(role, words, moves):
    from zarya.handlers import on_booking_reply
    m = _reply_msg(words)
    b = _booking_obj(note="шашлыки")
    g, s, u, n = _patch_reply_deps(b)
    with g, s as set_note, u, n, patch("zarya.handlers.busy_intervals", AsyncMock(return_value=[])), \
            patch("zarya.handlers.reschedule_booking", AsyncMock(return_value=b)) as move, \
            patch("zarya.handlers.update_linked_time", AsyncMock()) as retime, patch("zarya.handlers.scheduler.schedule") as arm, \
            patch("core.booking.owner_cancel.notify_friend", AsyncMock()) as told:
        await on_booking_reply(m, booking_id=7, role=role, tg_id=42)
    set_note.assert_not_awaited()
    assert move.await_count == retime.await_count == arm.call_count == told.await_count == int(moves)
    assert m.answer.call_args[0][0].startswith("Перенесла") is moves
    if moves:
        assert "💬 шашлыки" in m.reply_to_message.edit_text.call_args[0][0]
