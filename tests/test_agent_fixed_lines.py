"""The fixed lines of the budget (#377): added, changed, removed, taken back, and never written as one spending."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from core import classifier as clf
from core.budget_lines import fixed_line
from nexus.agent import live
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — the fixture

LINES = "SELECT name, amount FROM budget_lines WHERE user_id = :u AND is_active ORDER BY id"


@pytest.fixture(autouse=True)
def _clean_plan():
    _sql("DELETE FROM budget_lines WHERE user_id = :u", u=U)
    yield
    _sql("DELETE FROM budget_lines WHERE user_id = :u", u=U)


def _lines():
    return [(n, float(a)) for n, a in _sql(LINES, u=U)]


def _spent():
    return _sql("SELECT count(*) FROM nexus_budget WHERE user_id = :u", u=U)[0][0]


async def test_added_changed_removed_and_taken_back(world, monkeypatch):
    spent = _spent()
    Model(monkeypatch, [use("plan", action="fixed_set", name="интернет", category="💻 Подписки")],
          [use("plan", action="fixed_set", name="интернет")], [use("plan", action="fixed_off", name="интернет")])
    await world.say("постоянный расход интернет 500")
    assert _lines() == [("интернет", 500.0)] and "500₽ в месяц" in world.texts()[-1]
    await world.say("измени обязательный расход интернет на 600")
    assert _lines() == [("интернет", 600.0)] and "было 500₽" in world.texts()[-1]
    await world.say("убери постоянный расход интернет")
    assert _lines() == [] and _spent() == spent
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _lines() == [("интернет", 600.0)] and world.old == []


@pytest.mark.parametrize("action", ["one_off", "money"])
async def test_never_one_spending(world, monkeypatch, action):
    """Whatever the model picks: a one-off becomes the fixed line, «money» goes the old way."""
    call = use("plan", action="one_off", name="интернет", category="💻 Подписки") if action == "one_off" \
        else use("money", type="expense", what="интернет", category="💻 Подписки")
    spent = _spent()
    Model(monkeypatch, [call])
    await world.say("постоянный расход интернет 500")
    assert _spent() == spent
    assert (_lines() == [("интернет", 500.0)]) if action == "one_off" else world.old == ["постоянный расход интернет 500"]


async def test_two_lines_of_one_name_are_asked_about(world, monkeypatch):
    from core import budget_lines
    for category in ("🏠 Жильё", "💻 Подписки"):
        await budget_lines.save(U, "fixed", "связь", 300, category=category)
    Model(monkeypatch, [use("plan", action="fixed_off", name="связь")])
    await world.say("убери постоянный расход связь")
    assert len(_lines()) == 2 and "Какая постоянная строка" in world.texts()[-1]
    await world.press(next(data for label, data in world.buttons().items() if label.startswith("связь")))
    assert len(_lines()) == 1


@pytest.mark.parametrize("kinds", ["money", "money,debts,changes,memory", "lists"])
@pytest.mark.parametrize("words", ["постоянный расход интернет 500", "расход обязательный связь 700",
                                   "убери постоянный расход интернет", "добавь ежемесячный платёж облако 200"])
def test_with_budget_off_it_is_the_old_ways(monkeypatch, kinds, words):
    monkeypatch.setenv("AGENT_KINDS", kinds)
    assert fixed_line(words) and live.old_by_code(words) and not clf.plain_money(words)


def test_words_that_are_no_fixed_line():
    assert not fixed_line("постоянно трачу на кофе 300") and not fixed_line("обязательно купить корм 500")


async def test_the_old_way_saves_the_line_whatever_the_model_called_it(monkeypatch):
    from nexus.handlers import memory
    saved = AsyncMock()
    monkeypatch.setattr(memory, "handle_memory_save", saved)
    monkeypatch.setattr(clf, "react", AsyncMock())
    add = AsyncMock()
    monkeypatch.setattr(clf._fin_repo, "add", add)
    await clf.process_item({"type": "expense", "amount": 500, "title": "интернет"}, "постоянный расход интернет 500",
                           MagicMock(), {}, "u")
    assert saved.await_count == 1 and add.await_count == 0
