"""«Сделано», move, cancel, rename and delete by the agent: found by code, asked when unsure, always with «Вернуть»."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from core import deeds
from core.repos.pg_tasks_repo import PgTasksRepo
from nexus.agent import live
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — the fixture


async def _task(title, days=1):
    day = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")
    return (await deeds.create(user_id=U, title=title, deadline=f"{day}T12:00", tz_offset=3)).task_id


def _row(task_id):
    return _sql("SELECT s.code, t.title, t.deadline FROM tasks t JOIN task_status s ON s.id = t.status_id "
                "WHERE t.id = :i", i=int(task_id))[0]


def _change(**args):
    return use("change", **args)


async def test_done_is_written_and_taken_back(world, monkeypatch):
    task_id = await _task("Полить фикус")
    Model(monkeypatch, [_change(what="task", op="done", which="полить фикус")])
    await world.say("полила фикус")
    assert world.old == [] and _row(task_id)[0] == "Done" and "сделано" in world.texts()[-1]
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _row(task_id)[0] == "Not started"


async def test_done_of_a_repeating_task_is_taken_back(world, monkeypatch):
    task_id = await _task("Полить фикус")
    await PgTasksRepo().set_repeat_fields(task_id, "Ежедневно", user_id=U)
    before = _row(task_id)
    Model(monkeypatch, [_change(what="task", op="done", which="полить фикус")])
    await world.say("полила фикус")
    assert _row(task_id)[2] != before[2]                     # the series went on to the next day
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _row(task_id) == before


async def test_two_that_fit_are_asked_about_and_the_button_needs_no_model(world, monkeypatch):
    first, second = await _task("Позвонить Придуманне", 1), await _task("Позвонить Вымыславу", 2)
    model = Model(monkeypatch, [_change(what="task", op="done", which="позвонить")])
    await world.say("отметь позвонить сделано")
    options = world.buttons()
    assert _row(first)[0] == _row(second)[0] == "Not started" and "Оставить" in options
    await world.press(next(data for label, data in options.items() if "Вымыслав" in label))
    assert (_row(first)[0], _row(second)[0]) == ("Not started", "Done") and len(model.requests) == 1


async def test_a_move_keeps_the_time_and_goes_back(world, monkeypatch):
    task_id = await _task("Отчёт")
    before = _row(task_id)[2]
    Model(monkeypatch, [_change(what="task", op="move", which="отчёт", when_words="через 3 дня")])
    await world.say("перенеси отчёт через 3 дня")
    moved = _row(task_id)[2]
    assert moved != before and moved.time() == before.time()
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _row(task_id)[2] == before


async def test_cancel_and_rename_go_back(world, monkeypatch):
    task_id = await _task("Купить землю")
    Model(monkeypatch, [_change(what="task", op="rename", which="купить землю", new_title="Купить грунт")])
    await world.say("переименуй купить землю в купить грунт")
    assert _row(task_id)[1] == "Купить грунт"
    await world.press(world.buttons()["↩️ Вернуть"])
    Model(monkeypatch, [_change(what="task", op="cancel", which="купить землю")])
    await world.say("отмени купить землю")
    assert _row(task_id)[0] == "Archived"
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _row(task_id)[:2] == ("Not started", "Купить землю")


async def test_a_deletion_is_asked_first_and_goes_back(world, monkeypatch):
    Model(monkeypatch, [use("add_to_list", list="buy", items=[{"name": "свечи"}])])
    await world.say("купить свечи")
    Model(monkeypatch, [_change(what="buy", op="delete", which="свечи")])
    await world.say("удали свечи из покупок")
    status = "SELECT status FROM nexus_lists WHERE user_id = :u"
    before = _sql(status, u=U)
    await world.press(world.buttons()["Да"])
    assert _sql(status, u=U) != before
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _sql(status, u=U) == before


async def test_nothing_is_changed_when_nothing_fits(world, monkeypatch):
    await _task("Полить фикус")
    Model(monkeypatch, [_change(what="task", op="done", which="помыть окна")])
    await world.say("помыла окна")
    assert "Не нашёл" in world.texts()[-1] and not _sql("SELECT 1 FROM agent_writes WHERE user_id = :u", u=U)


async def test_switched_off_the_old_way_keeps_it(world, monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", ",".join(k for k in live.KINDS if k != "changes"))
    await world.say("отмени купить землю")
    assert world.old == ["отмени купить землю"]


def test_money_and_memory_stay_with_the_old_way(monkeypatch):
    monkeypatch.setenv("AGENT_KINDS", ",".join(k for k in live.KINDS if k != "money"))
    for words in ("купила молоко 89", "потратила на такси"):
        assert live.old_by_code(words), words
    for words in ("отмени купить землю", "полила фикус"):
        assert not live.old_by_code(words), words
