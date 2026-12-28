"""core/deeds/moving.py — moving the deadline and the reminder of a task (ADR-0079).

A wall string is the owner's local time: 'YYYY-MM-DDTHH:MM', or 'YYYY-MM-DD' for «all day».
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from core import deeds
from core.date_extract import to_local_wall
from core.deeds import ports
from core.props import _text
from core.reminder_scheduler import cycle_on, explicit_repeat_time, first_run_wall

logger = logging.getLogger("core.deeds")

MOVED, UNCHANGED = "moved", "unchanged"
PAST_REMINDER = "past_reminder"              # nothing is written
ASK_MEETING, SLOT_TAKEN = "ask_meeting", "slot_taken"      # the app only: nothing is written

#: what to do with the linked meeting: move it (the bot, by words) · ask first (the app) · move it after «да», if the
#: new time is free · leave it (the booking itself moved, the scheduler's quiet move)
MEETING_MOVE, MEETING_ASK, MEETING_CONFIRMED, MEETING_KEEP = "move", "ask", "confirmed", "keep"

LEAD_MIN = 60                # a default reminder before a timed deadline
ALLDAY_HOUR = 10             # and on the day of an «all day» one


@dataclass
class Moved:
    outcome: str
    title: str = ""
    deadline: str = ""
    reminder: str = ""
    deadline_changed: bool = False
    reminder_changed: bool = False
    reminder_dropped: bool = False           # it would have landed in the past
    meeting_moved: bool = False
    notify_warn: str = ""
    meeting_stays: str = ""                  # a postponed reminder: the meeting stays at this local wall time
    meeting_unchecked: bool = False          # the meeting could not be looked up: treated as there is one
    reminder_after_meeting: bool = False

    @property
    def ok(self) -> bool:
        return self.outcome in (MOVED, UNCHANGED)


def _dt(wall: str) -> datetime:
    return datetime.strptime(wall[:16], "%Y-%m-%dT%H:%M") if "T" in wall else datetime.strptime(wall[:10], "%Y-%m-%d")


def _wall(value: datetime, timed: bool) -> str:
    return value.strftime("%Y-%m-%dT%H:%M" if timed else "%Y-%m-%d")


def is_future(wall: str, tz_offset: int, now: datetime) -> bool:
    """A date without a time is future while the day is not over."""
    local = now.replace(tzinfo=None)
    return _dt(wall) > local if "T" in wall else _dt(wall).date() >= local.date()


def default_reminder(deadline: str, tz_offset: int, now: Optional[datetime] = None) -> Optional[str]:
    """The reminder a deadline gets by itself; None when it is past already or the date does not parse."""
    if not deadline:
        return None
    zone = timezone(timedelta(hours=tz_offset))
    now = now or datetime.now(zone)
    try:
        value = _dt(deadline) - timedelta(minutes=LEAD_MIN) if "T" in deadline \
            else _dt(deadline).replace(hour=ALLDAY_HOUR)
    except ValueError:
        return None
    return None if value.replace(tzinfo=zone) <= now else _wall(value, True)


def _new_dates(old_dl: str, old_rem: str, deadline: Optional[str], reminder: Optional[str], *, keep_time: bool,
               drag_deadline: bool, tz_offset: int, now: datetime):
    """(deadline, reminder, reminder dropped) after the move; '' — none."""
    if deadline == "":
        return "", "", False
    new_dl = old_dl
    if deadline is not None:
        new_dl = deadline
        if keep_time and "T" not in deadline and "T" in old_dl:
            new_dl = f"{deadline}T{old_dl[11:16]}"
    elif reminder and drag_deadline and old_dl:
        # postponing a reminder takes the deadline along: by the same delta, or up to the reminder's day
        if old_rem and "T" in old_dl and "T" in reminder and is_future(reminder, tz_offset, now):
            new_dl = _wall(_dt(old_dl) + (_dt(reminder) - _dt(old_rem)), True)
        elif reminder[:10] > old_dl[:10]:
            new_dl = reminder

    if reminder is not None:
        return new_dl, reminder, False
    if new_dl == old_dl or not old_rem or not old_dl:
        return new_dl, old_rem, False
    if ("T" in new_dl) == ("T" in old_dl):
        moved = _wall(_dt(old_rem) + (_dt(new_dl) - _dt(old_dl)), True)
    else:
        moved = default_reminder(new_dl, tz_offset, now) or ""
    if not moved or not is_future(moved, tz_offset, now):
        return new_dl, "", True
    return new_dl, moved, False


def _place(task, reminder: str, deadline: str, moved: "tuple[str, str]", *, once: bool, postponed: bool, tz: int,
           now: datetime, cycle_day: Optional[date] = None) -> "tuple[str, str]":
    """Where this cycle stands by its series, to be kept beside the moved dates; two empty strings: nowhere else."""
    place = deeds.series_place(task)
    if not deeds.is_recurring(task) or not (once or postponed):
        return "", ""
    if once and not any(place):
        # a series that has only an hour stands at its next run
        place = (reminder, deadline) if reminder or deadline else (first_run_wall(task.repeat_time, tz, now), "")
        if to_local_wall(task.completed_at or "", tz)[:10] != now.strftime("%Y-%m-%d"):
            # the row can stand on the next cycle already while the one of today is still open and on the screen
            place = cycle_on(deeds.repeat_kind(task), task.repeat_time, place, cycle_day or now.date())
    return ("", "") if moved == place else place


async def _meeting(task_id: str, user_id: str):
    from core.booking.repo import get_booking_by_link
    from core.booking.tables import BLOCKING_BOOKING_STATUSES
    booking = await get_booking_by_link(user_id=user_id, nexus_task_id=str(task_id))
    return booking if booking and booking.status in BLOCKING_BOOKING_STATUSES else None


async def _slot_is_free(booking, start: datetime, end: datetime) -> bool:
    from core.booking.busy import busy_intervals
    taken = await busy_intervals(booking.user_id, start, end)
    return not any(i.overlaps(start, end) for i in taken
                   if not (i.source == "booking" and i.ref_id == str(booking.id)))


async def _move_meeting(result: Moved, booking, start: datetime) -> None:
    from core.booking.repo import reschedule_booking
    await reschedule_booking(booking.id, start, start + (booking.end_at - booking.start_at), user_id=booking.user_id)
    result.meeting_moved = True
    if ports.meeting_moved:
        result.notify_warn = await ports.meeting_moved(booking, booking.start_at, start) or ""


async def move(task_id: str, *, user_id: str, tg_id: int, deadline: Optional[str] = None,
               reminder: Optional[str] = None, keep_time: bool = True, drag_deadline: bool = False, once: Optional[bool] = None,
               cycle_day: Optional[date] = None,
               fired_wall: str = "", meeting: str = MEETING_MOVE, chat_id: Optional[int] = None,
               tz_offset: Optional[int] = None, now: Optional[datetime] = None) -> Moved:
    """Move a task in time. ``None`` — not asked; ``""`` — take the date away.

    A moved deadline takes the reminder with it unless one is given; a given reminder in the past is refused.
    ``drag_deadline`` — the reminder is being postponed, not edited: the deadline goes along, unless the task has a
    meeting — then only the reminder moves, the deadline and the meeting stay and the friend hears nothing. ``fired_wall`` — the time of the reminder that
    has just fired and is cleared in the row. ``keep_time=False`` — «all day» was asked for.
    ``once`` — a series moves for this one time: its place is kept in the row and the next cycle is counted from there (#751).
    ``once=False`` — the whole series moves, its repeat time too. Not said: the dates of the series move, a postponed
    reminder leaves the kept place as it is. ``cycle_day`` — the day the moved cycle stood on, today when not said.
    """
    task = await deeds._owned(task_id, user_id)
    if not task:
        return Moved(deeds.NOT_FOUND)
    if task.status == "Archived":
        return Moved(deeds.CLOSED, title=task.title)

    tz = await deeds._tz(tg_id, tz_offset)
    now = now or datetime.now(timezone(timedelta(hours=tz)))
    old_dl = deeds.deadline_wall(task, tz)
    if task.deadline and getattr(task, "deadline_all_day", False) and tz >= 0:
        old_dl = to_local_wall(task.deadline, tz)[:10]   # after a time-zone change the day is stored as local midnight
    row_rem = deeds._reminder_wall(task, tz)
    old_rem = row_rem or fired_wall
    held, unchecked = None, False
    if drag_deadline and reminder and deadline is None:
        try:
            held = await _meeting(task.id, task.user_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("deeds: meeting lookup failed: %s", type(e).__name__)
            unchecked = True
        if held or unchecked:
            drag_deadline = False
    new_dl, new_rem, dropped = _new_dates(old_dl, old_rem, deadline, reminder, keep_time=keep_time,
                                          drag_deadline=drag_deadline, tz_offset=tz, now=now)
    if reminder and "T" not in reminder:
        reminder = f"{reminder}T09:00"
        new_rem = reminder
    result = Moved(MOVED, title=task.title, deadline=new_dl, reminder=new_rem, reminder_dropped=dropped,
                   deadline_changed=new_dl != old_dl,
                   reminder_changed=(new_rem != row_rem and bool(new_rem or row_rem)) or dropped)
    if reminder and reminder != row_rem and not is_future(reminder, tz, now):
        return Moved(PAST_REMINDER, title=task.title, deadline=old_dl, reminder=row_rem)
    result.meeting_unchecked = unchecked
    if held:
        start = held.start_at if held.start_at.tzinfo else held.start_at.replace(tzinfo=timezone.utc)
        start = start.astimezone(timezone(timedelta(hours=tz)))
        result.meeting_stays = _wall(start, True)
        result.reminder_after_meeting = _dt(reminder) > start.replace(tzinfo=None)
    if not result.deadline_changed and not result.reminder_changed:
        result.outcome = UNCHANGED
        return result

    place = _place(task, row_rem, old_dl, (new_rem, new_dl), once=once, postponed=drag_deadline or held or unchecked, tz=tz, now=now,
                   cycle_day=cycle_day)
    booking, start = None, None
    if meeting != MEETING_KEEP and result.deadline_changed and "T" in new_dl:
        try:
            booking = await _meeting(task.id, task.user_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("deeds: meeting lookup failed: %s", type(e).__name__)
            if meeting != MEETING_MOVE:
                return Moved(deeds.FAILED, title=task.title)
        if booking:
            start = _dt(new_dl).replace(tzinfo=timezone(timedelta(hours=tz)))
            if meeting == MEETING_ASK:
                return Moved(ASK_MEETING, title=task.title, deadline=new_dl, reminder=new_rem)
            if meeting == MEETING_CONFIRMED and not await _slot_is_free(booking, start,
                                                                        start + (booking.end_at - booking.start_at)):
                return Moved(SLOT_TAKEN, title=task.title, deadline=new_dl)

    props: dict = {}
    if result.deadline_changed:
        props["Дедлайн"] = {"date": {"start": deeds._with_zone(new_dl, tz)} if new_dl else None}
    if result.reminder_changed:
        props["Напоминание"] = {"date": {"start": deeds._with_zone(new_rem, tz)} if new_rem else None}
    if place != deeds.series_place(task):
        props["Место в серии"] = place
    hour = explicit_repeat_time(task.repeat_time) if once is False and deeds.is_recurring(task) else None
    if hour and result.reminder_changed:
        # a reminder that would ring in the past is not set, the hour of the series is what was asked all the same
        rings = new_rem or (_wall(_dt(old_rem) + (_dt(new_dl) - _dt(old_dl)), True) if dropped and "T" in old_dl and "T" in new_dl else "")
        if rings and rings[11:16] != hour:
            props["Время повтора"] = _text(task.repeat_time.strip().replace(hour, rings[11:16], 1))
    await deeds._repo.set_props(task.id, props, user_id=user_id)

    if booking:
        await deeds._quietly("meeting", lambda: _move_meeting(result, booking, start))
    if task.status != "Done":
        await deeds._quietly("jobs", lambda: _rearm(task, result, chat_id=chat_id or tg_id, tz=tz, now=now))
    return result


async def _rearm(task, result: Moved, *, chat_id: int, tz: int, now: datetime) -> None:
    if not ports.jobs:
        return                                      # a process without jobs: the periodic re-arm reads the row
    if not chat_id:
        ports.jobs.remove(task.id)                  # nobody to send to here: drop the stale ones, the re-arm sets new
        return
    reminder = result.reminder if result.reminder and is_future(result.reminder, tz, now) else ""
    await deeds._arm(task, chat_id=chat_id, tz_offset=tz, reminder=reminder, deadline=result.deadline)
