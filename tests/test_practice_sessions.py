"""Actions on readings behind the door (ADR-0083): draft, save once, verdict, «Вернуть»."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from arcana.repos.pg_clients_repo import PgClientsRepo
from core.arcana_gate import sessions as readings
from core.db import get_engine

READING = dict(date="2030-05-01", question="Что с переездом", cards="The Sun", interpretation="Ясно.", deck="Уэйт")


def _user() -> str:
    return f"u-{uuid.uuid4().hex[:12]}"


def _rows(user: str) -> list:
    with get_engine().connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text(
            "SELECT id, archived, work_id, outcome_id FROM sessions WHERE user_id = :u ORDER BY id"), {"u": user})]


async def test_a_draft_writes_nothing():
    user = _user()
    ready = await readings.draft(user, **READING)
    assert ready.outcome == readings.SAVED and _rows(user) == []
    assert (await readings.save(user_id=user, **ready.fields)).write_id


async def test_a_draft_refuses_nobody_nothing_and_a_foreign_client():
    user, other = _user(), _user()
    client_id = await PgClientsRepo().create(name="Пончик", user_id=other)
    assert (await readings.draft("", **READING)).outcome == readings.NO_OWNER
    assert (await readings.draft(user, date="2030-05-01")).outcome == readings.EMPTY
    assert (await readings.draft(user, client_id=str(client_id), **READING)).outcome == readings.NO_CLIENT


async def test_the_same_reading_is_not_written_twice():
    user = _user()
    first = await readings.save(user_id=user, **READING)
    again = await readings.save(user_id=user, **{**READING, "interpretation": "Другими словами."})
    assert again.outcome == readings.ALREADY and again.page_id == first.page_id and again.write_id == 0
    assert len(_rows(user)) == 1
    other = await readings.save(user_id=user, **{**READING, "cards": "The Moon"})
    assert other.write_id and len(_rows(user)) == 2


async def test_taking_a_save_back_is_the_owners_and_only_once():
    user = _user()
    saved = await readings.save(user_id=user, **READING)
    assert await readings.undo_save(_user(), saved.write_id) == ("not_found", [])
    assert await readings.undo_save(user, saved.write_id) == ("undone", [saved.page_id])
    assert _rows(user)[0]["archived"]
    assert (await readings.undo_save(user, saved.write_id))[0] == "already_undone"
    assert (await readings.save(user_id=user, **READING)).write_id          # it may be written again


async def test_a_reading_with_money_has_no_undo():
    saved = await readings.save(user_id=_user(), amount=500, **READING)
    assert saved.outcome == readings.SAVED and saved.write_id == 0


async def test_a_work_made_for_the_reading_leaves_with_it():
    user = _user()
    client_id = str(await PgClientsRepo().create(name="Тучка", user_id=user))
    saved = await readings.save(user_id=user, client_id=client_id, **READING)
    work_id, created = await readings.link_work(user, [saved.page_id], client_id, "Расклад")
    assert created
    assert (await readings.undo_save(user, saved.write_id))[0] == "undone"
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT s.code FROM works w JOIN work_status s ON s.id = w.status_id WHERE w.id = :i"),
                            {"i": int(work_id)}).scalar() == "archived"


async def test_a_verdict_is_taken_back():
    user = _user()
    saved = await readings.save(user_id=user, **READING)
    before = _rows(user)[0]["outcome_id"]
    assert await readings.verdict(_user(), saved.page_id, "yes") == (False, 0)
    ok, write_id = await readings.verdict(user, saved.page_id, "yes")
    assert ok and write_id and _rows(user)[0]["outcome_id"] != before
    assert await readings.verdict(user, saved.page_id, "yes") == (True, 0)
    assert await readings.undo_verdict(user, write_id) == "undone"
    assert _rows(user)[0]["outcome_id"] == before


async def test_taking_a_theme_back_leaves_what_was_saved_between():
    user = _user()
    one = await readings.save(user_id=user, **READING)
    between = await readings.save(user_id=user, **{**READING, "question": "Посторонний вопрос"})
    two = await readings.save(user_id=user, **{**READING, "cards": "The Moon"})
    batch = await readings.batch(user, [one.write_id, two.write_id])
    assert await readings.undo_save(_user(), batch) == ("not_found", [])
    assert await readings.undo_save(user, batch) == ("undone", [one.page_id, two.page_id])
    assert [r["archived"] for r in _rows(user)] == [True, False, True] and between.page_id


async def test_a_sum_added_on_resend_is_not_dropped():
    user = _user()
    await readings.save(user_id=user, **READING)
    assert (await readings.save(user_id=user, amount=500, **READING)).outcome == readings.SAVED
    assert len(_rows(user)) == 2
