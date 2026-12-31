"""How long a task takes, checklists and subtasks (CLASSIFIER_GAPS G6, G15, G16). Every word is invented."""
from __future__ import annotations

import pytest

from nexus.agent import act
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — the fixture


@pytest.fixture
def tasks(world, monkeypatch):  # noqa: F811
    def clean():
        for table in ("nexus_lists", "tasks"):
            _sql(f"DELETE FROM {table} WHERE user_id = :u", u=U)

    clean()

    async def say(words, *calls):
        Model(monkeypatch, list(calls))
        before = len(world.texts())
        await world.say(words)
        return world.texts()[before:]

    yield say
    clean()


def _tasks():
    return [(r.title, r.duration_min, r.is_archived) for r in _sql(
        "SELECT t.title, t.duration_min, s.code = 'Archived' AS is_archived FROM tasks t JOIN task_status s ON s.id = t.status_id "
        "WHERE t.user_id = :u ORDER BY t.id", u=U)]


def _items():
    return [(r.name, r.group_name, r.status) for r in _sql(
        "SELECT name, group_name, status FROM nexus_lists WHERE user_id = :u ORDER BY name", u=U)]


@pytest.mark.parametrize("words, minutes", [
    ("созвон в 15:00 на полчаса", 30), ("встреча на 2 часа", 120), ("уборка, длительность 1 час 30 минут", 90),
    ("занятие займёт час", 60), ("созвон на два часа дня", None), ("позвонить через 2 часа", None),
    ("перенести на час раньше", None), ("напомни за час", None), ("на кухне протечка", None)])
def test_how_long_is_read_by_code(words, minutes):
    assert act._lasts(words)[0] == minutes


async def test_a_task_with_a_length_keeps_it(world, tasks):  # noqa: F811
    said = await tasks("созвон по саду на полчаса", use("add_task", title="созвон по саду на полчаса"))
    assert [t[:2] for t in _tasks()] == [("созвон по саду", 30)] and "длится" in said[0]


async def test_a_checklist_makes_its_task_and_the_undo_takes_both(world, tasks):  # noqa: F811
    await tasks("чеклист поход: спички, фляга", use("add_to_list", list="checklist", name="поход",
                                                    items=[{"name": "спички"}, {"name": "фляга"}]))
    assert [t[0] for t in _tasks()] == ["поход"] and [i[:2] for i in _items()] == [("спички", "поход"), ("фляга", "поход")]
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _tasks()[0][2] and {i[2] for i in _items()} == {"archived"}


async def test_subtasks_go_under_the_open_task_and_the_undo_leaves_it(world, tasks):  # noqa: F811
    await tasks("ремонт сарая", use("add_task", title="ремонт сарая"))
    await tasks("разбей ремонт сарая: доски, гвозди", use("add_to_list", list="checklist", name="ремонт сарая",
                                                          items=[{"name": "доски"}, {"name": "гвозди"}]))
    assert len(_tasks()) == 1 and len(_items()) == 2
    linked = _sql("SELECT DISTINCT task_id FROM nexus_lists WHERE user_id = :u", u=U)
    assert str(linked[0][0]) == str(_sql("SELECT id FROM tasks WHERE user_id = :u", u=U)[0][0])
    await world.press(world.buttons()["↩️ Вернуть"])
    assert not _tasks()[0][2] and {i[2] for i in _items()} == {"archived"}


async def test_of_two_fitting_tasks_she_picks_one(world, tasks):  # noqa: F811
    await tasks("ремонт сарая", use("add_task", title="ремонт сарая"))
    await tasks("ремонт крыльца", use("add_task", title="ремонт крыльца"))
    said = await tasks("подзадачи ремонту: доски", use("add_to_list", list="checklist", name="ремонт",
                                                       items=[{"name": "доски"}]))
    assert "К какому делу" in said[0] and _items() == []
    await world.press(world.buttons()["ремонт крыльца"])
    assert [i[:2] for i in _items()] == [("доски", "ремонт крыльца")] and len(_tasks()) == 2


async def test_a_ticked_item_stays_on_undo(world, tasks):  # noqa: F811
    await tasks("чеклист поход: спички, фляга", use("add_to_list", list="checklist", name="поход",
                                                    items=[{"name": "спички"}, {"name": "фляга"}]))
    under = world.buttons()["↩️ Вернуть"]
    _sql("UPDATE nexus_lists SET status = 'Done' WHERE user_id = :u AND name = 'фляга' RETURNING id", u=U)
    await world.press(under)
    assert {i[0]: i[2] for i in _items()} == {"спички": "archived", "фляга": "Done"}
    assert "ты уже меняла сама" in world.texts()[-1]


async def test_the_length_of_an_old_task_is_changed_and_returned(world, tasks):  # noqa: F811
    await tasks("ремонт сарая", use("add_task", title="ремонт сарая"))
    await tasks("поставь длительность 2 часа: ремонт сарая",
                use("change", what="task", op="duration", which="ремонт сарая", new_title="2 часа"))
    assert _tasks()[0][1] == 120, (world.old, [dict(r.result or {}) for r in _sql("SELECT result FROM inbox_thoughts WHERE user_id = :u", u=U)])
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _tasks()[0][1] is None


# ── a task that is already there (#817) ──────────────────────────────────────

@pytest.mark.parametrize("first, second, same", [
    ("полить фикус", "фикус полить", True), ("купить лампочки", "купить лампочку", True),
    ("помыть окна", "помыть окно", True), ("разобрать антресоль", "разобрать антресоли", True),
    ("позвонить соседу", "позвонить соседу", True), ("полить фикус", "полить кактус", False),
    ("купить корм", "купить корм рыбкам", False), ("помыть окна", "помыть пол", False),
    ("записаться к врачу", "записаться к ветеринару", False), ("уборка", "уборка в гараже", False),
    ("убрать балкон", "убрать подвал", False), ("полить грядку 1", "полить грядку 2", False),
    ("сдать макет 12", "сдать макет", False), ("подстричь кота", "покормить кота", False)])
def test_what_counts_as_the_same_task(first, second, same):
    assert (act._words(first) == act._words(second)) is same


async def _add(tasks, title, when=""):
    more = {"when_words": when} if when else {}
    return await tasks(f"{title} {when}".strip(), use("add_task", title=title, **more))


@pytest.mark.parametrize("when", ["", "завтра"])
async def test_the_same_task_is_not_written_twice(world, tasks, when):  # noqa: F811
    await _add(tasks, "полить фикус", when)
    said = await _add(tasks, "полить фикус", when)
    assert "Уже есть" in said[0] and len(_tasks()) == 1


@pytest.mark.parametrize("button, count", [("Перенести то", 1), ("Записать второе", 2), ("Не записывать", 1)])
async def test_the_same_task_with_another_day_is_asked_about(world, tasks, button, count):  # noqa: F811
    await _add(tasks, "полить фикус", "завтра")
    before = _sql("SELECT deadline FROM tasks WHERE user_id = :u", u=U)[0].deadline
    said = await _add(tasks, "полить фикус", "послезавтра")
    assert "уже есть" in said[0] and len(_tasks()) == 1
    await world.press(world.buttons()[button])
    after = _sql("SELECT deadline FROM tasks WHERE user_id = :u ORDER BY id", u=U)
    assert len(after) == count and (after[0].deadline != before) is (button == "Перенести то")


async def test_a_repeating_task_and_a_one_time_one_stay_apart(world, tasks):  # noqa: F811
    await tasks("поливать фикус каждый день в 10", use("add_task", title="полить фикус", when_words="каждый день в 10"))
    await _add(tasks, "полить фикус", "завтра")
    assert len(_tasks()) == 2


async def test_a_failed_check_loses_nothing(world, tasks, monkeypatch):  # noqa: F811
    await _add(tasks, "полить фикус")

    async def broken(user_id):
        raise RuntimeError("x")

    monkeypatch.setattr(act.deeds, "open_tasks", broken)
    await _add(tasks, "полить фикус")
    assert len(_tasks()) == 2


async def test_a_sign_in_the_name_of_a_task_is_shown_as_it_was_written(world, tasks):  # noqa: F811
    await _add(tasks, "полить фикус & кактус", "завтра")
    said = await _add(tasks, "полить фикус & кактус", "послезавтра")
    assert "фикус &amp; кактус" in said[0] and "&amp;amp;" not in said[0]
