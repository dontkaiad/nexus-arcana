"""#657: a payment word and a number without a currency — after «done» the bot and the app ask; only «Да» writes."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time

from core import deeds
from core.deeds.money import asked_amount
from miniapp.backend.app import app
from tests.test_done_entries_agree import (ENTRIES, MARK, NOW, OTHER, TG, _call, _msg, _utc, make, state,  # noqa: F401
                                           world)
from nexus.handlers import tasks_done

NOTE = "оплата 500"


@pytest.mark.parametrize("note,amount", [
    ("оплата 500", 500), ("взнос: 300", 300), ("пошлина 2000", 2000), ("заплатить 1 500 за приём", 1500),
    ("оплата приёма 700, кабинет 12", 700), ("500 за оплату", 500), ("стоимость 1200", 1200),
    ("оплата 499,50", 499.5), ("прийти в 15:00, оплата 900", 900), ("тел +7 999 123 45 67, оплата 800", 800),
    ("доплата 150 курьеру", 150), ("оплата 1 500 000", 1500000)])
def test_the_sum_to_ask_about(note, amount):
    assert asked_amount(note) == amount


@pytest.mark.parametrize("note", [
    "оплата 15.12", "оплата 15.12.2026", "оплатить до 15 числа", "заплатить за свет до 10", "оплата 100 ₽",
    "оплата в 2027 году", "оплата за 2026", "оплатить квартиру 128", "оплатить заказ 45123",
    "оплатить счёт 40817810", "оплата по договору 5544332", "оплата, тел 89991234567", "оплата, 999 123 45 67",
    "оплата в 10:30", "оплата на месте, кабинет 312", "оплата №455", "паспорт, 2 фото, оплата на месте",
    "залог, этаж 3", "оплата 500 евро", "оплата 500 $", "оплата за 90 минут", "платье 440 размера",
    "квартира 128", "оплата по номеру 5544", "взять 500 с собой", "оплата. Кабинет 312", "плата 1000-1500",
    "цветы на 8 марта, оплата картой", "оплата картой 4455", "оплата по карте *4455", "оплата, комната 412",
    "оплата, палата 214", "оплата, вагон 105", "оплата, код домофона: 1234", "оплата, пароль 4821",
    "оплата, паспорт 4510 123456", "оплата, полис 778899", "оплата, бронь 778812", "оплата, id 123456",
    "оплата €500", "оплата $500", "оплата 500 юаней", "оплата 500 злотых"])
def test_nothing_to_ask(note):
    assert asked_amount(note) == 0


@pytest.fixture
def client(world):  # noqa: F811

    async def spend(note, user_id, tg_id, amount=0):
        world.spent.append((note, amount))
        return note, amount or 100.0, "💳 Прочее", f"fin-{len(world.spent)}"

    from unittest.mock import patch
    from core.deeds import ports
    with patch.object(ports, "spend", spend):
        yield TestClient(app)


def _asked(mock) -> list:
    """The «записать расход?» messages a handler sent: (text, the data of «Да», of «Нет»)."""
    out = []
    for call in mock.await_args_list:
        text = call.args[0] if call.args else call.kwargs.get("text", "")
        if "Записать расход" in text:
            yes, no = call.kwargs["reply_markup"].inline_keyboard[0]
            assert (yes.text, no.text) == ("Да", "Нет")
            out.append((text, yes.callback_data, no.callback_data))
    return out


async def _press(data):
    call = _call(data)
    await tasks_done.on_task_expense(call)
    return call


async def test_the_bot_asks_and_yes_writes_once(world, client):  # noqa: F811
    tid = make(note=NOTE)
    msg = _msg()
    await _reply_done(msg, tid)
    ((text, yes, no),) = _asked(msg.answer)
    assert "500 ₽" in text and world.spent == []                       # no answer: nothing is written
    first = await _press(yes)
    assert "Записал расход: 500 ₽" in first.message.edit_text.await_args.args[0]
    for again in (yes, no):                                             # the message keeps saying what was written
        late = await _press(again)
        late.message.edit_text.assert_not_awaited()
        late.answer.assert_awaited_with("Этот вопрос уже закрыт")
    assert world.spent == [(NOTE, 500.0)]


async def _reply_done(msg, tid):
    from nexus.handlers import tasks as tm
    await tm.handle_reminder_reply_done(msg, tid, "полить фикус")


async def test_no_writes_nothing_and_closes_the_question(world, client):  # noqa: F811
    tid = make(note=NOTE)
    msg = _msg()
    await _reply_done(msg, tid)
    ((_, yes, no),) = _asked(msg.answer)
    await _press(no)
    await _press(yes)
    assert world.spent == []


async def test_reopen_takes_the_question_and_the_expense(world, client):  # noqa: F811
    tid = make(note=NOTE)
    first = client.post(f"/api/tasks/{tid}/done").json()
    assert first["ask_expense"] == {"amount": 500.0, "cycle": "once", "task_id": tid} and world.spent == []
    assert client.post(f"/api/tasks/{tid}/reopen").status_code == 200
    late = client.post(f"/api/tasks/{tid}/expense", json={"cycle": "once", "write": True}).json()
    assert late["expense"] is None and world.spent == []              # the old question is dead

    client.post(f"/api/tasks/{tid}/done")
    got = client.post(f"/api/tasks/{tid}/expense", json={"cycle": "once", "write": True}).json()
    assert got["expense"]["amount"] == 500.0 and len(world.spent) == 1
    client.post(f"/api/tasks/{tid}/reopen")
    assert world.deleted == ["fin-1"]


async def test_the_undo_of_the_app_takes_the_confirmed_expense_back(world, client):  # noqa: F811
    tid = make(note=NOTE)
    done = client.post(f"/api/tasks/{tid}/done").json()
    client.post(f"/api/tasks/{tid}/expense", json={"cycle": "once", "write": True})
    assert client.post("/api/undo", json={"token": done["undo"]}).status_code == 200
    assert world.deleted == ["fin-1"]


async def test_a_series_pays_once_in_each_cycle(world, client):  # noqa: F811
    tid = make(repeat="Ежедневно", repeat_time="10:00", reminder=_utc(2026, 12, 17, 7), note=NOTE)
    cycles = []
    for day in ("2026-12-17 09:00:00", "2026-12-18 09:00:00"):
        with freeze_time(day):
            res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
            again = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
            assert again.ask is None
            cycles.append(res.ask.cycle)
            for _ in range(2):
                await deeds.confirm_expense(tid, res.ask.cycle, user_id=MARK, tg_id=TG)
    assert len(set(cycles)) == 2 and len(world.spent) == 2


@pytest.mark.parametrize("who", [OTHER, ""])
async def test_only_the_owner_answers(world, client, who):  # noqa: F811
    tid = make(note=NOTE)
    res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    assert (await deeds.confirm_expense(tid, res.ask.cycle, user_id=who, tg_id=TG)).outcome == deeds.NOT_FOUND
    assert (await deeds.decline_expense(tid, res.ask.cycle, user_id=who)).outcome == deeds.NOT_FOUND
    assert world.spent == []
    assert (await deeds.confirm_expense(tid, res.ask.cycle, user_id=MARK, tg_id=TG)).expense.amount == 500.0


async def test_a_failed_write_leaves_the_question_open(world, client):  # noqa: F811
    from unittest.mock import AsyncMock, patch
    from core.deeds import ports
    tid = make(note=NOTE)
    res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    with patch.object(ports, "spend", AsyncMock(side_effect=RuntimeError)):
        assert (await deeds.confirm_expense(tid, res.ask.cycle, user_id=MARK, tg_id=TG)).outcome == deeds.FAILED
    assert (await deeds.confirm_expense(tid, res.ask.cycle, user_id=MARK, tg_id=TG)).expense.amount == 500.0


async def test_a_task_closed_by_its_expense_is_not_asked(world, client):  # noqa: F811
    tid = make(note=NOTE)
    res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3, spend=False)
    assert res.ask is None


async def test_a_series_closed_by_its_expense_is_not_asked_later_in_that_cycle(world, client):  # noqa: F811
    tid = make(repeat="Еженедельно", reminder=_utc(2026, 12, 18, 7), note=NOTE)
    with freeze_time("2026-12-14 09:00:00"):
        await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3, spend=False)
    with freeze_time("2026-12-18 09:00:00"):
        res = await deeds.done(tid, user_id=MARK, tg_id=TG, source="test", tz_offset=3)
    assert res.ok and res.ask is None


@pytest.mark.parametrize("entry", [e for e in ENTRIES if e not in ("miniapp", "cross", "grouped")])
async def test_every_entry_of_the_bot_asks(world, client, entry):  # noqa: F811
    from unittest.mock import AsyncMock, patch
    from nexus.handlers import tasks as tm
    tid = make(note=NOTE)
    said = AsyncMock()
    with patch.object(tm, "ask_expense", said):
        await ENTRIES[entry](tid)
    assert said.await_count == 1 and world.spent == []


async def test_the_reminder_message_asks_too(world, client):  # noqa: F811
    from unittest.mock import AsyncMock, MagicMock, patch
    from nexus.handlers import tasks as tm
    tid = make(note=NOTE)
    bot = MagicMock(send_message=AsyncMock())
    with patch.object(tm, "_bot", bot):
        await ENTRIES["grouped"](tid)
    assert "Записать расход 500 ₽?" in bot.send_message.await_args.args[1]
