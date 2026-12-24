"""#492: об отдельных записях Claude бот не пишет, Память приходит одним беззвучным сообщением на пачку изменений."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from core import bot_notify, mcp_ideas, mcp_lists, mcp_memory, obraz_write, pending_kv

TG = 49201
UNDO = "mcp_mem_undo:"


@pytest.fixture
def api(monkeypatch):
    """Telegram подменён на уровне одного вызова Bot API; сообщения получают номера 100, 101, …"""
    calls: list = []

    async def post(url: str, payload: dict):
        calls.append((url.rsplit("/", 1)[1], payload))
        return {"message_id": 99 + sum(1 for m, _ in calls if m == "sendMessage")}

    monkeypatch.setattr(bot_notify, "_post", post)
    monkeypatch.setattr(bot_notify, "_token_for", lambda bot: "test-token")
    pending_kv.delete(TG, "notify_batch:nexus")
    yield calls
    pending_kv.delete(TG, "notify_batch:nexus")


async def _remember(n: int, fact: str) -> None:
    note = mcp_memory.chat_text(fact, "я", "active")
    assert await bot_notify.notify_user(TG, note, "nexus", reply_markup=mcp_memory.undo_keyboard(n))


@pytest.mark.parametrize("text", [
    obraz_write.chat_text("wishlist_add", "Шарф"), obraz_write.undo_chat_text("wishlist_add"),
    mcp_lists.chat_text(["лампа"]), mcp_lists.chat_text(["лампа"], shopping=True), mcp_lists.chat_text(["свеча"], arcana=True),
    mcp_lists.undo_chat_text(1, 0), mcp_ideas.chat_text("идея"), mcp_ideas.undo_chat_text(1), mcp_memory.undo_chat_text(1),
])
async def test_single_records_send_nothing(api, text):
    assert await bot_notify.notify_user(TG, text, "nexus", reply_markup=mcp_lists.undo_keyboard(1)) is True
    assert api == []


async def test_a_batch_is_one_silent_message_with_an_undo_per_record(api):
    await _remember(1, "Тучка любит коробки")
    await _remember(2, "Пончик спит днём")
    await _remember(3, "Рыжик пьёт из крана")

    assert [m for m, _ in api] == ["sendMessage", "editMessageText", "editMessageText"]
    first, last = api[0][1], api[-1][1]
    assert first["disable_notification"] is True
    assert first["reply_markup"]["inline_keyboard"] == [[{"text": "↩️ Отменить", "callback_data": f"{UNDO}1"}]]
    assert last["message_id"] == 100
    assert last["text"].startswith("1. 🧠 ") and "3. " in last["text"] and "Рыжик" in last["text"]
    assert [b["callback_data"] for row in last["reply_markup"]["inline_keyboard"] for b in row] == [f"{UNDO}{n}" for n in (1, 2, 3)]


async def test_a_later_change_opens_a_new_batch(api, monkeypatch):
    await _remember(1, "Тучка любит коробки")
    monkeypatch.setattr(bot_notify, "BATCH_WINDOW_SEC", -1)
    await _remember(2, "Пончик спит днём")
    assert [m for m, _ in api] == ["sendMessage", "sendMessage"]


async def test_a_message_that_cannot_be_edited_is_replaced_by_a_new_one(api, monkeypatch):
    await _remember(1, "Тучка любит коробки")

    async def post(url: str, payload: dict):
        api.append((url.rsplit("/", 1)[1], payload))
        return None if url.endswith("editMessageText") else {"message_id": 200}

    monkeypatch.setattr(bot_notify, "_post", post)
    await _remember(2, "Пончик спит днём")
    assert [m for m, _ in api] == ["sendMessage", "editMessageText", "sendMessage"]
    assert api[-1][1]["text"].startswith("🧠 ")


async def test_undo_of_one_record_keeps_the_others_undoable(api, monkeypatch):
    from core import user_manager
    from nexus.handlers import memory as handlers

    await _remember(1, "Тучка любит коробки")
    await _remember(2, "Пончик спит днём")
    monkeypatch.setattr(user_manager, "get_user_id", AsyncMock(return_value="quiet-test"))
    monkeypatch.setattr(mcp_memory, "undo_write", AsyncMock(return_value={"outcome": "undone", "memory_id": 5}))
    monkeypatch.setattr(mcp_memory, "send_alert", AsyncMock())
    call = MagicMock()
    call.data, call.from_user.id = f"{UNDO}1", TG
    call.answer, call.message.edit_text = AsyncMock(), AsyncMock()

    await handlers.cb_mcp_mem_undo(call)

    text = call.message.edit_text.await_args.args[0]
    markup = call.message.edit_text.await_args.kwargs["reply_markup"]
    assert "отменено" in text.split("\n")[0] and "отменено" not in text.split("\n")[1]
    assert [b.callback_data for row in markup.inline_keyboard for b in row] == [f"{UNDO}2"]
    await _remember(3, "Рыжик пьёт из крана")                                # отменённое не оживает
    assert [b["callback_data"] for row in api[-1][1]["reply_markup"]["inline_keyboard"] for b in row] == [f"{UNDO}2", f"{UNDO}3"]
