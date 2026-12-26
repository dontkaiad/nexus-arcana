"""#374 — «Сделано» на повторяющейся задаче сдвигает серию одинаково в боте и в Mini App.

Одна реализация (``nexus.handlers.tasks.complete_recurring_task``), два входа:
бот (``_handle_recurring_deadline_done``) и ``POST /api/tasks/{id}/done``.
Время замораживается freezegun; репозиторий — in-memory фейк (PG тут не нужен).
Названия задач вымышленные.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time

from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes.tasks import _serialize_pg_task
from core.repos.pg_tasks_repo import Task

TG = 700000374
USER = "user-374"


class FakeRepo:
    """Минимум PgTasksRepo, который трогает «Сделано»: статус, журнал, props."""

    def __init__(self, task: Task):
        self.task = task
        self.journal: list = []
        self.statuses: list = []

    async def retrieve_page(self, _id):
        return self.task

    async def set_in_progress(self, _id):
        self.task.status = "In progress"
        self.statuses.append("In progress")

    async def set_status(self, _id, status):
        self.task.status = status
        self.statuses.append(status)
        return True

    async def record_completion(self, _id, done_by="", source="app"):
        self.journal.append((done_by, source))
        return True

    async def claim_cycle(self, _id, user_id, *, done_at, day_start, props=None):
        was = self.task.completed_at
        if user_id != self.task.user_id or (was and datetime.fromisoformat(was) >= day_start):
            return False
        self.task.status, self.task.completed_at = "In progress", done_at.isoformat()
        self.statuses.append("In progress")
        await self.set_props(_id, props or {})
        return True

    async def claim_done(self, _id, user_id, *, done_at):
        if user_id != self.task.user_id or self.task.status == "Done":
            return False
        self.task.status, self.task.completed_at = "Done", done_at.isoformat()
        self.statuses.append("Done")
        return True

    async def set_props(self, _id, props, user_id=None):
        if "Статус" in props:
            self.task.status = props["Статус"]["status"]["name"]
        if "Время завершения" in props:
            self.task.completed_at = props["Время завершения"]["date"]["start"]
        if "Дедлайн" in props:
            self.task.deadline = props["Дедлайн"]["date"]["start"]
        if "Напоминание" in props:
            self.task.reminder = props["Напоминание"]["date"]["start"]


def _task(**kw) -> Task:
    base = dict(id="t374", title="полить фикус", status="In progress",
                repeat="Ежедневно", repeat_time="", user_id=USER)
    base.update(kw)
    return Task(**base)


class Env:
    """Патчит всё внешнее вокруг одной задачи и даёт два входа: бот и Mini App."""

    def __init__(self, task: Task, tz: int = 3):
        self.repo = FakeRepo(task)
        self.tz = tz
        self.sched = MagicMock()
        self.schedule_reminder = AsyncMock()
        self.schedule_deadline = AsyncMock()
        self.global_streak = AsyncMock(return_value=None)
        self.task_streak = MagicMock()
        self.notify = AsyncMock()

    def __enter__(self):
        import nexus.handlers.tasks  # noqa: F401 — first: it imports its parts
        from core import deeds
        from nexus.handlers import tasks_done, tasks_edit
        from nexus.handlers import tasks as tm
        from miniapp.backend.routes import writes as w
        self._ps = [
            patch.object(tasks_edit, "_repo", self.repo),
            patch.object(tasks_done, "_repo", self.repo),
            patch.object(tm, "_repo", self.repo),
            patch.object(deeds, "_repo", self.repo),
            patch.object(tm, "get_user_id", AsyncMock(return_value=USER)),
            patch("core.bot_notify.clear_task_reminder", AsyncMock(return_value=False)),
            patch("core.booking.linkage.complete_linked_booking", AsyncMock()),
            patch.object(tm, "_scheduler", self.sched),
            patch.object(tm, "_schedule_reminder", self.schedule_reminder),
            patch.object(tm, "_schedule_deadline_check", self.schedule_deadline),
            patch.object(tm, "_get_user_tz", AsyncMock(return_value=self.tz)),
            patch("core.day_streak.update_streak", self.global_streak),
            patch("core.task_streaks.update_task_streak", self.task_streak),
            patch.object(w, "_tasks_pg_repo", self.repo),
            patch.object(w, "get_user_id", AsyncMock(return_value=USER)),
            patch.object(w, "today_user_tz", AsyncMock(return_value=(date(2000, 1, 1), self.tz))),
            patch.object(w, "notify_user", self.notify),
            patch.object(w, "clear_task_reminder", AsyncMock(return_value=False)),
            patch.object(w, "_cancel_task_jobs", MagicMock()),
        ]
        for p in self._ps:
            p.start()
        app.dependency_overrides[current_user_id] = lambda: TG
        return self

    def __exit__(self, *a):
        for p in self._ps:
            p.stop()
        app.dependency_overrides.clear()

    async def bot_done(self):
        from nexus.handlers import tasks as tm
        msg = MagicMock()
        msg.chat.id = TG
        msg.answer = AsyncMock()
        await msg.answer(tm.done_text(await tm.mark_done(self.repo.task.id, TG, chat_id=TG)))
        return msg

    def miniapp_done(self):
        return TestClient(app).post(f"/api/tasks/{self.repo.task.id}/done")

    def state(self) -> dict:
        t = self.repo.task
        return {
            "status": t.status, "reminder": t.reminder, "deadline": t.deadline,
            "completed_day": (t.completed_at or "")[:10], "journal": len(self.repo.journal),
            "global_streak": self.global_streak.await_count,
            "task_streak": self.task_streak.call_count,
        }


def _msk(y, m, d, hh=0, mm=0) -> str:
    return f"{y:04d}-{m:02d}-{d:02d}T{hh:02d}:{mm:02d}:00+03:00"


# ── правило сдвига ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
@freeze_time("2026-12-17 09:00:00")           # 12:00 МСК
async def test_daily_reminder_eight_days_ago_moves_to_tomorrow_same_time():
    with Env(_task(reminder=_msk(2026, 12, 9, 10, 0))) as env:
        await env.bot_done()
    t = env.repo.task
    assert t.status == "In progress"
    assert t.reminder.startswith("2026-12-18T10:00")        # не «сегодня в 10:00», не 8 шагов назад
    env.schedule_reminder.assert_awaited_once()
    assert env.schedule_reminder.await_args.args[2] == "2026-12-18T10:00"


@pytest.mark.asyncio
@pytest.mark.parametrize("utc_now", ["2026-12-17 12:00:00",    # 15:00 МСК — до 16:00
                                     "2026-12-17 14:00:00"])   # 17:00 МСК — после 16:00
async def test_daily_reminder_today_at_16_moves_to_tomorrow_before_and_after(utc_now):
    with freeze_time(utc_now):
        with Env(_task(reminder=_msk(2026, 12, 17, 16, 0))) as env:
            await env.bot_done()
    assert env.repo.task.reminder.startswith("2026-12-18T16:00")


@pytest.mark.asyncio
@freeze_time("2026-12-17 09:00:00")
async def test_monthly_with_future_date_is_only_marked():
    task = _task(repeat="Ежемесячно", reminder=_msk(2026, 12, 25, 10, 0))
    with Env(task) as env:
        await env.bot_done()
    t = env.repo.task
    assert t.reminder == _msk(2026, 12, 25, 10, 0)           # дату не меняли
    assert t.status == "In progress" and t.completed_at.startswith("2026-12-17")
    assert len(env.repo.journal) == 1                         # но отметка в журнале есть
    env.schedule_reminder.assert_not_awaited()                # и job не трогали


@pytest.mark.asyncio
@freeze_time("2026-12-17 09:00:00")
async def test_double_tap_same_day_does_not_shift_again_or_write_journal():
    with Env(_task(reminder=_msk(2026, 12, 9, 10, 0))) as env:
        await env.bot_done()
        first = env.state()
        msg = await env.bot_done()                            # тот же день
        second = env.state()
    assert first == second                                    # ни сдвига, ни журнала, ни стриков
    assert first["journal"] == 1 and first["global_streak"] == 1 and first["task_streak"] == 1
    assert env.schedule_reminder.await_count == 1
    assert "уже отмечено" in msg.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_next_day_tap_is_a_new_completion():
    with Env(_task(reminder=_msk(2026, 12, 9, 10, 0))) as env:
        with freeze_time("2026-12-17 09:00:00"):
            await env.bot_done()
        with freeze_time("2026-12-18 09:00:00"):
            await env.bot_done()
    assert len(env.repo.journal) == 2
    assert env.repo.task.reminder.startswith("2026-12-19T10:00")


@pytest.mark.asyncio
@freeze_time("2026-12-17 07:00:00")                           # 10:00 МСК
async def test_without_reminder_first_run_of_repeat_time_is_not_today():
    with Env(_task(repeat_time="16:00")) as env:
        await env.bot_done()
    assert env.repo.task.reminder.startswith("2026-12-18T16:00")


# ── пояс пользователя ────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("tz,expected", [
    (9, "2026-12-19T08:00"),      # у неё уже 18 декабря → напоминание «сегодня» → сдвиг
    (3, "2026-12-18T02:00"),      # у неё ещё 17-е → напоминание завтра → только отметка
])
@freeze_time("2026-12-17 20:00:00")
async def test_user_timezone_decides_which_day_is_today(tz, expected):
    rem = "2026-12-17T23:00:00+00:00"                          # = 18 дек 08:00 в +09 / 02:00 в +03
    with Env(_task(reminder=rem), tz=tz) as env:
        await env.bot_done()
    from core.date_extract import to_local_wall
    assert to_local_wall(env.repo.task.reminder, tz).startswith(expected)


# ── бот и Mini App дают одно и то же ─────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("kw", [
    dict(reminder=_msk(2026, 12, 9, 10, 0)),
    dict(reminder=_msk(2026, 12, 17, 16, 0)),
    dict(repeat="Ежемесячно", reminder=_msk(2026, 12, 25, 10, 0)),
    dict(repeat="Еженедельно", reminder=_msk(2026, 12, 1, 9, 30), deadline=_msk(2026, 12, 1, 18, 0)),
    dict(repeat_time="16:00"),
    dict(repeat_time="every_2d", reminder=_msk(2026, 12, 15, 10, 0)),
])
@freeze_time("2026-12-17 09:00:00")
async def test_bot_and_miniapp_end_in_the_same_state(kw):
    with Env(_task(**kw)) as bot_env:
        await bot_env.bot_done()
    with Env(_task(**kw)) as app_env:
        r = app_env.miniapp_done()
    assert r.status_code == 200 and r.json()["status"] == "In progress"
    assert bot_env.state() == app_env.state()
    assert bot_env.schedule_reminder.await_count == app_env.schedule_reminder.await_count


# ── Mini App ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kw,next_day", [
    (dict(repeat="Ежедневно", repeat_time=""), "2026-12-18"),
    (dict(repeat="Нет", repeat_time="every_3d"), "2026-12-20"),    # интервал без «Повтора» тоже серия
])
@freeze_time("2026-12-17 09:00:00")
def test_repeat_without_repeat_time_never_becomes_done(kw, next_day):
    """Раньше без «Времени повтора» задача получала Done и серия умирала."""
    with Env(_task(reminder=_msk(2026, 12, 9, 10, 0), **kw)) as env:
        r = env.miniapp_done()
    assert r.status_code == 200
    assert "Done" not in env.repo.statuses and env.repo.task.status == "In progress"
    assert r.json()["next"] == next_day


@freeze_time("2026-12-17 09:00:00")
def test_miniapp_double_tap_reports_already_done_and_writes_nothing_twice():
    with Env(_task(reminder=_msk(2026, 12, 9, 10, 0))) as env:
        c = TestClient(app)
        first = c.post("/api/tasks/t374/done").json()
        snap = env.state()
        second = c.post("/api/tasks/t374/done").json()
    assert first["outcome"] == "shifted" and second["outcome"] == "already_done"
    assert env.state() == snap
    env.notify.assert_not_awaited()                           # из приложения в чат не пишет ни один тап


@freeze_time("2026-12-17 09:00:00")
def test_one_shot_task_still_becomes_done_in_miniapp():
    with Env(_task(repeat="Нет", repeat_time="", status="Not started")) as env:
        r = env.miniapp_done()
    assert r.json()["status"] == "Done" and env.repo.statuses == ["Done"]


# ── GET /api/tasks: done_today ───────────────────────────────────────────────

@freeze_time("2026-12-17 09:00:00")
def test_listing_shows_done_today_and_next_date_after_a_page_refresh():
    with Env(_task(reminder=_msk(2026, 12, 9, 10, 0))) as env:
        env.miniapp_done()
    # «обновление страницы» = заново сериализуем то, что лежит в хранилище
    item = _serialize_pg_task(env.repo.task, date(2026, 12, 17), 3)
    assert item["done_today"] is True and item["status"] == "active"
    assert item["next_date"] == "2026-12-18"


def test_done_today_follows_the_users_timezone():
    t = _task(reminder=_msk(2026, 12, 25, 10, 0), completed_at="2026-12-17T21:30:00+00:00")
    assert _serialize_pg_task(t, date(2026, 12, 18), 3)["done_today"] is True     # у неё уже 18-е 00:30
    assert _serialize_pg_task(t, date(2026, 12, 18), 0)["done_today"] is False    # по UTC это вчера
    assert _serialize_pg_task(t, date(2026, 12, 17), 0)["done_today"] is True


def test_one_shot_task_is_never_done_today():
    t = _task(repeat="Нет", repeat_time="", completed_at="2026-12-17T09:00:00+00:00")
    assert _serialize_pg_task(t, date(2026, 12, 17), 0)["done_today"] is False


@freeze_time("2026-12-17 22:30:00")          # already the 18th in UTC+3, still the 17th in UTC
async def test_utc_zero_is_a_zone_and_not_the_default_one():
    with Env(_task(reminder="2026-12-17T09:00:00+00:00"), tz=0) as env:
        await env.bot_done()
        assert env.state()["completed_day"] == "2026-12-17"
