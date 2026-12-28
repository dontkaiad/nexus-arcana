"""core/deeds/ports.py — what a process gives to the actions at start-up (ADR-0079).

The Nexus process registers both (`nexus/handlers/tasks.py`). A process without them writes the row and leaves the
jobs to the periodic re-arm.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Optional, Protocol, Tuple


class Jobs(Protocol):
    def remove(self, task_id: str) -> None: ...

    async def arm(self, task_id: str, title: str, *, chat_id: int, tz_offset: int, reminder_wall: str,
                  deadline_wall: str, duration_min: Optional[int]) -> None:
        """Set the jobs to what the row says now: the reminder, else the deadline ping."""


# (note, user_id, tg_id[, amount=]) → (description, amount, category, finance_id) or None when the note has no money.
# ``amount`` is the sum the owner confirmed: it is written as it is, and no model is asked.
Spend = Callable[..., Awaitable[Optional[Tuple[str, float, str, Any]]]]

# (booking, old start, new start): tell the friend; returns a warning line when it could not
MeetingMoved = Callable[[Any, Any, Any], Awaitable[Optional[str]]]

# tg_id → the owner's time zone offset
Zone = Callable[[int], Awaitable[int]]

# finance_id → the expense of a taken back «done» is removed
Unspend = Callable[[str, str], Awaitable[None]]

jobs: Optional[Jobs] = None
unspend: Optional[Unspend] = None
tz: Optional[Zone] = None
spend: Optional[Spend] = None
meeting_moved: Optional[MeetingMoved] = None


def register(*, jobs_port: Jobs, spend_port: Spend, meeting_port: Optional[MeetingMoved] = None,
             tz_port: Optional[Zone] = None, unspend_port: Optional[Unspend] = None) -> None:
    global jobs, spend, meeting_moved, tz, unspend
    jobs, spend, meeting_moved, tz, unspend = jobs_port, spend_port, meeting_port, tz_port, unspend_port
