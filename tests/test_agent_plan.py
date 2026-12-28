"""A limit and a one-off spending by the agent: the sum is code's, «Вернуть» gives the plan back."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from nexus.agent import live, plan
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — the fixture

LINES = "SELECT category, amount FROM budget_lines WHERE user_id = :u AND is_active"


@pytest.fixture(autouse=True)
def _clean_plan():
    _sql("DELETE FROM budget_lines WHERE user_id = :u", u=U)
    yield
    _sql("DELETE FROM budget_lines WHERE user_id = :u", u=U)


@pytest.mark.parametrize("word, category", [("кафе", "🍱 Кафе/Доставка"), ("продукты", "🍜 Продукты"),
                                            ("штуки", ""), ("импульсивные траты", "🎲 Импульсивные"),
                                            ("прочные ботинки", ""), ("доставку цветов", ""), ("всё кроме кафе", "")])
def test_the_category_of_her_word(word, category):
    assert plan.category_of(word) == category


async def test_a_limit_is_written_changed_and_taken_back(world, monkeypatch):
    Model(monkeypatch, [use("plan", action="limit", name="кафе")])
    await world.say("лимит на кафе 5000")
    assert world.old == [] and [float(a) for _, a in _sql(LINES, u=U)] == [5000.0]
    Model(monkeypatch, [use("plan", action="limit", name="кафе")])
    await world.say("лимит на кафе 7000")
    assert [float(a) for _, a in _sql(LINES, u=U)] == [7000.0]
    await world.press(world.buttons()["↩️ Вернуть"])
    assert [float(a) for _, a in _sql(LINES, u=U)] == [5000.0]


async def test_the_budget_screen_needs_no_model(world, monkeypatch):
    from nexus.handlers import finance
    screen = AsyncMock()
    monkeypatch.setattr(finance, "start_budget_analysis", screen)
    model = Model(monkeypatch, [])
    await world.say("покажи бюджет")
    assert screen.await_count == 1 and world.old == [] and model.requests == []


def test_switched_off_the_plan_stays_with_the_old_way(monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", ",".join(k for k in live.KINDS if k != "budget"))
    assert live.old_by_code("лимит на кафе 5000")
    monkeypatch.setenv("AGENT_KINDS", ",".join(live.KINDS))
    assert not live.old_by_code("лимит на кафе 5000")


async def test_two_limits_keep_their_names(world, monkeypatch):
    Model(monkeypatch, [use("plan", action="limit", name="кафе"), use("plan", "t2", action="limit", name="продукты")])
    await world.say("лимит на кафе 5000 и на продукты 8000")
    await world.press(world.buttons()["продукты 8 000"])
    assert [(c, float(a)) for c, a in _sql(LINES, u=U)] == [("🍜 Продукты", 8000.0)]


async def test_a_limit_line_beside_the_list_keeps_its_name(world, monkeypatch):
    Model(monkeypatch, [use("plan", action="limit", name="импульсивные", category="💳 Прочее")])
    await world.say("лимит на импульсивные 3000")
    assert [c for c, _ in _sql(LINES, u=U)] == ["🎲 Импульсивные"]


def test_the_name_of_a_spending_is_not_read_as_a_category():
    ctx = type("Ctx", (), {"tz_offset": 3, "spoken_at": None})()
    todo = plan._todo(ctx, {"action": "one_off", "name": "продление паспорта", "category": "💳 Прочее"})
    assert todo["category"] == "💳 Прочее"


@pytest.mark.parametrize("name", ["импульсивные траты", "непонятные штуки"])
async def test_a_limit_of_two_words_is_the_right_line_or_a_question(world, monkeypatch, name):
    Model(monkeypatch, [use("plan", action="limit", name=name, category="💳 Прочее")])
    await world.say(f"лимит на {name} 3000")
    lines = [c for c, _ in _sql(LINES, u=U)]
    assert lines == (["🎲 Импульсивные"] if name.startswith("импульс") else [])
    if not lines:
        assert "Какая категория" in world.texts()[-1]
