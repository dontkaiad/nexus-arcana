"""tests/test_nexus_tasks_feed.py — отдельный .ics-фид задач Nexus для Apple Календаря (ADR-0047).

SQLite in-memory (как test_booking_busy.py): тот же SQL, что в проде, без PG. Время передаётся в функцию, часы не подменяем.
Покрыто: VALARM (в момент напоминания, иначе дедлайна, «весь день» в 10:00 по поясу), пояс, изоляция по user_id,
отсутствие данных Arcana / броней / практики, закрытая и просроченная задача исчезают, стабильный UID, только ближайший
цикл повтора, другой токен, секретная ссылка не светится в логах. Данные вымышленные.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool

from core.booking.busy import busy_intervals
from core.booking.ics import IcsEvent, build_ics
from core.booking.tasks_feed import tasks_feed_events
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes.booking import feed_token, tasks_feed_token
from miniapp.backend.routes.tasks import hidden_from_mcp
from miniapp.backend.server import RedactFeedTokens, install_feed_redaction

UTC = timezone.utc
NOW = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)      # 11:00 МСК
ME, OTHER = "u-me", "u-other"


def _ts(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S+00:00")


def _engine():
    eng = sa.create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with eng.begin() as c:
        c.execute(sa.text("CREATE TABLE task_status (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL)"))
        c.execute(sa.text("CREATE TABLE task_category (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL)"))
        for code in ("Not started", "In progress", "Done", "Archived"):
            c.execute(sa.text("INSERT INTO task_status (code) VALUES (:c)"), {"c": code})
        for code in ("💳 Прочее", "🔮 Практика", "🕯️ Расходники"):
            c.execute(sa.text("INSERT INTO task_category (code) VALUES (:c)"), {"c": code})
        c.execute(sa.text(
            "CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, cat_id INTEGER, deadline TEXT, reminder TEXT, "
            "status_id INTEGER, category_id INTEGER, duration_min INTEGER, user_id TEXT DEFAULT '', "
            "deadline_all_day INTEGER NOT NULL DEFAULT 0, for_sitter INTEGER NOT NULL DEFAULT 0)"))
        c.execute(sa.text(
            "CREATE TABLE works (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, deadline TEXT, scheduled_at TEXT, "
            "status_id INTEGER, duration_min INTEGER, user_id TEXT DEFAULT '')"))
        c.execute(sa.text("CREATE TABLE work_status (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL, "
                          "emoji TEXT, label TEXT NOT NULL DEFAULT '', sort INTEGER DEFAULT 0)"))
        c.execute(sa.text(
            "CREATE TABLE booking (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT DEFAULT '', context TEXT, "
            "start_at TEXT NOT NULL, end_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', "
            "requester_name TEXT DEFAULT '', note TEXT DEFAULT '', token TEXT NOT NULL DEFAULT '', nexus_task_id TEXT, arcana_work_id TEXT)"))
        c.execute(sa.text("CREATE TABLE booking_block (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT DEFAULT '', "
                          "start_at TEXT NOT NULL, end_at TEXT NOT NULL, reason TEXT DEFAULT '')"))
    return eng


def add(eng, title, *, deadline=None, reminder=None, all_day=False, status="Not started", user=ME,
        category="💳 Прочее", duration=None, sitter=False) -> int:
    with eng.begin() as c:
        sid = c.execute(sa.text("SELECT id FROM task_status WHERE code=:c"), {"c": status}).scalar()
        cid = c.execute(sa.text("SELECT id FROM task_category WHERE code=:c"), {"c": category}).scalar()
        return c.execute(sa.text(
            "INSERT INTO tasks (title, deadline, reminder, status_id, category_id, duration_min, user_id, deadline_all_day, "
            "for_sitter) VALUES (:t,:d,:r,:s,:c,:du,:u,:a,:f)"),
            {"t": title, "d": _ts(deadline) if deadline else None, "r": _ts(reminder) if reminder else None, "s": sid,
             "c": cid, "du": duration, "u": user, "a": int(all_day), "f": int(sitter)}).lastrowid


def day(y, m, d) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)          # так бот хранит дедлайн «весь день»: UTC-полночь даты + флаг


async def feed(eng, user=ME, tz=3, now=NOW):
    return await tasks_feed_events(user, tz, hide_category=hidden_from_mcp, now=now, engine=eng)


def by_title(events):
    return {e.summary: e for e in events}


# ── VALARM ───────────────────────────────────────────────────────────────────

async def test_alarm_is_at_the_reminder_when_there_is_one():
    eng = _engine()
    rem = NOW + timedelta(hours=2)
    add(eng, "сдать отчёт", deadline=NOW + timedelta(hours=6), reminder=rem)
    (ev,) = await feed(eng)
    assert ev.start == NOW + timedelta(hours=6) and ev.alarm_at == rem
    ics = build_ics([ev])
    assert "BEGIN:VALARM" in ics and "ACTION:DISPLAY" in ics
    assert f"TRIGGER;VALUE=DATE-TIME:{rem.strftime('%Y%m%dT%H%M%SZ')}" in ics


async def test_alarm_is_at_the_deadline_when_there_is_no_reminder():
    eng = _engine()
    add(eng, "созвон", deadline=NOW + timedelta(hours=5))
    (ev,) = await feed(eng)
    assert ev.alarm_at == NOW + timedelta(hours=5)


async def test_a_reminder_without_a_deadline_is_a_short_event_with_its_alarm():
    eng = _engine()
    rem = NOW + timedelta(hours=3)
    add(eng, "полить цветы", reminder=rem)
    (ev,) = await feed(eng)
    assert ev.start == rem and ev.end == rem + timedelta(minutes=15) and ev.alarm_at == rem and not ev.all_day


async def test_a_reminder_only_task_still_does_not_block_the_zarya_slots():
    eng = _engine()
    add(eng, "полить цветы", reminder=NOW + timedelta(hours=3))
    assert len(await feed(eng)) == 1
    assert await busy_intervals(ME, NOW, NOW + timedelta(days=2), engine=eng, include_all_day=True) == []


async def test_a_past_alarm_is_not_written_but_the_event_stays():
    eng = _engine()
    add(eng, "сдать", deadline=NOW + timedelta(hours=5), reminder=NOW - timedelta(hours=1))
    (ev,) = await feed(eng)
    assert ev.alarm_at is None and "VALARM" not in build_ics([ev])


# ── «весь день» и пояс ───────────────────────────────────────────────────────

@pytest.mark.parametrize("tz,alarm_utc", [(3, "20261218T070000Z"), (9, "20261218T010000Z"), (-5, "20261218T150000Z")])
async def test_all_day_without_a_reminder_alarms_at_ten_local_time(tz, alarm_utc):
    eng = _engine()
    add(eng, "до пятницы", deadline=day(2026, 12, 18), all_day=True)
    (ev,) = await feed(eng, tz=tz)
    ics = build_ics([ev])
    assert "DTSTART;VALUE=DATE:20261218" in ics and "DTEND;VALUE=DATE:20261219" in ics    # дата не плывёт с поясом
    assert f"TRIGGER;VALUE=DATE-TIME:{alarm_utc}" in ics


async def test_all_day_with_a_reminder_alarms_at_the_reminder():
    eng = _engine()
    rem = datetime(2026, 12, 18, 13, 30, tzinfo=UTC)
    add(eng, "до пятницы", deadline=day(2026, 12, 18), all_day=True, reminder=rem)
    (ev,) = await feed(eng)
    assert ev.alarm_at == rem


async def test_the_all_day_boundary_is_the_local_date():
    eng = _engine()
    add(eng, "вчерашнее", deadline=day(2026, 12, 16), all_day=True)
    add(eng, "сегодняшнее", deadline=day(2026, 12, 17), all_day=True)
    # 17.12 21:30 UTC — у UTC+3 уже 18.12 (сегодняшнее ушло), у UTC-5 ещё 17.12 16:30 (осталось)
    late = datetime(2026, 12, 17, 21, 30, tzinfo=UTC)
    assert [e.summary for e in await feed(eng, tz=3, now=late)] == []
    assert [e.summary for e in await feed(eng, tz=-5, now=late)] == ["сегодняшнее"]


# ── что не отдаём ────────────────────────────────────────────────────────────

async def test_closed_cancelled_and_overdue_tasks_are_not_in_the_feed():
    eng = _engine()
    add(eng, "живая", deadline=NOW + timedelta(hours=4))
    add(eng, "готова", deadline=NOW + timedelta(hours=4), status="Done")
    add(eng, "отменена", deadline=NOW + timedelta(hours=4), status="Archived")
    add(eng, "просрочена", deadline=NOW - timedelta(hours=5))
    add(eng, "просрочена на день", deadline=day(2026, 12, 15), all_day=True)
    add(eng, "напоминание прошло", reminder=NOW - timedelta(hours=2))
    assert [e.summary for e in await feed(eng)] == ["живая"]


async def test_a_task_that_gets_closed_disappears_from_the_next_feed():
    eng = _engine()
    tid = add(eng, "сдать", deadline=NOW + timedelta(hours=4))
    assert len(await feed(eng)) == 1
    with eng.begin() as c:
        c.execute(sa.text("UPDATE tasks SET status_id=(SELECT id FROM task_status WHERE code='Done') WHERE id=:i"), {"i": tid})
    assert await feed(eng) == []


async def test_a_recurring_task_is_one_event_for_the_nearest_cycle_and_the_uid_survives_the_shift():
    eng = _engine()
    tid = add(eng, "зарядка", deadline=NOW + timedelta(hours=20), reminder=NOW + timedelta(hours=19))
    (first,) = await feed(eng)
    with eng.begin() as c:   # «Сделано»: бот двигает ту же строку на следующий цикл
        c.execute(sa.text("UPDATE tasks SET deadline=:d, reminder=:r WHERE id=:i"),
                  {"d": _ts(NOW + timedelta(hours=44)), "r": _ts(NOW + timedelta(hours=43)), "i": tid})
    (second,) = await feed(eng)
    assert first.uid == second.uid == f"nexus-task-{tid}@heylark"
    assert second.start == NOW + timedelta(hours=44)
    assert "RRULE" not in build_ics([first])


async def test_the_uid_is_stable_between_two_requests():
    eng = _engine()
    add(eng, "дело", deadline=NOW + timedelta(hours=4))
    assert [e.uid for e in await feed(eng)] == [e.uid for e in await feed(eng)]


async def test_a_sitter_task_is_silent_for_the_owner_during_the_care_period():
    eng = _engine()
    add(eng, "лоток", deadline=NOW + timedelta(hours=4), sitter=True)
    with patch("core.care.is_active", return_value=True):
        assert await feed(eng) == []
    with patch("core.care.is_active", return_value=False):
        assert len(await feed(eng)) == 1


# ── изоляция и отсутствие чужих данных ───────────────────────────────────────

async def test_only_the_owners_tasks_and_never_those_without_an_owner():
    eng = _engine()
    add(eng, "моя", deadline=NOW + timedelta(hours=4))
    add(eng, "чужая", deadline=NOW + timedelta(hours=4), user=OTHER)
    add(eng, "ничья", deadline=NOW + timedelta(hours=4), user="")
    assert [e.summary for e in await feed(eng, user=ME)] == ["моя"]
    assert [e.summary for e in await feed(eng, user=OTHER)] == ["чужая"]
    assert await feed(eng, user="") == []                       # пустой владелец — пустой фид, а не «все»


async def test_no_arcana_work_booking_block_or_practice_task_gets_in():
    eng = _engine()
    add(eng, "обычное", deadline=NOW + timedelta(hours=4))
    add(eng, "разобрать колоду Тучки", deadline=NOW + timedelta(hours=4), category="🔮 Практика")
    add(eng, "свечи для Пончика", deadline=NOW + timedelta(hours=4), category="🕯️ Расходники")
    booked = add(eng, "встреча: шашлыки", deadline=NOW + timedelta(hours=6))
    with eng.begin() as c:
        c.execute(sa.text("INSERT INTO works (title, scheduled_at, user_id) VALUES ('расклад для Рыжика', :s, :u)"),
                  {"s": _ts(NOW + timedelta(hours=3)), "u": ME})
        c.execute(sa.text("INSERT INTO booking (user_id, context, start_at, end_at, status, requester_name, note, nexus_task_id)"
                          " VALUES (:u,'friends',:s,:e,'confirmed','Тучка','шашлыки',:t)"),
                  {"u": ME, "s": _ts(NOW + timedelta(hours=6)), "e": _ts(NOW + timedelta(hours=7)), "t": str(booked)})
        c.execute(sa.text("INSERT INTO booking_block (user_id, start_at, end_at, reason) VALUES (:u,:s,:e,'отпуск')"),
                  {"u": ME, "s": _ts(NOW), "e": _ts(NOW + timedelta(days=3))})
    events = await feed(eng)
    assert [e.summary for e in events] == ["обычное"]
    ics = build_ics(events)
    for leaked in ("Тучка", "Пончик", "Рыжик", "расклад", "шашлыки", "отпуск"):
        assert leaked not in ics


# ── маршруты, токен, логи ────────────────────────────────────────────────────

TG, UID = 999001, "owner-uid-1"


@pytest.fixture
def client():
    with patch("core.config.config.allowed_ids", [TG]), \
         patch("core.config.config.session_secret", "test-secret"), \
         patch("core.user_manager.get_user_id", AsyncMock(return_value=UID)), \
         patch("core.location.get_user_tz", AsyncMock(return_value=5)):
        yield TestClient(app, base_url="http://app.example")


def test_the_tasks_feed_has_its_own_token_and_the_two_feeds_do_not_open_each_other(client):
    mine, old = tasks_feed_token(UID), feed_token(UID)
    assert mine and mine != old
    with patch("core.booking.tasks_feed.tasks_feed_events", AsyncMock(return_value=[])) as ev:
        assert client.get(f"/feed/nexus/{mine}.ics").status_code == 200
        ev.assert_awaited_once()
        assert ev.await_args.args == (UID, 5)                       # владелец и его пояс
        assert client.get(f"/feed/nexus/{old}.ics").status_code == 404
        assert client.get(f"/feed/{mine}.ics").status_code == 404   # старый фид новым токеном не открыть
        assert client.get("/feed/nexus/deadbeef.ics").status_code == 404


def test_the_feed_is_off_without_a_session_secret(client):
    with patch("core.config.config.session_secret", ""):
        assert tasks_feed_token(UID) == ""
        assert client.get("/feed/nexus/" + "a" * 40 + ".ics").status_code == 404
        app.dependency_overrides[current_user_id] = lambda: TG
        try:
            assert client.get("/api/booking/nexus-feed-url").status_code == 503
        finally:
            app.dependency_overrides.clear()


def test_the_button_endpoint_gives_a_webcal_link_that_opens_the_feed(client):
    app.dependency_overrides[current_user_id] = lambda: TG
    try:
        r = client.get("/api/booking/nexus-feed-url")
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    url = r.json()["url"]
    assert url == f"webcal://app.example/feed/nexus/{tasks_feed_token(UID)}.ics"
    with patch("core.booking.tasks_feed.tasks_feed_events", AsyncMock(return_value=[])):
        assert client.get("/feed/nexus/" + url.rsplit("/", 1)[1]).status_code == 200


def test_the_old_booking_feed_is_unchanged_it_has_no_alarms():
    t0 = datetime(2026, 9, 15, 9, 0, tzinfo=UTC)
    out = build_ics([IcsEvent(uid="a@heylark", start=t0, end=t0 + timedelta(hours=1), summary="созвон")])
    assert "VALARM" not in out and "TRIGGER" not in out


def test_the_secret_link_is_never_logged(client, caplog):
    app.dependency_overrides[current_user_id] = lambda: TG
    caplog.set_level(logging.DEBUG)
    try:
        url = client.get("/api/booking/nexus-feed-url").json()["url"]
        token = url.rsplit("/", 1)[1][:-4]
        with patch("core.booking.tasks_feed.tasks_feed_events", AsyncMock(return_value=[])):
            client.get(f"/feed/nexus/{token}.ics")
            client.get("/feed/nexus/" + "0" * 40 + ".ics")             # неверный токен тоже не должен попасть в лог
    finally:
        app.dependency_overrides.clear()
    # httpx — это клиент самого теста (он печатает URL со своей стороны); нас интересует всё, что пишет сервер
    server_log = "\n".join(r.getMessage() for r in caplog.records if r.name.split(".")[0] not in ("httpx", "httpcore"))
    assert token not in server_log and "0" * 40 not in server_log


@pytest.mark.parametrize("path", ["/feed/nexus/" + "ab12" * 10 + ".ics", "/feed/" + "ab12" * 10 + ".ics"])
def test_uvicorns_access_line_blanks_the_feed_token(path):
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:5", "GET", path, "1.1", 200), None)
    assert RedactFeedTokens().filter(rec) is True
    assert "ab12" not in rec.getMessage() and "<hidden>" in rec.getMessage()
    assert rec.getMessage().endswith("200")


def test_the_redaction_is_installed_once_and_survives_uvicorn_configuring_its_loggers():
    import uvicorn
    install_feed_redaction()
    uvicorn.Config(app)                                                   # переконфигурирует логгеры uvicorn
    install_feed_redaction()
    access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, RedactFeedTokens) for f in access.filters) == 1


async def test_no_alarms_while_the_computer_rings_the_events_stay():
    """ADR-0082: the browser shows the reminder itself."""
    eng = _engine()
    add(eng, "сдать отчёт", deadline=NOW + timedelta(hours=6), reminder=NOW + timedelta(hours=2))
    (ev,) = await tasks_feed_events(ME, 3, hide_category=hidden_from_mcp, now=NOW, engine=eng, alarms=False)
    assert ev.summary == "сдать отчёт" and ev.alarm_at is None
