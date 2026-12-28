"""After «Вернуть» or «Удалить»: no money on a removed record, and the work it closed is open again."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy import text

from arcana.repos.pg_clients_repo import PgClientsRepo
from arcana.repos.pg_sessions_repo import PgSessionsRepo
from arcana.repos.pg_works_repo import PgWorksRepo
from core import payment
from core.arcana_gate import rituals, sessions as readings
from core.db import get_engine

READING = dict(date="2030-05-01", question="Что с переездом", cards="The Sun", interpretation="Ясно.", deck="Уэйт")


def _user() -> str:
    return f"u-{uuid.uuid4().hex[:12]}"


def _value(query: str, **args):
    with get_engine().connect() as conn:
        return conn.execute(text(query), args).scalar()


async def test_no_money_on_a_removed_or_foreign_reading():
    user = _user()
    page = (await readings.save(user_id=user, **READING)).page_id
    assert await payment.write_payment(page, "sessions", "money", amount=100, user_id=_user()) is False
    assert await payment.write_payment(page, "sessions", "money", amount=100, user_id=user) is True
    await PgSessionsRepo().archive(page, user)
    assert await payment.record_alive(page, "sessions", user) is False
    for kind in ("money", "gift", "debt", "barter_done"):
        assert await payment.write_payment(page, "sessions", kind, amount=900, user_id=user) is False
    assert await payment.resolve_barter_received(page, "sessions", user_id=user) is False
    assert float(_value("SELECT paid FROM sessions WHERE id = :i", i=int(page))) == 100


async def test_a_pay_button_under_a_removed_ritual_asks_nothing(monkeypatch):
    from arcana.handlers import payment as handler

    asked = AsyncMock()
    monkeypatch.setattr(handler, "_set_pending", asked)
    monkeypatch.setattr(handler, "record_alive", AsyncMock(return_value=False))
    monkeypatch.setattr(handler, "_owner", AsyncMock(return_value="u"))
    for press in (handler.cb_pay_money, handler.cb_pay_debt, handler.cb_pay_barter, handler.cb_barter_to_money):
        call = MagicMock(data="pay:rituals:5", answer=AsyncMock())
        call.message.answer, call.message.edit_reply_markup = AsyncMock(), AsyncMock()
        await press(call)
        call.message.answer.assert_awaited_once_with(handler.REMOVED)
    asked.assert_not_awaited()


async def _open_work(user: str, client_id: str, category: str) -> str:
    return str(await PgWorksRepo().create(title="Работа для Тучки", category=category, client_id=client_id,
                                          user_id=user))


def _status(work_id: str) -> str:
    return _value("SELECT s.code FROM works w JOIN work_status s ON s.id = w.status_id WHERE w.id = :i", i=int(work_id))


async def test_undo_opens_the_work_the_reading_closed():
    user = _user()
    client_id = str(await PgClientsRepo().create(name="Тучка", user_id=user))
    work_id = await _open_work(user, client_id, "🃏 Расклад")
    saved = await readings.save(user_id=user, client_id=client_id, **READING)
    assert await readings.link_work(user, [saved.page_id], client_id, "Расклад") == (work_id, False)
    assert _status(work_id) == "done"
    assert (await readings.undo_save(user, saved.write_id))[0] == "undone"
    assert _status(work_id) == "open"


async def test_a_work_touched_since_stays_done():
    user = _user()
    client_id = str(await PgClientsRepo().create(name="Пончик", user_id=user))
    work_id = await _open_work(user, client_id, "✨ Ритуал")
    saved = await rituals.save(user_id=user, name="Защита", date="2030-05-01", client_id=client_id)
    await rituals.link_work(user, saved.ritual.id, client_id, "Защита")
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE works SET title = 'Другое' WHERE id = :i"), {"i": int(work_id)})   # as edits do
    assert await rituals.undo_save(user, saved.write_id) == "undone"
    assert _status(work_id) == "done"


async def test_a_work_held_by_another_record_stays_done():
    user = _user()
    client_id = str(await PgClientsRepo().create(name="Рыжик", user_id=user))
    work_id = await _open_work(user, client_id, "🃏 Расклад")
    one = await readings.save(user_id=user, client_id=client_id, **READING)
    two = await readings.save(user_id=user, client_id=client_id, **{**READING, "cards": "The Moon"})
    await readings.link_work(user, [one.page_id, two.page_id], client_id, "Тема")
    await readings.undo_save(user, one.write_id)
    assert _status(work_id) == "done"
    await readings.undo_save(user, two.write_id)
    assert _status(work_id) == "open"


async def test_an_earlier_cycle_does_not_hold_a_repeating_work():
    user = _user()
    client_id = str(await PgClientsRepo().create(name="Тучка", user_id=user))
    work_id = str(await PgWorksRepo().create(
        title="Еженедельный расклад", category="🃏 Расклад", client_id=client_id, user_id=user,
        deadline=datetime.now(timezone.utc) - timedelta(days=1), repeat="Еженедельно", repeat_time="12:00"))
    deadline = lambda: _value("SELECT deadline FROM works WHERE id = :i", i=int(work_id))

    first = await readings.save(user_id=user, client_id=client_id, **READING)
    await readings.link_work(user, [first.page_id], client_id, "Расклад")
    with get_engine().begin() as conn:                                  # a week later: the cycle is due again
        conn.execute(text("UPDATE works SET deadline = :d, reminder = NULL WHERE id = :i"),
                     {"d": datetime.now(timezone.utc) - timedelta(days=1), "i": int(work_id)})
    second_week = deadline()
    second = await readings.save(user_id=user, client_id=client_id, **{**READING, "date": "2030-05-08"})
    await readings.link_work(user, [second.page_id], client_id, "Расклад")
    assert deadline() != second_week

    await readings.undo_save(user, second.write_id)
    assert deadline() == second_week
