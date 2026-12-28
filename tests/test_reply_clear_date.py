"""«убери дату» as a reply to a task or a work: a rule, no model call (#512)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from core.reply_update import asks_to_clear_date
from core.repos.pg_tasks_repo import PgTasksRepo


@pytest.mark.parametrize("text", ["убери дату", "Без даты", "сними срок.", "без срока!"])
def test_the_rule_reads_the_whole_reply(text):
    assert asks_to_clear_date(text)


@pytest.mark.parametrize("text", ["убери", "перенеси на среду", "убери дату из названия и поставь срочно", ""])
def test_a_longer_or_other_reply_goes_on_to_the_parser(text):
    assert not asks_to_clear_date(text)


@pytest.mark.asyncio
async def test_a_reply_clears_the_date_without_a_model():
    from nexus.handlers import reply_update
    task = await PgTasksRepo().create("", {"Задача": {"title": [{"text": {"content": "Полить цветы"}}]},
                                           "Дедлайн": {"date": {"start": "2030-12-30T12:00:00+03:00"}},
                                           "Напоминание": {"date": {"start": "2030-12-30T12:00:00+03:00"}},
                                           "🪪 Пользователи": {"relation": [{"id": "u"}]}})
    message = SimpleNamespace(reply_to_message=SimpleNamespace(message_id=2), chat=SimpleNamespace(id=1), text="убери дату",
                              caption=None, from_user=SimpleNamespace(id=1), answer=AsyncMock(), react=AsyncMock())
    mapping = {"bot": "nexus", "page_type": "task", "page_id": task}
    with patch.object(reply_update, "get_message_page", AsyncMock(return_value=mapping)), \
         patch.object(reply_update, "react", AsyncMock()), \
         patch.object(reply_update, "parse_reply", AsyncMock()) as model:
        assert await reply_update.handle_reply_update(message, "u") is True

    saved = await PgTasksRepo().retrieve_for_job(task)
    assert (saved.deadline, saved.reminder) == ("", "")
    model.assert_not_called()
    assert "Убрал дату" in message.answer.await_args.args[0]
