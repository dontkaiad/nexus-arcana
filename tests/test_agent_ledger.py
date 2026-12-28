"""Debts, goals and the cushion by the agent: the sum is code's, closing is asked, «Вернуть» gives the rows back."""
from __future__ import annotations

import pytest

from nexus.agent import live
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — the fixture

DEBTS = "SELECT name, amount, is_active FROM debts WHERE user_id = :u ORDER BY id"


@pytest.fixture(autouse=True)
def _clean_books():
    def clean():
        for table in ("debts", "goals", "cushion_transactions", "cushion"):
            _sql(f"DELETE FROM {table} WHERE user_id = :u", u=U)

    clean()
    yield
    clean()


def _rows():
    return [(n, float(a), live_) for n, a, live_ in _sql(DEBTS, u=U)]


async def _say(world, monkeypatch, words, **call):
    Model(monkeypatch, [use("ledger", **call)])
    await world.say(words)


async def test_a_debt_is_written_paid_and_every_step_goes_back(world, monkeypatch):
    await _say(world, monkeypatch, "новый долг Вымыслав 900", action="debt_new", name="Вымыслав")
    assert world.old == [] and _rows() == [("Вымыслав", 900.0, True)]
    await _say(world, monkeypatch, "отдала Вымыслав 400", action="debt_pay", name="Вымыслав")
    assert _rows() == [("Вымыслав", 500.0, True)]
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _rows() == [("Вымыслав", 900.0, True)]


async def test_closing_a_debt_is_asked_first(world, monkeypatch):
    await _say(world, monkeypatch, "новый долг Придуманна 300", action="debt_new", name="Придуманна")
    await _say(world, monkeypatch, "отдала долг Придуманна 300", action="debt_pay", name="Придуманна")
    assert _rows() == [("Придуманна", 300.0, True)]
    await world.press(world.buttons()["Да"])
    assert _rows()[0][2] is False
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _rows() == [("Придуманна", 300.0, True)]


async def test_a_new_debt_taken_back_is_gone(world, monkeypatch):
    await _say(world, monkeypatch, "новый долг Вымыслав 900", action="debt_new", name="Вымыслав")
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _rows() == []


async def test_the_cushion_goes_up_and_back(world, monkeypatch):
    await _say(world, monkeypatch, "положила в подушку 700", action="cushion_add", name="")
    balance = "SELECT balance FROM cushion WHERE user_id = :u"
    assert float(_sql(balance, u=U)[0][0]) == 700
    await world.press(world.buttons()["↩️ Вернуть"])
    assert float(_sql(balance, u=U)[0][0]) == 0


async def test_an_unknown_debt_changes_nothing(world, monkeypatch):
    await _say(world, monkeypatch, "отдала долг Вымыславу 400", action="debt_pay", name="Вымыславу")
    assert "Не нашёл" in world.texts()[-1] and _rows() == []


def test_switched_off_debts_stay_with_the_old_way(monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", ",".join(k for k in live.KINDS if k != "debts"))
    assert live.old_by_code("отдала долг Вымыславу 500")
    monkeypatch.setenv("AGENT_KINDS", ",".join(k for k in live.KINDS if k != "budget"))
    assert not live.old_by_code("отдала долг Вымыславу 500") and live.old_by_code("лимит на кафе 5000")


async def test_a_debt_beside_an_expense_goes_the_old_way_whole(world, monkeypatch):
    Model(monkeypatch, [use("money", type="expense", what="такси", category="🚕 Транспорт"),
                        use("ledger", "t2", action="debt_new", name="Вымыслав")])
    await world.say("такси 300 и долг Вымыславу 900")
    assert world.old == ["такси 300 и долг Вымыславу 900"] and _rows() == []


async def test_a_new_debt_never_takes_over_a_similar_one(world, monkeypatch):
    await _say(world, monkeypatch, "новый долг Мара Вымышленная 500", action="debt_new", name="Мара Вымышленная")
    await _say(world, monkeypatch, "новый долг Мара 900", action="debt_new", name="Мара")
    assert _rows() == [("Мара Вымышленная", 500.0, True), ("Мара", 900.0, True)]


async def test_undo_of_an_older_record_keeps_what_came_after(world, monkeypatch):
    await _say(world, monkeypatch, "новый долг Вымыслав 900", action="debt_new", name="Вымыслав")
    await _say(world, monkeypatch, "отдала Вымыслав 400", action="debt_pay", name="Вымыслав")
    older = world.buttons()["↩️ Вернуть"]
    await _say(world, monkeypatch, "отдала Вымыслав 100", action="debt_pay", name="Вымыслав")
    await world.press(older)
    assert _rows() == [("Вымыслав", 400.0, True)]


async def test_two_debts_and_two_sums_keep_their_names(world, monkeypatch):
    await _say(world, monkeypatch, "новый долг Вымыслав 900", action="debt_new", name="Вымыслав")
    await _say(world, monkeypatch, "новый долг Придуманна 800", action="debt_new", name="Придуманна")
    Model(monkeypatch, [use("ledger", action="debt_pay", name="Вымыславу"),
                        use("ledger", "t2", action="debt_pay", name="Придуманне")])
    await world.say("отдала Вымыславу 400 и Придуманне 300")
    await world.press(world.buttons()["Придуманне 300"])
    await world.press(world.buttons()["Да, Придуманна"])
    assert _rows() == [("Вымыслав", 900.0, True), ("Придуманна", 500.0, True)]


async def test_a_similar_name_is_asked_and_never_paid_silently(world, monkeypatch):
    await _say(world, monkeypatch, "новый долг Мария 900", action="debt_new", name="Мария")
    await _say(world, monkeypatch, "отдала Маре 400", action="debt_pay", name="Мария")      # the model may «fix» the name
    assert _rows() == [("Мария", 900.0, True)] and "Это про «Мария»?" in world.texts()[-1]
    await world.press(world.buttons()["Да, Мария"])
    assert _rows() == [("Мария", 500.0, True)]


async def test_a_known_alias_of_a_person_needs_no_question(world, monkeypatch):
    from core.repos import pg_people_repo
    _sql("DELETE FROM people WHERE user_id = :u", u=U)
    pg_people_repo.create(U, "Придуманна", ["Приду"])
    try:
        await _say(world, monkeypatch, "новый долг Придуманна 900", action="debt_new", name="Придуманна")
        await _say(world, monkeypatch, "отдала Приду 400 долга", action="debt_pay", name="Приду")
        assert _rows() == [("Придуманна", 500.0, True)]
    finally:
        _sql("DELETE FROM people WHERE user_id = :u", u=U)


async def test_a_new_debt_with_a_similar_name_is_asked(world, monkeypatch):
    await _say(world, monkeypatch, "новый долг Мария 900", action="debt_new", name="Мария")
    await _say(world, monkeypatch, "новый долг Мара 100", action="debt_new", name="Мара")
    assert _rows() == [("Мария", 900.0, True)]
    await world.press(world.buttons()["Новый: Мара"])
    assert _rows() == [("Мария", 900.0, True), ("Мара", 100.0, True)]


@pytest.mark.parametrize("said, name", [("отдала Марии 400, Петя подождёт", "Марии"), ("отдала Мария Петрова 400", "Мария")])
async def test_another_name_in_the_message_never_pays(world, monkeypatch, said, name):
    await _say(world, monkeypatch, "новый долг Мария 900", action="debt_new", name="Мария")
    await _say(world, monkeypatch, "новый долг Петя 800", action="debt_new", name="Петя")
    await _say(world, monkeypatch, said, action="debt_pay", name=name)
    assert [a for _, a, _ in _rows()] == [900.0, 800.0] and "Это про «Мария»?" in world.texts()[-1]


async def test_a_new_debt_the_repo_would_merge_is_asked(world, monkeypatch):
    await _say(world, monkeypatch, "новый долг Борис 900", action="debt_new", name="Борис")
    await _say(world, monkeypatch, "новый долг Борисов 100", action="debt_new", name="Борисов")
    assert _rows() == [("Борис", 900.0, True)] and "Новый: Борисов" not in world.buttons()


@pytest.mark.parametrize("card, said, name, call", [
    ("Борис", "отдала Борисов 100", "Борисов", "debt_pay"),
    ("Борис", "новый долг Борисов 100", "Борисов", "debt_new"),
    ("Мария", "отдала Марии Петровой 100", "Марии Петровой", "debt_pay"),
    ("Мария", "отдала мария петрова 100", "мария", "debt_pay"),
])
async def test_a_card_never_makes_a_similar_name_the_same(world, monkeypatch, card, said, name, call):
    from core.repos import pg_people_repo
    _sql("DELETE FROM people WHERE user_id = :u", u=U)
    pg_people_repo.create(U, card, [])
    try:
        await _say(world, monkeypatch, f"новый долг {card} 900", action="debt_new", name=card)
        await _say(world, monkeypatch, said, action=call, name=name)
        assert _rows() == [(card, 900.0, True)]
    finally:
        _sql("DELETE FROM people WHERE user_id = :u", u=U)
