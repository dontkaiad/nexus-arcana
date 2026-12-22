"""Tests for GET /api/today — Mini App backend wave 1."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from miniapp.backend import cache
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes.today import first_emoji
from core.repos.pg_finance_repo import BudgetEntry
from nexus.repos.pg_tasks_repo import Task as PgTask


FAKE_TG_ID = 700000001
FAKE_USER_ID = "user-notion-id-42"


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    """Redirect adhd cache to a tmp SQLite file per test."""
    db_file = tmp_path / "adhd_cache.db"
    monkeypatch.setattr(cache, "_DB_PATH", str(db_file))
    cache._init_db()
    yield


@pytest.fixture
def client():
    """TestClient with auth dep overridden to return a fixed tg_id."""
    app.dependency_overrides[current_user_id] = lambda: FAKE_TG_ID
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _today_local_iso(tz_offset: int = 3) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=tz_offset)).strftime("%Y-%m-%d")


def _today_local_date(tz_offset: int = 3):
    return (datetime.now(timezone.utc) + timedelta(hours=tz_offset)).date()


def _make_task(task_id, title, *, status="Not started", prio="🔴 Срочно",
               cat="🏥 Здоровье", deadline="", reminder="",
               repeat_time="", repeat=None, completed_at=""):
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
        completed_at=completed_at or "",
        user_id=FAKE_USER_ID,
    )


def _make_expense(amount: float):
    return {"id": "fin-1", "properties": {"Сумма": {"number": amount}}}



# ─── first_emoji ──────────────────────────────────────────────────────────────

def test_first_emoji_picks_symbol():
    assert first_emoji("🔴 Срочно") == "🔴"
    assert first_emoji("💻 Подписки") == "💻"
    assert first_emoji("⚪ Можно потом") == "⚪"


def test_first_emoji_returns_empty_when_no_emoji():
    assert first_emoji("Срочно") == ""
    assert first_emoji("") == ""


# ─── /api/today ───────────────────────────────────────────────────────────────

def test_today_returns_all_keys_and_classifies_tasks(client):
    tz = 3
    today = _today_local_iso(tz)
    yesterday = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=2)).strftime("%Y-%m-%d")
    tomorrow = (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=3)).strftime("%Y-%m-%d")

    tasks = [
        # overdue — deadline in the past
        _make_task("t-overdue", "Налоги", deadline=yesterday, cat="💳 Прочее",
                   prio="🟡 Важно"),
        # scheduled — deadline today with time + reminder 60 min before
        _make_task("t-sched", "Врач",
                   deadline=f"{today}T09:00:00+03:00",
                   reminder=f"{today}T08:00:00+03:00",
                   cat="🏥 Здоровье", prio="🔴 Срочно"),
        # scheduled — repeating task with repeat_time
        _make_task("t-repeat", "Витамины",
                   deadline=None, repeat_time="08:30", repeat="Ежедневно",
                   cat="🏥 Здоровье", prio="🟡 Важно"),
        # today without time — goes to tasks
        _make_task("t-today", "Разобрать лоток",
                   deadline=today, cat="🏠 Жильё", prio="⚪ Можно потом"),
        # future — goes to tasks
        _make_task("t-future", "Отправить счёт",
                   deadline=tomorrow, cat="💻 Подписки", prio="🟡 Важно"),
    ]
    expenses = [
        BudgetEntry(id="f1", description="test", amount=1500, category="🚬 Привычки",
                    type_="💸 Расход", source="💳 Карта", date=today, user_id=""),
        BudgetEntry(id="f2", description="test", amount=1104, category="🍜 Продукты",
                    type_="💸 Расход", source="💳 Карта", date=today, user_id=""),
    ]

    claude_mock = AsyncMock(return_value="Начни с лотка — 2 минуты.")

    with patch("miniapp.backend.routes.today._tasks_repo.active", AsyncMock(return_value=tasks)), \
         patch("miniapp.backend.routes.today._budget_repo.query", AsyncMock(return_value=expenses)), \
         patch("miniapp.backend.routes.today.budget_day_limit_from_plan", AsyncMock(return_value=3000)), \
         patch("miniapp.backend.routes.today.ask_claude", claude_mock), \
         patch("miniapp.backend.routes.today.today_user_tz", AsyncMock(return_value=(_today_local_date(tz), tz))), \
         patch("miniapp.backend.routes.today.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("nexus.handlers.streaks.get_streak",
               return_value={"streak": 8, "best": 12, "last_activity_date": today,
                             "rest_day_date": None, "rest_days_used": 0,
                             "streak_start_date": today}), \
         patch("nexus.handlers.streaks.is_rest_day_available", return_value=True):
        resp = client.get("/api/today")

    assert resp.status_code == 200, resp.text
    data = resp.json()

    # top-level keys
    for key in ("date", "weekday", "tz_offset", "streak", "budget",
                "overdue", "scheduled", "tasks", "adhd_tip"):
        assert key in data, f"missing key: {key}"

    assert data["date"] == today
    assert data["tz_offset"] == tz
    assert data["streak"] == {
        "current": 8,
        "best": 12,
        "last_activity_date": today,
        "rest_day_available": True,
    }

    # budget: default 3000, spent 1500+1104=2604
    assert data["budget"]["day"] == 3000
    assert data["budget"]["spent_today"] == 2604
    assert data["budget"]["left"] == 3000 - 2604
    assert data["budget"]["pct"] == round(2604 / 3000 * 100)

    # classification
    assert len(data["overdue"]) == 1
    assert data["overdue"][0]["id"] == "t-overdue"
    assert data["overdue"][0]["cat"] == "💳 Прочее"
    assert data["overdue"][0]["prio"] == "🟡"
    assert data["overdue"][0]["days_ago"] == 2

    sched_ids = {s["id"] for s in data["scheduled"]}
    assert sched_ids == {"t-sched", "t-repeat"}
    doc = next(s for s in data["scheduled"] if s["id"] == "t-sched")
    assert doc["time"] == "09:00"
    assert doc["reminder_min"] == 60
    vit = next(s for s in data["scheduled"] if s["id"] == "t-repeat")
    assert vit["time"] == "08:30"
    assert vit["reminder_min"] is None
    assert vit["repeat"] == "Ежедневно"

    # wave7.3: в tasks теперь только сегодняшние задачи без времени.
    # Будущие не показываются на главном экране.
    task_ids = [t["id"] for t in data["tasks"]]
    assert "t-today" in task_ids
    assert "t-future" not in task_ids

    assert data["adhd_tip"] == "Начни с лотка — 2 минуты."
    assert claude_mock.await_count == 1


@pytest.mark.parametrize("repeat", ["Еженедельно", "Ежемесячно"])
@pytest.mark.parametrize("days,shown", [(0, True), (3, False)])
def test_today_shows_weekly_and_monthly_only_on_their_day(client, repeat, days, shown):
    day = (_today_local_date() + timedelta(days=days)).isoformat()
    task = _make_task("t-series", "Полить кактус", deadline=f"{day}T16:00:00+03:00",
                      reminder=f"{day}T16:00:00+03:00", repeat_time="16:00", repeat=repeat)
    with patch("miniapp.backend.routes.today._tasks_repo.active", AsyncMock(return_value=[task])), \
         patch("miniapp.backend.routes.today._budget_repo.query", AsyncMock(return_value=[])), \
         patch("miniapp.backend.routes.today.budget_day_limit_from_plan", AsyncMock(return_value=3000)), \
         patch("miniapp.backend.routes.today.ask_claude", AsyncMock(return_value="")), \
         patch("miniapp.backend.routes.today.today_user_tz", AsyncMock(return_value=(_today_local_date(), 3))), \
         patch("miniapp.backend.routes.today.get_user_id", AsyncMock(return_value=FAKE_USER_ID)):
        data = client.get("/api/today").json()
    assert [s["id"] for s in data["scheduled"]] == (["t-series"] if shown else [])


def test_series_falls_on():
    from datetime import date

    from core.recurrence import series_falls_on as falls
    # срок в будущем: только сам срок и напоминание
    assert not falls(date(2026, 12, 22), "Ежемесячно", date(2027, 1, 25), date(2026, 12, 25))
    assert falls(date(2026, 12, 25), "Ежемесячно", date(2027, 1, 25), date(2026, 12, 25))
    # без срока прошедшее напоминание ведёт серию
    assert falls(date(2027, 2, 28), "Ежемесячно", None, date(2027, 1, 31))
    assert not falls(date(2027, 2, 27), "Ежемесячно", None, date(2027, 1, 31))
    assert falls(date(2026, 12, 22), "Еженедельно", None, date(2026, 12, 8))
    assert not falls(date(2026, 12, 23), "Еженедельно", None, date(2026, 12, 8))
    assert not falls(date(2026, 12, 22), "Еженедельно", None, None)


def test_today_progress_total_excludes_no_date_tasks(client):
    """Счётчик «Мой день» (0/N) = scheduled + today_no_time; задачи без даты
    вообще (no_date, весь бэклог) в него НЕ входят, даже если их много."""
    tz = 3
    today = _today_local_iso(tz)
    tasks = [
        _make_task("s1", "Врач", deadline=f"{today}T09:00:00+03:00",
                   cat="🏥 Здоровье", prio="🟡 Важно"),                       # scheduled
        _make_task("t1", "Разобрать лоток", deadline=today,
                   cat="🏠 Быт", prio="⚪ Можно потом"),                       # today_no_time
        _make_task("n1", "Прочитать статью", cat="💡 Инсайт", prio="⚪ Можно потом"),   # no_date
        _make_task("n2", "Разобрать шкаф", cat="🏠 Быт", prio="⚪ Можно потом"),        # no_date
        _make_task("n3", "Позвонить в банк", cat="💳 Прочее", prio="⚪ Можно потом"),   # no_date
    ]

    with patch("miniapp.backend.routes.today._tasks_repo.active", AsyncMock(return_value=tasks)), \
         patch("miniapp.backend.routes.today._budget_repo.query", AsyncMock(return_value=[])), \
         patch("miniapp.backend.routes.today.budget_day_limit_from_plan", AsyncMock(return_value=0)), \
         patch("core.budget.get_limits", AsyncMock(return_value={})), \
         patch("miniapp.backend.routes.today.ask_claude", AsyncMock(return_value="tip")), \
         patch("miniapp.backend.routes.today.today_user_tz",
               AsyncMock(return_value=(_today_local_date(tz), tz))), \
         patch("miniapp.backend.routes.today.get_user_id", AsyncMock(return_value=FAKE_USER_ID)), \
         patch("nexus.handlers.streaks.get_streak",
               return_value={"streak": 0, "best": 0, "last_activity_date": None,
                             "rest_day_date": None, "rest_days_used": 0, "streak_start_date": None}), \
         patch("nexus.handlers.streaks.is_rest_day_available", return_value=False):
        data = client.get("/api/today").json()

    assert len(data["no_date"]) == 3           # бэклог отдан в ответе (не удалён)
    assert data["progress_total"] == 2         # 1 scheduled + 1 today_no_time, БЕЗ no_date
    assert data["progress_total"] == len(data["scheduled"]) + len(data["tasks"])


def test_today_caches_adhd_tip_across_calls(client):
    tz = 3
    today = _today_local_iso(tz)
    claude_mock = AsyncMock(return_value="Дыши спокойно, ты сегодня точно справишься.")

    with patch("miniapp.backend.routes.today._tasks_repo.active", AsyncMock(return_value=[])), \
         patch("miniapp.backend.routes.today._budget_repo.query", AsyncMock(return_value=[])), \
         patch("miniapp.backend.routes.today.budget_day_limit_from_plan", AsyncMock(return_value=0)), \
         patch("miniapp.backend.routes.today.ask_claude", claude_mock), \
         patch("miniapp.backend.routes.today.today_user_tz", AsyncMock(return_value=(_today_local_date(tz), tz))), \
         patch("miniapp.backend.routes.today.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("nexus.handlers.streaks.get_streak",
               return_value={"streak": 0, "best": 0, "last_activity_date": None,
                             "rest_day_date": None, "rest_days_used": 0,
                             "streak_start_date": None}), \
         patch("nexus.handlers.streaks.is_rest_day_available", return_value=False):
        r1 = client.get("/api/today")
        r2 = client.get("/api/today")

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["adhd_tip"] == "Дыши спокойно, ты сегодня точно справишься."
    assert r2.json()["adhd_tip"] == "Дыши спокойно, ты сегодня точно справишься."
    # второй вызов обслужен из кэша — Claude не вызвался повторно
    assert claude_mock.await_count == 1


def test_today_plan_based_budget_day_limit(client):
    """budget['day'] берётся из budget_day_limit_from_plan, не из hardcoded 3000 (#141)."""
    tz = 3
    today_iso = _today_local_iso(tz)
    expense_entry = BudgetEntry(id="f1", description="test", amount=600,
                                category="🍜 Продукты", type_="💸 Расход",
                                source="💳 Карта", date=today_iso, user_id="")
    with patch("miniapp.backend.routes.today._tasks_repo.active", AsyncMock(return_value=[])), \
         patch("miniapp.backend.routes.today._budget_repo.query",
               AsyncMock(return_value=[expense_entry])), \
         patch("miniapp.backend.routes.today.budget_day_limit_from_plan",
               AsyncMock(return_value=5000)), \
         patch("miniapp.backend.routes.today.ask_claude",
               AsyncMock(return_value="tip")), \
         patch("miniapp.backend.routes.today.today_user_tz",
               AsyncMock(return_value=(_today_local_date(tz), tz))), \
         patch("miniapp.backend.routes.today.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("nexus.handlers.streaks.get_streak",
               return_value={"streak": 0, "best": 0, "last_activity_date": None,
                             "rest_day_date": None, "rest_days_used": 0,
                             "streak_start_date": None}), \
         patch("nexus.handlers.streaks.is_rest_day_available", return_value=False):
        resp = client.get("/api/today")

    assert resp.status_code == 200
    assert resp.json()["budget"]["day"] == 5000
    assert resp.json()["budget"]["spent_today"] == 600
    assert resp.json()["budget"]["left"] == 4400


def _today_ctx(tz=3, expenses_by_from=None, limits=None, day_limit=5000, payday=1):
    """Хелпер: патчит окружение /api/today. expenses_by_from — dict date_from→[entries]."""
    exp = expenses_by_from or {}

    async def fake_query(**kw):
        return exp.get(kw.get("date_from"), [])

    return [
        patch("miniapp.backend.routes.today._tasks_repo.active", AsyncMock(return_value=[])),
        patch("miniapp.backend.routes.today._budget_repo.query", AsyncMock(side_effect=fake_query)),
        patch("miniapp.backend.routes.today.budget_day_limit_from_plan", AsyncMock(return_value=day_limit)),
        patch("core.budget.get_limits", AsyncMock(return_value=(limits or {}))),
        patch("core.budget._budget_payday", AsyncMock(return_value=payday)),
        patch("core.repos.pg_finance_repo.PgNexusBudgetRepo.query", AsyncMock(side_effect=fake_query)),
        patch("miniapp.backend.routes.today.ask_claude", AsyncMock(return_value="tip")),
        patch("miniapp.backend.routes.today.today_user_tz",
              AsyncMock(return_value=(_today_local_date(tz), tz))),
        patch("miniapp.backend.routes.today.get_user_id", AsyncMock(return_value=FAKE_USER_ID)),
        patch("nexus.handlers.streaks.get_streak",
              return_value={"streak": 0, "best": 0, "last_activity_date": None,
                            "rest_day_date": None, "rest_days_used": 0, "streak_start_date": None}),
        patch("nexus.handlers.streaks.is_rest_day_available", return_value=False),
    ]


def _entry(amount, cat, date):
    return BudgetEntry(id=f"e{amount}", description="t", amount=amount, category=cat,
                       type_="💸 Расход", source="💳 Карта", date=date, user_id="")


def test_discretionary_free_no_spending(client):
    """Реальный случай Кай: дискр. лимиты 10000 (без привычек — #259, свой
    недельный лимит), трат по ним 0 → свободно = 10000.
    Отдельно от «Бюджета дня» (day_limit)."""
    tz = 3
    today = _today_local_iso(tz)
    period_start = today[:8] + "01"  # payday=1
    ctx = _today_ctx(tz=tz, day_limit=628,
                     limits={"продукты": 10000, "привычки": 6350,
                             "фикс": 40000, "разовые": 43650},   # фикс/разовые/привычки фильтруются
                     expenses_by_from={today: [], period_start: []})
    import contextlib
    with contextlib.ExitStack() as st:
        for p in ctx:
            st.enter_context(p)
        b = client.get("/api/today").json()["budget"]

    assert b["discretionary_free"] == 10000
    assert b["day"] == 628                       # «Бюджет дня» не тронут
    assert b["spent_today"] == 0


def test_discretionary_free_subtracts_period_spending(client):
    """Транзакция 2000₽ 🍜 Продукты в этом периоде → свободно 10000 − 2000 = 8000."""
    tz = 3
    today = _today_local_iso(tz)
    period_start = today[:8] + "01"
    ctx = _today_ctx(tz=tz,
                     limits={"продукты": 10000, "привычки": 6350},
                     expenses_by_from={
                         today: [_entry(2000, "🍜 Продукты", today)],
                         period_start: [_entry(2000, "🍜 Продукты", today)],
                     })
    import contextlib
    with contextlib.ExitStack() as st:
        for p in ctx:
            st.enter_context(p)
        b = client.get("/api/today").json()["budget"]

    assert b["discretionary_free"] == 8000


def test_discretionary_free_ignores_one_off(client):
    """Bugfix (после #237): 📦 Разовые — параллельный счётчик со своим лимитом,
    НЕ дискреционная трата. Крупная разовая трата не должна обнулять
    «Свободно» (10000 остаётся 10000, а не 10000 − 9313)."""
    tz = 3
    today = _today_local_iso(tz)
    period_start = today[:8] + "01"
    ctx = _today_ctx(tz=tz,
                     limits={"продукты": 10000, "привычки": 6350},
                     expenses_by_from={
                         today: [_entry(9313, "📦 Разовые", today)],
                         period_start: [_entry(9313, "📦 Разовые", today)],
                     })
    import contextlib
    with contextlib.ExitStack() as st:
        for p in ctx:
            st.enter_context(p)
        b = client.get("/api/today").json()["budget"]

    assert b["discretionary_free"] == 10000


def test_spent_today_excludes_parallel_categories(client):
    """«Потрачено сегодня» для «Бюджета дня» не включает 📦 Разовые / 🔒 Фикс
    (у них свой лимит на период). Обычная категория — входит как раньше."""
    tz = 3
    today = _today_local_iso(tz)
    period_start = today[:8] + "01"
    by_from = {today: [_entry(9313, "📦 Разовые", today),   # ← коммуналка, не в счёт
                       _entry(1200, "🍜 Продукты", today)]}  # ← обычная, в счёт
    if period_start != today:          # в первый день месяца ключи совпадают — второй затёр бы первый
        by_from[period_start] = []
    ctx = _today_ctx(tz=tz, day_limit=628,
                     limits={"продукты": 10000, "привычки": 6350},
                     expenses_by_from=by_from)
    import contextlib
    with contextlib.ExitStack() as st:
        for p in ctx:
            st.enter_context(p)
        b = client.get("/api/today").json()["budget"]

    assert b["spent_today"] == 1200          # только Продукты, 9313 Разовых исключены
    assert b["left"] == 628 - 1200
    assert b["pct"] == round(1200 / 628 * 100)


def test_spent_today_query_uses_today_as_date_to(client):
    """_spent_today не включает завтрашние траты — date_to=today (#140)."""
    tz = 3
    today = _today_local_iso(tz)
    tomorrow = (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")

    query_mock = AsyncMock(return_value=[])

    with patch("miniapp.backend.routes.today._tasks_repo.active", AsyncMock(return_value=[])), \
         patch("miniapp.backend.routes.today._budget_repo.query", query_mock), \
         patch("miniapp.backend.routes.today.budget_day_limit_from_plan", AsyncMock(return_value=0)), \
         patch("miniapp.backend.routes.today.ask_claude", AsyncMock(return_value="tip")), \
         patch("miniapp.backend.routes.today.today_user_tz",
               AsyncMock(return_value=(_today_local_date(tz), tz))), \
         patch("miniapp.backend.routes.today.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("nexus.handlers.streaks.get_streak",
               return_value={"streak": 0, "best": 0, "last_activity_date": None,
                             "rest_day_date": None, "rest_days_used": 0,
                             "streak_start_date": None}), \
         patch("nexus.handlers.streaks.is_rest_day_available", return_value=False):
        r = client.get("/api/today")

    assert r.status_code == 200
    kw = query_mock.call_args.kwargs
    assert kw["date_to"] == today, f"date_to должен быть today={today!r}, не tomorrow={tomorrow!r}"
    assert kw["date_to"] != tomorrow


def test_today_rejects_missing_init_data():
    """Без X-Telegram-Init-Data — 401 (dep_override не ставим)."""
    app.dependency_overrides.clear()
    c = TestClient(app)
    resp = c.get("/api/today")
    assert resp.status_code == 401
