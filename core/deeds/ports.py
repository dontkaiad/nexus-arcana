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


# (note, user_id, tg_id) → (description, amount, category, finance_id) or None when the note has no money
Spend = Callable[[str, str, int], Awaitable[Optional[Tuple[str, float, str, Any]]]]

jobs: Optional[Jobs] = None
spend: Optional[Spend] = None


def register(*, jobs_port: Jobs, spend_port: Spend) -> None:
    global jobs, spend
    jobs, spend = jobs_port, spend_port
