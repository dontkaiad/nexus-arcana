"""Forgetting and fixing a fact, and a new town, by the agent: asked when it removes, always with «Вернуть»."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core import location, memory, tz_change
from core.repos.memory_repo import MemoryRepo
from nexus.agent import changes, live
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, world  # noqa: F401 — the fixture

FACT = "Придуманна любит мятный чай"


@pytest.fixture
def facts(monkeypatch):
    monkeypatch.setattr(memory, "find_for_change", AsyncMock(return_value=[SimpleNamespace(id="7", fact=FACT)]))
    repo = SimpleNamespace(set_active=AsyncMock(return_value=1), update_fields=AsyncMock(return_value=True))
    monkeypatch.setattr(MemoryRepo, "set_active", lambda self, *a, **k: repo.set_active(*a, **k))
    monkeypatch.setattr(MemoryRepo, "update_fields", lambda self, *a, **k: repo.update_fields(*a, **k))
    return repo


async def test_forgetting_is_asked_first_and_goes_back(world, facts, monkeypatch):
    Model(monkeypatch, [use("memory_change", op="forget", which="мятный чай")])
    await world.say("забудь про мятный чай")
    assert world.old == [] and not facts.set_active.await_count
    await world.press(world.buttons()["Да"])
    facts.set_active.assert_awaited_with(["7"], False, user_id=U)
    await world.press(world.buttons()["↩️ Вернуть"])
    facts.set_active.assert_awaited_with(["7"], True, user_id=U)


async def test_a_fixed_fact_gets_its_old_words_back(world, facts, monkeypatch):
    Model(monkeypatch, [use("memory_change", op="fix", which="мятный чай", new_fact="Придуманна любит чёрный чай")])
    await world.say("исправь про мятный чай: она любит чёрный")
    facts.update_fields.assert_awaited_with("7", fact="Придуманна любит чёрный чай", user_id=U)
    await world.press(world.buttons()["↩️ Вернуть"])
    facts.update_fields.assert_awaited_with("7", fact=FACT, user_id=U)


async def test_a_new_town_moves_the_zone_and_goes_back(world, monkeypatch):
    change = AsyncMock(return_value=tz_change.TzChange(old=3, new=5))
    monkeypatch.setattr(changes.tz_change, "change_user_tz", change)
    monkeypatch.setattr(location, "get_user_city", AsyncMock(return_value="Moscow"))
    Model(monkeypatch, [use("set_zone")])
    await world.say("я теперь в Екатеринбурге")
    assert change.await_args.kwargs["offset"] == 5 and world.old == []
    await world.press(world.buttons()["↩️ Вернуть"])
    assert change.await_args.kwargs == {"offset": 3, "city": "Moscow", "user_id": U}


async def test_a_town_code_does_not_know_goes_the_old_way(world, monkeypatch):
    Model(monkeypatch, [use("set_zone")])
    await world.say("я теперь в Нижних Выдумках")
    assert world.old == ["я теперь в Нижних Выдумках"]


def test_switched_off_memory_stays_with_the_old_way(monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", ",".join(k for k in live.KINDS if k != "memory"))
    assert live.old_by_code("забудь, что я люблю мяту")
    monkeypatch.setenv("AGENT_KINDS", ",".join(live.KINDS))
    assert not live.old_by_code("забудь, что я люблю мяту")
