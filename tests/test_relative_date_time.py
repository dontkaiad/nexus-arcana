"""#671: «через N дней/неделю в HH:MM» keeps the time; phrases that already worked stay as they were."""
from datetime import datetime, timedelta, timezone

import pytest
from freezegun import freeze_time

from core.date_extract import (apply_daypart, extract_wall_datetime, parse_relative_time,
                               parse_when, strip_when_text)

TZ = 3
NOW = datetime(2026, 11, 10, 12, 30, tzinfo=timezone(timedelta(hours=TZ)))  # a Tuesday
NOW_UTC = "2026-11-10 09:30:00"


@pytest.mark.parametrize("phrase, date, time", [
    ("через 3 дня в 15:00", "2026-11-13", "15:00"),
    ("через 2 дня в 9", "2026-11-12", "09:00"),
    ("через 5 дней на 15 часов", "2026-11-15", "15:00"),
    ("через неделю в 9", "2026-11-17", "09:00"),
    ("через 2 недели", "2026-11-24", None),
    ("через неделю", "2026-11-17", None),
    ("через 2 дня утром", "2026-11-12", None),  # like «завтра утром»: a part of the day is not an hour
    ("через час", "2026-11-10", "13:30"),
])
def test_relative_phrases(phrase, date, time):
    assert parse_when(phrase, TZ, NOW) == {"date": date, "time": time}


@pytest.mark.parametrize("phrase, date, time", [
    ("через 3 дня", "2026-11-13", None),
    ("через 30 минут", "2026-11-10", "13:00"),
    ("через 2 часа", "2026-11-10", "14:30"),
    ("послезавтра в 15:00", "2026-11-12", "15:00"),
    ("завтра утром", "2026-11-11", None),
    ("21 ноября в 15:00", "2026-11-21", "15:00"),
    ("в субботу в 15:00", "2026-11-14", "15:00"),
])
def test_phrases_that_worked_before(phrase, date, time):
    assert parse_when(phrase, TZ, NOW) == {"date": date, "time": time}


@freeze_time(NOW_UTC)
@pytest.mark.parametrize("phrase, wall", [
    ("через 3 дня в 15:00", "2026-11-13T15:00"),
    ("через неделю в 9", "2026-11-17T09:00"),
    ("через 3 дня", "2026-11-13T12:30"),  # no time named: the current one, as before
    ("через час", "2026-11-10T13:30"),
    ("через 2 часа", "2026-11-10T14:30"),
])
def test_wall_string(phrase, wall):
    assert parse_relative_time(phrase, TZ) == wall
    assert extract_wall_datetime(phrase, TZ) == wall


def test_day_part_is_not_read_from_the_offset_itself():
    """«3 дня» is a distance, not «3 o'clock in the afternoon»."""
    assert apply_daypart("через 3 дня в 5:00", "05:00") == "05:00"
    assert apply_daypart("через 3 дня в 9 вечера", "09:00") == "21:00"
    assert apply_daypart("в 3 дня", "03:00") == "15:00"


@pytest.mark.parametrize("phrase, title", [
    ("полить цветы через неделю в 9", "полить цветы"),
    ("позвонить через час", "позвонить"),
    ("полить цветы через 3 дня в 15:00", "полить цветы"),
])
def test_offset_leaves_the_title(phrase, title):
    assert strip_when_text(phrase) == title


@freeze_time(NOW_UTC)
@pytest.mark.asyncio
async def test_reply_to_deadline_keeps_the_time(monkeypatch):
    """The edit path has its own reader of «через N дней»."""
    from nexus.handlers import tasks as T
    from nexus.handlers.tasks_reminders import _human_date_to_iso

    async def tz(_uid):
        return TZ

    monkeypatch.setattr(T, "_get_user_tz", tz)
    assert await _human_date_to_iso("через 3 дня в 15:00", 1) == "2026-11-13T15:00"
    assert await _human_date_to_iso("через неделю", 1) == "2026-11-17"
