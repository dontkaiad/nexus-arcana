"""tests/test_recurring_task_status.py — повторяющиеся задачи: статус
«In progress» после клика «Сделано» + Mini App скрывает выполненные сегодня.

Контекст (BACKLOG.md Bug #1):
- Раньше _handle_recurring_task_reset перезаписывал статус в Not started,
  что противоречило ожиданию Кай. Теперь — In progress + Время завершения=now.
- Mini App today.py теперь читает «Время завершения» и не показывает в
  расписании сегодня повторяющиеся задачи, выполненные сегодня.

Privacy: тесты используют generic названия задач и обобщённые группы.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient


# ── «Сделано» на серии (core/deeds, ADR-0079) ───────────────────────────────


def _make_task(*, repeat="Ежедневно", repeat_time="16:00|every_2d",
               deadline="", reminder=""):
    """Task domain object для повторяющейся задачи."""
    from core.repos.pg_tasks_repo import Task
    return Task(
        id="test-task-id",
        title="тестовая задача",
        repeat=repeat,
        repeat_time=repeat_time or "",
        deadline=deadline or "",
        reminder=reminder or "",
        user_id="user-137",
    )


async def _done(task, tz=3) -> dict:
    """«Сделано» поверх подставного хранилища: что записано в даты и когда отмечено."""
    from core import deeds

    written: dict = {}
    repo = MagicMock()
    repo.retrieve_page = AsyncMock(return_value=task)
    repo.record_completion = AsyncMock()

    async def claim_cycle(_id, _user, *, done_at, day_start, props=None):
        written["completed"] = done_at
        written.update(props or {})
        return True

    async def set_props(_id, props, user_id=None):
        written.update(props)

    repo.claim_cycle, repo.set_props = claim_cycle, set_props
    with patch.object(deeds, "_repo", repo), \
         patch("core.day_streak.update_streak", AsyncMock(return_value=None)), \
         patch("core.task_streaks.update_task_streak"), \
         patch("core.bot_notify.clear_task_reminder", AsyncMock()):
        res = await deeds.done(task.id, user_id="user-137", tg_id=999_001, source="test", tz_offset=tz)
    assert res.ok
    return written


@pytest.mark.asyncio
async def test_done_on_a_series_with_a_deadline_shifts_both():
    written = await _done(_make_task(deadline="2026-06-01", reminder="2026-06-01T09:00:00+03:00"))
    assert "completed" in written and "Дедлайн" in written and "Напоминание" in written


@pytest.mark.asyncio
async def test_done_restores_the_canonical_time_after_a_snooze():
    """issue #67: после снуза возвращается HH:MM из «Времени повтора», а не снузенное время."""
    written = await _done(_make_task(reminder="2026-05-10T20:29:00+03:00"))
    reminder = written["Напоминание"]["date"]["start"]
    assert "T16:00" in reminder and "T20:29" not in reminder


@pytest.mark.asyncio
@pytest.mark.parametrize("tz", [3, 5])
async def test_completion_timestamp_uses_user_tz(tz):
    """«Выполнено сегодня» считается по личному поясу."""
    written = await _done(_make_task(), tz=tz)
    assert written["completed"].utcoffset() == timedelta(hours=tz)


@pytest.mark.asyncio
async def test_done_without_a_reminder_computes_the_first_run():
    """#137: напоминание пусто + «Время повтора» → новое напоминание в будущем, в каноническое время."""
    written = await _done(_make_task())
    reminder = datetime.fromisoformat(written["Напоминание"]["date"]["start"])
    assert (reminder.hour, reminder.minute) == (16, 0) and reminder > datetime.now(timezone.utc)


# ── Fix B: today.py фильтр completed_today ──────────────────────────────────

FAKE_TG_ID = 700000001
FAKE_USER_ID = "user-notion-id-fix-1"


@pytest.fixture(autouse=True)
def isolated_cache_b(tmp_path, monkeypatch):
    from miniapp.backend import cache
    db_file = tmp_path / "adhd_cache.db"
    monkeypatch.setattr(cache, "_DB_PATH", str(db_file))
    cache._init_db()
    yield


@pytest.fixture
def client():
    from miniapp.backend.app import app
    from miniapp.backend.auth import current_user_id

    app.dependency_overrides[current_user_id] = lambda: FAKE_TG_ID
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _today_local_date(tz_offset: int = 3):
    return (datetime.now(timezone.utc) + timedelta(hours=tz_offset)).date()


def _make_task_page(task_id, title, *, status="Not started", prio="🔴 Срочно",
                    cat="🏠 Жильё", deadline="", reminder="",
                    repeat_time="", repeat=None, completed=""):
    from core.repos.pg_tasks_repo import Task as PgTask
    return PgTask(
        id=task_id,
        title=title,
        status=status,
        priority=prio,
        category=cat,
        deadline=deadline or "",
        reminder=reminder or "",
        repeat_time=repeat_time or "",
        repeat=repeat or "Нет",
        completed_at=completed or "",
        user_id=FAKE_USER_ID,
    )


def _today_get_response(client, tasks):
    today_date = _today_local_date(3)
    with patch("miniapp.backend.routes.today._tasks_repo.active", AsyncMock(return_value=tasks)), \
         patch("miniapp.backend.routes.today._budget_repo.query", AsyncMock(return_value=[])), \
         patch("miniapp.backend.routes.today.budget_day_limit_from_plan", AsyncMock(return_value=0)), \
         patch("miniapp.backend.routes.today.ask_claude",
               AsyncMock(return_value="tip")), \
         patch("miniapp.backend.routes.today.today_user_tz",
               AsyncMock(return_value=(today_date, 3))), \
         patch("miniapp.backend.routes.today.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("core.day_streak.get_streak", return_value={
             "streak": 0, "best": 0, "last_activity_date": str(today_date),
             "rest_day_date": None, "rest_days_used": 0,
             "streak_start_date": str(today_date),
         }), \
         patch("core.day_streak.is_rest_day_available", return_value=True):
        return client.get("/api/today")


def test_recurring_completed_today_hidden_from_schedule(client):
    """Recurring + completed=сегодня утром → не в scheduled."""
    today_local = _today_local_date(3)
    today_str = today_local.isoformat()
    completed_morning = f"{today_str}T08:00:00+03:00"
    reminder_today = f"{today_str}T16:00:00+03:00"

    tasks = [
        _make_task_page(
            "t-done-today", "повторяющаяся выполнена",
            status="In progress", repeat="Ежедневно",
            repeat_time="16:00|every_2d",
            reminder=reminder_today,
            completed=completed_morning,
        ),
    ]

    resp = _today_get_response(client, tasks)
    assert resp.status_code == 200
    data = resp.json()
    sched_ids = [s["id"] for s in data.get("scheduled", [])]
    assert "t-done-today" not in sched_ids, \
        "выполненная сегодня recurring задача должна быть скрыта из scheduled"


def test_recurring_completed_yesterday_shown_when_today_is_occurrence(client):
    """Recurring + completed=вчера, сегодня=вхождение → в scheduled."""
    today_local = _today_local_date(3)
    today_str = today_local.isoformat()
    yesterday = (today_local - timedelta(days=1)).isoformat()
    completed_yesterday = f"{yesterday}T08:00:00+03:00"
    # Anchor = сегодня → today_date - anchor = 0 days, % 1 == 0 → occurrence
    reminder_today = f"{today_str}T16:00:00+03:00"

    tasks = [
        _make_task_page(
            "t-done-yest", "повторяющаяся вчерашняя",
            status="In progress", repeat="Ежедневно",
            repeat_time="16:00|every_1d",
            reminder=reminder_today,
            completed=completed_yesterday,
        ),
    ]

    resp = _today_get_response(client, tasks)
    assert resp.status_code == 200
    data = resp.json()
    sched_ids = [s["id"] for s in data.get("scheduled", [])]
    assert "t-done-yest" in sched_ids, \
        "вчерашнее выполнение не должно скрывать сегодняшнее вхождение"


def test_recurring_no_completion_default_behavior(client):
    """Recurring без completed_at → стандартное поведение (показ если вхождение сегодня)."""
    today_local = _today_local_date(3)
    today_str = today_local.isoformat()
    reminder_today = f"{today_str}T16:00:00+03:00"

    tasks = [
        _make_task_page(
            "t-fresh", "свежая повторяющаяся",
            status="Not started", repeat="Ежедневно",
            repeat_time="16:00|every_1d",
            reminder=reminder_today,
            completed=None,
        ),
    ]

    resp = _today_get_response(client, tasks)
    assert resp.status_code == 200
    data = resp.json()
    sched_ids = [s["id"] for s in data.get("scheduled", [])]
    assert "t-fresh" in sched_ids


def test_non_recurring_completion_field_does_not_break_today(client):
    """Non-recurring задача с completed_at не должна сломать today.py.

    Done/Complete всё равно фильтруются на уровне _fetch_nexus_tasks; а если
    Не закрыта — completion_today не должен прятать (т.к. repeat_time пуст).
    """
    today_local = _today_local_date(3)
    today_str = today_local.isoformat()
    completed_morning = f"{today_str}T08:00:00+03:00"

    tasks = [
        _make_task_page(
            "t-nonrec", "обычная задача с completed",
            status="Not started", repeat=None, repeat_time="",
            deadline=today_str, completed=completed_morning,
        ),
    ]

    resp = _today_get_response(client, tasks)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    # Без repeat_time guard не срабатывает — задача попадает в today_no_time
    # или scheduled (зависит от наличия времени дедлайна).
    all_ids = (
        [s["id"] for s in data.get("scheduled", [])] +
        [t["id"] for t in data.get("tasks", [])]
    )
    assert "t-nonrec" in all_ids, \
        "non-recurring задача с completed_at должна остаться видимой"


# ── Fix C: #137 — recurring с repeat_time, reminder IS NULL ─────────────────


@pytest.mark.asyncio
async def test_restore_pass3_revives_recurring_without_reminder():
    """restore_reminders_on_startup проход 3: задача с repeat_time и reminder=NULL
    получает reminder в PG и APScheduler job (#137).
    """
    from nexus.handlers import tasks
    from core.repos.pg_tasks_repo import Task as PgTask

    orphan = PgTask(
        id="orphan-1",
        title="каждые 2 дня",
        repeat="Ежедневно",
        repeat_time="16:00|every_2d",
        reminder="",
        deadline="",
        user_id="notion-user-x",
    )

    set_props_calls: list = []
    schedule_calls: list = []

    async def fake_set_props(task_id, props):
        set_props_calls.append((task_id, props))

    async def fake_schedule(chat_id, title, reminder_dt, task_id, tz_offset=3, recipients=None):
        schedule_calls.append((task_id, reminder_dt))

    fake_pg = MagicMock()
    fake_pg.active_with_future_reminder = AsyncMock(return_value=[])
    fake_pg.active_with_past_reminder = AsyncMock(return_value=[])
    fake_pg.active_recurring_without_reminder = AsyncMock(return_value=[orphan])
    fake_pg.active_with_future_deadline_no_reminder = AsyncMock(return_value=[])

    fake_bot = MagicMock()
    fake_scheduler = MagicMock()

    with patch.object(tasks, "_scheduler", fake_scheduler), \
         patch.object(tasks, "_bot", fake_bot), \
         patch.object(tasks._repo, "set_props", AsyncMock(side_effect=fake_set_props)), \
         patch.object(tasks._flow, "schedule_reminder", fake_schedule), \
         patch.object(tasks, "_get_user_tz", AsyncMock(return_value=3)), \
         patch("core.repos.pg_tasks_repo.PgTasksRepo", return_value=fake_pg), \
         patch("core.user_manager.get_user",
               AsyncMock(return_value={"user_id": "notion-user-x"})), \
         patch("core.config.config") as mock_cfg:
        mock_cfg.allowed_ids = [999_001]
        await tasks.restore_reminders_on_startup()

    assert set_props_calls, "set_props должен быть вызван для orphan"
    task_id, props = set_props_calls[0]
    assert task_id == "orphan-1"
    assert "Напоминание" in props

    reminder_iso = props["Напоминание"]["date"]["start"]
    assert "T16:00" in reminder_iso, f"Ожидался T16:00, got {reminder_iso}"

    assert schedule_calls, "scheduler должен получить job для orphan"
    assert schedule_calls[0][0] == "orphan-1"

