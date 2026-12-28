"""#377 stage 4: what the list handlers of the two bots do today, pinned before anything moves to core/.
Made-up names."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import arcana.deeds.supplies as supply_deeds
from arcana.handlers import lists as arcana
from nexus.handlers import lists as nexus

ITEMS = [
    {"id": "1", "name": "Корм", "type": "🛒 Покупки", "status": "Not started", "category": "🐾 Коты"},
    {"id": "2", "name": "Свеча", "type": "📋 Чеклист", "status": "Not started", "group": "Алтарь"},
    {"id": "3", "name": "Мел", "type": "📋 Чеклист", "status": "Done", "group": "Алтарь"},
    {"id": "4", "name": "Соль", "type": "📦 Инвентарь", "status": "Not started", "category": "💳 Прочее",
     "quantity": 2, "expiry": "2031-03-01"},
]


def test_the_whole_list_is_drawn_by_one_function():
    assert nexus._build_list_text_and_buttons is arcana._build_list_text_and_buttons
    text, buttons = nexus._build_list_text_and_buttons(ITEMS, {"1"}, "Список")
    assert "✅ Корм · 🐾" in text and "📋 Алтарь</b> (1/2)" in text and "Соль × 2 · до 2031-03-01 · 💳" in text
    assert [row[0].callback_data for row in buttons] == ["lt_1", "lt_2", "lt_checkout"]


def test_other_is_arcanas_own_category_only_in_arcana():
    assert arcana._ARCANA_CATS_SET - nexus._ARCANA_CATS_SET == {"💳 Прочее"}
    assert nexus._ARCANA_CATS_SET < arcana._ARCANA_CATS_SET


def _through(add):
    """The practice adds through arcana.deeds.supplies: the same mock sees its items."""
    async def record(user_id, items):
        await add(items)
        return [("9", 1)] * len(items)
    return record


async def _buy(module, parsed):
    msg = MagicMock()
    msg.text, msg.answer = "купить соль", AsyncMock()
    add = AsyncMock(return_value=[{"id": "9", "name": "Соль", "category": parsed.get("category") or ""}])
    with patch.object(module, "parse_buy_text", AsyncMock(return_value=[dict(parsed)])), \
         patch.object(module._repo, "search_memory_categories", AsyncMock(return_value={})) as hints, \
         patch.object(module._repo, "get", AsyncMock(return_value=[])), \
         patch.object(module._repo, "add", add), \
         patch.object(supply_deeds._repo, "record", _through(add)), \
         patch("core.message_pages.save_message_page", AsyncMock()):
        if module is nexus:
            with patch.object(nexus, "react", AsyncMock()):
                await module.handle_list_buy(msg, {"text": msg.text}, user_id="u1")
        else:
            await module.handle_list_buy(msg, {"text": msg.text}, user_id="u1")
    return add, hints, msg


@pytest.mark.asyncio
async def test_a_purchase_without_a_category_gets_a_different_default():
    add, _, _ = await _buy(nexus, {"name": "Соль"})
    assert add.await_args.args[0][0]["category"] == "💳 Прочее"
    add, _, _ = await _buy(arcana, {"name": "Соль"})
    assert add.await_args.args[0][0]["category"] == "🕯️ Расходники"


@pytest.mark.asyncio
async def test_both_ask_memory_for_hints_as_the_owner():
    _, ours, _ = await _buy(nexus, {"name": "Соль"})
    _, theirs, _ = await _buy(arcana, {"name": "Соль"})
    assert ours.await_args.args == theirs.await_args.args == (["соль"], "u1")


@pytest.mark.asyncio
async def test_each_bot_sends_the_other_ones_things_away():
    add, _, msg = await _buy(nexus, {"name": "Свеча", "category": "🕯️ Расходники"})
    add.assert_not_awaited()
    assert "к Аркане" in msg.answer.await_args.args[0]
    add, _, msg = await _buy(arcana, {"name": "Корм", "category": "🐾 Коты"})
    add.assert_not_awaited()
    assert "к Nexus" in msg.answer.await_args.args[0]
