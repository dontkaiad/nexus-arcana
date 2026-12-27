"""tests/test_checklist_parent_pg.py — checklist parent ✅ Задача создаётся в PG.

nexus.handlers.lists._checklist_task → core.deeds.create (PG).
Используется только Nexus-чеклистами; Arcana subtasks (subtasks_handler) этот
путь не зовёт (пишет list-items с relation на существующую работу).
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from core.repos.pg_tasks_repo import _extract_title, _extract_status, _extract_select


@pytest.mark.asyncio
async def test_add_checklist_task_creates_in_pg():
    from nexus.handlers.lists import _checklist_task

    with patch("core.deeds._repo.create", AsyncMock(return_value="pg-77")) as m_create:
        result = await _checklist_task("Покупки на дачу", "u-1")

    assert result == "pg-77"
    m_create.assert_awaited_once()
    props = m_create.call_args.args[1]
    assert _extract_title(props["Задача"]) == "Покупки на дачу"
    assert _extract_status(props["Статус"]) == "Not started"
    assert _extract_select(props["Приоритет"]) == "Важно"
    assert _extract_select(props["Категория"]) == "💳 Прочее"
    assert props["🪪 Пользователи"]["relation"][0]["id"] == "u-1"


@pytest.mark.asyncio
async def test_a_checklist_with_no_owner_gets_no_task():
    from nexus.handlers.lists import _checklist_task

    with patch("core.deeds._repo.create", AsyncMock(return_value="pg-1")) as m_create:
        assert await _checklist_task("Чеклист", "") == ""
    m_create.assert_not_awaited()
