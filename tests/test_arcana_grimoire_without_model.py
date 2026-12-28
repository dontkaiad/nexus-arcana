"""With the model down an explicit «в гримуар: …» is written by code; everything else waits as before (ADR-0083)."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana.handlers import grimoire
from core import llm_health
from core.claude_client import LLMUnavailable

OWNER = "u-grim-offline"


def _msg(text: str):
    m = MagicMock()
    m.from_user.id = 42
    m.text = text
    m.caption = None
    m.photo = None
    m.reply_to_message = None
    m.answer = AsyncMock()
    return m


@pytest.mark.parametrize("text,words", [
    ("в гримуар: рецепт масла защиты", "рецепт масла защиты"),
    ("Запиши в гримуар — заговор на доход", "заговор на доход"),
    ("в гримуар:", ""),
    ("открой гримуар: любовь", ""),
    ("это надо в гримуар", ""),
])
def test_what_counts_as_said_outright(text, words):
    assert grimoire.said_to_grimoire(text) == words


@pytest.mark.asyncio
async def test_written_as_is_with_undo():
    msg = _msg("в гримуар: рецепт масла защиты")
    with patch.object(grimoire, "ask_claude", AsyncMock(side_effect=LLMUnavailable("api", 500))):
        await grimoire.handle_grimoire_add(msg, msg.text, OWNER)
    reply = msg.answer.await_args.args[0]
    assert "Записано в гримуар" in reply and "ИИ недоступен" in reply
    back = msg.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert back.callback_data.startswith("grim_undo:")
    found = await grimoire.arcana_gate.gateway().grimoire_find(OWNER)
    assert [(e.title, e.text) for e in found] == [("рецепт масла защиты", "рецепт масла защиты")]


@pytest.mark.asyncio
async def test_a_guess_of_the_router_is_not_written():
    msg, save = _msg("новый рецепт масла"), AsyncMock()
    with patch.object(grimoire, "ask_claude", AsyncMock(side_effect=LLMUnavailable("api", 500))), \
         patch.object(grimoire, "_save_entry", save):
        await grimoire.handle_grimoire_add(msg, msg.text, OWNER)
    save.assert_not_awaited()
    assert msg.answer.await_args.args[0] == llm_health.UNAVAILABLE_REPLY


@pytest.mark.asyncio
async def test_the_router_down_still_reaches_the_grimoire():
    from arcana.handlers import base
    msg, write = _msg("в гримуар: тест"), AsyncMock()
    with patch.object(base, "ask_claude", AsyncMock(side_effect=LLMUnavailable("api", 500))), \
         patch.object(base, "react", AsyncMock()), \
         patch("core.preprocess.normalize_text", AsyncMock(return_value=msg.text)), \
         patch.object(grimoire, "write_without_model", write):
        await base.route_message(msg, user_id=OWNER)
    assert write.await_args.args[1:] == ("тест", OWNER)
