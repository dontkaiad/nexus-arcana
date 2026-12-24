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
    assert await adapter.keeps_its_time(SimpleNamespace(id=987654321)) is False      # настоящий запрос к базе


@pytest.mark.parametrize("adapter,key", [(nexus_tasks._NexusReminderAdapter(), "nexus_task_id"),
                                         (ArcanaReminderAdapter(), "arcana_work_id")], ids=["nexus", "arcana"])
async def test_a_record_with_a_confirmed_booking_stays(adapter, key):
    with patch("core.booking.repo.get_booking_by_link", autospec=True, return_value=_booking("confirmed")) as get:
        assert await adapter.keeps_its_time(SimpleNamespace(id=5)) is True
    assert get.await_args.kwargs == {key: "5"}


async def test_dropping_a_booked_task_cancels_the_booking():
    with patch.object(nexus_tasks, "delete_task_reminder", AsyncMock()), \
         patch.object(nexus_tasks._repo, "set_archived", AsyncMock()), \
         patch.object(nexus_tasks, "_cancel_linked_booking", AsyncMock(return_value="\n🗓 Бронь тоже отменена")) as cancel:
        assert await nexus_tasks._NexusReminderAdapter().archive("5") == "🗓 Бронь тоже отменена"
    cancel.assert_awaited_once_with("5")


@pytest.mark.parametrize("hours,cancels", [(2, True), (-2, False)], ids=["ahead", "past"])
async def test_a_past_meeting_is_dropped_without_a_message_to_the_friend(hours, cancels):
    booking = SimpleNamespace(status="confirmed", start_at=datetime.now(timezone.utc) + timedelta(hours=hours))
    with patch.object(nexus_tasks, "delete_task_reminder", AsyncMock()), \
         patch.object(nexus_tasks._repo, "set_archived", AsyncMock()), \
         patch("core.booking.repo.get_booking_by_link", autospec=True, return_value=booking), \
         patch.object(nexus_tasks, "_cancel_linked_booking", AsyncMock(return_value="")) as cancel:
        await nexus_tasks._NexusReminderAdapter().archive("5")
    assert cancel.await_count == int(cancels)


def test_arcana_knows_a_deadline_removed_in_the_app():
    ad = ArcanaReminderAdapter()
    assert ad.deadline_removed(SimpleNamespace(deadline_dt=None))
    assert not ad.deadline_removed(SimpleNamespace(deadline_dt=datetime.now(timezone.utc)))
