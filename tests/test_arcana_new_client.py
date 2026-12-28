"""A name with no card: the bot asks «Завести клиента?», holds what it read, and writes it after the answer."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana import pending_new_client as held_store
from arcana.deeds import clients as deeds
from arcana.handlers import new_client
from core.arcana_gate import clients as clients_gate

OWNER = "u-new-client"


def _msg(uid: int = 42):
    m = MagicMock()
    m.from_user.id = uid
    m.chat.id = 1
    m.answer = AsyncMock(return_value=MagicMock(message_id=7, chat=MagicMock(id=1)))
    m.edit_reply_markup = AsyncMock()
    return m


def _press(data: str, uid: int = 42):
    call = MagicMock()
    call.data = data
    call.from_user.id = uid
    call.answer = AsyncMock()
    call.message = _msg(uid)
    return call


def _card(name: str, id_: str = "5", type_code: str = "paid"):
    card = MagicMock(id=id_, type_code=type_code)
    card.name = name
    return card


def _buttons(message) -> list:
    return [b for row in message.answer.await_args.kwargs["reply_markup"].inline_keyboard for b in row]


@pytest.mark.asyncio
async def test_unknown_name_is_asked_and_nothing_is_created():
    msg, create = _msg(), AsyncMock()
    with patch.object(clients_gate, "find", AsyncMock(return_value=None)), \
         patch.object(clients_gate, "similar", AsyncMock(return_value=[_card("Тестана")])), \
         patch.object(clients_gate, "create", create):
        got = await new_client.known_or_ask(msg, "Тестане", user_id=OWNER, kind="ritual", payload={"data": {}, "text": "т"})
    assert got is None
    create.assert_not_awaited()
    assert "Завести клиента?" in msg.answer.await_args.args[0]
    buttons = _buttons(msg)
    assert buttons[0].text == "👤 Тестана"                                   # the similar name goes first
    assert [b.callback_data.split(":")[1] for b in buttons] == ["use", "paid", "free", "self", "no"]
    assert all(len(b.callback_data.encode()) <= 64 for b in buttons)


@pytest.mark.asyncio
async def test_known_name_is_not_asked():
    msg = _msg()
    with patch.object(clients_gate, "find", AsyncMock(return_value=_card("Тестана"))):
        assert await new_client.known_or_ask(msg, "Тестана", user_id=OWNER, kind="work", payload={}) == "5"
    msg.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_similar_names():
    cards = [_card("Тестана", "1"), _card("Пробий", "2"), _card("Тестана", "3", "self")]
    with patch.object(deeds._repo, "list_all", AsyncMock(return_value=cards)):
        assert [c.id for c in await deeds.similar(OWNER, "Тестане")] == ["1"]        # a case ending
        assert [c.id for c in await deeds.similar(OWNER, "Тестана Пробная")] == ["1"]
        assert await deeds.similar(OWNER, "Мельхиор") == []
        assert await deeds.similar("", "Тестана") == []


async def _hold(kind: str = "ritual") -> str:
    msg = _msg()
    with patch.object(clients_gate, "similar", AsyncMock(return_value=[])):
        await new_client.ask(msg, "Тестана", user_id=OWNER, kind=kind, payload={"data": {"name": "р"}, "text": "т"})
    return _buttons(msg)[0].callback_data.split(":")[2]


@pytest.mark.asyncio
async def test_answer_creates_the_card_and_writes_what_was_read():
    slug = await _hold()
    ritual = AsyncMock(return_value=True)
    with patch.object(clients_gate, "create", AsyncMock(return_value=("recorded", "9", 3))) as create, \
         patch.object(new_client, "save_message_page", AsyncMock()), \
         patch("arcana.handlers.rituals.handle_add_ritual", ritual):
        await new_client.cb_new_client(_press(f"ncl:paid:{slug}"))
        await new_client.cb_new_client(_press(f"ncl:paid:{slug}"))              # a second press does nothing
    create.assert_awaited_once()
    ritual.assert_awaited_once()
    kwargs = ritual.await_args.kwargs
    assert (kwargs["parsed"], kwargs["chosen"]) == ({"name": "р"}, ("9", "Тестана"))
    assert held_store.claim(slug, 42) is None


@pytest.mark.asyncio
async def test_a_failed_write_keeps_the_record():
    slug = await _hold()
    with patch.object(new_client, "resolve_self_client", AsyncMock(return_value="s")), \
         patch("arcana.handlers.rituals.handle_add_ritual", AsyncMock(side_effect=RuntimeError("down"))):
        await new_client.cb_new_client(_press(f"ncl:self:{slug}"))
    assert held_store.claim(slug, 42)["name"] == "Тестана"
    held_store.drop(slug)


@pytest.mark.asyncio
async def test_another_account_cannot_take_the_record_and_cancel_drops_it():
    slug = await _hold()
    await new_client.cb_new_client(_press(f"ncl:no:{slug}", uid=43))
    with patch.object(clients_gate, "create", AsyncMock()) as create:
        await new_client.cb_new_client(_press(f"ncl:no:{slug}"))
    create.assert_not_awaited()
    assert held_store.claim(slug, 42) is None


@pytest.mark.asyncio
async def test_work_preview_waits_for_the_answer():
    from arcana.handlers import work_preview as wp
    slug = await _hold("work")
    show = AsyncMock()
    with patch.object(clients_gate, "get", AsyncMock(return_value=_card("Пробий", "4"))), \
         patch.object(wp, "show_preview", show):
        await new_client.cb_new_client(_press(f"ncl:use:{slug}:4"))
    data = show.await_args.args[1]
    assert (data["client_id"], data["client_name"], data["user_id"]) == ("4", "Пробий", OWNER)


@pytest.mark.asyncio
async def test_reply_with_a_new_name_is_not_written_by_itself():
    import core.reply_update as ru
    with patch.object(clients_gate, "find", AsyncMock(return_value=None)), \
         patch.object(clients_gate, "create", AsyncMock()) as create:
        applied = await ru.apply_updates(page_id="1", page_type="session", db_id=None,
                                         updates={"client_name": "Тестана"}, user_id=OWNER)
    assert applied == {ru.NEW_CLIENT: "Тестана"}
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_record_keeps_the_day_it_was_said():
    from datetime import datetime, timezone
    slug = await _hold()
    ritual = AsyncMock(return_value=True)
    with patch.object(new_client, "resolve_self_client", AsyncMock(return_value="s")), \
         patch("arcana.handlers.rituals.handle_add_ritual", ritual):
        held = held_store.claim(slug, 42)
        held_store.release(slug)
        await new_client.cb_new_client(_press(f"ncl:self:{slug}"))
    assert ritual.await_args.kwargs["at"] == datetime.fromisoformat(held["at"])


@pytest.mark.asyncio
async def test_a_repeat_after_a_partial_failure_still_holds_the_rest():
    from datetime import timedelta, timezone
    from arcana.handlers import sessions as sess
    items = [{"question": "раз", "cards": ["шут"]}, {"question": "два", "cards": ["маг"]}]
    msg = _msg()
    msg.text = "сессия"
    save = AsyncMock(side_effect=[MagicMock(outcome=sess.sessions_gate.ALREADY), RuntimeError("down")])
    with patch.object(sess.sessions_gate, "save", save), \
         patch.object(sess, "ask_claude", AsyncMock(return_value="<p>т</p>")), \
         patch.object(sess, "_make_triplet_summary", AsyncMock(return_value="")), \
         patch.object(sess, "_rag_voice_block", AsyncMock(return_value="")), \
         patch.object(sess, "_rag_index_batch_safe", AsyncMock()), \
         patch.object(sess, "_resolve_category", AsyncMock(return_value=(None, ""))), \
         patch.object(sess._repo, "prev_for_client", AsyncMock(return_value=[])), \
         patch.object(sess._repo, "session_group_exists", AsyncMock(return_value=False)), \
         patch.object(sess._repo, "group_subject_id", AsyncMock(return_value=None)):
        written = await sess._handle_multi_session(
            msg, {"session_name": "Тема"}, items, timezone(timedelta(hours=3)), 3.0, OWNER,
            forced_client_id="7", forced_client_name="Тестана",
        )
    assert written is False
