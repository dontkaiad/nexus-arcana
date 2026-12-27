"""#367: what a guest can reach is read and changed for the owner of the calendar only."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from core.booking import repo
from core.booking.tables import booking, booking_availability
from core.db import get_engine
from core.owner import NoOwner
from core.repos.lists_table import nexus_lists
from core.repos.tasks_tables import task_status, tasks
from core.shared_items import shared_items_summary

OWNER, OTHER = "test-guest-owner", "test-guest-other"
START = datetime(2027, 1, 12, 9, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def rows():
    yield
    with get_engine().begin() as c:
        for table in (booking, booking_availability, tasks, nexus_lists):
            c.execute(sa.delete(table).where(table.c.user_id.in_([OWNER, OTHER, ""])
                                             & (sa.func.coalesce(table.c.user_id, "x") != "x")))


def _row(user_id: str) -> int:
    """Written past the repo: an ownerless row can no longer be made through it."""
    with get_engine().begin() as c:
        return c.execute(booking.insert().values(
            user_id=user_id, context="friends", start_at=START, end_at=START + timedelta(hours=1),
            status="pending", requester_name="Ника", note="", source="web", token=f"t-{user_id or 'none'}",
        ).returning(booking.c.id)).scalar()


@pytest.mark.parametrize("theirs", [OTHER, ""])
async def test_a_number_of_a_foreign_booking_reaches_nothing(theirs):
    bid = _row(theirs)
    assert await repo.get_booking(booking_id=bid, user_id=OWNER) is None
    assert await repo.set_booking_status(bid, "confirmed", user_id=OWNER) is None
    assert await repo.set_booking_note(bid, "x", user_id=OWNER) is None
    assert await repo.reschedule_booking(bid, START, START + timedelta(hours=2), user_id=OWNER) is None
    untouched = await repo.get_booking(token=f"t-{theirs or 'none'}")          # the token is its own right
    assert (untouched.status, untouched.note) == ("pending", "")


async def test_an_empty_owner_is_refused_and_never_means_everybody():
    bid = _row(OWNER)
    for call in (repo.get_booking(booking_id=bid), repo.set_booking_status(bid, "declined", user_id=""),
                 repo.list_bookings(""), repo.list_availability(""),
                 repo.create_booking(user_id="", context="friends", start_at=START, end_at=START, status="pending")):
        with pytest.raises(NoOwner):
            await call
    assert await shared_items_summary("") == ""


async def test_the_guest_sees_the_owners_shared_things_and_nothing_else():
    with get_engine().begin() as c:
        open_id = c.execute(sa.select(task_status.c.id).where(task_status.c.code == "Not started")).scalar()
        for user_id, title in ((OWNER, "пойти в кино"), (OTHER, "чужое дело"), ("", "ничьё дело")):
            c.execute(tasks.insert().values(title=title, user_id=user_id, status_id=open_id, shared=True))
        c.execute(tasks.insert().values(title="своё скрытое", user_id=OWNER, status_id=open_id, shared=False))
    assert await shared_items_summary(OWNER) == "пойти в кино"
    mine = {b.user_id for b in await repo.list_bookings(OWNER, upcoming_only=False)}
    _row(OTHER), _row("")
    assert {b.user_id for b in await repo.list_bookings(OWNER, upcoming_only=False)} == mine


@pytest.mark.parametrize("theirs", [OTHER, ""])
async def test_a_link_is_written_and_found_for_its_owner_only(theirs):
    bid = _row(theirs)
    assert await repo.set_booking_link(bid, user_id=OWNER, nexus_task_id="900367") is None
    with get_engine().begin() as c:
        c.execute(booking.update().where(booking.c.id == bid).values(nexus_task_id="900367"))
    assert await repo.get_booking_by_link(user_id=OWNER, nexus_task_id="900367") is None
    with pytest.raises(NoOwner):
        await repo.get_booking_by_link(user_id="", nexus_task_id="900367")
