"""tests/test_task_cancel_ambiguous.py — отмена задачи при равном совпадении.

Регресс: `handle_task_cancel` молча архивировал первую из равных по скору задач
(отмена деструктивна) вместо уточнения.
"""
from __future__ import annotations

import nexus.handlers.tasks  # noqa: F401 — first: it imports its parts
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from deeds_stub import cancel_stub

from nexus.handlers import tasks
from core.repos.pg_tasks_repo import Task as PgTask
from nexus.handlers import tasks_done


def _task(task_id: str, title: str) -> PgTask:
    return PgTask(id=task_id, title=title, repeat="Нет", user_id="u-1")


async def _cancel(task_list, hint: str):
    msg = MagicMock()
    msg.answer = AsyncMock()
    with patch.object(tasks._repo, "active", AsyncMock(return_value=task_list)), \
         patch.object(tasks, "get_user_id", AsyncMock(return_value="u-1")), cancel_stub("интернет") as cancel:
        await tasks.handle_task_cancel(msg, hint, user_id="u-1")
    return msg.answer.call_args[0][0], cancel


@pytest.mark.asyncio
async def test_tie_asks_to_clarify_without_archiving():
    two = [_task("c-1", "позвонить в банк"), _task("c-2", "позвонить в сервис")]
    sent, cancel = await _cancel(two, "отмени задачу позвонить")

    cancel.assert_not_called()
    assert "несколько" in sent.lower()
    assert "позвонить в банк" in sent and "позвонить в сервис" in sent


@pytest.mark.asyncio
async def test_unique_match_archives_and_drops_reminder():
    two = [_task("u-1", "оплатить интернет"), _task("u-2", "позвонить в банк")]
    sent, cancel = await _cancel(two, "отмени задачу интернет")

    assert cancel.await_args.args == ("u-1",)
    assert "отменена" in sent
