"""«Пересчитать бюджет» без открытой настройки берёт владельца из нажатия (#535)."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import nexus.handlers.finance  # noqa: F401 — first: it imports its parts
from nexus.handlers import finance, finance_budget_setup


@pytest.mark.asyncio
@pytest.mark.parametrize("state,expected", [(None, "owner-1"), ({"notion_uid": "owner-2"}, "owner-2")])
async def test_recalc_keeps_the_owner(state, expected):
    saved = {}
    call = MagicMock()
    call.from_user.id = 1
    call.answer = AsyncMock()
    with patch.object(finance_budget_setup, "_budget_get", return_value=state), \
         patch.object(finance_budget_setup, "_budget_set", lambda uid, s: saved.update(s)), \
         patch.object(finance, "_run_budget_analysis", AsyncMock()):
        await finance_budget_setup.on_budget_recalc_full(call, user_id="owner-1")
    assert saved["notion_uid"] == expected
