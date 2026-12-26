"""The actions of core/deeds over tasks kept in memory, for tests of a single channel: no database, no finance."""
from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import nexus.handlers.tasks as tm  # first: it registers the ports
from core import deeds
from core.deeds import expenses, ports


@contextmanager
def stubbed(*tasks, user: str = "u-stub"):
    by_id = {t.id: t for t in tasks}
    for t in tasks:
        t.user_id = t.user_id or user
    owner = tasks[0].user_id if tasks else user
    stub = SimpleNamespace(
        claim_done=AsyncMock(return_value=True), claim_cycle=AsyncMock(return_value=True),
        daily=AsyncMock(return_value=None), clear=AsyncMock(return_value=False), spend=AsyncMock(return_value=None))
    ledger = os.path.join(tempfile.mkdtemp(), "expenses.db")
    patches = [
        patch.object(deeds._repo, "retrieve_page", AsyncMock(side_effect=by_id.get)),
        patch.object(deeds._repo, "claim_done", stub.claim_done),
        patch.object(deeds._repo, "claim_cycle", stub.claim_cycle),
        patch.object(deeds._repo, "set_props", AsyncMock()),
        patch.object(deeds._repo, "record_completion", AsyncMock()),
        patch.object(expenses, "_db_path", MagicMock(return_value=ledger)),
        patch.object(ports, "spend", stub.spend),
        patch.object(tm, "get_user_id", AsyncMock(return_value=owner)),
        patch.object(tm, "_get_user_tz", AsyncMock(return_value=3)),
        patch("core.day_streak.update_streak", stub.daily),
        patch("core.task_streaks.update_task_streak"),
        patch("core.bot_notify.clear_task_reminder", stub.clear),
        patch("core.booking.linkage.complete_linked_booking", AsyncMock()),
    ]
    for p in patches:
        p.start()
    try:
        yield stub
    finally:
        for p in reversed(patches):
            p.stop()
