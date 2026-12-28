"""The reminders of the cat app (ADR-0080, step 2): PUT / DELETE /api/module/v1/cat-reminders/{key}, its token, the job
that closes finished courses, and the migration. Real test DB; names are invented."""
from __future__ import annotations

import importlib.util
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from core import cat_reminders as svc
from core.config import config
from core.db import get_engine
from core.repos import pg_cat_health_repo, pg_cats_repo
from miniapp.backend import cat_deeds_auth as gate
from miniapp.backend.app import app
from tests.deeds_stub import jobs_into

MARK = "test-cat-reminders"
OWNER = 700000321
TOKEN = "deeds-" + "d" * 40
OTHER_TOKEN = "other-" + "o" * 40
TZ = 3
CAT = 900000001                                       # an id of the cat app: there is no such row here
URL = "/api/module/v1/cat-reminders/"


def today() -> date:
    return datetime.now(timezone(timedelta(hours=TZ))).date()


D = lambda n: (today() + timedelta(days=n)).isoformat()  # noqa: E731


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(config, "cat_deeds_token", TOKEN)
    monkeypatch.setattr(config, "cat_deeds_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    monkeypatch.setattr(gate, "_limiter", gate.FailureLimiter())
    svc._locks.clear()
    who = AsyncMock(return_value=MARK)
    with patch("miniapp.backend.routes.module_cat_reminders.get_user_id", who), \
         patch("core.cat_reminders.get_user_id", who), patch("core.cat_health.get_user_id", who), \
         patch("core.cat_reminders.get_user_tz", AsyncMock(return_value=TZ)), \
         patch("core.cat_health._today_tz", AsyncMock(side_effect=lambda tg: (today(), TZ))), \
         jobs_into(AsyncMock()) as jobs, patch("core.bot_notify.clear_task_reminder", AsyncMock(return_value=False)):
        jobs.remove = MagicMock()
        yield
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM cat_reminders WHERE user_id = :u"), {"u": MARK})
        c.execute(text("DELETE FROM tasks WHERE user_id = :u"), {"u": MARK})
        c.execute(text("DELETE FROM cats WHERE user_id = :u"), {"u": MARK})


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False, headers={"Authorization": f"Bearer {TOKEN}"})


def tasks():
    with get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(text(
            "SELECT t.id, t.title, t.cat_id, t.reminder, t.repeat_time, s.code AS status FROM tasks t "
            "JOIN task_status s ON s.id = t.status_id WHERE t.user_id = :u ORDER BY t.id"), {"u": MARK})]


def open_tasks():
    return [t for t in tasks() if t["status"] not in ("Done", "Archived")]


def course(**kw):
    return {"kind": "course", "cat_id": CAT, "title": "💊 Тучка: капли", "starts_on": D(0), "ends_on": D(5), **kw}


def visit(**kw):
    return {"kind": "visit", "cat_id": CAT, "title": "💉 Тучка: прививка", "on": D(10), **kw}


# ── the token ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("header", [None, "Bearer wrong", f"Bearer {OTHER_TOKEN}"])
def test_without_the_token_nothing_opens(monkeypatch, header):
    monkeypatch.setattr(config, "cats_write_token", OTHER_TOKEN)
    c = TestClient(app, raise_server_exceptions=False)
    h = {"Authorization": header} if header else {}
    assert c.put(URL + "k", json=course(), headers=h).status_code == 401
    assert c.delete(URL + "k", headers=h).status_code == 401
    assert tasks() == []


@pytest.mark.parametrize("other", ["cats_write_token", "cats_read_token", "sitter_lists_token", "care_write_token",
                                   "care_period_token", "mcp_write_token", "nexus_atelier_token"])
def test_a_token_shared_with_another_door_shuts_this_one(client, monkeypatch, other):
    monkeypatch.setattr(config, other, TOKEN)
    assert client.put(URL + "k", json=course()).status_code == 401


def test_a_short_token_or_a_stranger_owner_shuts_the_routes(monkeypatch):
    monkeypatch.setattr(config, "cat_deeds_token", "short")
    assert TestClient(app).put(URL + "k", json=course(), headers={"Authorization": "Bearer short"}).status_code == 401
    monkeypatch.setattr(config, "cat_deeds_token", TOKEN)
    monkeypatch.setattr(config, "cat_deeds_owner_tg_id", 1)
    assert TestClient(app).put(URL + "k", json=course(), headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 401


OWNER_URL = "/api/module/v1/cat-owner"


def test_the_cat_app_is_told_the_time_zone_and_nothing_else(client):
    with patch("miniapp.backend.routes.module_cat_reminders.get_user_tz", AsyncMock(return_value=10)) as tz:
        answer = client.get(OWNER_URL)
    assert answer.status_code == 200 and answer.json() == {"tz_offset": 10}
    tz.assert_awaited_once_with(OWNER)


@pytest.mark.parametrize("header", [None, "Bearer wrong", f"Bearer {OTHER_TOKEN}"])
def test_the_time_zone_is_shut_without_the_cat_token(monkeypatch, header):
    monkeypatch.setattr(config, "cats_write_token", OTHER_TOKEN)
    c = TestClient(app, raise_server_exceptions=False)
    assert c.get(OWNER_URL, headers={"Authorization": header} if header else {}).status_code == 401


@pytest.mark.parametrize("body", [visit(on=None), visit(ends_on=D(1)), course(starts_on=None), course(ends_on=D(-3)),
                                  course(title="   "), course(extra=1), course(cat_id=0)])
def test_a_wrong_request_writes_nothing(client, body):
    assert client.put(URL + "k", json=body).status_code == 422
    assert tasks() == []


# ── one key, one task ───────────────────────────────────────────────────────

def test_the_same_request_twice_gives_one_task(client):
    a = client.put(URL + "med:1", json=course()).json()
    b = client.put(URL + "med:1", json=course()).json()
    assert a["task_id"] == b["task_id"]
    (t,) = tasks()
    assert t["cat_id"] == CAT and t["title"] == "💊 Тучка: капли" and t["repeat_time"] and t["reminder"]


def test_a_changed_request_replaces_the_task(client):
    a = client.put(URL + "med:1", json=course()).json()["task_id"]
    b = client.put(URL + "med:1", json=course(title="💊 Тучка: капли — 2")).json()["task_id"]
    assert a != b
    assert [t["id"] for t in open_tasks()] == [b]


def test_a_task_the_owner_closed_is_not_made_again(client):
    a = client.put(URL + "visit:1", json=visit()).json()["task_id"]
    with get_engine().begin() as c:
        c.execute(text("UPDATE tasks SET status_id = (SELECT id FROM task_status WHERE code = 'Done') WHERE id = :i"), {"i": a})
    assert client.put(URL + "visit:1", json=visit()).json()["task_id"] == a
    assert len(tasks()) == 1


def _die_before_the_last_write(client, key, body):
    """The task is made, the process dies before the key learns it: only the claim is left."""
    from core.repos import pg_cat_reminders_repo as repo
    real = repo.save

    def save(*a, **kw):
        if kw["fingerprint"]:
            raise RuntimeError("died")
        real(*a, **kw)

    with patch.object(repo, "save", save):
        assert client.put(URL + key, json=body).status_code == 500
    return [t["id"] for t in open_tasks()]


def test_a_task_left_by_a_dead_attempt_is_replaced_not_taken_over(client):
    (old,) = _die_before_the_last_write(client, "visit:1", visit())
    new = client.put(URL + "visit:1", json=visit(on=D(20))).json()["task_id"]
    assert new != old and [t["id"] for t in open_tasks()] == [new]


def test_delete_after_a_dead_attempt_closes_what_it_left(client):
    _die_before_the_last_write(client, "med:1", course())
    assert client.delete(URL + "med:1").status_code == 200
    assert open_tasks() == []


def test_a_task_without_its_cat_yet_is_found_too(client):
    (old,) = _die_before_the_last_write(client, "med:1", course())
    with get_engine().begin() as c:
        c.execute(text("UPDATE tasks SET cat_id = NULL, repeat_id = NULL WHERE id = :i"), {"i": old})
    new = client.put(URL + "med:1", json=course()).json()["task_id"]
    assert [t["id"] for t in open_tasks()] == [new] and new != old


def test_a_task_of_the_owner_with_the_same_title_is_not_touched(client):
    with get_engine().begin() as c:
        mine = c.execute(text(
            "INSERT INTO tasks (user_id, title, cat_id, status_id) VALUES (:u, :n, :c, "
            "(SELECT id FROM task_status WHERE code = 'Not started')) RETURNING id"),
            {"u": MARK, "n": course()["title"], "c": CAT}).scalar_one()
    with patch("core.deeds.create", AsyncMock(side_effect=RuntimeError("db"))):
        assert client.put(URL + "med:1", json=course()).status_code == 503
    client.put(URL + "med:1", json=course())
    assert client.delete(URL + "med:1").status_code == 200
    assert [t["id"] for t in open_tasks()] == [mine]


def test_a_course_that_lost_its_repeat_is_not_accepted(client):
    with patch("core.repos.pg_tasks_repo.PgTasksRepo.set_repeat_fields", AsyncMock(return_value=False)):
        assert client.put(URL + "med:1", json=course()).status_code == 503
    assert open_tasks() == []
    assert client.put(URL + "med:1", json=course()).status_code == 200
    assert open_tasks()[0]["repeat_time"]


def test_a_task_that_was_not_written_says_so_and_is_written_on_the_retry(client):
    with patch("core.deeds.create", AsyncMock(side_effect=RuntimeError("db"))):
        assert client.put(URL + "med:1", json=course()).status_code == 503
    assert tasks() == []
    assert client.put(URL + "med:1", json=course()).status_code == 200
    assert len(tasks()) == 1


@pytest.mark.parametrize("done,status", [(True, "Done"), (False, "Archived")])
def test_delete_closes_the_task_and_repeats_safely(client, done, status):
    client.put(URL + "visit:1", json=visit())
    assert client.delete(URL + f"visit:1?done={str(done).lower()}").status_code == 200
    assert client.delete(URL + f"visit:1?done={str(done).lower()}").status_code == 200
    assert [t["status"] for t in tasks()] == [status]


def test_a_course_that_is_over_makes_no_task(client):
    r = client.put(URL + "med:1", json=course(starts_on=D(-10), ends_on=D(-2)))
    assert r.json() == {"ok": True, "task_id": None}
    assert tasks() == []


def test_a_row_written_by_the_switch_replaces_its_task_instead_of_adding_one(client):
    """The switch links a key to a task made before the move: no fingerprint yet."""
    from core.repos import pg_cat_reminders_repo as repo
    with get_engine().begin() as c:
        old = c.execute(text(
            "INSERT INTO tasks (user_id, title, cat_id, status_id) VALUES (:u, 'Тучка: старое', :c, "
            "(SELECT id FROM task_status WHERE code = 'Not started')) RETURNING id"), {"u": MARK, "c": CAT}).scalar_one()
    repo.save(MARK, "med:1", fingerprint="", cat_id=CAT, title="Тучка: старое", task_id=old, ends_on=None)
    new = client.put(URL + "med:1", json=course()).json()["task_id"]
    assert [t["id"] for t in open_tasks()] == [new]


# ── the job ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_the_job_closes_finished_courses_of_both_kinds(client):
    cat = pg_cats_repo.create(MARK, "Пончик")
    client.put(URL + "med:1", json=course())
    med = pg_cat_health_repo.add_med(MARK, cat, "капли", today() - timedelta(days=10), days=3)
    with get_engine().begin() as c:
        tid = c.execute(text(
            "INSERT INTO tasks (user_id, title, cat_id, status_id) VALUES (:u, 'Пончик: капли', :c, "
            "(SELECT id FROM task_status WHERE code = 'Not started')) RETURNING id"), {"u": MARK, "c": cat}).scalar_one()
        c.execute(text("UPDATE cat_medications SET task_id = :t WHERE id = :i"), {"t": tid, "i": med["id"]})
        c.execute(text("UPDATE cat_reminders SET ends_on = :d WHERE user_id = :u"), {"u": MARK, "d": today() - timedelta(days=1)})
    await svc.close_finished_courses()
    assert [t["status"] for t in tasks()] == ["Done", "Done"]
    await svc.close_finished_courses()                                          # again: nothing to do
    assert client.put(URL + "med:1", json=course()).json()["task_id"] is None   # and the same request brings nothing back
    assert len(tasks()) == 2


@pytest.mark.asyncio
async def test_a_course_still_going_is_left_alone(client):
    client.put(URL + "med:1", json=course(ends_on=D(1)))
    await svc.close_finished_courses()
    assert len(open_tasks()) == 1


@pytest.mark.asyncio
async def test_the_job_leaves_a_course_extended_while_it_waited(client):
    from core.repos import pg_cat_reminders_repo as repo
    client.put(URL + "med:1", json=course())
    with patch.object(repo, "ended", lambda user_id, today: ["med:1"]):        # read before a PUT extended the course
        await svc.finish_ended(OWNER, MARK)
    assert len(open_tasks()) == 1 and repo.get(MARK, "med:1")["task_id"] == open_tasks()[0]["id"]


@pytest.mark.asyncio
async def test_a_health_course_whose_close_failed_is_closed_by_the_next_run(client):
    cat = pg_cats_repo.create(MARK, "Пончик")
    med = pg_cat_health_repo.add_med(MARK, cat, "капли", today() - timedelta(days=10), days=3)
    with get_engine().begin() as c:
        tid = c.execute(text(
            "INSERT INTO tasks (user_id, title, cat_id, status_id) VALUES (:u, 'Пончик: капли', :c, "
            "(SELECT id FROM task_status WHERE code = 'Not started')) RETURNING id"), {"u": MARK, "c": cat}).scalar_one()
        c.execute(text("UPDATE cat_medications SET task_id = :t WHERE id = :i"), {"t": tid, "i": med["id"]})
    with patch("core.deeds.finish", AsyncMock(side_effect=RuntimeError("db"))):
        await svc.close_finished_courses()
    assert len(open_tasks()) == 1
    await svc.close_finished_courses()
    assert open_tasks() == []


# ── the migration ───────────────────────────────────────────────────────────

def test_migration_down_and_up():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = next((Path(__file__).resolve().parent.parent / "alembic" / "versions").glob("*_cat_reminders.py"))
    spec = importlib.util.spec_from_file_location("_mig_cat_rem", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    def fks(conn):
        return {f["name"] for f in inspect(conn).get_foreign_keys("tasks")}

    with get_engine().connect() as conn:
        trans = conn.begin()
        try:
            assert "fk_tasks_cat" not in fks(conn)
            conn.execute(text("INSERT INTO tasks (user_id, title, cat_id, status_id) VALUES (:u, 'x', :c, "
                              "(SELECT id FROM task_status WHERE code = 'Not started'))"), {"u": MARK, "c": CAT})
            with Operations.context(MigrationContext.configure(conn)):
                mig.downgrade()                                   # a task of a cat of the other app does not stop it
                assert "fk_tasks_cat" in fks(conn) and "cat_reminders" not in inspect(conn).get_table_names()
                mig.upgrade()
                assert "fk_tasks_cat" not in fks(conn) and "cat_reminders" in inspect(conn).get_table_names()
        finally:
            trans.rollback()
