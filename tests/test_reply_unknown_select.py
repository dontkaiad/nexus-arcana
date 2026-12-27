"""#366: reply с категорией или приоритетом, которых нет в справочнике, не выдаётся за «Дополнено»."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

from core import reply_update as ru
from core.repos.pg_tasks_repo import Task
import pytest
from deeds_stub import actions_over_bot_repo  # noqa: F401

pytestmark = pytest.mark.usefixtures("actions_over_bot_repo")


async def _apply(page_type, updates):
    with patch("core.repos.pg_tasks_repo.PgTasksRepo.set_props", AsyncMock()) as task_set, \
         patch("core.repos.pg_tasks_repo.PgTasksRepo.retrieve_page",
               AsyncMock(return_value=Task(id="7", title="дело"))), \
         patch("arcana.repos.pg_works_repo.PgWorksRepo.set_props", AsyncMock()) as work_set:
        applied = await ru.apply_updates("7", page_type, None, updates, user_id="u-stub", tz_offset=3)
    return applied, (task_set if page_type == "task" else work_set)


async def test_unknown_task_category_is_not_reported_as_saved():
    applied, saved = await _apply("task", {"category": "абракадабра"})
    assert "Категория" not in applied
    saved.assert_not_awaited()
    message = ru.reply_head(applied) + await ru.format_applied(applied)
    assert "Дополнено" not in message and "абракадабра" in message and "Прочее" in message


async def test_a_known_category_is_saved_under_its_full_name():
    applied, saved = await _apply("task", {"category": "коты"})
    assert applied["Категория"] == "Коты"
    assert saved.await_args.args[1]["Категория"] == {"select": {"name": "Коты"}}
    assert (ru.reply_head(applied) + await ru.format_applied(applied)).startswith("✏️ Дополнено:")


async def test_unknown_priority_is_rejected_and_the_rest_is_saved():
    for page_type in ("task", "work"):
        # a task's dates go through core/deeds, not through this writer
        other, key = ({"category": "коты"}, "Категория") if page_type == "task" else ({"deadline": "2030-01-05"}, "Дедлайн")
        applied, saved = await _apply(page_type, {"priority": "абракадабра", **other})
        assert "Приоритет" not in applied and key in applied
        saved.assert_awaited_once()
        message = ru.reply_head(applied) + await ru.format_applied(applied)
        assert "Дополнено" in message and "абракадабра" in message and "Срочно" in message
        assert "_rejected" not in message


async def test_known_priorities_pass():
    for word in ("срочно", "Важно", "можно потом"):
        applied, saved = await _apply("task", {"priority": word})
        assert "Приоритет" in applied, word
        saved.assert_awaited_once()
