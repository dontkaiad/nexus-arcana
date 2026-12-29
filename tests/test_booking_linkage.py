"""tests/test_booking_linkage.py — confirmed booking → Nexus task / 🔮 Work (#23 B6).

In-memory SQLite; real table defs; verifies link creates the row, writes the id
back on the booking, and unlink archives it.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone

from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from sqlalchemy.pool import StaticPool

from deeds_stub import cancel_on, create_on, edit_on

from core.booking.linkage import (
    complete_linked_booking, link_block, link_booking, unlink_block, unlink_booking, update_linked_time,
    update_linked_title,
)
from core.owner import NoOwner
from core.booking.repo import create_booking, get_booking, reschedule_booking

UTC = timezone.utc
START = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)

# raw CREATE (sqlite can't run the pg `now()` server-defaults) — mirror
# core/booking/tables.py:booking column-for-column so `.returning(booking)` works.
_BOOKING_DDL = """
CREATE TABLE booking (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL DEFAULT '',
  context TEXT NOT NULL, meeting_type_id INTEGER, requester_tg_id INTEGER,
  requester_name TEXT NOT NULL DEFAULT '', requester_contact TEXT NOT NULL DEFAULT '',
  start_at TEXT NOT NULL, end_at TEXT NOT NULL, hours NUMERIC,
  status TEXT NOT NULL DEFAULT 'pending', note TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'web', hold_expires_at TEXT,
  nexus_task_id TEXT, arcana_work_id TEXT, token TEXT NOT NULL DEFAULT '',
  created_at TEXT, decided_at TEXT
)
"""


_EVERY: dict = {}


@pytest.fixture(autouse=True)
def _tasks_in_the_test_db():
    """``deeds.create`` writes where the test reads."""
    class Current:
        def begin(self):
            return _EVERY["engine"].begin()

    with create_on(Current()):
        yield


def _engine():
    eng = _EVERY["engine"] = sa.create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with eng.begin() as c:
        c.execute(sa.text(_BOOKING_DDL))
        c.execute(sa.text(
            "CREATE TABLE task_status (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL)"))
        c.execute(sa.text(
            "CREATE TABLE work_status (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL, "
            "emoji TEXT, label TEXT NOT NULL DEFAULT '', sort INTEGER DEFAULT 0)"))
        for code in ("Not started", "In progress", "Done", "Archived"):
            c.execute(sa.text("INSERT INTO task_status (code) VALUES (:c)"), {"c": code})
        for code, label in (("open", "Открыто"), ("done", "Готово"),
                            ("archived", "Архив"), ("scheduled", "Запланировано")):
            c.execute(sa.text("INSERT INTO work_status (code, label) VALUES (:c, :l)"),
                      {"c": code, "l": label})
        c.execute(sa.text(
            "CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
            "deadline TEXT, reminder TEXT, status_id INTEGER, note TEXT, user_id TEXT DEFAULT '', "
            "duration_min INTEGER)"))
        c.execute(sa.text(
            "CREATE TABLE works (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
            "deadline TEXT, scheduled_at TEXT, category TEXT, status_id INTEGER, user_id TEXT DEFAULT '')"))
    return eng


async def _booking(eng, ctx):
    return await create_booking(
        user_id="u1", context=ctx, start_at=START, end_at=START + timedelta(hours=2),
        status="confirmed", hours=2, requester_name="Марина", requester_tg_id=5,
        source="tg_dm", engine=eng,
    )


@pytest.mark.asyncio
async def test_friends_booking_creates_task():
    eng = _engine()
    b = await _booking(eng, "friends")
    linked = await link_booking(b, engine=eng)
    assert linked.nexus_task_id and not linked.arcana_work_id
    with eng.connect() as c:
        row = c.execute(sa.text(
            "SELECT title, deadline, reminder FROM tasks WHERE id = :i"),
            {"i": int(linked.nexus_task_id)}).first()
    assert row.title == "☀️ Встреча: Марина"
    assert str(row.deadline).startswith("2026-10-01 12:00")
    assert row.reminder is None  # Zarya owns reminders, not the task


@pytest.mark.asyncio
async def test_friends_booking_title_uses_purpose_when_present():
    """#239: "не просто встреча с тем-то, а НА ЧТО" — заголовок задачи =
    повод встречи (booking.note), имя уходит в заметку задачи."""
    eng = _engine()
    b = await create_booking(
        user_id="u1", context="friends", start_at=START, end_at=START + timedelta(hours=2),
        status="confirmed", hours=2, requester_name="Ваня", requester_tg_id=5,
        note="шашлыки в парке", source="tg_dm", engine=eng,
    )
    linked = await link_booking(b, engine=eng)
    with eng.connect() as c:
        row = c.execute(sa.text(
            "SELECT title, note FROM tasks WHERE id = :i"),
            {"i": int(linked.nexus_task_id)}).first()
    assert row.title == "☀️ шашлыки в парке"
    assert "Ваня" in row.note


@pytest.mark.asyncio
async def test_arcana_booking_creates_scheduled_work():
    eng = _engine()
    b = await _booking(eng, "arcana")
    linked = await link_booking(b, engine=eng)
    assert linked.arcana_work_id and not linked.nexus_task_id
    with eng.connect() as c:
        w = c.execute(sa.text(
            "SELECT scheduled_at, status_id, category FROM works WHERE id = :i"),
            {"i": int(linked.arcana_work_id)}).first()
        sid = c.execute(sa.text("SELECT code FROM work_status WHERE id = :i"),
                        {"i": w.status_id}).scalar()
    assert str(w.scheduled_at).startswith("2026-10-01 12:00")
    assert w.category == "🃏 Расклад"
    assert sid == "scheduled"


@pytest.mark.asyncio
async def test_link_is_idempotent():
    eng = _engine()
    b = await _booking(eng, "friends")
    first = await link_booking(b, engine=eng)
    again = await link_booking(first, engine=eng)
    assert again.nexus_task_id == first.nexus_task_id
    with eng.connect() as c:
        n = c.execute(sa.text("SELECT count(*) FROM tasks")).scalar()
    assert n == 1


@pytest.mark.asyncio
async def test_unlink_archives_task():
    eng = _engine()
    b = await link_booking(await _booking(eng, "friends"), engine=eng)
    with cancel_on(eng):
        await unlink_booking(b, engine=eng)
    with eng.connect() as c:
        sid = c.execute(sa.text("SELECT status_id FROM tasks WHERE id = :i"),
                        {"i": int(b.nexus_task_id)}).scalar()
        code = c.execute(sa.text("SELECT code FROM task_status WHERE id = :i"), {"i": sid}).scalar()
    assert code == "Archived"


@pytest.mark.asyncio
async def test_unlink_noop_when_unlinked():
    eng = _engine()
    b = await _booking(eng, "friends")
    await unlink_booking(b, engine=eng)  # must not raise


# ── #220 (B7): reschedule → синк дедлайна задачи / scheduled_at Работы ──────

@pytest.mark.asyncio
async def test_reschedule_friends_updates_task_deadline():
    """The task's time goes through core/deeds (the reminder follows it); the meeting itself has moved already."""
    eng = _engine()
    b = await link_booking(await _booking(eng, "friends"), engine=eng)
    new_start = START + timedelta(days=3)
    moved = await reschedule_booking(b.id, new_start, new_start + timedelta(hours=5), user_id=b.user_id, engine=eng)
    assert moved.hours == 5                                  # a new length is kept, not only the new end
    with patch("core.deeds.move", AsyncMock()) as move:
        with edit_on(eng):
            await update_linked_time(moved, engine=eng)
    move.assert_awaited_once()
    assert move.await_args.args == (str(b.nexus_task_id),)
    assert move.await_args.kwargs["deadline"] == "2026-10-04T12:00" and move.await_args.kwargs["meeting"] == "keep"
    with eng.connect() as c:
        assert c.execute(sa.text("SELECT duration_min FROM tasks WHERE id = :i"),
                         {"i": int(moved.nexus_task_id)}).scalar() == int(round(moved.hours * 60))
    assert move.await_args.kwargs["user_id"] == b.user_id


@pytest.mark.asyncio
async def test_reschedule_arcana_updates_work_scheduled_at():
    eng = _engine()
    b = await link_booking(await _booking(eng, "arcana"), engine=eng)
    new_start = START + timedelta(days=3)
    moved = await reschedule_booking(b.id, new_start, new_start + timedelta(hours=1), user_id=b.user_id, engine=eng)
    await update_linked_time(moved, engine=eng)
    with eng.connect() as c:
        row = c.execute(sa.text("SELECT scheduled_at FROM works WHERE id = :i"),
                        {"i": int(b.arcana_work_id)}).first()
    assert str(row.scheduled_at).startswith("2026-10-04 12:00")


@pytest.mark.asyncio
async def test_update_linked_time_noop_when_unlinked():
    eng = _engine()
    b = await _booking(eng, "friends")
    await update_linked_time(b, engine=eng)  # must not raise, nothing to update


# ── task/work marked Done → linked booking 'completed', not cancelled ───────
# Регрессия: Кай отметила "встреча с Mihail Roman" сделанной в Nexus, но
# букинг продолжал показывать её как занято — не было моста обратно.

@pytest.mark.asyncio
async def test_task_done_completes_linked_friends_booking():
    eng = _engine()
    b = await link_booking(await _booking(eng, "friends"), engine=eng)
    await complete_linked_booking(user_id="u1", nexus_task_id=b.nexus_task_id, engine=eng)
    updated = await get_booking(booking_id=b.id, user_id=b.user_id, engine=eng)
    assert updated.status == "completed"


@pytest.mark.asyncio
async def test_work_done_completes_linked_arcana_booking():
    eng = _engine()
    b = await link_booking(await _booking(eng, "arcana"), engine=eng)
    await complete_linked_booking(user_id="u1", arcana_work_id=b.arcana_work_id, engine=eng)
    updated = await get_booking(booking_id=b.id, user_id=b.user_id, engine=eng)
    assert updated.status == "completed"


@pytest.mark.asyncio
async def test_complete_linked_booking_noop_when_unlinked():
    eng = _engine()
    await complete_linked_booking(user_id="u1", nexus_task_id=None, engine=eng)  # must not raise


@pytest.mark.asyncio
async def test_complete_linked_booking_does_not_touch_already_terminal_status():
    """Не перезаписываем cancelled/declined обратно в completed, если задачу
    отметили Done уже ПОСЛЕ того как бронь отменили вручную."""
    eng = _engine()
    b = await link_booking(await _booking(eng, "friends"), engine=eng)
    from core.booking.repo import set_booking_status
    await set_booking_status(b.id, "cancelled_by_owner", user_id=b.user_id, engine=eng)
    await complete_linked_booking(user_id="u1", nexus_task_id=b.nexus_task_id, engine=eng)
    updated = await get_booking(booking_id=b.id, user_id=b.user_id, engine=eng)
    assert updated.status == "cancelled_by_owner"


# ── reply на бронь: set_booking_note + update_linked_title ──────────────────

def _task_title(eng, task_id):
    with eng.connect() as c:
        return c.execute(sa.text("SELECT title FROM tasks WHERE id = :i"), {"i": int(task_id)}).scalar()


@pytest.mark.asyncio
async def test_set_booking_note_updates_row():
    from core.booking.repo import set_booking_note
    eng = _engine()
    b = await _booking(eng, "friends")
    got = await set_booking_note(b.id, "шашлыки", user_id=b.user_id, engine=eng)
    assert got.note == "шашлыки" and got.status == "confirmed"
    assert (await get_booking(booking_id=b.id, user_id=b.user_id, engine=eng)).note == "шашлыки"
    assert await set_booking_note(9999, "x", user_id=b.user_id, engine=eng) is None


@pytest.mark.asyncio
async def test_update_linked_title_rewrites_friends_task_title():
    from core.booking.linkage import update_linked_title
    from core.booking.repo import set_booking_note
    eng = _engine()
    b = await link_booking(await _booking(eng, "friends"), engine=eng)
    assert _task_title(eng, b.nexus_task_id) == "☀️ Встреча: Марина"
    b2 = await set_booking_note(b.id, "шашлыки", user_id=b.user_id, engine=eng)
    with edit_on(eng):
        await update_linked_title(b2, engine=eng)
    assert _task_title(eng, b.nexus_task_id) == "☀️ шашлыки"
    b3 = await set_booking_note(b.id, "", user_id=b.user_id, engine=eng)  # пусто → дефолтный заголовок
    with edit_on(eng):
        await update_linked_title(b3, engine=eng)
    assert _task_title(eng, b.nexus_task_id) == "☀️ Встреча: Марина"


@pytest.mark.asyncio
async def test_update_linked_title_skips_arcana_and_unlinked_and_never_raises():
    from core.booking.linkage import update_linked_title
    eng = _engine()
    arc = await link_booking(await _booking(eng, "arcana"), engine=eng)
    await update_linked_title(arc, engine=eng)  # не friends → no-op
    with eng.connect() as c:
        assert c.execute(sa.text("SELECT title FROM works WHERE id = :i"),
                         {"i": int(arc.arcana_work_id)}).scalar() == "🔮 Марина: консультация"
    await update_linked_title(await _booking(eng, "friends"), engine=eng)  # без задачи — no-op
    broken = (await link_booking(await _booking(eng, "friends"), engine=eng))
    with eng.begin() as c:
        c.execute(sa.text("DROP TABLE tasks"))
    await update_linked_title(broken, engine=eng)  # БД сломана — не бросает


def _rows(eng):
    with eng.connect() as c:
        return c.execute(sa.text(
            "SELECT t.title, t.user_id, s.code, t.deadline FROM tasks t JOIN task_status s ON s.id = t.status_id")).all()


@pytest.mark.asyncio
async def test_a_booking_or_a_block_with_no_owner_creates_no_task():
    eng = _engine()
    with pytest.raises(NoOwner):                              # such a row would be seen by nobody
        await create_booking(user_id="", context="friends", start_at=START, end_at=START + timedelta(hours=2),
                             status="confirmed", requester_name="Марина", engine=eng)
    b = dataclasses.replace(await _booking(eng, "friends"), user_id="")
    assert (await link_booking(b, engine=eng)).nexus_task_id is None
    session = dataclasses.replace(b, context="arcana")
    assert (await link_booking(session, engine=eng)).arcana_work_id is None
    block = {"id": 1, "user_id": "", "start_at": START, "end_at": START + timedelta(hours=2), "reason": "дача"}
    assert not (await link_block(block, engine=eng)).get("nexus_task_id")
    assert _rows(eng) == []


@pytest.mark.asyncio
async def test_booking_writes_do_not_touch_a_task_of_another_owner():
    """A link that points at someone else's task changes nothing there: not on cancel, move or rename."""
    eng = _engine()
    b = await link_booking(await _booking(eng, "friends"), engine=eng)
    foreign = dataclasses.replace(b, user_id="u2", start_at=START + timedelta(days=3), note="другое")
    before = _rows(eng)
    with cancel_on(eng):
        await unlink_booking(foreign, engine=eng)
    await update_linked_time(foreign, engine=eng)
    await update_linked_title(foreign, engine=eng)
    with cancel_on(eng):
        await unlink_block(b.nexus_task_id, "u2", engine=eng)
    with cancel_on(eng):
        await unlink_block(b.nexus_task_id, "", engine=eng)
    assert _rows(eng) == before
    with cancel_on(eng):
        await unlink_block(b.nexus_task_id, "u1", engine=eng)
    assert _rows(eng)[0].code == "Archived"
