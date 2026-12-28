"""The actions of core/deeds over tasks kept in memory, for tests of a single channel: no database, no finance."""
from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace
import inspect
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import nexus.handlers.tasks as tm  # first: it registers the ports
from core import deeds
from core.deeds import expenses, ports


@contextmanager
def stubbed(*tasks, user: str = "u-stub"):
    by_id = {t.id: t for t in tasks}
    for t in tasks:
        t.user_id = t.user_id or user
    owner = tasks[0].user_id if tasks else user
    stub = SimpleNamespace(
        claim_done=AsyncMock(return_value=True), claim_cycle=AsyncMock(return_value=True),
        daily=AsyncMock(return_value=None), clear=AsyncMock(return_value=False), spend=AsyncMock(return_value=None))
    ledger = os.path.join(tempfile.mkdtemp(), "expenses.db")
    patches = [
        patch.object(deeds._repo, "retrieve_page", AsyncMock(side_effect=lambda i, *_: by_id.get(i))),
        patch.object(deeds._repo, "retrieve_for_job", AsyncMock(side_effect=by_id.get)),
        patch.object(deeds._repo, "claim_done", stub.claim_done),
        patch.object(deeds._repo, "claim_cycle", stub.claim_cycle),
        patch.object(deeds._repo, "set_props", AsyncMock()),
        patch.object(deeds._repo, "record_completion", AsyncMock()),
        patch.object(expenses, "_db_path", MagicMock(return_value=ledger)),
        patch.object(ports, "spend", stub.spend),
        patch.object(tm, "get_user_id", AsyncMock(return_value=owner)),
        patch.object(tm, "_get_user_tz", AsyncMock(return_value=3)),
        patch("core.day_streak.update_streak", stub.daily),
        patch("core.task_streaks.update_task_streak"),
        patch("core.bot_notify.clear_task_reminder", stub.clear),
        patch("core.booking.linkage.complete_linked_booking", AsyncMock()),
    ]
    for p in patches:
        p.start()
    try:
        yield stub
    finally:
        for p in reversed(patches):
            p.stop()


class _BotsRepo:
    """What the actions read and write, seen through the repo a test put into the bot's handlers."""

    def __init__(self, real, user):
        self._real, self._user = real, user

    def _now(self):
        from nexus.handlers import tasks_edit
        return next((r for r in (tm._repo, tasks_edit._repo) if r is not self._real), self._real)

    async def retrieve_for_job(self, task_id):
        return await self.retrieve_page(task_id)

    async def retrieve_page(self, task_id, user_id=""):
        repo = self._now()
        read = repo.retrieve_page
        if inspect.ismethod(read) and repo is self._real:       # not replaced by the test: the real one asks whose it is
            read = repo.retrieve_for_job
        task = await read(task_id)
        if task:
            task.user_id = self._user
        return task

    async def set_props(self, task_id, props, user_id=None):
        await self._now().set_props(task_id, props)

    def __getattr__(self, name):
        return getattr(self._now(), name)


@pytest.fixture
def actions_over_bot_repo():
    with patch.object(deeds, "_repo", _BotsRepo(deeds._repo, "u-stub")), \
         patch.object(tm, "get_user_id", AsyncMock(return_value="u-stub")):
        yield


async def reply_to_task(updates: dict, tz: int = 3, task=None):
    """A reply to the task card with the model's answer given; → (what was written, the bot's words, the jobs)."""
    from core.repos.pg_tasks_repo import Task
    from nexus.handlers import reply_update

    message = MagicMock(chat=MagicMock(id=111), from_user=MagicMock(id=700000001), text="правка", caption=None)
    message.answer = AsyncMock()
    task = task or Task(id="42", title="позвонить нотариусу")
    task.user_id = "u-stub"
    jobs = SimpleNamespace(reminder=AsyncMock(), deadline=AsyncMock(), props=AsyncMock())
    with patch("core.repos.pg_tasks_repo.PgTasksRepo.set_props", jobs.props), \
         patch.object(reply_update, "get_message_page",
                      AsyncMock(return_value={"page_id": task.id, "page_type": "task", "bot": "nexus"})), \
         patch.object(reply_update, "parse_reply", AsyncMock(return_value=dict(updates))), \
         patch.object(reply_update, "react", AsyncMock()), \
         patch("core.reply_update.merge_task_when_updates", AsyncMock(side_effect=lambda _p, u, *_a, **_k: u)), \
         patch.object(tm, "_get_user_tz", AsyncMock(return_value=tz)), \
         patch.object(tm, "_remove_task_jobs"), \
         patch.object(tm, "_schedule_reminder", jobs.reminder), \
         patch.object(tm, "_schedule_deadline_check", jobs.deadline), \
         patch.object(tm._repo, "retrieve_page", AsyncMock(return_value=task)), \
         patch.object(tm._repo, "retrieve_for_job", AsyncMock(return_value=task)), \
         patch.object(tm._repo, "set_props", jobs.props):
        await reply_update.handle_reply_update(message, user_id="u-stub")
    written = {}
    for call in jobs.props.await_args_list:
        written.update(call.args[1])
    return written, " ".join(str(c.args[0]) for c in message.answer.await_args_list), jobs


def cancel_on(engine):
    """``deeds.cancel`` for a test whose tasks live in its own SQLite: the same owner boundary, the status only."""
    import sqlalchemy as sa

    async def cancel(task_id, *, user_id, **_):
        with engine.begin() as c:
            c.execute(sa.text("UPDATE tasks SET status_id = (SELECT id FROM task_status WHERE code = 'Archived') "
                              "WHERE id = :i AND user_id = :u"), {"i": int(task_id), "u": user_id})
        return deeds.cancelling.Cancelled(deeds.cancelling.CANCELLED)

    return patch.object(deeds, "cancel", cancel)


def cancel_stub(title: str = ""):
    """``deeds.cancel`` for a test of one channel: what it was called with is the whole check."""
    return patch.object(deeds, "cancel", AsyncMock(return_value=deeds.cancelling.Cancelled(
        deeds.cancelling.CANCELLED, title=title)))


def edit_on(engine):
    """``deeds.edit`` of a title or a length for a test whose tasks live in its own SQLite, with the same owner boundary."""
    import sqlalchemy as sa

    async def edit(task_id, *, user_id, title=None, duration=None, **_):
        column, value = ("title", title) if title is not None else ("duration_min", duration)
        with engine.begin() as c:
            c.execute(sa.text(f"UPDATE tasks SET {column} = :v WHERE id = :i AND user_id = :u"),
                      {"v": value, "i": int(task_id), "u": user_id})
        return deeds.editing.Edited(deeds.editing.EDITED, title=title)

    return patch.object(deeds, "edit", edit)


def create_on(engine):
    """``deeds.create`` for a test whose tasks live in its own SQLite: the columns the booking writes."""
    import sqlalchemy as sa

    async def create(*, user_id, title, deadline="", reminder="", note="", duration=None, **_):
        when = lambda v: datetime.fromisoformat(v).replace(tzinfo=None).isoformat(" ") if v else None
        cols = {"title": title, "user_id": user_id, "deadline": when(deadline), "reminder": when(reminder),
                "note": note, "duration_min": duration}
        cols = {k: v for k, v in cols.items() if v not in (None, "")}      # a test's table may lack a column
        with engine.begin() as c:
            tid = c.execute(sa.text(
                f"INSERT INTO tasks (status_id, {', '.join(cols)}) VALUES "
                f"((SELECT id FROM task_status WHERE code = 'Not started'), {', '.join(':' + k for k in cols)}) "
                "RETURNING id"), cols).scalar()
        return deeds.creating.Created(deeds.creating.CREATED, str(tid))

    return patch.object(deeds, "create", create)


def jobs_into(arm):
    """``ports.jobs`` that records what was armed as ``arm(task_id, tg_id, title, wall, tz)``."""
    async def _arm(task_id, title, *, chat_id, tz_offset, reminder_wall, deadline_wall, duration_min):
        if reminder_wall:
            await arm(task_id, chat_id, title, reminder_wall, tz_offset)

    return patch.object(ports, "jobs", MagicMock(arm=_arm))
