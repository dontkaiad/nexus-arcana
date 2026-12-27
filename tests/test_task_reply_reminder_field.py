"""Regression: reply "напоминание завтра в 11" on a task confirmation message
routed the date into deadline instead of reminder, because the task reply-update
schema (core/reply_update.py) only ever had a deadline field — no reminder field
existed at all, so Haiku had nowhere else to put a reminder date.

Repro (user report): task created with deadline only (no "напомни" in the
original text). Reply "напоминание завтра в 11" → bot answered
"Дополнено: • Дедлайн: <same date>" instead of setting Напоминание.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from deeds_stub import reply_to_task

import core.reply_update as ru
from deeds_stub import actions_over_bot_repo  # noqa: F401

pytestmark = pytest.mark.usefixtures("actions_over_bot_repo")


def test_task_reply_system_has_reminder_field_and_word_rule():
    system = ru._task_reply_system(3)
    assert '"reminder"' in system
    assert "напомин" in system.lower()


@pytest.mark.asyncio
async def test_a_reminder_said_in_a_reply_is_written_with_the_users_zone_and_scheduled():
    """A wall time with no offset would be read as UTC and shown shifted by the zone."""
    for tz, zone in ((3, "+03:00"), (5, "+05:00")):
        written, said, jobs = await reply_to_task({"reminder": "2030-08-19 11:00"}, tz=tz)
        assert written == {"Напоминание": {"date": {"start": f"2030-08-19T11:00{zone}"}}}
        jobs.reminder.assert_awaited_once_with(111, "позвонить нотариусу", "2030-08-19T11:00", "42", tz)
        jobs.deadline.assert_not_awaited()
        assert "Дедлайн" not in said


@pytest.mark.asyncio
async def test_a_reminder_in_the_past_is_refused():
    written, said, jobs = await reply_to_task({"reminder": "2020-08-19 11:00"})
    assert written == {} and "уже прошло" in said
    jobs.reminder.assert_not_awaited()
