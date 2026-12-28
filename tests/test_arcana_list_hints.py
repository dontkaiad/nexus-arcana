"""#377: Arcana asks for category hints from the owner's memory, as Nexus does; without an owner there were none."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch


async def test_the_hints_are_asked_for_the_owner():
    from arcana.handlers import lists

    message = MagicMock()
    message.answer = AsyncMock()
    hints = AsyncMock(return_value={})
    with patch.object(lists._repo, "search_memory_categories", hints), \
         patch.object(lists, "parse_buy_text", AsyncMock(return_value=[])):
        await lists.handle_list_buy(message, {"text": "купить свечи"}, user_id="u")

    hints.assert_awaited_once_with(["свечи"], "u")
