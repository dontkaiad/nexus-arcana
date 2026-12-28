"""Works of the practice: add, move, done, take back (ADR-0083). «Done» itself is core/deeds/works.done, the one for every
entry; here it gets the journal."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Optional, Tuple

from arcana.repos import pg_practice_journal as journal
from arcana.repos.pg_works_repo import PgWorksRepo
from core import deeds
from core.deeds import works as work_actions

_repo = PgWorksRepo()

RECORDED, ALREADY, NO_OWNER, NOT_FOUND, FAILED = "recorded", "already", "no_owner", "not_found", "failed"
# what a move or a «done» may change in the row; «Вернуть» puts back exactly these
_CHANGEABLE = ("deadline", "reminder", "scheduled_at", "tz_offset", "duration_min", "duration_source", "status_id",
               "category", "priority_id", "notes")


@dataclass
class Added:
    outcome: str
    work_id: str = ""
    write_id: int = 0               # in the journal; 0: nothing was written now

    @property
    def ok(self) -> bool:
        return self.outcome in (RECORDED, ALREADY)


async def add(*, user_id: str, personal: bool = False, **fields: Any) -> Added:
    """The same open work of the same owner is not made twice. `personal`: no client, the columns of ADR-0040."""
    if not user_id:
        return Added(NO_OWNER)
    found = await _repo.record(user_id=user_id, personal=personal, **fields)
    if found is None:
        return Added(FAILED)
    work_id, write_id = found
    return Added(RECORDED if write_id else ALREADY, work_id, write_id)


async def find(user_id: str, work_id: str):
    """The owner's work; None for another's and for one without an owner (#367)."""
    return await _repo.find_by_id(work_id, user_id) if user_id else None


async def set_reminder(user_id: str, work_id: str, reminder: datetime) -> bool:
    """False: not the owner's work, nothing was written."""
    return await _repo.set_reminder(work_id, reminder, user_id) if user_id else False


async def snapshot(user_id: str, work_id: str) -> Optional[dict]:
    """The owner's work before a change made elsewhere (a reply that edits it), for `moved`."""
    return await journal.snapshot("works", work_id, user_id)


async def moved(user_id: str, work_id: str, before: Optional[dict]) -> int:
    """Journal what differs from `before`; the id for «Вернуть», 0 when nothing changed."""
    if not before:
        return 0
    return await journal.changed(user_id, "work_move", "works", work_id, before, _CHANGEABLE, guard=("status_id",))


async def move(user_id: str, work_id: str, *, day: date, tz_offset: int) -> Tuple[str, int]:
    """The deadline to another day."""
    before = await snapshot(user_id, work_id)
    if before is None:
        return NOT_FOUND, 0
    if not await _repo.set_deadline(work_id, day, user_id, tz_offset=tz_offset):
        return FAILED, 0
    write_id = await moved(user_id, work_id, before)
    return (RECORDED if write_id else ALREADY), write_id


async def done(user_id: str, work_id: str, *, tg_id: int, chat_id: Optional[int] = None,
               tz_offset: Optional[int] = None) -> "tuple[deeds.Done, int]":
    before = await snapshot(user_id, work_id)
    booking = await _booking(user_id, work_id) if before else None
    result = await work_actions.done(work_id, user_id=user_id, tg_id=tg_id, chat_id=chat_id, tz_offset=tz_offset)
    write_id = 0
    if before and result.ok:
        extra = {"booking": booking} if booking and booking != await _booking(user_id, work_id) else None
        write_id = await journal.changed(user_id, "work_done", "works", work_id, before, _CHANGEABLE, extra)
    return result, write_id


async def undo(user_id: str, write_id: int) -> str:
    """'undone' · 'already_undone' · 'not_found' (also somebody else's) · 'expired' · 'changed'."""
    kind = await journal.kind_of(write_id, user_id)
    if kind == "work_add":
        # an added work is archived, as «удали» does: its subtasks and links stay whole
        outcome, work_id, _ = await journal.undo_add(write_id, user_id, kind, "works", _repo.archive_in,
                                                     ignore=("reminder", "updated_at", "tz_offset"))
    elif kind in ("work_move", "work_done"):
        outcome, work_id, after = await journal.undo_change(write_id, user_id, kind, "works")
        if outcome == journal.UNDONE and after.get("booking"):
            from core.booking.repo import set_booking_status
            await set_booking_status(*after["booking"], user_id=user_id)
    else:
        return journal.NOT_FOUND
    if outcome == journal.UNDONE:
        await _drop_jobs(str(work_id))
    return outcome


async def _booking(user_id: str, work_id: str) -> Optional[list]:
    from core.booking.repo import get_booking_by_link
    booking = await get_booking_by_link(user_id=user_id, arcana_work_id=work_id)
    return [booking.id, booking.status] if booking else None


async def _drop_jobs(work_id: str) -> None:
    """The periodic re-arm of Arcana (≤90 s) sets the jobs of the row as it is now."""
    from arcana.bot import arcana_reminder_flow
    arcana_reminder_flow.remove_jobs(work_id)
