"""Clients as actions behind the door (ADR-0083): create once, change, «Вернуть», the owner."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text

from core.arcana_gate import clients
from core.db import get_engine

OWNER, OTHER = "test-client-owner", "test-client-other"


@pytest.fixture(autouse=True)
def _clean():
    yield
    with get_engine().begin() as c:
        for table in ("practice_writes", "works", "clients"):
            c.execute(text("DELETE FROM %s WHERE user_id IN (:a, :b)" % table), {"a": OWNER, "b": OTHER})


def rows(owner=OWNER):
    with get_engine().connect() as c:
        return c.execute(text("SELECT id, name, contact, request FROM clients WHERE user_id = :u"), {"u": owner}).all()


def create(user_id=OWNER, name="Тучка", **more):
    return clients.create(user_id, name=name, **more)


async def test_created_once_and_found_only_by_the_owner():
    a, b = await asyncio.gather(create(), create(name="тучка"))
    assert sorted([a[0], b[0]]) == ["already", "recorded"] and a[1] == b[1] and len(rows()) == 1
    assert (await clients.find(OWNER, "Тучк")).id == a[1]
    assert await clients.find(OTHER, "Тучка") is None and await clients.get(OTHER, a[1]) is None
    assert await create(user_id="") == ("no_owner", "", 0)


async def test_change_and_back():
    _, client_id, _ = await create(contact="почта")
    assert await clients.change(OTHER, client_id, contact="чужое") == (False, 0)
    saved, write_id = await clients.change(OWNER, client_id, contact="телефон", request="расклад на год")
    assert saved and write_id
    assert await clients.change(OWNER, client_id, contact="телефон") == (True, 0)
    assert (await clients.undo(OTHER, write_id))[0] == "not_found"
    assert (await clients.undo(OWNER, write_id))[0] == "undone"
    assert (rows()[0].contact, rows()[0].request) == ("почта", None)


async def test_a_new_card_is_taken_back_unless_something_hangs_on_it():
    _, empty, write_empty = await create()
    _, used, write_used = await create(name="Пончик")
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO works (title, client_id, user_id) VALUES ('x', :c, :u)"), {"c": int(used), "u": OWNER})
    assert (await clients.undo(OWNER, write_used))[0] == "changed" and len(rows()) == 2
    assert (await clients.undo(OWNER, write_empty))[0] == "undone"
    assert [r.name for r in rows()] == ["Пончик"]
    assert (await clients.undo(OWNER, write_empty))[0] == "already_undone"


async def test_undo_drops_the_collecting_mode_of_that_card(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from arcana import pending_clients
    from arcana.handlers import clients as handler

    dropped = AsyncMock()
    monkeypatch.setattr(pending_clients, "get_pending_client", AsyncMock(return_value={"page_id": "7"}))
    monkeypatch.setattr(pending_clients, "delete_pending_client", dropped)
    query = MagicMock(data="client_undo:1", answer=AsyncMock())
    query.message.edit_text = AsyncMock()

    monkeypatch.setattr(handler.clients_gate, "undo", AsyncMock(return_value=("undone", "8")))
    await handler.cb_client_undo(query, OWNER)
    dropped.assert_not_awaited()                                # another card is being filled

    monkeypatch.setattr(handler.clients_gate, "undo", AsyncMock(return_value=("undone", "7")))
    await handler.cb_client_undo(query, OWNER)
    dropped.assert_awaited_once_with(query.from_user.id)


async def test_a_birthday_that_was_not_written_is_not_reported(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from arcana import pending_clients
    from arcana.handlers import clients as handler

    monkeypatch.setattr(pending_clients, "get_pending_client",
                        AsyncMock(return_value={"page_id": "7", "birthday_new": "2030-01-01"}))
    monkeypatch.setattr(pending_clients, "update_pending_client", AsyncMock())
    monkeypatch.setattr(handler, "_update_notion", AsyncMock(return_value=(False, 0)))
    callback = MagicMock(data="client_bday_yes:5", answer=AsyncMock())
    callback.from_user.id = 5
    callback.message.edit_text = AsyncMock()

    await handler.cb_bday_yes(callback, OWNER)
    callback.answer.assert_awaited_once_with("Не записалось")
