"""#686: a finished work closes the booking it was made with — from every entry, through one function."""
from __future__ import annotations

import ast
import pathlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from arcana.repos.works_tables import work_status, works
from arcana.work_cycle import finish_work
from core.owner import NoOwner
from core.booking.tables import booking
from core.db import get_engine
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id

TG = 700000686
OWNER, OTHER = "test-work-owner", "test-work-other"
START = datetime(2027, 1, 12, 9, tzinfo=timezone.utc)
ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def clean():
    with patch("core.user_manager.get_user_id", AsyncMock(return_value=OWNER)):     # who presses in the bot
        yield
    with get_engine().begin() as c:
        c.execute(sa.delete(booking).where(booking.c.user_id.in_([OWNER, OTHER])))
        c.execute(sa.delete(works).where(works.c.title == "Рыжик 686"))


def _work(owner: str = OWNER) -> str:
    with get_engine().begin() as c:
        opened = c.execute(sa.select(work_status.c.id).where(work_status.c.code == "open")).scalar()
        return str(c.execute(works.insert().values(title="Рыжик 686", user_id=owner, status_id=opened)
                             .returning(works.c.id)).scalar())


def _booking(work_id: str, owner: str = OWNER, status: str = "confirmed") -> int:
    with get_engine().begin() as c:
        return c.execute(booking.insert().values(
            user_id=owner, context="arcana", start_at=START, end_at=START + timedelta(hours=1), status=status,
            requester_name="Ника", note="", source="web", token=f"t686-{owner}-{work_id}", arcana_work_id=work_id,
        ).returning(booking.c.id)).scalar()


def _state(work_id: str, booking_id: int) -> tuple:
    with get_engine().connect() as c:
        code = c.execute(sa.select(work_status.c.code).select_from(works.join(
            work_status, works.c.status_id == work_status.c.id)).where(works.c.id == int(work_id))).scalar()
        return code, c.execute(sa.select(booking.c.status).where(booking.c.id == booking_id)).scalar()


def _message() -> MagicMock:
    m = MagicMock()
    m.from_user = SimpleNamespace(id=TG)
    m.chat.id = TG
    m.text = "🔔 Напоминание: Рыжик 686"
    for name in ("answer", "reply", "edit_text", "edit_reply_markup"):
        setattr(m, name, AsyncMock())
    return m


def _call(data: str) -> MagicMock:
    c = MagicMock()
    c.data, c.from_user, c.message, c.answer = data, SimpleNamespace(id=TG), _message(), AsyncMock()
    return c


@pytest.fixture
def client():
    app.dependency_overrides[current_user_id] = lambda: TG
    with patch("miniapp.backend.routes.writes.get_user_id", AsyncMock(return_value=OWNER)), \
         patch("miniapp.backend.undo.get_user_id", AsyncMock(return_value=OWNER)):
        yield TestClient(app)
    app.dependency_overrides.pop(current_user_id, None)


# ── the entries ──────────────────────────────────────────────────────────────

async def miniapp(work_id, client):
    assert client.post(f"/api/arcana/works/{work_id}/done").status_code == 200


async def button(work_id, client):
    from arcana.handlers import work_reminder_kb
    await work_reminder_kb.work_complete(_call(f"work_complete_{work_id}"))


async def reminder(work_id, client):
    from arcana.reminder_adapter import ArcanaReminderAdapter
    await ArcanaReminderAdapter().complete(work_id, "Рыжик 686", tg_id=TG, chat_id=TG, tz_offset=3)


async def by_text(work_id, client):
    from arcana.handlers import works as handler
    with patch.object(handler, "ask_claude", AsyncMock(return_value="Рыжик 686")):
        await handler.handle_work_done(_message(), "сделала Рыжик 686", OWNER)


async def report_cancelled(work_id, client):
    from arcana.handlers import work_report
    pending = {"type": "work_report", "slug": "s", "work_id": work_id, "title": "Рыжик 686", "user_id": OWNER}
    with patch.object(work_report, "get_pending", AsyncMock(return_value=pending)), \
         patch.object(work_report, "delete_pending", AsyncMock()):
        await work_report.cb_work_report_cancel(_call("wrep_cancel:s"))


async def practice_record(work_id, client):
    from core.work_relation import close_work_as_done
    assert await close_work_as_done(work_id, OWNER)


async def checklist(work_id, client):
    from arcana.handlers import lists
    await lists.on_complete_work(_call(f"list_complete_work_{work_id}"))


ENTRIES = [miniapp, button, reminder, by_text, report_cancelled, practice_record, checklist]


@pytest.mark.parametrize("entry", ENTRIES, ids=lambda f: f.__name__)
async def test_every_entry_closes_the_booking(entry, client):
    work_id = _work()
    bid = _booking(work_id)
    await entry(work_id, client)
    assert _state(work_id, bid) == ("done", "completed")


# ── what must not happen ─────────────────────────────────────────────────────

async def test_a_recurring_work_that_moves_on_keeps_its_booking(client):
    work_id = _work()
    bid = _booking(work_id)
    moved = AsyncMock(return_value=("shifted", "2027-01-19"))
    from core.work_relation import close_work_as_done
    weekly = SimpleNamespace(repeat="Еженедельно", title="Рыжик 686", user_id=OWNER, status="open")
    with patch("arcana.work_cycle.complete_recurring_work", moved), \
         patch("arcana.repos.pg_works_repo.PgWorksRepo.find_by_id", AsyncMock(return_value=weekly)):
        await close_work_as_done(work_id, OWNER)
    moved.assert_awaited_once()
    assert _state(work_id, bid) == ("open", "confirmed")


async def test_a_second_press_changes_nothing(client):
    work_id = _work()
    bid = _booking(work_id)
    assert await finish_work(work_id, OWNER)
    with get_engine().begin() as c:                                  # as if the owner had reopened the booking
        c.execute(booking.update().where(booking.c.id == bid).values(status="confirmed"))
    assert await finish_work(work_id, OWNER)
    assert _state(work_id, bid) == ("done", "confirmed")
    assert client.post(f"/api/arcana/works/{work_id}/done").status_code == 200


async def test_a_booking_of_another_owner_is_left_alone():
    work_id = _work()
    bid = _booking(work_id, owner=OTHER)
    assert await finish_work(work_id, OWNER)
    assert _state(work_id, bid) == ("done", "confirmed")


@pytest.mark.parametrize("owner,asking", [("", OWNER), (OWNER, OTHER)])
async def test_a_work_without_an_owner_or_of_another_owner_is_not_found(owner, asking):
    """#367: a number is not enough; the work and its booking stay as they were."""
    work_id = _work(owner=owner)
    bid = _booking(work_id)
    assert await finish_work(work_id, asking) is False
    assert _state(work_id, bid) == ("open", "confirmed")


async def test_done_without_an_asker_is_refused_outright():
    work_id = _work(owner="")
    with pytest.raises(NoOwner):
        await finish_work(work_id, "")
    assert _state(work_id, _booking(work_id))[0] == "open"


async def test_a_work_without_a_booking_and_a_number_that_is_no_work():
    work_id = _work()
    assert await finish_work(work_id, OWNER)
    assert await finish_work("999999999", OWNER) is False


@pytest.mark.parametrize("broken", ["core.booking.linkage.get_booking_by_link",
                                    "core.booking.linkage.set_booking_status"])
async def test_a_failed_booking_sync_does_not_break_done(broken):
    work_id = _work()
    bid = _booking(work_id)
    with patch(broken, AsyncMock(side_effect=RuntimeError("db is away"))):
        assert await finish_work(work_id, OWNER)
    assert _state(work_id, bid) == ("done", "confirmed")


@pytest.mark.parametrize("status", ["pending", "confirmed"])
async def test_the_way_back_in_the_app_returns_the_work_and_the_booking(client, status):
    work_id = _work()
    bid = _booking(work_id, status=status)
    token = client.post(f"/api/arcana/works/{work_id}/done").json()["undo"]
    assert _state(work_id, bid) == ("done", "completed")
    assert client.post("/api/undo", json={"token": token}).status_code == 200
    assert _state(work_id, bid) == ("open", status)


async def test_removing_a_work_is_not_a_meeting_that_happened(client):
    work_id = _work()
    bid = _booking(work_id)
    assert client.post(f"/api/arcana/works/{work_id}/cancel").status_code == 200
    assert _state(work_id, bid) == ("archived", "confirmed")


# ── the guard ────────────────────────────────────────────────────────────────

# Calls with the same names that finish something else: list items and Nexus tasks.
NOT_WORKS = {
    ("arcana/handlers/lists.py", "_repo"), ("nexus/handlers/lists.py", "_repo"),
    ("nexus/handlers/lists.py", "_tm"), ("nexus/handlers/tasks_done.py", "_tasks"),
    ("nexus/handlers/tasks_buttons.py", "tasks"), ("nexus/handlers/tasks_edit.py", "_tasks"),
    ("nexus/handlers/tasks_reminders.py", "tasks"),
}
THE_ONE = ("arcana/work_cycle.py", "repo")


def _closings():
    for folder in ("arcana", "core", "nexus", "miniapp/backend", "zarya"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                    continue
                name = node.func.attr
                done = any(isinstance(a, ast.Constant) and a.value == "done"
                           for a in [*node.args, *[k.value for k in node.keywords]])
                if name in ("mark_done", "mark_work_done") or (name == "set_status" and done):
                    yield str(path.relative_to(ROOT)), ast.unparse(node.func.value)


def test_only_one_function_closes_a_work():
    found = set(_closings())
    assert THE_ONE in found
    assert found - NOT_WORKS - {THE_ONE} == set(), "a work is closed by arcana.work_cycle.finish_work only"


async def test_an_aborted_report_of_a_cancelled_work_says_it_is_cancelled(client):
    from arcana.handlers import work_report
    work_id = _work()
    assert client.post(f"/api/arcana/works/{work_id}/cancel").status_code == 200
    pending = {"type": "work_report", "slug": "s", "work_id": work_id, "title": "Рыжик 686", "user_id": OWNER}
    call = _call("wrep_cancel:s")
    with patch.object(work_report, "get_pending", AsyncMock(return_value=pending)), \
         patch.object(work_report, "delete_pending", AsyncMock()):
        await work_report.cb_work_report_cancel(call)
    assert "отменена" in call.message.answer.await_args.args[0]
