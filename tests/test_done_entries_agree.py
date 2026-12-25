"""#376 — любой вход «Сделано» на повторяющейся задаче даёт один и тот же итог.

Входы: Mini App, кнопка ✅, reply «сделано» на плашку, текст «сделала …», выбор из списка, мультивыбор,
«трата закрывает задачу», завершение задачи из чеклиста, правка «статус = готово». Все идут в
``complete_recurring_task``; повторный вход в тот же день ничего не меняет. Одноразовая задача закрывается
как раньше. Названия вымышленные.
"""
from __future__ import annotations

import nexus.handlers.tasks  # noqa: F401 — first: it imports its parts
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun import freeze_time

from test_recurring_done_shift import Env, TG, USER, _msk, _task
from nexus.handlers import tasks_done

NOW = "2026-12-17 09:00:00"      # 12:00 МСК


def _call(data: str, text: str = "Напоминание: полить фикус") -> MagicMock:
    c = MagicMock()
    c.data = data
    c.from_user = SimpleNamespace(id=TG)
    c.answer = AsyncMock()
    c.message = MagicMock()
    c.message.text = text
    c.message.chat.id = TG
    c.message.message_id = 5
    for name in ("answer", "reply", "edit_text", "edit_reply_markup"):
        setattr(c.message, name, AsyncMock())
    return c


def _msg() -> MagicMock:
    m = MagicMock()
    m.from_user = SimpleNamespace(id=TG)
    m.chat.id = TG
    m.message_id = 6
    for name in ("answer", "reply"):
        setattr(m, name, AsyncMock())
    return m


class Entries:
    """Все входы «Сделано» вокруг одной Env."""

    def __init__(self, env: Env):
        self.env = env
        self.tm = __import__("nexus.handlers.tasks", fromlist=["x"])
        self.done = __import__("nexus.handlers.tasks_done", fromlist=["x"])     # after tasks, which imports it
        self.env.repo.active = AsyncMock(return_value=[env.repo.task])

    async def miniapp(self):
        assert self.env.miniapp_done().status_code == 200

    async def button(self):
        await self.tm.task_complete(_call(f"task_complete_{self.env.repo.task.id}"))

    async def reply(self):
        await self.tm.handle_reminder_reply_done(_msg(), self.env.repo.task.id, self.env.repo.task.title)

    async def text(self):
        await self.done.handle_task_done(_msg(), "полить фикус", USER)

    async def select(self):
        await self.done.task_done_select(_call(f"task_done_select_{self.env.repo.task.id}"))

    async def multi(self):
        t = self.env.repo.task
        self.tm._done_multi_tasks[TG] = [(1, t.title, t.id, t)]
        self.tm._done_multi_selected[TG] = {t.id}
        await self.done.cb_done_multi_confirm(_call("done_multi_confirm"))

    async def cross(self):
        await self.done.on_task_cross(_call(f"task_cross_{self.env.repo.task.id}"))

    async def checklist(self):
        from nexus.handlers import lists
        t = self.env.repo.task

        async def _mark_done(tid):      # одноразовая родительская задача закрывается как раньше
            return await self.env.repo.set_status(tid, "Done")

        with patch.object(lists._repo, "find_task", AsyncMock(return_value=[{"id": t.id}])), \
             patch.object(lists._repo, "mark_task_done", AsyncMock(side_effect=_mark_done)), \
             patch("nexus.repos.tasks_repo._repo", self.env.repo):
            await lists.on_complete_task(_call(f"list_complete_task_{t.id}"), user_id=USER)

    async def edit(self):
        t = self.env.repo.task
        from nexus.handlers import tasks_edit          # nexus.handlers.tasks is imported above and owns it
        await tasks_edit._apply_edit(_msg(), "task", t.id, t.title, "status", "готово", USER)


ENTRIES = ["miniapp", "button", "reply", "text", "select", "multi", "cross", "checklist", "edit"]


@pytest.fixture(autouse=True)
def _quiet():
    from nexus.handlers import tasks as tm
    with patch("nexus.handlers.utils.react", AsyncMock()), \
         patch.object(tasks_done, "delete_task_reminder", AsyncMock()), patch.object(tm, "delete_task_reminder", AsyncMock()), \
         patch("core.task_reminder_msg.delete_task_reminder", AsyncMock()), \
         patch.object(tm, "_update_streak_line", AsyncMock(return_value="")), \
         patch.object(tm, "_remove_task_jobs", MagicMock()):
        yield


async def _run(entry: str, **kw):
    with freeze_time(NOW):
        with Env(_task(reminder=_msk(2026, 12, 9, 10, 0), **kw)) as env:
            await getattr(Entries(env), entry)()
            return env, env.state()


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ENTRIES)
async def test_every_entry_shifts_the_series_and_never_closes_it(entry):
    env, st = await _run(entry)
    assert env.repo.task.status == "In progress" and "Done" not in env.repo.statuses
    assert st["reminder"].startswith("2026-12-18T10:00")
    assert st["journal"] == 1 and st["global_streak"] == 1 and st["task_streak"] == 1


@pytest.mark.asyncio
async def test_all_entries_end_in_the_same_state():
    states = {e: (await _run(e))[1] for e in ENTRIES}
    reference = states["miniapp"]
    assert {e: s for e, s in states.items() if s != reference} == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ENTRIES)
async def test_second_tap_on_the_same_day_changes_nothing(entry):
    with freeze_time(NOW):
        with Env(_task(reminder=_msk(2026, 12, 9, 10, 0))) as env:
            e = Entries(env)
            await getattr(e, entry)()
            first = env.state()
            await getattr(e, entry)()
            assert env.state() == first


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["button", "reply", "text", "select", "multi", "cross", "checklist", "edit"])
async def test_repeat_time_only_task_is_a_series_too(entry):
    """Раньше «Время повтора» без «Повтора» закрывало серию в части входов."""
    env, _ = await _run(entry, repeat="Нет", repeat_time="every_3d")
    assert "Done" not in env.repo.statuses and env.repo.task.status == "In progress"


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["button", "reply", "text", "select", "multi", "cross", "checklist"])
async def test_one_shot_task_is_still_closed(entry):
    from nexus.handlers import tasks as tm
    with freeze_time(NOW), patch.object(tasks_done, "_expense_from_note_on_done", AsyncMock()):
        with Env(_task(repeat="Нет", repeat_time="", status="Not started")) as env:
            await getattr(Entries(env), entry)()
    assert "Done" in env.repo.statuses and not env.repo.task.completed_at.startswith("2026-12-1")


@pytest.mark.asyncio
async def test_one_shot_task_status_edit_still_writes_done():
    with freeze_time(NOW):
        with Env(_task(repeat="Нет", repeat_time="", status="Not started")) as env:
            await Entries(env).edit()
    assert env.repo.task.status == "Done"
