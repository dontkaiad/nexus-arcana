"""tests/test_tz_change.py — смена часового пояса владельца (#387, docs/specs/TIMEZONE.md).

Правило: разовое остаётся в том же МОМЕНТЕ (и помнит пояс, в котором поставлено), повторяющееся живёт по МЕСТНЫМ часам
(база серии переставляется), «на весь день» не съезжает на соседний день; бот, /tz и Mini App дают одинаковый итог.
Реальная БД, вымышленные данные."""
from __future__ import annotations

import importlib.util
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text

import core.location as loc
from arcana.repos.pg_works_repo import PgWorksRepo
from core.db import get_engine
from core.props import _date, _select, _title
from core.tz_change import TzChange, change_user_tz, tz_change_reply
from core.tz_display import explicit_offset, origin_note, reinterpret, zone_label, tz_of
from core.repos.pg_tasks_repo import PgTasksRepo
from tests._legacy_rows import guard_off

REPO = Path(__file__).resolve().parent.parent
OWNER = "test-tz-change-a"
OWNER_B = "test-tz-change-b"
TG_A, TG_A2, TG_B = 700000131, 700000132, 700000133
UTC = timezone.utc


def tz(h: int) -> timezone:
    return timezone(timedelta(hours=h))


def utc(s: str) -> datetime:
    return datetime.fromisoformat(s).astimezone(UTC)


@pytest.fixture(autouse=True)
def _env():
    loc.invalidate_tz_cache()
    for tg in (TG_A, TG_A2, TG_B):
        loc.invalidate_tz_cache(tg)
    with patch.object(loc, "_invalidate_weather_cache"), \
         patch("core.tz_change._rearm_jobs", AsyncMock()):
        yield
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM tasks WHERE user_id LIKE 'test-tz-change-%'"))
        c.execute(text("DELETE FROM works WHERE user_id LIKE 'test-tz-change-%'"))
        c.execute(text("DELETE FROM memories WHERE user_id LIKE 'test-tz-change-%'"))
        c.execute(text("DELETE FROM user_settings WHERE user_id LIKE 'test-tz-change-%'"))
        c.execute(text("DELETE FROM owner_settings WHERE user_id LIKE 'test-tz-change-%'"))
    loc.invalidate_tz_cache()


async def mk_task(owner, title, *, reminder=None, deadline=None, repeat=None, repeat_time=None):
    props = {"Задача": _title(title), "Приоритет": _select("🟡 Важно"), "Категория": _select("💳 Прочее"),
             "🪪 Пользователи": {"relation": [{"id": owner}]}}
    if reminder:
        props["Напоминание"] = _date(reminder)
    if deadline:
        props["Дедлайн"] = _date(deadline)
    tid = await PgTasksRepo().create("", props)
    if repeat:
        await PgTasksRepo().set_repeat_fields(tid, repeat, None, repeat_time, user_id=owner)
    return tid


async def mk_work(owner, title, *, reminder=None, deadline=None, tzo=3, repeat="Нет", repeat_time=None):
    wid = await PgWorksRepo().create(title, deadline=deadline, user_id=owner, tz_offset=tzo,
                                     repeat=repeat, repeat_time=repeat_time)
    if reminder:
        await PgWorksRepo().set_reminder(wid, reminder, owner)
    return wid


def task_row(tid):
    with get_engine().connect() as c:
        return c.execute(text("SELECT reminder, deadline, tz_offset, deadline_all_day FROM tasks WHERE id=:i"),
                         {"i": int(tid)}).fetchone()


def work_row(wid):
    with get_engine().connect() as c:
        return c.execute(text("SELECT reminder, deadline, tz_offset FROM works WHERE id=:i"), {"i": int(wid)}).fetchone()


def _shown(moment, current: int, origin) -> str:
    """The clock in the current zone, plus the origin note when there is one."""
    note = origin_note(moment, current, origin)
    return moment.astimezone(tz_of(current)).strftime("%H:%M") + (f" ({note})" if note else "")


# ── pure helpers ──────────────────────────────────────────────────────────────

def test_zone_label_and_origin_note():
    assert zone_label(3) == "МСК" and zone_label(5) == "UTC+5" and zone_label(-5) == "UTC-5"
    moment = utc("2026-12-20T11:00:00+00:00")                       # 14:00 UTC+3 = 16:00 UTC+5
    # the original is on another date than the current local one → the date is shown
    late = utc("2026-12-20T20:30:00+00:00")                                    # 23:30 on 20.12 in UTC+3, 01:30 on 21.12 in UTC+5
    assert origin_note(late, 5, 3) == "20.12 23:30 МСК"
    assert origin_note(late, 3, 5) == "21.12 01:30 UTC+5"


def test_explicit_offset_ignores_utc_dates_and_fractions():
    assert explicit_offset("2026-12-20T16:00+05:00") == 5
    assert explicit_offset("2026-12-20T16:00:00-03:00") == -3
    for not_a_zone in ("2026-12-20T16:00Z", "2026-12-20T16:00+00:00", "2026-12-20", "2026-12-20T16:00",
                       "2026-12-20T16:00+05:30", "", None):
        assert explicit_offset(not_a_zone) is None


def test_reinterpret_is_its_own_inverse():
    moment = utc("2026-12-21T13:00:00+00:00")                        # 16:00 UTC+3
    there = reinterpret(moment, 3, 5)
    assert there == utc("2026-12-21T11:00:00+00:00")                 # 16:00 UTC+5: another moment
    assert reinterpret(there, 5, 3) == moment


def test_reply_text():
    assert tz_change_reply(TzChange(3, 5, 2)) == (
        "Пояс UTC+5. Разовые остались в те же моменты, 2 повтора переставлено по местным часам.")
    assert tz_change_reply(TzChange(3, 5, 1)).endswith("1 повтор переставлен по местным часам.")
    assert tz_change_reply(TzChange(3, 5, 5)).endswith("5 повторов переставлено по местным часам.")
    assert tz_change_reply(TzChange(3, 5, 0)).endswith("повторяющихся нет.")
    assert tz_change_reply(TzChange(5, 5)) == "Пояс UTC+5, без изменений."


# ── the zone of setting is written with the time ──────────────────────────────

@pytest.mark.asyncio
async def test_task_remembers_zone_of_setting():
    a = await mk_task(OWNER, "Тучка: написать", reminder="2026-12-20T14:00+03:00")
    b = await mk_task(OWNER, "Пончик: поить", reminder="2026-12-20T11:00:00+00:00")        # UTC is not a zone of setting
    c = await mk_task(OWNER, "Рыжик: лоток", deadline="2026-12-22")                       # date only
    assert task_row(a).tz_offset == 3
    assert task_row(b).tz_offset is None and task_row(c).tz_offset is None
    await PgTasksRepo().set_props(b, {"Напоминание": _date("2026-12-20T16:00+05:00")})   # edited later in another zone
    assert task_row(b).tz_offset == 5


@pytest.mark.asyncio
async def test_work_remembers_zone_of_setting():
    w = await mk_work(OWNER, "Расклад для Маши", deadline=datetime(2026, 12, 20, 14, 0, tzinfo=tz(3)), tzo=3)
    assert work_row(w).tz_offset == 3
    await PgWorksRepo().set_reminder(w, datetime(2026, 12, 20, 16, 0, tzinfo=tz(5)), OWNER)
    assert work_row(w).tz_offset == 5
    await PgWorksRepo().set_reminder(w, datetime(2026, 12, 20, 12, 0, tzinfo=UTC), OWNER)        # UTC does not overwrite the zone
    assert work_row(w).tz_offset == 5


# ── the rule itself ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_one_off_keeps_moment_and_shows_original_time():
    tid = await mk_task(OWNER, "написать челу", reminder="2026-12-20T14:00+03:00")
    before = task_row(tid)

    res = await change_user_tz(TG_A, offset=5, city="Екатеринбург", user_id=OWNER)

    after = task_row(tid)
    assert (res.old, res.new, res.recurring_moved) == (3, 5, 0)
    assert after.reminder == before.reminder == utc("2026-12-20T11:00:00+00:00")           # the same moment
    assert after.tz_offset == 3                                                           # set in UTC+3
    assert origin_note(after.reminder, 5, after.tz_offset) == "14:00 МСК"
    # the list line of the bot
    from nexus.handlers.tasks import _format_task_dates
    assert _format_task_dates("", "2026-12-20T16:00", tz_offset=5, origin_tz=3) == "🔔 20.12 16:00 (14:00 МСК)"
    assert _format_task_dates("", "2026-12-20T16:00", tz_offset=3, origin_tz=3) == "🔔 20.12 16:00"


@pytest.mark.asyncio
async def test_recurring_task_keeps_local_clock():
    tid = await mk_task(OWNER, "Тучка: таблетка", reminder="2026-12-21T16:00+03:00", repeat="Ежедневно",
                        repeat_time="16:00")

    res = await change_user_tz(TG_A, offset=5, user_id=OWNER)

    row = task_row(tid)
    assert res.recurring_moved == 1
    assert row.reminder.astimezone(tz(5)).strftime("%Y-%m-%d %H:%M") == "2026-12-21 16:00"   # 16:00 stays 16:00 local
    assert row.reminder == utc("2026-12-21T11:00:00+00:00")                                  # = another moment
    assert row.tz_offset == 5                                                                # the series now lives in UTC+5
    assert _shown(row.reminder, 5, row.tz_offset) == "16:00"                            # no brackets


@pytest.mark.asyncio
async def test_recurring_work_keeps_local_clock_and_one_off_work_keeps_moment():
    series = await mk_work(OWNER, "Ритуал на неделю", reminder=datetime(2026, 12, 21, 16, 0, tzinfo=tz(3)),
                           deadline=datetime(2026, 12, 21, 18, 0, tzinfo=tz(3)), repeat="Ежедневно", repeat_time="16:00")
    once = await mk_work(OWNER, "Расклад для Игоря", reminder=datetime(2026, 12, 20, 14, 0, tzinfo=tz(3)),
                         deadline=datetime(2026, 12, 20, 15, 0, tzinfo=tz(3)))
    once_before = work_row(once)

    res = await change_user_tz(TG_A, offset=5, user_id=OWNER)

    s, o = work_row(series), work_row(once)
    assert res.recurring_moved == 1
    assert s.reminder.astimezone(tz(5)).strftime("%H:%M") == "16:00"
    assert s.deadline.astimezone(tz(5)).strftime("%H:%M") == "18:00"
    assert s.tz_offset == 5
    assert (o.reminder, o.deadline) == (once_before.reminder, once_before.deadline)         # moments untouched
    assert o.tz_offset == 3
    assert _shown(o.reminder, 5, o.tz_offset) == "16:00 (14:00 МСК)"


@pytest.mark.asyncio
async def test_there_and_back_restores_the_original_view():
    series = await mk_task(OWNER, "Рыжик: корм", reminder="2026-12-21T16:00+03:00", deadline="2026-12-21T18:00+03:00",
                           repeat="Ежедневно", repeat_time="16:00")
    once = await mk_task(OWNER, "написать челу", reminder="2026-12-20T14:00+03:00")
    work = await mk_work(OWNER, "Ритуал", reminder=datetime(2026, 12, 21, 16, 0, tzinfo=tz(3)), repeat="Ежедневно",
                         repeat_time="16:00")
    snap = (tuple(task_row(series)), tuple(task_row(once)), tuple(work_row(work)))

    assert (await change_user_tz(TG_A, offset=5, user_id=OWNER)).recurring_moved == 2
    assert (await change_user_tz(TG_A, offset=3, user_id=OWNER)).recurring_moved == 2

    assert (tuple(task_row(series)), tuple(task_row(once)), tuple(work_row(work))) == snap


@pytest.mark.asyncio
@pytest.mark.parametrize("new", [5, -5, 1])
async def test_all_day_deadline_keeps_its_day(new):
    from miniapp.backend._helpers import to_local_date
    task = await mk_task(OWNER, "заплатить за интернет", deadline="2026-12-20")
    series = await mk_task(OWNER, "Пончик: когти", deadline="2026-12-20", repeat="Еженедельно", repeat_time="09:00")
    work = await mk_work(OWNER, "Расклад без времени", deadline=datetime(2026, 12, 20, 0, 0, tzinfo=tz(3)))

    await change_user_tz(TG_A, offset=new, user_id=OWNER)

    for tid in (task, series):
        assert to_local_date(task_row(tid).deadline.isoformat(), new) == date(2026, 12, 20)
    assert work_row(work).deadline.astimezone(tz(new)).strftime("%Y-%m-%d %H:%M") == "2026-12-20 00:00"


@pytest.mark.asyncio
async def test_closed_and_foreign_rows_are_not_touched():
    mine_done = await mk_task(OWNER, "старое", reminder="2026-12-21T16:00+03:00", repeat="Ежедневно", repeat_time="16:00")
    await PgTasksRepo().set_status(mine_done, "Done", OWNER)
    foreign = await mk_task(OWNER_B, "чужое", reminder="2026-12-21T16:00+03:00", repeat="Ежедневно", repeat_time="16:00")
    before = (tuple(task_row(mine_done)), tuple(task_row(foreign)))

    res = await change_user_tz(TG_A, offset=5, user_id=OWNER)

    assert res.recurring_moved == 0
    assert (tuple(task_row(mine_done)), tuple(task_row(foreign))) == before


@pytest.mark.asyncio
async def test_unchanged_zone_touches_nothing_and_does_not_rearm():
    tid = await mk_task(OWNER, "Рыжик: корм", reminder="2026-12-21T16:00+03:00", repeat="Ежедневно", repeat_time="16:00")
    before = tuple(task_row(tid))
    with patch("core.tz_change._rearm_jobs", AsyncMock()) as rearm:
        res = await change_user_tz(TG_A, offset=3, user_id=OWNER)
    assert not res.changed and tuple(task_row(tid)) == before
    rearm.assert_not_awaited()


@pytest.mark.asyncio
async def test_change_rearms_jobs_and_writes_one_zone_for_the_owner():
    with patch("core.tz_change._rearm_jobs", AsyncMock()) as rearm, \
         patch("core.user_manager.get_tg_ids_for_user", AsyncMock(return_value=[TG_A, TG_A2])), \
         patch("core.user_manager.get_user_id", AsyncMock(return_value=OWNER)):
        await change_user_tz(TG_A, offset=5, city="Екатеринбург", user_id=OWNER)
        loc.invalidate_tz_cache()
        assert await loc.get_user_tz(TG_A) == 5 and await loc.get_user_tz(TG_A2) == 5    # one row, both accounts read it (#468)
    rearm.assert_awaited_once()
    with get_engine().connect() as c:
        row = c.execute(text("SELECT utc_offset, city FROM owner_settings WHERE user_id=:u"), {"u": OWNER}).one()
        in_memory = c.execute(text("SELECT count(*) FROM memories WHERE user_id=:u AND key_name ~ '^(tz|city)_'"), {"u": OWNER}).scalar()
    assert tuple(row) == (5, "Екатеринбург")
    assert in_memory == 0                                               # nothing of the zone is written to memory any more


# ── one path: bot, /tz, Mini App ──────────────────────────────────────────────

def _seed(owner):
    async def go():
        await mk_task(owner, "Тучка: таблетка", reminder="2026-12-21T16:00+03:00", repeat="Ежедневно", repeat_time="16:00")
        await mk_task(owner, "написать челу", reminder="2026-12-20T14:00+03:00")
        await mk_task(owner, "заплатить", deadline="2026-12-22")
        await mk_work(owner, "Ритуал", reminder=datetime(2026, 12, 21, 16, 0, tzinfo=tz(3)), repeat="Ежедневно",
                      repeat_time="16:00")
        await mk_work(owner, "Расклад для Маши", reminder=datetime(2026, 12, 20, 14, 0, tzinfo=tz(3)))
    return go()


def _snapshot(owner):
    with get_engine().connect() as c:
        t = c.execute(text("SELECT title, reminder, deadline, tz_offset FROM tasks WHERE user_id=:u ORDER BY title"), {"u": owner}).fetchall()
        w = c.execute(text("SELECT title, reminder, deadline, tz_offset FROM works WHERE user_id=:u ORDER BY title"), {"u": owner}).fetchall()
    return [tuple(r) for r in t], [tuple(r) for r in w]


@pytest.mark.asyncio
async def test_bot_and_mini_app_give_the_same_result():
    from miniapp.backend.routes import weather
    from nexus.handlers import tasks as tasks_mod

    await _seed(OWNER)
    await _seed(OWNER_B)

    msg = MagicMock()
    msg.from_user.id = TG_A
    msg.chat.id = TG_A
    msg.answer = AsyncMock()
    with patch.object(tasks_mod, "ask_claude", AsyncMock(side_effect=AssertionError("no model for a known city"))):
        await tasks_mod._update_user_tz(msg, "я в екатеринбурге", user_id=OWNER)
    bot_reply = msg.answer.await_args.args[0]

    with patch.object(weather, "get_user_id", AsyncMock(return_value=OWNER_B)), \
         patch.object(weather, "sqlite3", MagicMock()):
        api = await weather.set_weather_city(tg_id=TG_B, payload={"city": "Екатеринбург"})

    assert _snapshot(OWNER) == _snapshot(OWNER_B)
    assert api["tz"] == 5 and api["moved_recurring"] == 2
    assert api["message"] in bot_reply and bot_reply.startswith("🕐 Пояс UTC+5.")


@pytest.mark.asyncio
async def test_slash_tz_of_both_bots_goes_the_same_way():
    from core.shared_handlers import handle_tz_command

    await _seed(OWNER)
    msg = MagicMock()
    msg.text = "/tz UTC+5"
    msg.from_user.id = TG_A
    msg.chat.id = TG_A
    msg.answer = AsyncMock()
    await handle_tz_command(msg, user_id=OWNER)
    assert "2 повтора переставлено" in msg.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_model_failure_keeps_zone_and_data():
    from nexus.handlers import tasks as tasks_mod

    tid = await mk_task(OWNER, "Рыжик: корм", reminder="2026-12-21T16:00+03:00", repeat="Ежедневно", repeat_time="16:00")
    before = tuple(task_row(tid))
    msg = MagicMock()
    msg.from_user.id = TG_A
    msg.chat.id = TG_A
    msg.answer = AsyncMock()
    with patch.object(tasks_mod, "ask_claude", AsyncMock(side_effect=RuntimeError("network down"))):
        await tasks_mod._update_user_tz(msg, "я в нарнии", user_id=OWNER)
    assert tuple(task_row(tid)) == before
    assert await loc.get_user_tz(TG_A) == 3
    assert "не получилось разобрать" in msg.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_mini_app_unknown_city_changes_neither_zone_nor_data():
    from miniapp.backend.routes import weather

    tid = await mk_task(OWNER, "Рыжик: корм", reminder="2026-12-21T16:00+03:00", repeat="Ежедневно", repeat_time="16:00")
    before = tuple(task_row(tid))
    with patch.object(weather, "get_user_id", AsyncMock(return_value=OWNER)), patch.object(weather, "sqlite3", MagicMock()):
        res = await weather.set_weather_city(tg_id=TG_A, payload={"city": "Нарния"})
    assert res["tz"] is None and res["moved_recurring"] == 0
    assert tuple(task_row(tid)) == before


# ── showing the zone ──────────────────────────────────────────────────────────

def test_mini_app_serialises_original_time_next_to_the_time():
    from miniapp.backend.routes.tasks import _serialize_pg_task
    from core.repos.pg_tasks_repo import Task

    t = Task(id="1", title="написать челу", reminder="2026-12-20T11:00:00+00:00", deadline="2026-12-20T12:00:00+00:00",
             tz_offset=3)
    out = _serialize_pg_task(t, date(2026, 12, 20), 5)
    assert (out["reminder_time"], out["reminder_time_origin"]) == ("16:00", "14:00 МСК")
    assert (out["deadline_time"], out["deadline_time_origin"]) == ("17:00", "15:00 МСК")
    same = _serialize_pg_task(t, date(2026, 12, 20), 3)
    assert same["reminder_time_origin"] is None and same["deadline_time_origin"] is None
    t.tz_offset = None
    assert _serialize_pg_task(t, date(2026, 12, 20), 5)["reminder_time_origin"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("origin,expect_note", [(3, True), (5, False), (None, False)])
async def test_push_texts_carry_original_time_only_when_zones_differ(origin, expect_note):
    from core.reminder_scheduler import ReminderAdapter, ReminderScheduler

    class Ad(ReminderAdapter):
        def now(self):
            return datetime(2026, 11, 1, tzinfo=UTC)

        async def get(self, item_id):
            return SimpleNamespace(status="open", repeat="Нет", tz_offset=origin)

    jobs = {}
    sched = MagicMock()
    sched.add_job = lambda fn, **kw: jobs.__setitem__(kw["id"], fn)
    bot = MagicMock()
    bot.send_message = AsyncMock(return_value=SimpleNamespace(chat=SimpleNamespace(id=1), message_id=2))
    flow = ReminderScheduler(adapter=Ad())
    flow.init(bot, sched)

    await flow.schedule_reminder(1, "написать челу", "2030-12-20T16:00", "7", tz_offset=5)
    await flow.schedule_deadline_check(1, "сдать отчёт", "2030-12-20T17:00", "8", tz_offset=5)
    await flow.schedule_deadline_check(1, "весь день", "2030-12-20", "9", tz_offset=5)
    await jobs["reminder_7"]()
    await jobs["deadline_8"]()
    await jobs["deadline_9"]()

    texts = [c.args[1] for c in bot.send_message.await_args_list]
    assert ("· 16:00 (14:00 МСК)" in texts[0]) is expect_note
    assert ("· 17:00 (15:00 МСК)" in texts[1]) is expect_note
    assert "(" not in texts[2]                                    # an all-day deadline has no hour to show
    if not expect_note:
        assert texts[0].startswith("🔔 <b>Напоминание:</b> написать челу\n")


# ── migration back-fill ───────────────────────────────────────────────────────

def test_migration_backfills_old_rows_with_the_zone_of_their_owner():
    spec = importlib.util.spec_from_file_location("tz_origin_mig", REPO / "alembic/versions/d4f6a8c0e2b3_tz_offset_origin.py")
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    with get_engine().begin() as c, guard_off(c):
        c.execute(text("INSERT INTO memories (fact_text, key_name, user_id) VALUES ('5', 'tz_1', :a), ('abc', 'tz_2', :b)"),
                  {"a": OWNER, "b": OWNER_B})
        sid = c.execute(text("SELECT id FROM task_status WHERE code='Not started'")).scalar()
        for u in (OWNER, OWNER_B, "test-tz-change-c"):
            c.execute(text("INSERT INTO tasks (title, status_id, user_id, reminder) VALUES ('t', :s, :u, now())"), {"s": sid, "u": u})
        c.execute(text(f"UPDATE tasks SET tz_offset = {mig._OWNER_TZ.format(t='tasks')} WHERE user_id LIKE 'test-tz-change-%'"))
        got = dict(c.execute(text("SELECT user_id, tz_offset FROM tasks WHERE user_id LIKE 'test-tz-change-%'")).fetchall())
    assert got == {OWNER: 5, OWNER_B: 3, "test-tz-change-c": 3}          # own zone / a non-numeric fact is ignored / default
