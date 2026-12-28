"""The Nexus side of the move of the cats (ADR-0080, step 5): scripts/cats_move.py on the test database. Invented records."""
from __future__ import annotations

import importlib.util
import json
import stat
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from core.db import get_engine
from core.repos import pg_cats_move_repo as repo
from core.repos import pg_cats_repo

_spec = importlib.util.spec_from_file_location("cats_move", Path(__file__).parent.parent / "scripts" / "cats_move.py")
move = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(move)

MARK = "test-cats-move"
TODAY = date.today()


def _run(sql, **args):
    with get_engine().begin() as c:
        r = c.execute(text(sql), {"u": MARK, **args})
        return r.scalar() if r.returns_rows else None


def _clean():
    for table in ("cat_reminders", "tasks", "memories", "cats", "care_periods"):
        _run("DELETE FROM %s WHERE user_id = :u" % table)


@pytest.fixture
def cat():
    _clean()
    cid = pg_cats_repo.create(MARK, "Тучка", ["Туча"], photo_url="https://example.org/a.jpg")
    yield cid
    _clean()


def _task(cat_id, title, status="Not started"):
    return _run("INSERT INTO tasks (user_id, title, cat_id, status_id) VALUES (:u, :t, :c, (SELECT id FROM task_status WHERE code = :s)) RETURNING id",
                t=title, c=cat_id, s=status)


def _course(cat_id, task_id, status="active"):
    return _run("INSERT INTO cat_medications (cat_id, user_id, name, starts_on, days, ends_on, status, task_id) "
                "VALUES (:c, :u, 'капли', :a, 10, :b, :s, :t) RETURNING id", c=cat_id, a=TODAY, b=TODAY + timedelta(days=9), s=status, t=task_id)


def _visit(cat_id, task_id, status):
    return _run("INSERT INTO cat_vet_visits (cat_id, user_id, kind, title, visit_on, status, task_id) "
                "VALUES (:c, :u, 'visit', 'осмотр', :d, :s, :t) RETURNING id", c=cat_id, d=TODAY, s=status, t=task_id)


async def _same(url):
    return b"abc"


async def test_the_export_holds_the_cats_their_facts_and_the_task_count(cat, tmp_path):
    _run("INSERT INTO memories (user_id, cat_id, category, key_name, fact_text) VALUES (:u, :c, :g, 'k1', 'Тучка: любит окно')", c=cat, g=repo.CATEGORY)
    _run("INSERT INTO memories (user_id, category, key_name, fact_text) VALUES (:u, :g, 'k2', 'поилку мыть')", g=repo.CATEGORY)
    _run("INSERT INTO memories (user_id, category, key_name, fact_text) VALUES (:u, 'other', 'k3', 'не про котов')")
    _task(cat, "дело")
    path = tmp_path / "cats.json"
    path.write_text("old")
    path.chmod(0o644)
    lines = await move.export(MARK, str(path), _same)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [f["key_name"] for f in data["memories"]] == ["k1", "k2"] and "fts" not in data["memories"][0]
    assert data["photos"] == [{"cat_id": cat, "size": 3, "sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"}]
    assert data["nexus"]["tasks"] == 1
    assert not any("Тучка" in line or "окно" in line for line in lines)


def test_reminder_keys_are_dry_unless_applied_refreshed_and_undone(cat):
    course = _course(cat, _task(cat, "💊 капли"))
    planned = _visit(cat, _task(cat, "осмотр Тучки"), "planned")
    done = _visit(cat, _task(cat, "следующий осмотр"), "done")
    _visit(cat, _task(cat, "сделано", "Done"), "planned")                # a closed task: no key
    assert move.reminders(MARK, apply=False)[:2] == ["open reminders: 3", "keys missing or naming another task: 3"]
    assert repo.keys_held(MARK) == {}
    move.reminders(MARK, apply=True)
    assert set(repo.keys_held(MARK)) == {"course:%d" % course, "visit:%d" % planned, "visit:%d:next" % done}
    assert _run("SELECT count(*) FROM cat_reminders WHERE user_id = :u AND fingerprint = ''") == 0    # no sweep of leftovers
    new = _task(cat, "💊 капли")                                          # the course got another task since (way back, edit)
    _run("UPDATE cat_medications SET task_id = :t WHERE id = :i", t=new, i=course)
    move.reminders(MARK, apply=True)
    assert repo.keys_held(MARK)["course:%d" % course] == new
    _run("UPDATE cat_reminders SET fingerprint = 'from-the-app' WHERE user_id = :u AND key = :k", k="visit:%d" % planned)
    assert move.reminders(MARK, apply=False, undo=True)[0].endswith(": 2")
    move.reminders(MARK, apply=True, undo=True)
    assert set(repo.keys_held(MARK)) == {"visit:%d" % planned}            # the app's own row stays


async def test_check_sees_a_missing_task_a_doubled_one_a_missing_key_and_a_new_task(cat, tmp_path):
    def daily(title):
        task = _task(cat, title)
        _run("UPDATE tasks SET repeat_id = (SELECT min(id) FROM task_repeat) WHERE id = :i", i=task)
        return task

    task = daily("💊 Тучка: капли")
    _course(cat, task)
    path = str(tmp_path / "cats.json")
    await move.export(MARK, path, _same)
    assert move.check(MARK, path)[1] == 1                                # no key yet
    move.reminders(MARK, apply=True)
    assert move.check(MARK, path)[1] == 0
    daily("💊 Тучка: капли — другая доза")                                # the old reminder that did not close
    lines, differences = move.check(MARK, path)
    assert differences == 3 and "daily medicine reminders of no course: 1" in lines    # that, the count and the highest id
    _run("UPDATE tasks SET status_id = (SELECT id FROM task_status WHERE code = 'Done') WHERE user_id = :u")
    assert "courses going on without their own task: 1" in move.check(MARK, path)[0]


async def test_two_courses_of_one_name_and_a_last_day_without_a_task_are_no_difference(cat, tmp_path):
    for _ in range(2):
        task = _task(cat, "💊 Тучка: капли")
        _course(cat, task)
    last = _course(cat, None)
    _run("UPDATE cat_medications SET ends_on = :d WHERE id = :i", d=TODAY, i=last)
    move.reminders(MARK, apply=True)
    path = str(tmp_path / "cats.json")
    await move.export(MARK, path, _same)
    assert move.check(MARK, path, today=TODAY)[1] == 0


def test_word_forms_are_made_again_only_with_apply(cat):
    _run("UPDATE cats SET aliases_norm = '{}' WHERE id = :i", i=cat)
    assert move.word_forms(MARK, apply=False)[0].endswith(": 1")
    assert pg_cats_repo.resolve_cat(MARK, ["Тучку"]) == []
    move.word_forms(MARK, apply=True)
    assert [c["id"] for c in pg_cats_repo.resolve_cat(MARK, ["Тучку"])] == [cat]
    assert move.word_forms(MARK, apply=False)[0].endswith(": 0")


def test_the_switch_waits_for_a_sitter_and_for_the_morning(cat):
    from datetime import datetime, timezone
    noon = datetime(TODAY.year, TODAY.month, TODAY.day, 14, 0, tzinfo=timezone(timedelta(hours=3)))
    assert move.gate(MARK, noon)[1] == 0
    assert move.gate(MARK, noon.replace(hour=9))[1] == 1
    _run("INSERT INTO care_periods (user_id, starts_on, ends_on) VALUES (:u, :a, :b)", a=TODAY + timedelta(days=7), b=TODAY + timedelta(days=9))
    assert move.gate(MARK, noon)[1] == 1
    _run("UPDATE care_periods SET starts_on = :a WHERE user_id = :u", a=TODAY + timedelta(days=8))
    assert move.gate(MARK, noon)[1] == 0
    _run("DELETE FROM care_periods WHERE user_id = :u")
