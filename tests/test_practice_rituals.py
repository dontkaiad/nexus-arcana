"""Actions on rituals behind the door (ADR-0083): draft, save once, verdict, write-off, «Вернуть»."""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

from arcana.repos.pg_clients_repo import PgClientsRepo
from core.arcana_gate import rituals
from core.db import get_engine
from core.repos.pg_nexus_lists_repo import PgArcanaInventoryRepo

RITUAL = dict(name="Защита дома", date="2030-05-01", consumables="свеча 1шт")


def _user() -> str:
    return f"u-{uuid.uuid4().hex[:12]}"


def _value(query: str, user: str):
    with get_engine().connect() as conn:
        return conn.execute(text(query), {"u": user}).scalar()


async def test_a_draft_writes_nothing_and_refuses_a_foreign_client():
    user, other = _user(), _user()
    client_id = await PgClientsRepo().create(name="Пончик", user_id=other)
    assert (await rituals.draft(user, client_id=str(client_id), **RITUAL)).outcome == rituals.NO_CLIENT
    assert (await rituals.draft(user, **RITUAL)).outcome == rituals.SAVED
    assert _value("SELECT count(*) FROM rituals WHERE user_id = :u", user) == 0


async def test_saved_once_and_taken_back_by_the_owner():
    user = _user()
    first = await rituals.save(user_id=user, **RITUAL)
    again = await rituals.save(user_id=user, **RITUAL)
    assert again.outcome == rituals.ALREADY and again.ritual.id == first.ritual.id and again.write_id == 0
    assert await rituals.undo_save(_user(), first.write_id) == "not_found"
    assert await rituals.undo_save(user, first.write_id) == "undone"
    assert await rituals.undo_save(user, first.write_id) == "already_undone"
    assert _value("SELECT archived FROM rituals WHERE user_id = :u", user) is True


async def test_a_ritual_with_money_has_no_undo():
    assert (await rituals.save(user_id=_user(), amount=500, **RITUAL)).write_id == 0


async def test_a_verdict_is_taken_back():
    user = _user()
    saved = await rituals.save(user_id=user, **RITUAL)
    before = _value("SELECT outcome_id FROM rituals WHERE user_id = :u", user)
    assert await rituals.verdict(_user(), saved.ritual.id, "positive") == (False, 0)
    ok, write_id = await rituals.verdict(user, saved.ritual.id, "positive")
    assert ok and write_id
    assert await rituals.undo_verdict(user, write_id) == "undone"
    assert _value("SELECT outcome_id FROM rituals WHERE user_id = :u", user) == before


async def test_a_write_off_happens_once_and_is_put_back():
    user = _user()
    await PgArcanaInventoryRepo().add_item(name="Свеча чёрная", quantity=3, user_id=user)
    saved = await rituals.save(user_id=user, **RITUAL)
    rows = [{"found": True, "inventory_name": "Свеча чёрная", "name": "свеча", "needed": 1, "after": 2, "unit": "шт"}]
    quantity = "SELECT quantity FROM arcana_inventory WHERE user_id = :u"

    done = await rituals.write_off(user, rows, saved.ritual.id)
    assert done.writes and float(_value(quantity, user)) == 2
    assert (await rituals.write_off(user, rows, saved.ritual.id)).outcome == rituals.ALREADY
    assert await rituals.undo_save(user, saved.write_id) == "changed"           # the stock is still written off

    ids = (min(done.writes), max(done.writes))
    assert await rituals.undo_write_off(_user(), *ids) == "not_found"
    assert await rituals.undo_write_off(user, *ids) == "undone" and float(_value(quantity, user)) == 3
    assert await rituals.undo_save(user, saved.write_id) == "undone"


async def test_a_removed_ritual_takes_nothing_from_the_stock():
    user = _user()
    await PgArcanaInventoryRepo().add_item(name="Свеча белая", quantity=3, user_id=user)
    saved = await rituals.save(user_id=user, **RITUAL)
    assert await rituals.undo_save(user, saved.write_id) == "undone"
    rows = [{"found": True, "inventory_name": "Свеча белая", "name": "свеча", "needed": 1, "after": 2, "unit": "шт"}]
    assert (await rituals.write_off(user, rows, saved.ritual.id)).outcome == rituals.ALREADY
    assert float(_value("SELECT quantity FROM arcana_inventory WHERE user_id = :u", user)) == 3


async def test_a_write_off_that_fails_half_way_writes_nothing():
    user = _user()
    for name in ("Свеча первая", "Свеча вторая"):
        await PgArcanaInventoryRepo().add_item(name=name, quantity=3, user_id=user)
    saved = await rituals.save(user_id=user, **RITUAL)
    rows = [{"found": True, "inventory_name": n, "name": n, "needed": 1, "after": 2, "unit": "шт"}
            for n in ("Свеча первая", "Свеча вторая")]
    total = "SELECT sum(quantity) FROM arcana_inventory WHERE user_id = :u"

    real, calls = PgArcanaInventoryRepo.set_left_in, []

    def second_fails(self, *args):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("db")
        real(self, *args)

    with patch.object(PgArcanaInventoryRepo, "set_left_in", second_fails):
        with pytest.raises(RuntimeError):
            await rituals.write_off(user, rows, saved.ritual.id)
    assert float(_value(total, user)) == 6

    done = await rituals.write_off(user, rows, saved.ritual.id)              # pressed again
    assert len(done.writes) == 2 and float(_value(total, user)) == 4
    assert await rituals.undo_write_off(user, min(done.writes), max(done.writes)) == "undone"
    assert float(_value(total, user)) == 6


async def test_a_sum_added_on_resend_is_not_dropped():
    user = _user()
    await rituals.save(user_id=user, **RITUAL)
    assert (await rituals.save(user_id=user, amount=500, **RITUAL)).outcome == rituals.SAVED
