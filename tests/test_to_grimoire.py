"""«это надо в гримуар» называет место: в гримуар идут слова, о которых спросили, а не сам ответ."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana.handlers import intent_resolve as ir
from core import pending_kv

UID, OWNER = 700100, "owner-1"
WORDS = "чистка комнаты https://example.org/5581"


def _msg(text="", reply=None):
    m = MagicMock()
    m.text, m.caption, m.reply_to_message = text, None, reply
    m.from_user = SimpleNamespace(id=UID)
    m.answer = AsyncMock()
    return m


def _buttons(msg):
    return {b.text: b.callback_data for row in msg.answer.await_args.kwargs["reply_markup"].inline_keyboard for b in row}


@pytest.fixture
def add():
    pending_kv.delete(UID, ir._ASKED_ABOUT)
    with patch("arcana.handlers.grimoire.handle_grimoire_add", AsyncMock()) as made, patch("core.utils.react", AsyncMock()):
        yield made
    pending_kv.delete(UID, ir._ASKED_ABOUT)


@pytest.mark.parametrize("ask", [ir.ask_ritual_disambiguation, ir.ask_practice_or_nexus, ir.send_nexus_redirect])
async def test_an_answer_in_words_writes_what_was_asked_about(add, ask):
    await ask(_msg(WORDS), WORDS, OWNER)
    bot = SimpleNamespace(from_user=SimpleNamespace(is_bot=True), text="🤔 Это надо запланировать или уже сделала?", caption=None)
    assert await ir.handle_to_grimoire(_msg(reply=bot), "это надо в гримуар", OWNER)
    assert add.await_args.args[1:] == (WORDS, OWNER)


@pytest.mark.parametrize("ask", [ir.ask_ritual_disambiguation, ir.ask_practice_or_nexus, ir.send_nexus_redirect])
async def test_the_button_writes_once(add, ask):
    msg = _msg(WORDS)
    await ask(msg, WORDS, OWNER)
    call = MagicMock(data=_buttons(msg)["📖 В гримуар"], from_user=SimpleNamespace(id=UID), answer=AsyncMock())
    call.message.answer, call.message.edit_reply_markup = AsyncMock(), AsyncMock()
    with patch.object(ir, "message_as_actor", lambda c: c.message):
        await ir.cb_to_grimoire(call)
        await ir.cb_to_grimoire(call)
    add.assert_awaited_once()
    assert add.await_args.args[1:] == (WORDS, OWNER)
    call.message.answer.assert_awaited_once()             # the second press is told, not silent


async def test_a_reply_to_her_own_message_takes_that_message(add):
    await ir.send_nexus_redirect(_msg("другое"), "другое", OWNER)
    own = SimpleNamespace(from_user=SimpleNamespace(is_bot=False), text=WORDS, caption=None)
    assert await ir.handle_to_grimoire(_msg(reply=own), "в гримуар", OWNER)
    assert add.await_args.args[1] == WORDS


async def test_nothing_was_asked_the_bot_says_what_it_needs(add):
    msg = _msg()
    assert await ir.handle_to_grimoire(msg, "запиши это в гримуар", OWNER)
    add.assert_not_awaited()
    msg.answer.assert_awaited_once()


@pytest.mark.parametrize("text", ["запиши в гримуар: полынь от дурных снов", "что у меня в гримуаре", "полынь в гримуар", "ритуал на удачу", ""])
async def test_a_message_with_words_of_its_own_goes_as_before(add, text):
    assert await ir.handle_to_grimoire(_msg(), text, OWNER) is False
