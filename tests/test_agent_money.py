"""Expenses and incomes by the agent: the sum is code's, two or none are asked, every record has «Вернуть»."""
from __future__ import annotations

import pytest

from nexus.agent import live, money, tools
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — the fixture

ROWS = "SELECT b.amount, b.description FROM nexus_budget b WHERE b.user_id = :u ORDER BY b.id"


@pytest.fixture(autouse=True)
def _clean_budget():
    _sql("DELETE FROM nexus_budget WHERE user_id = :u", u=U)
    yield
    _sql("DELETE FROM nexus_budget WHERE user_id = :u", u=U)


def _spent(what="такси", category="🚕 Транспорт"):
    return use("money", type="expense", what=what, category=category)


@pytest.mark.parametrize("said, found", [
    ("такси 450", [450]), ("такси 450р", [450]), ("зарплата 80к", [80000]), ("5 тыс на ремонт", [5000]),
    ("коту корм 1 500 руб", [1500]), ("такси в 14:30 за 300", [300]), ("к врачу в 9, такси 600", [600]),
    ("2 пачки чая 350", [350]), ("такси 300 и кофе 200", [300, 200]), ("купила молоко", []),
    ("такси 450 минералка 90", [450, 90]), ("кофе 200 днём и такси 450", [200, 450]), ("уплатила 300", [300]),
    ("пришла зарплата за 15 число", []), ("получила зарплату 25 декабря", []), ("интернет за декабрь 2026", []),
    ("молоко 2 л 180", [180]),
])
def test_the_sum_is_read_by_code(said, found):
    assert money.sums(said) == found


def test_the_model_has_no_field_for_a_sum(monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", ",".join(live.KINDS))
    tool = next(t for t in tools.all_tools() if t["name"] == "money")
    assert set(tool["input_schema"]["properties"]) == {"type", "what", "category"}


async def test_an_expense_is_written_and_taken_back(world, monkeypatch):
    Model(monkeypatch, [_spent()])
    await world.say("такси 450")
    assert world.old == [] and [(float(a), d) for a, d in _sql(ROWS, u=U)] == [(450.0, "такси")]
    await world.press(world.buttons()["↩️ Вернуть"])
    assert not _sql(ROWS, u=U)


async def test_two_sums_are_asked_and_the_button_needs_no_model(world, monkeypatch):
    model = Model(monkeypatch, [_spent()])
    await world.say("такси 300 и кофе 200")
    assert not _sql(ROWS, u=U) and "Только 200" in world.buttons()
    await world.press(world.buttons()["Только 300"])
    assert [float(a) for a, _ in _sql(ROWS, u=U)] == [300.0] and len(model.requests) == 1


async def test_no_category_is_asked(world, monkeypatch):
    Model(monkeypatch, [use("money", type="expense", what="штука")])
    await world.say("штука 700")
    assert not _sql(ROWS, u=U)
    await world.press(world.buttons()["🍜 Продукты"])
    assert [float(a) for a, _ in _sql(ROWS, u=U)] == [700.0]


@pytest.mark.parametrize("words", ["отдала долг Вымыславу 500", "лимит на кафе 5000", "отложи в подушку 3000",
                                   "напиши Придуманне что я потратила 500"])
def test_the_rest_of_money_stays_with_the_old_way(monkeypatch, words):
    monkeypatch.setenv("AGENT_KINDS", ",".join(k for k in live.KINDS if k not in ("debts", "budget")))
    assert live.old_by_code(words)


def test_switched_off_money_stays_with_the_old_way(monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", ",".join(k for k in live.KINDS if k != "money"))
    assert live.old_by_code("такси 450")


async def test_each_button_keeps_the_name_of_its_own_sum(world, monkeypatch):
    Model(monkeypatch, [_spent(), use("money", "t2", type="expense", what="кофе", category="🍱 Кафе/Доставка")])
    await world.say("такси 300 и кофе 200 и ещё 50")
    assert not _sql(ROWS, u=U)
    await world.press(world.buttons()["кофе 200"])
    assert [(float(a), d) for a, d in _sql(ROWS, u=U)] == [(200.0, "кофе")]


async def test_a_second_question_is_said_and_not_dropped(world, monkeypatch):
    Model(monkeypatch, [use("ask", question="Во сколько стрижка?", options=["в 10", "в 12"]), use("money", "t2", type="expense", what="такси")])
    await world.say("такси 300 и кофе 200, и стрижка")
    assert "уточни отдельно" in world.texts()[-1] and not _sql(ROWS, u=U)


@pytest.mark.parametrize("words", ["получила 5000 за приворот", "заказчица заплатила 4000"])
def test_income_of_the_practice_stays_with_the_old_way(monkeypatch, words):
    monkeypatch.setenv("AGENT_KINDS", ",".join(live.KINDS))
    assert live.old_by_code(words)


async def test_money_is_dated_by_the_day_it_was_said(monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import AsyncMock
    from nexus.agent import act

    monkeypatch.setattr(money, "_history", AsyncMock(return_value=""))
    ran = AsyncMock()
    monkeypatch.setattr(money, "run", ran)
    ctx = act.Ctx(U, 1, 1, 1, "такси 450", [], 3, spoken_at=datetime(2026, 3, 10, 9, tzinfo=timezone.utc))
    await money.apply(ctx, None, [{"type": "expense", "what": "такси"}])
    assert ran.await_args.args[2]["date"] == "2026-03-10"


@pytest.mark.parametrize("said, names", [
    ("такси 300 и кофе 200", ["такси", "кофе"]), ("такси до дома 450 кофе 200", ["такси", "кофе"]),
    ("продукты в магазине 300 кофе 200", ["продукты", "кофе"]), ("300 такси, 200 кофе", ["такси", "кофе"]),
    ("взяла кофе, такси 300", ["такси"]),
])
def test_each_sum_gets_the_name_beside_it(said, names):
    calls = [{"what": "кофе"}, {"what": "такси"}, {"what": "продукты"}]
    calls = [c for c in calls if c["what"] in said]
    amounts = money.found(said)
    assert [money._call_of(calls, said, amounts, i)["what"] for i in range(len(amounts))] == names


@pytest.mark.parametrize("said, names, want", [
    ("кофе 300 и такси 500", ["такси", "кофе"], ["кофе", "такси"]),
    ("300 такси, 200 кофе", ["кофе", "такси"], ["такси", "кофе"]),
    ("такси до дома 450 кофе 200", ["такси", "кофе"], ["такси", "кофе"]),
    ("кофе 300 и кофе 200", ["кофе", "кофе"], ["кофе", "кофе"]),
    ("кофе 300 и такси 500", ["кофе"], None), ("кофе 300 и такси 500", ["кофе", "поездка"], None),
    ("кофе такси 300 500", ["кофе", "такси"], None), ("кофе 300 такси 500 и ещё 100", ["кофе", "такси"], None),
])
def test_pairs_of_a_name_and_a_sum(said, names, want):
    order = money._pairs([{"what": n} for n in names], said, money.found(said))
    assert (order and [c["what"] for c in order]) == want


async def test_two_things_are_two_records_each_with_its_own_undo(world, monkeypatch):
    Model(monkeypatch, [use("money", type="expense", what="кофе", category="🍱 Кафе/Доставка"),
                        use("money", "t2", type="expense", what="такси", category="🚕 Транспорт")])
    await world.say("кофе 300 и такси 500")
    assert [(float(a), d) for a, d in _sql(ROWS, u=U)] == [(300.0, "кофе"), (500.0, "такси")]
    buttons = world.buttons()
    await world.press(next(v for k, v in buttons.items() if "кофе" in k))
    assert [(float(a), d) for a, d in _sql(ROWS, u=U)] == [(500.0, "такси")]
    await world.press(buttons["↩️ Вернуть"])
    assert not _sql(ROWS, u=U)


@pytest.mark.parametrize("said", ["кофе и такси 800", "кофе 5 и такси 500", "кофе 300 и такси пятьсот"])
async def test_two_things_and_one_sum_write_nothing(world, monkeypatch, said):
    Model(monkeypatch, [use("money", type="expense", what="кофе", category="🍱 Кафе/Доставка"),
                        use("money", "t2", type="expense", what="такси", category="🚕 Транспорт")])
    await world.say(said)
    assert not _sql(ROWS, u=U) and "несколько трат" in world.texts()[-1]


async def test_undo_of_one_record_keeps_the_open_question(world, monkeypatch):
    Model(monkeypatch, [use("money", type="expense", what="кофе", category="🍱 Кафе/Доставка"),
                        use("money", "t2", type="expense", what="такси", category="🚕 Транспорт"),
                        use("money", "t3", type="expense", what="штука", category="нет такой")])
    await world.say("кофе 300, такси 500 и штука 700")
    buttons = world.buttons()
    assert "🍜 Продукты" in buttons
    await world.press(next(v for k, v in buttons.items() if "кофе" in k))
    assert "🍜 Продукты" in world.buttons()
