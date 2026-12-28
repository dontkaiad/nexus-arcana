"""A purchase with a group and a planned price (#377): written, named in the reply, no spending, all taken back."""
from __future__ import annotations

import pytest

from nexus.agent import live
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — the fixture


def _bought():
    return [(r.name, r.group_name, r.price_plan and float(r.price_plan), r.price_actual) for r in _sql(
        "SELECT name, group_name, price_plan, price_actual FROM nexus_lists WHERE user_id = :u ORDER BY id", u=U)]


def _spent():
    return _sql("SELECT count(*) FROM nexus_budget WHERE user_id = :u", u=U)[0][0]


async def test_group_and_price_are_written_said_and_taken_back(world, monkeypatch):
    Model(monkeypatch, [use("add_to_list", list="buy", items=[
        {"name": "тушь", "group": "косметичка", "price": 800}, {"name": "крем", "group": "косметичка", "price": 1500}])])
    spent = _spent()
    await world.say("добавь в косметичка: тушь 800, крем 1,5к")
    assert _bought() == [("тушь", "косметичка", 800.0, None), ("крем", "косметичка", 1500.0, None)]
    assert world.texts()[0] == "<b>тушь (800₽), крем (1 500₽)</b>\nв покупки, группа «косметичка»"
    assert _spent() == spent
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _bought() == []


async def test_a_price_and_a_group_she_did_not_say_are_dropped(world, monkeypatch):
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "свечи", "group": "ремонт", "price": 300}])])
    await world.say("купить свечи")
    assert _bought() == [("свечи", "", None, None)] and world.texts()[0] == "<b>свечи</b>\nв покупки"


async def test_two_groups_are_named_by_each_thing_and_a_known_one_keeps_its_spelling(world, monkeypatch):
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "тушь", "group": "Косметичка"}])],
          [use("add_to_list", list="buy", items=[{"name": "крем", "group": "косметичка"},
                                                 {"name": "гвозди", "group": "ремонт", "price": 90}])])
    await world.say("купить тушь в Косметичка")
    await world.say("купить крем в косметичку и гвозди на ремонт за 90")
    assert _bought() == [("тушь", "Косметичка", None, None), ("крем", "Косметичка", None, None),
                         ("гвозди", "ремонт", 90.0, None)]
    assert "крем (косметичка), гвозди (90₽, ремонт)" in world.texts()[-1]


@pytest.mark.parametrize("words", ["купить тушь 800р", "купить тушь за 800", "добавь в покупки крем 1,5к",
                                   "в список на ремонт шпатель 300 руб"])
def test_a_purchase_with_its_price_is_the_agents_when_lists_are_on(monkeypatch, words):
    monkeypatch.setenv("AGENT_KINDS", "lists")
    assert not live.old_by_code(words)
    monkeypatch.setenv("AGENT_KINDS", "tasks")
    assert live.old_by_code(words)


@pytest.mark.parametrize("words", ["купила тушь 800р", "купить не вышло, потратила 800", "такси 450",
                                   "убери из списка тушь за 800", "долг купить корм 800"])
def test_money_already_spent_or_changed_is_not(monkeypatch, words):
    monkeypatch.setenv("AGENT_KINDS", "lists")
    assert live.old_by_code(words)
