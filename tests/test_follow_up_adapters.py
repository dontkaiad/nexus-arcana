"""#492: то, что подделка репозиториев в test_follow_up не проверяет — настоящие адаптеры обоих ботов."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from arcana.reminder_adapter import ArcanaReminderAdapter
from nexus.handlers import tasks as nexus_tasks


def _booking(status: str):
    return SimpleNamespace(status=status)


@pytest.mark.parametrize("adapter", [nexus_tasks._NexusReminderAdapter(), ArcanaReminderAdapter()],
                         ids=["nexus", "arcana"])
async def test_a_record_without_a_booking_may_move(adapter):
    assert await adapter.keeps_its_time(SimpleNamespace(id=987654321, user_id="u-nobody")) is False      # настоящий запрос к базе


@pytest.mark.parametrize("adapter,key", [(nexus_tasks._NexusReminderAdapter(), "nexus_task_id"),
                                         (ArcanaReminderAdapter(), "arcana_work_id")], ids=["nexus", "arcana"])
async def test_a_record_with_a_confirmed_booking_stays(adapter, key):
    with patch("core.booking.repo.get_booking_by_link", autospec=True, return_value=_booking("confirmed")) as get:
        assert await adapter.keeps_its_time(SimpleNamespace(id=5, user_id="u-5")) is True
    assert get.await_args.kwargs == {"user_id": "u-5", key: "5"}


def test_arcana_knows_a_deadline_removed_in_the_app():
    ad = ArcanaReminderAdapter()
    assert ad.deadline_removed(SimpleNamespace(deadline_dt=None))
    assert not ad.deadline_removed(SimpleNamespace(deadline_dt=datetime.now(timezone.utc)))


@pytest.mark.parametrize("adapter", [nexus_tasks._NexusReminderAdapter(), ArcanaReminderAdapter()],
                         ids=["nexus", "arcana"])
async def test_a_failed_owner_lookup_is_a_failed_cancel_not_an_error(adapter):
    with patch.object(type(adapter), "_owner_of", AsyncMock(side_effect=RuntimeError("db is away"))):
        assert await adapter.cancel_booking("5") is None
