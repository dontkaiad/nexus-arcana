"""tests/test_task_done_booking_bridge.py — «done» completes the linked booking (#23 B6); a bare status write does not."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from core import deeds
from core.repos.pg_tasks_repo import PgTasksRepo, Task


@pytest.mark.asyncio
async def test_done_completes_the_linked_booking():
    task = Task(id="87", title="встреча", user_id="u-87")
    with patch.object(deeds._repo, "retrieve_page", AsyncMock(return_value=task)), \
         patch.object(deeds._repo, "claim_done", AsyncMock(return_value=True)), \
         patch.object(deeds._repo, "record_completion", AsyncMock()), \
         patch("core.day_streak.update_streak", AsyncMock(return_value=None)), \
         patch("core.bot_notify.clear_task_reminder", AsyncMock()), \
         patch("core.booking.linkage.complete_linked_booking", AsyncMock()) as complete:
        assert (await deeds.done("87", user_id="u-87", tg_id=1, source="test", tz_offset=3)).ok
    complete.assert_awaited_once_with(user_id="u-87", nexus_task_id="87")


@pytest.mark.asyncio
async def test_set_status_non_done_does_not_touch_booking():
    repo = PgTasksRepo()
    with patch("core.repos.pg_tasks_repo._set_status_sync", return_value=True), \
         patch("core.booking.linkage.complete_linked_booking", AsyncMock()) as complete:
        await repo.set_status("87", "In progress", "u1")
    complete.assert_not_awaited()
