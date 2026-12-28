"""#375 — «Готово» на повторяющейся Работе Arcana: бот и Mini App дают один итог.

Входы: Mini App (`POST /api/arcana/works/{id}/done`), кнопка ✅ на напоминании, завершение работы из
чеклиста. Все идут в ``complete_recurring_work``: серия сдвигается, статус остаётся 'open', повторное
«Готово» в тот же день ничего не меняет, одноразовая работа закрывается как раньше. Названия вымышленные.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time

from arcana.repos.works_repo import Work
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id

TG = 424242
MSK = timezone(timedelta(hours=3))
NOW = "2026-12-17 09:00:00"          # 12:00 МСК


@pytest.fixture(autouse=True)
def _record_is_own():
    """The repos here are fakes: whose record it is is checked in tests/test_miniapp_record_owner.py."""
    with patch("miniapp.backend.routes._owned.owns", AsyncMock(return_value=True)):
        yield


class FakeWorks:
    """Одна Работа в памяти; интерфейс — то, что трогают три входа."""

    def __init__(self, work: Work):
        self.work = work
        self.statuses: list[str] = []
        self.cycles = 0

    async def find_by_id(self, _id, user_id):
        return self.work

    async def reschedule_cycle(self, _id, user_id, deadline=None, reminder=None):
        self.cycles += 1
        self.work.status = "open"
        if deadline is not None:
            self.work.deadline_dt = deadline
        if reminder is not None:
            self.work.reminder_dt = reminder
        return True

    async def set_status(self, _id, status, user_id):
        self.statuses.append(status)
        self.work.status = status
        return True

    async def mark_done(self, _id, user_id):
        return await self.set_status(_id, "done", user_id)

    def state(self) -> dict:
        w = self.work
        return {"status": w.status, "deadline": w.deadline_dt, "reminder": w.reminder_dt,
                "cycles": self.cycles, "closed": "done" in self.statuses}


def _work(**kw) -> Work:
    base = dict(
        id="42", user_id="u1", title="Полив рассады", priority="Важно", deadline_str="", category_str="",
        has_client=False, status="open",
        deadline_dt=datetime(2026, 12, 9, 10, 0, tzinfo=MSK),
        reminder_dt=datetime(2026, 12, 9, 10, 0, tzinfo=MSK),
        repeat="Ежедневно", repeat_time="10:00",
    )
    base.update(kw)
    return Work(**base)


class Env:
    def __init__(self, work: Work):
        self.fake = FakeWorks(work)
        self._cm: list = []

    def __enter__(self):
        flow = MagicMock()
        flow.schedule_reminder = AsyncMock()
        flow.schedule_deadline_check = AsyncMock()
        for p in (
            patch("arcana.repos.pg_works_repo.PgWorksRepo", return_value=self.fake),
            patch("miniapp.backend.routes.writes._works_pg_repo", self.fake),
            patch("miniapp.backend.routes.writes.notify_user", AsyncMock()),
            patch("miniapp.backend.routes.writes.get_user_id", AsyncMock(return_value="u1")),
            patch("miniapp.backend.routes.writes.today_user_tz", AsyncMock(return_value=(None, 3))),
            patch("arcana.bot.arcana_reminder_flow", flow),
            patch("core.user_manager.get_user_id", AsyncMock(return_value="u1")),
            patch("core.user_manager.get_tg_ids_for_user", AsyncMock(return_value=[TG])),
            patch("core.shared_handlers.get_user_tz", AsyncMock(return_value=3)),
        ):
            p.start()
            self._cm.append(p)
        app.dependency_overrides[current_user_id] = lambda: TG
        return self

    def __exit__(self, *a):
        app.dependency_overrides.clear()
        for p in reversed(self._cm):
            p.stop()


def _call(data: str) -> MagicMock:
    c = MagicMock()
    c.data = data
    c.from_user = SimpleNamespace(id=TG)
    c.answer = AsyncMock()
    c.message = MagicMock()
    c.message.text = "🔔 Напоминание: Полив рассады"
    c.message.chat.id = TG
    for n in ("answer", "reply", "edit_text", "edit_reply_markup"):
        setattr(c.message, n, AsyncMock())
    return c


async def miniapp(env: Env):
    assert TestClient(app).post("/api/arcana/works/42/done").status_code == 200


async def button(env: Env):
    from arcana.handlers import work_reminder_kb as wk
    with patch.object(wk, "_get_tz", AsyncMock(return_value=3)):
        await wk.work_complete(_call("work_complete_42"))


async def checklist(env: Env):
    from arcana.handlers import lists
    await lists.on_complete_work(_call("list_complete_work_42"))


ENTRIES = {"miniapp": miniapp, "button": button, "checklist": checklist}


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ENTRIES)
async def test_every_entry_shifts_the_series_and_keeps_it_open(entry):
    with freeze_time(NOW), Env(_work()) as env:
        await ENTRIES[entry](env)
    st = env.fake.state()
    assert st["status"] == "open" and not st["closed"] and st["cycles"] == 1
    assert st["reminder"].astimezone(MSK).strftime("%Y-%m-%d %H:%M") == "2026-12-18 10:00"


@pytest.mark.asyncio
async def test_all_entries_end_in_the_same_state():
    states = {}
    for name, fn in ENTRIES.items():
        with freeze_time(NOW), Env(_work()) as env:
            await fn(env)
        states[name] = env.fake.state()
    assert {n: s for n, s in states.items() if s != states["miniapp"]} == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ENTRIES)
async def test_second_tap_on_the_same_day_changes_nothing(entry):
    with freeze_time(NOW), Env(_work()) as env:
        await ENTRIES[entry](env)
        first = env.fake.state()
        await ENTRIES[entry](env)
        assert env.fake.state() == first


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["miniapp", "button"])
async def test_two_different_entries_the_same_day_shift_once(entry):
    with freeze_time(NOW), Env(_work()) as env:
        await ENTRIES[entry](env)
        other = "button" if entry == "miniapp" else "miniapp"
        await ENTRIES[other](env)
    assert env.fake.cycles == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ENTRIES)
async def test_one_shot_work_is_still_closed(entry):
    with freeze_time(NOW), Env(_work(repeat="Нет", repeat_time="")) as env:
        await ENTRIES[entry](env)
    assert env.fake.statuses == ["done"] and env.fake.cycles == 0


@pytest.mark.asyncio
async def test_miniapp_without_reminder_shifts_by_deadline():
    with freeze_time(NOW), Env(_work(reminder_dt=None)) as env:
        await miniapp(env)
    assert env.fake.work.deadline_dt.astimezone(MSK).strftime("%Y-%m-%d") == "2026-12-18"


@pytest.mark.asyncio
async def test_works_do_not_touch_task_streaks():
    """ADR-0023: у Работ нет стриков."""
    with freeze_time(NOW), Env(_work()) as env, \
         patch("core.task_streaks.update_task_streak") as streak:
        await miniapp(env)
    streak.assert_not_called()
