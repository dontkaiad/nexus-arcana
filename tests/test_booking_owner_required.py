"""Booking reads and writes of an owner's rows need that owner (#535)."""
from datetime import date, datetime, timedelta, timezone

import pytest

from core.booking import agenda, busy, repo, slots
from core.owner import NoOwner

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("read", [
    lambda: repo._list_sync(None, "", None, True),
    lambda: repo._rows(None, repo.booking_availability, ""),
    lambda: repo._delete(None, repo.booking_availability, 1, ""),
    lambda: slots._rows_sync(None, "", "nexus"),
])
def test_without_an_owner_it_is_refused(read):
    with pytest.raises(NoOwner):
        read()


@pytest.mark.asyncio
async def test_public_reads_without_an_owner_are_refused():
    with pytest.raises(NoOwner):
        await repo.list_bookings("")
    with pytest.raises(NoOwner):
        await busy.busy_intervals("", NOW, NOW + timedelta(days=1))
    with pytest.raises(NoOwner):
        await agenda.day_agenda("", date(2030, 1, 1), date(2030, 1, 2))
