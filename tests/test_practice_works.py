"""Works as actions behind the door (ADR-0083): add, move, done, «Вернуть»; the owner is required."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from core.arcana_gate import works
from core.db import get_engine

OWNER, OTHER = "test-works-owner", "test-works-other"
WHEN = datetime(2031, 3, 1, 18, 0, tzinfo=timezone(timedelta(hours=3)))


@pytest.fixture(autouse=True)
def _clean():
    yield
    with get_engine().begin() as c:
        for table in ("practice_writes", "works"):
            c.execute(text("DELETE FROM %s WHERE user_id IN (:a, :b)" % table), {"a": OWNER, "b": OTHER})


def one(sql_text, **p):
    with get_engine().connect() as c:
        return c.execute(text(sql_text), p).one()


def state(work_id):
    return one("SELECT s.code, w.deadline, w.title FROM works w JOIN work_status s ON s.id = w.status_id WHERE w.id = :i",
               i=int(work_id))


def add(user_id=OWNER, title="разложить на месяц", **more):
    return works.add(user_id=user_id, title=title, priority="Важно", deadline=WHEN, category="🃏 Расклад", tz_offset=3, **more)


async def test_added_once_also_at_the_same_moment():
    a, b = await asyncio.gather(add(), add())
    assert sorted([a.outcome, b.outcome]) == ["already", "recorded"] and a.work_id == b.work_id
    assert (await add()).write_id == 0
    assert one("SELECT count(*) AS n FROM works WHERE user_id = :u", u=OWNER).n == 1
    assert (await add(title="другая")).outcome == "recorded"


async def test_no_owner_nothing():
    assert (await add(user_id="")).outcome == "no_owner"


async def test_undo_of_add_archives_and_only_for_the_owner():
    done = await add()
    assert await works.undo(OTHER, done.write_id) == "not_found" and await works.undo("", done.write_id) == "not_found"
    assert await works.undo(OWNER, done.write_id) == "undone" and state(done.work_id).code == "archived"
    assert await works.undo(OWNER, done.write_id) == "already_undone"
    assert (await add()).outcome == "recorded"                      # it can be made anew


async def test_a_reminder_set_after_saving_does_not_block_the_undo_an_edit_does():
    a, b = await add(), await add(title="вторая")
    with get_engine().begin() as c:
        c.execute(text("UPDATE works SET reminder = now() WHERE id = :i"), {"i": int(a.work_id)})
        c.execute(text("UPDATE works SET title = 'иначе' WHERE id = :i"), {"i": int(b.work_id)})
    assert await works.undo(OWNER, a.write_id) == "undone"
    assert await works.undo(OWNER, b.write_id) == "changed" and state(b.work_id).code == "open"


async def test_move_and_back():
    made = await add()
    assert await works.move(OTHER, made.work_id, day=date(2031, 3, 5), tz_offset=3) == ("not_found", 0)
    outcome, write_id = await works.move(OWNER, made.work_id, day=date(2031, 3, 5), tz_offset=3)
    assert outcome == "recorded" and state(made.work_id).deadline.astimezone(WHEN.tzinfo).day == 5
    assert await works.move(OWNER, made.work_id, day=date(2031, 3, 5), tz_offset=3) == ("already", 0)
    assert await works.undo(OWNER, write_id) == "undone" and state(made.work_id).deadline == WHEN


async def test_done_and_back():
    made = await add()
    result, write_id = await works.done(OWNER, made.work_id, tg_id=1, tz_offset=3)
    assert result.ok and write_id and state(made.work_id).code == "done"
    again, second = await works.done(OWNER, made.work_id, tg_id=1, tz_offset=3)
    assert again.outcome == "already_done" and second == 0
    theirs, none = await works.done(OTHER, made.work_id, tg_id=1, tz_offset=3)
    assert theirs.outcome == "not_found" and none == 0
    assert await works.undo(OWNER, write_id) == "undone" and state(made.work_id).code == "open"


@pytest.mark.parametrize("table", ["works; drop table x", "memories"])
async def test_the_journal_writes_only_known_tables(table):
    from arcana.repos import pg_practice_journal as journal
    with pytest.raises(ValueError):
        await journal.snapshot(table, "1", OWNER)


async def test_the_same_work_with_a_named_reminder_is_another_one():
    first = await add()
    assert (await add(reminder=WHEN - timedelta(days=9))).outcome == "recorded"
    assert (await add()).work_id == first.work_id


async def test_one_practice_from_the_bot_and_from_an_agent():
    mine = await add(title="свеча", repeat="Нет")
    theirs = await works.add(user_id=OWNER, personal=True, title="свеча", priority="Важно", deadline=WHEN,
                             category="🃏 Расклад", tz_offset=3)
    assert (theirs.outcome, theirs.work_id) == ("already", mine.work_id)


async def test_a_move_is_not_taken_back_from_a_done_work():
    made = await add()
    _, write_id = await works.move(OWNER, made.work_id, day=date(2031, 3, 5), tz_offset=3)
    await works.done(OWNER, made.work_id, tg_id=1, tz_offset=3)
    assert await works.undo(OWNER, write_id) == "changed" and state(made.work_id).code == "done"
