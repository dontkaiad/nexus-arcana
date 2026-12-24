"""Nexus and Arcana answer in private chats only (core/middleware.py:WhitelistMiddleware)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from aiogram import Dispatcher

from core.middleware import WhitelistMiddleware


@pytest.mark.parametrize("chat_type", ["group", "supergroup", "channel"])
@pytest.mark.parametrize("button", [False, True])
@pytest.mark.parametrize("tg_id", [1001, 999])
async def test_silent_outside_private_chat(chat_type, button, tg_id):
    chat = SimpleNamespace(type=chat_type)
    answer = AsyncMock()
    event = SimpleNamespace(message=SimpleNamespace(chat=chat), answer=answer) if button \
        else SimpleNamespace(chat=chat, answer=answer)
    handler = AsyncMock()
    user = SimpleNamespace(id=tg_id, username="x", first_name="x", last_name="")
    with patch("core.middleware.config.allowed_ids", [1001]):
        await WhitelistMiddleware()(handler, event, {"event_from_user": user})
    handler.assert_not_awaited()
    answer.assert_not_awaited()


async def test_private_chat_passes():
    handler = AsyncMock()
    event = SimpleNamespace(chat=SimpleNamespace(type="private"), answer=AsyncMock())
    with patch("core.middleware.config.allowed_ids", [1001]), \
         patch("core.user_manager.get_user", AsyncMock(return_value={"user_id": "u", "permissions": {}})):
        await WhitelistMiddleware()(handler, event, {"event_from_user": SimpleNamespace(id=1001)})
    handler.assert_awaited_once()


def test_both_bots_use_the_gate():
    from arcana.bot import create_dp_and_bot
    from nexus.nexus_bot import dp as nexus_dp

    # the module routers attach to one dispatcher per process and another file may have done it already
    with patch("arcana.bot.config.arcana.tg_token", "123456:TESTTOKENNOTREAL_abcdefghijklmnopqrstuv"), \
         patch.object(Dispatcher, "include_router"):
        arcana_dp, _ = create_dp_and_bot()
    for dp in (arcana_dp, nexus_dp):
        for observer in (dp.message, dp.callback_query):
            assert any(isinstance(m, WhitelistMiddleware) for m in observer.middleware)
