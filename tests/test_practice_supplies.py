"""Purchases and stock of the practice as actions behind the door (ADR-0083): add once, «Вернуть», the owner."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text

from core.arcana_gate import supplies
from core.db import get_engine

OWNER, OTHER = "test-supply-owner", "test-supply-other"


@pytest.fixture(autouse=True)
def _clean():
    yield
    with get_engine().begin() as c:
        for table in ("practice_writes", "arcana_inventory"):
            c.execute(text("DELETE FROM %s WHERE user_id IN (:a, :b)" % table), {"a": OWNER, "b": OTHER})


def rows(owner=OWNER):
    with get_engine().connect() as c:
        return c.execute(text("SELECT name, list_type, status, quantity FROM arcana_inventory WHERE user_id = :u ORDER BY id"),
                         {"u": owner}).all()


def buy(*names, user_id=OWNER):
    return supplies.add(user_id, supplies.PURCHASES, [{"name": n, "category": "🕯️ Расходники"} for n in names])


async def test_added_once_and_in_the_right_list():
    a, b = await asyncio.gather(buy("свечи", "ладан"), buy("Свечи"))
    outcomes = sorted(x.outcome for x in a + b)
    assert outcomes == ["already", "recorded", "recorded"] and len(rows()) == 2
    stock = await supplies.add(OWNER, supplies.STOCK, [{"name": "свечи", "quantity": 3}])
    assert stock[0].outcome == "recorded" and {r.list_type for r in rows()} == {"покупки", "инвентарь"}
    more = await supplies.add(OWNER, supplies.STOCK, [{"name": "свечи", "quantity": 5}])
    assert more[0].outcome == "recorded"                       # another amount is another record


async def test_nothing_without_an_owner_or_for_another_list():
    assert await buy("свечи", user_id="") == []
    assert await supplies.add(OWNER, "📋 Чеклист", [{"name": "свечи"}]) == []


async def test_one_message_is_taken_back_whole_and_only_by_the_owner():
    done = await buy("свечи", "ладан")
    ids = [a.write_id for a in done]
    assert await supplies.undo(OTHER, min(ids), max(ids)) == "not_found"
    assert await supplies.undo("", min(ids), max(ids)) == "not_found"
    assert await supplies.undo(OWNER, min(ids), max(ids)) == "undone"
    assert [r.status for r in rows()] == ["archived", "archived"]
    assert await supplies.undo(OWNER, min(ids), max(ids)) == "already_undone"
    assert (await buy("свечи"))[0].outcome == "recorded"


async def test_a_bought_item_stays():
    done = await buy("свечи")
    with get_engine().begin() as c:
        c.execute(text("UPDATE arcana_inventory SET status = 'done' WHERE id = :i"), {"i": int(done[0].item_id)})
    assert await supplies.undo(OWNER, done[0].write_id, done[0].write_id) == "changed" and rows()[0].status == "done"


async def test_the_bot_offers_the_button_and_it_works():
    from arcana.handlers import lists as bot
    bot_done = await supplies.add(OWNER, supplies.STOCK, [{"name": "колода"}])
    query = MagicMock(data=bot._back([bot_done[0].write_id]).inline_keyboard[0][0].callback_data, answer=AsyncMock(),
                      message=MagicMock(edit_text=AsyncMock()))
    await bot.cb_supply_undo(query, user_id=OWNER)
    assert rows()[0].status == "archived"
    query.message.edit_text.assert_awaited_once()
