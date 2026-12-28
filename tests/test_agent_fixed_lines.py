"""The fixed lines of the budget (#377): added, changed, removed, taken back, and never written as one spending."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from core import classifier as clf
from core.budget_lines import fixed_line, fixed_part
from nexus.agent import live
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _message, _sql, world  # noqa: F401 — the fixture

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
    mine = [label for label in world.buttons() if label.startswith("связь")]
    assert len(mine) == 2 and len(set(mine)) == 2
    await world.press(world.buttons()[next(x for x in mine if "жильё" in x)])
    assert [c for (c,) in _sql("SELECT category FROM budget_lines WHERE user_id = :u AND is_active", u=U)] == ["💻 Подписки"]


@pytest.mark.parametrize("name, have", [("подписки", "интернет"), ("интернет", "интернет на даче")])
async def test_a_line_is_not_changed_by_its_category_or_a_part_of_its_name(world, monkeypatch, name, have):
    from core import budget_lines
    await budget_lines.save(U, "fixed", have, 500, category="💻 Подписки")
    Model(monkeypatch, [use("plan", action="fixed_set", name=name, category="💻 Подписки")])
    await world.say(f"постоянный расход {name} 300")
    assert _lines() == [(have, 500.0)] and "Какая постоянная строка" in world.texts()[-1]
    await world.press(world.buttons()["Новая строка"])
    assert _lines() == [(have, 500.0), (name, 300.0)]


async def test_a_new_line_of_a_taken_name_does_not_write_over(world, monkeypatch):
    from core import budget_lines
    for category in ("🏠 Жильё", "💻 Подписки"):
        await budget_lines.save(U, "fixed", "связь", 300, category=category)
    Model(monkeypatch, [use("plan", action="fixed_set", name="связь", category="💻 Подписки")])
    await world.say("постоянный расход связь 900")
    await world.press(world.buttons()["Новая строка"])
    assert sorted(a for _, a in _lines()) == [300.0, 300.0, 900.0]


@pytest.mark.parametrize("words", ["оплатила ежемесячный платёж за интернет 500", "внесла обязательный платёж 5000",
                                   "отмени обязательную встречу", "расход 500 обязательно запиши"])
def test_a_payment_made_and_other_words_are_no_fixed_line(words):
    assert not fixed_line(words)


def test_only_the_part_with_the_sum_is_the_line():
    both = "такси 450 и постоянный расход облако 200"
    assert fixed_part(both, 450) == "" and fixed_part(both, 200) == "постоянный расход облако 200"
    assert fixed_part("кофе 300, убери постоянный расход интернет", 300) == ""
    assert fixed_part("постоянный расход интернет, 500", 500) and fixed_part("расход интернет постоянный 1,5к", 1500)


async def test_a_one_off_beside_a_line_stays_a_one_off(world, monkeypatch):
    Model(monkeypatch, [use("plan", action="one_off", name="подарок", category="💳 Прочее"),
                        use("plan", "t2", action="fixed_set", name="интернет", category="💻 Подписки")])
    await world.say("разовый расход подарок 2000, постоянный расход интернет 500")
    spent = _spent()
    await world.press(next(data for label, data in world.buttons().items() if label.startswith("подарок")))
    assert _lines() == [] and _spent() == spent + 1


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


@pytest.mark.parametrize("words", [
    "расход на обязательную прививку коту 900", "платёж за обязательную страховку 5000", "траты на постоянных клиентов 700",
    "убери обязательную встречу", "удали постоянную задачу"])
def test_a_preposition_or_a_meeting_is_no_fixed_line(words):
    assert not fixed_line(words)


@pytest.mark.parametrize("words, other, line", [
    ("такси 450 плюс постоянный расход облако 200", 450, 200),
    ("такси 450 постоянный расход облако 200", 450, 200),
    ("постоянный расход облако 200 а такси 450", 450, 200),
])
def test_of_two_sums_only_the_one_of_the_phrase_is_the_line(words, other, line):
    assert fixed_part(words, other) == "" and fixed_part(words, line)


@pytest.mark.parametrize("words", ["такси 200 и постоянный расход облако 200",
                                   "разовый расход такси 200, постоянный расход облако 200"])
def test_equal_sums_are_told_apart_by_the_name(words):
    assert fixed_part(words, 200, "такси") == "" and fixed_part(words, 200, "облако")


@pytest.mark.parametrize("words", [
    "постоянный расход вода и свет 500", "постоянный расход интернет, домашний 500",
    "добавь ежемесячный платёж облако и диск 500", "постоянный расход интернет\n500", "интернет 500, постоянный расход",
    "внеси ежемесячный платёж облако 500", "внеси в постоянные расходы интернет 500",
    "постоянный расход интернет 100 мбит 500", "постоянный расход интернет 5 числа 500"])
def test_the_one_sum_of_the_line_is_found(words):
    assert fixed_line(words) and fixed_part(words, 500)


async def test_the_sum_given_after_a_question_is_the_line(world, monkeypatch):
    spent = _spent()
    one_off = use("plan", action="one_off", name="интернет", category="💻 Подписки")
    Model(monkeypatch, [one_off], [one_off])
    await world.say("постоянный расход интернет")
    asked = next(m for m in reversed(world.bot.sent) if getattr(m, "text", None))
    await world.say("500", reply_to=_message(world.bot, asked.text, message_id=world.bot.last_id))
    assert _lines() == [("интернет", 500.0)] and _spent() == spent


def test_the_sum_of_another_thing_stays_a_spending():
    assert fixed_part("такси 450, постоянный расход интернет", 450, "такси") == ""
    assert fixed_part("постоянный расход интернет, такси 450", 450, "такси") == ""
    assert fixed_part("постоянный расход интернет, домашний 500", 500, "интернет")
