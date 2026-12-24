"""#361: висящее превью работы не забирает чужое сообщение, в котором есть слово про дату."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana.handlers import work_preview as wp

PENDING = {"title": "написать пост", "_slug": "s1", "msg_id": 5, "chat_id": 1}


async def _send(text: str, **kw):
    message = MagicMock()
    message.from_user.id = 9361
    message.text = text
    message.answer = AsyncMock()
    message.bot.edit_message_text = AsyncMock()
    ask = AsyncMock()
    parse = AsyncMock(return_value={"deadline": "2030-01-01T10:00"})
    with patch.object(wp, "_pending_get", MagicMock(return_value=dict(PENDING))), \
         patch.object(wp, "_pending_set", MagicMock()), \
         patch.object(wp, "drop_pending", MagicMock()) as drop, \
         patch.object(wp, "_parse_clarification", parse), \
         patch.object(wp, "get_effective_tz", AsyncMock(return_value=(3, "МСК"))), \
         patch.object(wp, "_format_preview", MagicMock(return_value="x")), \
         patch("arcana.handlers.intent_resolve.ask_clarify_or_new", ask):
        handled = await wp.handle_work_clarification(message, **kw)
    return handled, ask, parse, drop


@pytest.mark.parametrize("text", ["что у меня сегодня", "какие расклады завтра?", "сколько заработала сегодня",
                                  "покажи работы на неделе"])
async def test_a_question_goes_to_the_router_and_the_preview_stays(text):
    handled, ask, parse, drop = await _send(text)
    assert handled is False
    parse.assert_not_awaited(), drop.assert_not_called(), ask.assert_not_awaited()


async def test_a_new_command_with_a_date_is_asked_about():
    handled, ask, parse, _ = await _send("сделать расклад клиенту завтра")
    assert handled is True
    ask.assert_awaited_once()
    parse.assert_not_awaited()


async def test_the_answer_it_is_a_clarification_is_not_asked_again():
    handled, ask, parse, _ = await _send("сделать расклад клиенту завтра", confirmed=True)
    assert handled is True
    ask.assert_not_awaited()
    parse.assert_awaited_once()


@pytest.mark.parametrize("text", ["завтра", "в 10:00", "напомни в пятницу", "через 2 дня", "давай на неделе"])
async def test_plain_clarifications_still_apply(text):
    handled, ask, parse, _ = await _send(text)
    assert handled is True
    parse.assert_awaited_once()
    ask.assert_not_awaited()


def test_the_keep_button_passes_the_answer_on():
    import inspect

    from arcana.handlers import intent_resolve
    assert "confirmed=True" in inspect.getsource(intent_resolve.cb_clarify_keep)
