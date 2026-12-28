"""The daily streak: a missed day ends it on the screen too, and two accounts of one owner have one streak."""
from __future__ import annotations

import sqlite3
from datetime import datetime as real_datetime

import pytest

from core import day_streak, task_streaks

HOME, WORK, STRANGER = 9_001, 9_002, 9_003


@pytest.fixture
def clock(tmp_path, monkeypatch):
    path = str(tmp_path / "streaks.db")
    for module in (day_streak, task_streaks):
        monkeypatch.setattr(module, "_DB_PATH", path)
        module._init_db()
    owner = lambda i: (HOME, WORK) if i in (HOME, WORK) else (i,)  # noqa: E731
    monkeypatch.setattr(day_streak, "accounts_of", owner)
    monkeypatch.setattr(task_streaks, "accounts_of", owner)

    class Clock:
        path = str(tmp_path / "streaks.db")
        day = 1

        def __call__(self, day):
            self.day = day
            return f"2026-12-{day:02d}"

    now = Clock()

    class Frozen(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime(2026, 12, now.day, 12, tzinfo=tz)

    monkeypatch.setattr(day_streak, "datetime", Frozen)
    return now


async def _done(clock, *days_and_accounts):
    for day, account in days_and_accounts:
        clock(day)
        await day_streak.update_streak(account, 3, source="test", task_id=f"t{day}")


async def test_a_missed_day_makes_it_zero_and_keeps_the_best(clock):
    await _done(clock, (1, HOME), (2, HOME), (3, HOME))

    assert day_streak.get_streak(HOME, clock(4))["streak"] == 3      # today is not over yet
    late = day_streak.get_streak(HOME, clock(5))
    assert (late["streak"], late["best"]) == (0, 3)

    assert (await day_streak.update_streak(HOME, 3))["streak"] == 1


async def test_a_rest_day_keeps_it(clock):
    await _done(clock, (1, HOME), (2, HOME))
    clock(3)
    await day_streak.request_rest_day(HOME, 3)

    assert day_streak.get_streak(HOME, clock(4))["streak"] == 2
    assert (await day_streak.update_streak(WORK, 3))["streak"] == 3
    assert day_streak.is_rest_day_available(WORK) is False


async def test_two_accounts_of_the_owner_have_one_streak(clock):
    await _done(clock, (1, HOME), (2, WORK), (3, HOME))

    for account in (HOME, WORK):
        assert day_streak.get_streak(account, clock(3))["streak"] == 3
    assert day_streak.get_streak(STRANGER, clock(3))["streak"] == 0


async def test_days_split_between_accounts_before_are_counted_again(clock):
    with sqlite3.connect(clock.path) as con:      # as it was kept until now: each account broke the streak of the other
        for day, account in ((1, HOME), (2, WORK), (3, HOME), (4, WORK)):
            con.execute("INSERT INTO streak_calls (user_id, source, ts) VALUES (?, 'test', ?)", (account, f"2026-12-{day:02d}T12:00:00+03:00"))
        for day, account in ((3, HOME), (4, WORK)):
            con.execute("INSERT INTO streaks (user_id, current_streak, best_streak, last_activity_date) VALUES (?, 1, 1, ?)", (account, f"2026-12-{day:02d}"))

    assert day_streak.get_streak(HOME, clock(5))["streak"] == 4
    assert (await day_streak.update_streak(HOME, 3))["streak"] == 5


async def test_a_day_taken_back_does_not_count(clock):
    await _done(clock, (1, HOME), (2, WORK))
    clock(3)
    before = day_streak.snapshot_streak(HOME)
    await day_streak.update_streak(HOME, 3, task_id="t3")
    day_streak.restore_streak(HOME, before, "t3")

    clock(4)
    assert (await day_streak.update_streak(HOME, 3, task_id="t4"))["streak"] == 1


def test_a_repeating_task_goes_on_from_the_other_account(clock):
    task_streaks.update_task_streak(HOME, "7", "Поменять воду", "Ежедневно", "2026-12-01")
    task_streaks.update_task_streak(WORK, "7", "Поменять воду", "Ежедневно", "2026-12-02")

    assert [(x["title"], x["current"]) for x in task_streaks.get_user_task_streaks(HOME)] == [("Поменять воду", 2)]
