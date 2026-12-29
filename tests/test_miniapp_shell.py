"""The first screen of the Mini App (#497): /api/day, /api/sections, /api/search-index, /api/notes on a real database."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from core.repos.pg_memory_repo import PgMemoryRepo
from core.repos.pg_nexus_lists_repo import PgNexusListsRepo
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes import shell
from core.repos.pg_tasks_repo import PgTasksRepo

TG = 700000001


def _day(offset: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=3, days=offset)).strftime("%Y-%m-%d")


@pytest.fixture
def owner():
    """A fresh owner per test: nothing from other files is counted."""
    uid = f"shell-{uuid.uuid4()}"
    app.dependency_overrides[current_user_id] = lambda: TG
    with patch.object(shell, "get_user_id", AsyncMock(return_value=uid)), \
         patch.object(shell, "_still_evening", return_value=False), \
         patch.object(shell, "today_user_tz", AsyncMock(side_effect=lambda _: (datetime.fromisoformat(_day()).date(), 3))):
        yield uid
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


async def _task(uid: str, title: str, deadline: str = "") -> str:
    props = {"Задача": {"title": [{"text": {"content": title}}]},
             "🪪 Пользователи": {"relation": [{"id": uid}]}}
    if deadline:
        props["Дедлайн"] = {"date": {"start": deadline}}
    return await PgTasksRepo().create("", props)


@pytest.mark.asyncio
async def test_plan_has_today_only_overdue_waits_and_subtasks_are_counted(owner, client):
    today = await _task(owner, "Полить цветы", f"{_day()}T18:00:00+03:00")
    late = await _task(owner, "Купить корм", _day(-2))
    await _task(owner, "Позже", _day(3))
    await _task(owner, "Без срока")
    await PgNexusListsRepo().add_item(name="Набрать воду", list_type="📋 Чеклист", task_id=today, user_id=owner)

    data = client.get("/api/day?mode=nexus").json()

    assert [p["title"] for p in data["plan"]] == ["Полить цветы"]
    assert data["plan"][0]["time"] == "18:00" and data["plan"][0]["section"] == "Дела"
    assert [s["title"] for s in data["plan"][0]["subtasks"]] == ["Набрать воду"]
    card = data["waiting"][0]
    assert card["question"] == "Купить корм" and "просрочено на 2" in card["section"]
    assert card["yes"]["path"] == f"/api/tasks/{late}/done"
    assert card["no"] == {"label": "На завтра", "path": f"/api/tasks/{late}/postpone", "body": {"date": _day(1)}}


@pytest.mark.asyncio
async def test_a_task_closed_today_stays_in_the_plan_as_done(owner, client):
    task = await _task(owner, "Сделанное", _day())
    await PgTasksRepo().set_status(task, "Done", owner)
    await PgTasksRepo().set_props(task, {"Время завершения": {"date": {"start": datetime.now(timezone.utc).isoformat(timespec="seconds")}}})

    plan = client.get("/api/day?mode=nexus").json()["plan"]

    assert [(p["title"], p["done"]) for p in plan] == [("Сделанное", True)]


@pytest.mark.asyncio
async def test_search_index_and_counts_read_the_owner_only(owner, client):
    await PgMemoryRepo().add(fact="Тучка любит коробки", key="тучка", category="🐾 Коты", user_id=owner)
    await PgNexusListsRepo().add_item(name="Корм", list_type="🛒 Покупки", user_id=owner)

    items = client.get("/api/search-index?mode=nexus").json()["items"]
    counts = client.get("/api/sections?mode=nexus").json()["counts"]

    assert {(i["section"], i["title"]) for i in items} == {("mem", "Тучка любит коробки"), ("shop", "Корм")}
    assert counts["mem"] == 1 and counts["shop"] == 1 and counts["ppl"] == 0
    assert counts["inv"] == 0 and counts["notes"] == 0 and counts["tasks"] == 0


def test_zarya_is_counted_on_her_side_and_who_waits_on_both(owner, client, monkeypatch):
    from types import SimpleNamespace as B

    async def ahead(user_id, **_):
        return [B(context="friends", status="confirmed"), B(context="arcana", status="confirmed"),
                B(context="arcana", status="confirmed"), B(context="arcana", status="pending")]
    monkeypatch.setattr("miniapp.backend.routes.shell.list_bookings", ahead)

    counts = {mode: client.get(f"/api/sections?mode={mode}").json()["counts"]["za"] for mode in ("nexus", "arcana")}

    assert counts == {"nexus": 2, "arcana": 3}


def test_arcana_day_and_notes_answer_on_an_empty_owner(owner, client):
    assert client.get("/api/day?mode=arcana").json()["undated"] == []
    day = client.get("/api/day?mode=arcana").json()
    assert day["plan"] == [] and day["waiting"] == [] and day["label"]
    assert day["moon"]["name"] and 0 <= day["moon"]["turn"] < 1 and len(day["moon"]["next"]) == 4
    assert client.get("/api/sections?mode=arcana").json()["counts"]["cli"] == 0
    assert client.get("/api/search-index?mode=arcana").status_code == 200
    assert client.get("/api/notes").json()["notes"] == []


@pytest.mark.asyncio
async def test_a_work_is_edited_by_its_owner_only(owner, client):
    from arcana.repos.pg_works_repo import PgWorksRepo
    from miniapp.backend.routes import writes

    repo = PgWorksRepo()
    work = await repo.create(title="Подготовить алтарь", priority="Можно потом", deadline=None, user_id=owner)
    foreign = await repo.create(title="Чужая", priority="Можно потом", deadline=None, user_id=f"other-{owner}")

    with patch.object(writes, "get_user_id", AsyncMock(return_value=owner)), \
         patch.object(writes, "today_user_tz", AsyncMock(return_value=(datetime.fromisoformat(_day()).date(), 3))), \
         patch.object(writes, "notify_user", AsyncMock()):
        assert client.post(f"/api/arcana/works/{work}/edit", json={"date": _day(), "deadline_time": "19:30", "prio": "🔴"}).status_code == 200
        assert client.post(f"/api/arcana/works/{work}/edit", json={"date": _day(1)}).status_code == 200
        assert client.post(f"/api/arcana/works/{foreign}/edit", json={"prio": "🔴"}).status_code == 404
        assert client.post(f"/api/arcana/works/{work}/edit", json={"prio": "❓"}).status_code == 400

    saved = next(w for w in await repo.list_all(owner) if str(w.id) == str(work))
    local = saved.deadline_dt.astimezone(timezone(timedelta(hours=3)))
    assert local.strftime("%Y-%m-%d %H:%M") == f"{_day(1)} 19:30"      # a new day keeps the time
    assert saved.priority == "Срочно"


@pytest.mark.asyncio
async def test_things_without_a_date_are_offered_up_to_three(owner, client):
    for title in ("Б", "А", "Г", "В"):
        await _task(owner, title)
    await _task(owner, "Со сроком", _day(3))
    await _task(f"other-{owner}", "Чужое")

    data = client.get("/api/day?mode=nexus").json()

    assert data["plan"] == []
    assert [x["title"] for x in data["undated"]] == ["А", "Б", "В"]
    assert [x["title"] for x in data["loose"]] == ["А", "Б", "В", "Г"]


def test_a_thing_drawn_on_the_day_keeps_its_length(owner, client):
    """The grid of the day makes a thing with its hour and its length, and the day gives the length back."""
    from miniapp.backend.routes import writes
    with patch.object(writes, "get_user_id", AsyncMock(return_value=owner)), \
         patch.object(writes, "today_user_tz", shell.today_user_tz):          # one zone for the write and the read
        made = client.post("/api/tasks", json={"title": "Полить фикус", "date": f"{_day()}T17:00:00", "duration_min": 90})
        assert made.status_code == 200, made.text
        assert client.post("/api/tasks", json={"title": "Миг", "date": f"{_day()}T17:00:00", "duration_min": 1}).status_code == 422

    plan = client.get("/api/day?mode=nexus").json()["plan"]

    assert [(x["title"], x["time"], x["dur"]) for x in plan] == [("Полить фикус", "17:00", 90)]


@pytest.mark.asyncio
async def test_the_night_of_arcana_lasts_till_six(owner, client, monkeypatch):
    from arcana.repos.pg_works_repo import PgWorksRepo
    repo, msk = PgWorksRepo(), timezone(timedelta(hours=3))
    today = datetime.fromisoformat(_day()).replace(tzinfo=msk)

    async def work(title, moment, **kw):
        return await repo.create(title=title, priority="Важно", deadline=moment, user_id=owner, tz_offset=3, **kw)

    await work("За полночь", today + timedelta(days=1, hours=2), duration_min=90)
    await work("Вечером", today + timedelta(hours=21))
    await work("Прошлая ночь", today + timedelta(hours=3))
    await work("Следующая ночь", today + timedelta(days=1, hours=21))
    await work("Когда-нибудь", None)

    monkeypatch.setattr(shell, "_tonight", lambda tz: today.date())
    day = client.get("/api/day?mode=arcana").json()
    assert day["night"] == _day()
    assert [(x["title"], x["time"], x["dur"]) for x in day["plan"]] == [("Вечером", "21:00", 0), ("За полночь", "02:00", 90)]
    assert [x["question"] for x in day["waiting"]] == ["Прошлая ночь"]
    assert [x["title"] for x in day["loose"]] == ["Когда-нибудь"]

    # at two in the morning the night of yesterday is still on
    monkeypatch.setattr(shell, "_tonight", lambda tz: today.date() - timedelta(days=1))
    assert [x["title"] for x in client.get("/api/day?mode=arcana").json()["plan"]] == ["Прошлая ночь"]


def test_tonight_turns_at_six():
    at = lambda hour: shell._tonight(3, datetime(2026, 12, 29, hour, 30, tzinfo=timezone(timedelta(hours=3)))).isoformat()
    assert [at(2), at(6), at(23)] == ["2026-12-28", "2026-12-29", "2026-12-29"]


@pytest.mark.asyncio
async def test_a_subtask_is_added_from_the_card_by_the_owner_only(owner, client):
    from arcana.repos.pg_works_repo import PgWorksRepo
    from miniapp.backend.routes import writes
    task = await _task(owner, "Собрать статью", f"{_day()}T18:00:00+03:00")
    work = await PgWorksRepo().create(title="Подготовить алтарь", priority="Важно",
                                      deadline=datetime.fromisoformat(f"{_day()}T21:00:00+03:00"), user_id=owner, tz_offset=3)
    with patch.object(writes, "get_user_id", AsyncMock(return_value=owner)):
        assert client.post(f"/api/tasks/{task}/subtasks", json={"title": " План "}).json()["title"] == "План"
        assert client.post(f"/api/arcana/works/{work}/subtasks", json={"title": "Свечи"}).status_code == 200
        assert client.post(f"/api/tasks/{task}/subtasks", json={"title": "  "}).status_code == 400
    with patch.object(writes, "get_user_id", AsyncMock(return_value=f"other-{owner}")):
        assert client.post(f"/api/tasks/{task}/subtasks", json={"title": "Чужое"}).status_code == 404
        assert client.post(f"/api/arcana/works/{work}/subtasks", json={"title": "Чужое"}).status_code == 404

    points = lambda mode: [s["title"] for x in client.get(f"/api/day?mode={mode}").json()["plan"] for s in x["subtasks"]]
    assert points("nexus") == ["План"]
    with patch.object(shell, "_tonight", lambda tz: datetime.fromisoformat(_day()).date()):
        assert points("arcana") == ["Свечи"]


@pytest.mark.asyncio
async def test_a_reminder_goes_and_the_hour_stays(owner, client):
    from miniapp.backend.routes import writes
    task = await _task(owner, "Созвон", f"{_day(1)}T18:00:00+03:00")
    with patch.object(writes, "get_user_id", AsyncMock(return_value=owner)), patch.object(writes, "today_user_tz", shell.today_user_tz):
        assert client.post(f"/api/tasks/{task}/edit", json={"reminder_date": _day(1), "time": "17:00"}).status_code == 200
        assert (await PgTasksRepo().retrieve_for_job(task)).reminder
        assert client.post(f"/api/tasks/{task}/edit", json={"no_reminder": True}).status_code == 200
    saved = await PgTasksRepo().retrieve_for_job(task)
    assert not saved.reminder and saved.deadline


async def test_one_thing_for_a_notification_and_only_her_own(owner, client):
    mine = await _task(owner, "Полить цветы", _day(3))
    await PgNexusListsRepo().add_item(name="Набрать воду", list_type="📋 Чеклист", task_id=mine, user_id=owner)
    alien = await _task(f"other-{owner}", "Чужое")
    got = client.get(f"/api/day/task/{mine}").json()
    assert got["title"] == "Полить цветы" and got["date"] == _day(3) and [x["title"] for x in got["subtasks"]] == ["Набрать воду"]
    assert client.get(f"/api/day/task/{alien}").status_code == 404
    assert client.get("/api/day/task/abc").status_code == 404


async def test_the_week_every_thing_on_its_day_and_the_daily_ones_once(owner, client):
    await _task(owner, "Сегодня", f"{_day()}T18:00:00+03:00")
    await _task(owner, "Послезавтра позже", f"{_day(2)}T19:00:00+03:00")
    early = await _task(owner, "Послезавтра раньше", f"{_day(2)}T09:00:00+03:00")
    await PgTasksRepo().set_props(early, {"Напоминание": {"date": {"start": f"{_day(1)}T21:00:00+03:00"}}})
    await _task(owner, "Весь день", _day(3))
    await _task(owner, "Просрочено", _day(-2))
    await _task(owner, "Через восемь дней", _day(8))
    await _task(owner, "Без срока")
    await _task(f"other-{owner}", "Чужое", _day(2))
    water = await _task(owner, "Поменять воду", f"{_day()}T11:00:00+03:00")
    await PgTasksRepo().set_props(water, {"Повтор": {"select": {"name": "Ежедневно"}},
                                          "Время повтора": {"rich_text": [{"text": {"content": "11:00"}}]}})

    week = client.get("/api/week").json()

    assert [d["date"] for d in week["days"]] == [_day(i) for i in range(7)]
    titles = [[x["title"] for x in d["items"]] for d in week["days"]]
    assert titles == [["Сегодня"], [], ["Послезавтра раньше", "Послезавтра позже"], ["Весь день"], [], [], []]
    assert week["daily"] == ["Поменять воду"] and [x["title"] for x in week["loose"]] == ["Без срока"]
    assert [x["title"] for x in week["past"]] == ["Просрочено"] and [x["title"] for x in week["later"]] == ["Через восемь дней"]
    later = client.get(f"/api/week?start={_day(7)}").json()
    assert [x["title"] for x in later["days"][1]["items"]] == ["Через восемь дней"] and later["past"] == later["later"] == []
    assert client.get(f"/api/week?start={_day(-5)}").json()["start"] == _day()          # the past is not leafed to


async def test_the_week_of_arcana_holds_what_was_left_and_what_comes_later(owner, client):
    from arcana.repos.pg_works_repo import PgWorksRepo
    for title, day in (("Прошлая", -2), ("Скоро", 2), ("Через десять дней", 10)):
        await PgWorksRepo().create(title=title, priority="Важно", deadline=datetime.fromisoformat(f"{_day(day)}T21:00:00+03:00"), user_id=owner, tz_offset=3)
    await PgWorksRepo().create(title="Чужая", priority="Важно", deadline=datetime.fromisoformat(f"{_day(-2)}T21:00:00+03:00"), user_id=f"other-{owner}", tz_offset=3)
    with patch.object(shell, "_tonight", lambda tz: datetime.fromisoformat(_day()).date()):
        week = client.get("/api/week?mode=arcana").json()
    assert [x["title"] for x in week["past"]] == ["Прошлая"] and [x["title"] for x in week["days"][2]["items"]] == ["Скоро"]
    assert [(x["title"], bool(x["stands"])) for x in week["later"]] == [("Через десять дней", True)]


@pytest.mark.asyncio
async def test_another_day_is_leafed_to(owner, client):
    from sqlalchemy import text

    from core.db import get_engine
    await _task(owner, "Завтрашнее", f"{_day(1)}T12:00:00+03:00")
    await _task(owner, "Вчерашнее", f"{_day(-1)}T12:00:00+03:00")
    daily = await _task(owner, "Полить цветы", f"{_day()}T18:00:00+03:00")
    with get_engine().begin() as c:
        c.execute(text("UPDATE tasks SET repeat_time = '18:00', repeat_id = (SELECT id FROM task_repeat WHERE code = 'Ежедневно') WHERE id = :i"), {"i": int(daily)})

    def titles(offset):
        got = client.get(f"/api/day/plan?mode=nexus&day={_day(offset)}").json()
        assert got["date"] == _day(offset)
        return [p["title"] for p in got["plan"]]

    assert titles(1) == ["Завтрашнее", "Полить цветы"]
    assert titles(-1) == ["Вчерашнее"]          # what of a series was missed is not known
    assert client.get("/api/day/plan?mode=arcana&day=" + _day(1)).json()["plan"] == []
    assert client.get("/api/day/plan?mode=nexus&day=2050-01-01").status_code == 422


@pytest.mark.asyncio
async def test_the_small_hours_stand_on_the_evening_before(owner, client):
    await _task(owner, "Ночное", f"{_day(1)}T00:30:00+03:00")
    await _task(owner, "Вечернее", f"{_day()}T23:00:00+03:00")
    await _task(owner, "Утреннее", f"{_day(1)}T09:00:00+03:00")

    def plan(url):
        return [(p["title"], p["time"], p.get("late", False), p["date"]) for p in client.get(url).json()["plan"]]

    assert plan("/api/day?mode=nexus") == [("Вечернее", "23:00", False, _day()), ("Ночное", "00:30", True, _day(1))]
    assert [p[0] for p in plan(f"/api/day/plan?mode=nexus&day={_day(1)}")] == ["Утреннее"]
    week = client.get("/api/week?mode=nexus").json()["days"]
    assert [[x["title"] for x in d["items"]] for d in week[:2]] == [["Вечернее"], ["Ночное", "Утреннее"]]      # the screen of the week moves it itself


@pytest.mark.asyncio
async def test_after_midnight_the_evening_goes_on_till_four(owner, client):
    await _task(owner, "Вечернее", f"{_day(-1)}T23:00:00+03:00")
    await _task(owner, "Ночное", f"{_day()}T00:30:00+03:00")
    closed = await _task(owner, "Закрытое ночью", f"{_day(-1)}T22:00:00+03:00")
    await PgTasksRepo().claim_done(closed, owner, done_at=datetime.fromisoformat(f"{_day()}T00:40:00+03:00"))
    with patch.object(shell, "_still_evening", return_value=True):
        plan = client.get(f"/api/day/plan?mode=nexus&day={_day(-1)}").json()["plan"]
    assert sorted((p["title"], p["done"], p.get("late", False)) for p in plan) == [
        ("Вечернее", False, False), ("Закрытое ночью", True, False), ("Ночное", False, True)]


@pytest.mark.asyncio
async def test_from_four_on_the_night_behind_does_not_stretch_the_day(owner, client):
    done = await _task(owner, "Сделанное ночью", f"{_day()}T00:15:00+03:00")
    await PgTasksRepo().claim_done(done, owner, done_at=datetime.fromisoformat(f"{_day()}T00:26:00+03:00"))
    await _task(owner, "Забытое ночью", f"{_day()}T01:00:00+03:00")
    await _task(owner, "Дневное", f"{_day()}T17:00:00+03:00")
    with patch.object(shell, "_still_evening", return_value=False):
        day = client.get("/api/day?mode=nexus").json()
        before = client.get(f"/api/day/plan?mode=nexus&day={_day(-1)}").json()["plan"]
        week = client.get("/api/week?mode=nexus").json()
    assert [(p["title"], p["time"]) for p in day["plan"]] == [("Дневное", "17:00")]
    assert "Забытое ночью" in [w["question"] for w in day["waiting"]]                    # not lost: asked
    assert [(p["title"], p["time"], p["done"], p.get("late")) for p in before] == [
        ("Сделанное ночью", "00:15", True, True), ("Забытое ночью", "01:00", False, True)]
    assert [x["title"] for x in week["days"][0]["items"]] == ["Дневное"] and [x["title"] for x in week["past"]] == ["Забытое ночью"]


def test_the_day_turns_at_four():
    def at(h):
        return datetime(2026, 12, 28, h, 30, tzinfo=timezone.utc)
    assert [shell._still_evening(3, at(h)) for h in (20, 21, 23, 0, 1, 2)] == [False, True, True, True, False, False]


@pytest.mark.asyncio
async def test_the_tags_of_a_note_are_changed_by_its_owner_only(owner, client):
    from nexus.repos.pg_notes_repo import PgNotesRepo
    repo = PgNotesRepo()
    new = f"Полки {uuid.uuid4().hex[:6]}"           # the names of tags are common to all tests
    mine, other = await repo.add("Лампа", ["💡 Идея"], _day(), owner), await repo.add("Чужая", ["💡 Идея"], _day(), "shell-other")
    assert client.post(f"/api/notes/{mine}/tags", json={"tags": ["идея", new, new.lower()]}).json()["tags"] == ["💡 Идея", new]
    got = client.get("/api/notes").json()
    assert set(got["notes"][0]["tags"]) >= {"💡 Идея", new} and new in got["tags"]
    assert client.post(f"/api/notes/{other}/tags", json={"tags": [new]}).status_code == 404
    assert client.post(f"/api/notes/{mine}/tags", json={"tags": []}).status_code == 422
    assert client.post(f"/api/notes/{mine}/tags", json={"tags": ["  "]}).status_code == 422


@pytest.mark.asyncio
async def test_the_week_brings_the_subtasks_of_every_day(owner, client):
    lists = PgNexusListsRepo()
    for title, day in (("Собрать сумку", 1), ("Через десять дней", 10), ("Вчерашнее", -1)):
        task = await _task(owner, title, _day(day))
        await lists.add_item(name=f"пункт: {title}", list_type="📋 Чеклист", task_id=task, user_id=owner)
    week = client.get("/api/week?mode=nexus").json()
    for row in (week["days"][1]["items"][0], week["later"][0], week["past"][0]):
        assert [s["title"] for s in row["subtasks"]] == [f"пункт: {row['title']}"]
    assert client.get(f"/api/day/plan?mode=nexus&day={_day(1)}").json()["plan"][0]["subtasks"]
