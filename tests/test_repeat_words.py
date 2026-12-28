"""A repeat and «напомни за» read by code, one reading for the agent and for the old path."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from core.repeat_words import apply_to, first_run, read_before, read_repeat, strip, unsupported

NOW = datetime(2027, 3, 1, 12, 0)          # a Monday


@pytest.mark.parametrize("said, kind, day, repeat_time", [
    ("пить воду каждый день", "Ежедневно", None, None),
    ("погладить Тучку каждый день в 9", "Ежедневно", None, "09:00"),
    ("каждое утро пить воду", "Ежедневно", None, "09:00"),
    ("каждый вечер в 9 полить цветы", "Ежедневно", None, "21:00"),
    ("йога каждую пятницу в 18", "Еженедельно", "Пт", "18:00"),
    ("по понедельникам выносить мусор", "Еженедельно", "Пн", None),
    ("напоминай каждое воскресенье в 19", "Еженедельно", "Вс", "19:00"),
    ("раз в неделю разбирать почту", "Еженедельно", None, None),
    ("платить за интернет раз в месяц", "Ежемесячно", None, None),
    ("менять воду Пончику каждые два дня в 17", "Ежедневно", None, "17:00|every_2d"),
    ("раз в 3 дня чистить лоток", "Ежедневно", None, "09:00|every_3d"),
])
def test_a_repeat_is_read(said, kind, day, repeat_time):
    got = read_repeat(said)
    assert (got.kind, got.day_of_week, got.repeat_time) == (kind, day, repeat_time)


@pytest.mark.parametrize("said", ["купить ежедневник", "каждому по свече", "подарок на каждый день рождения", "по средствам",
                                  "напомни за хлебом сходить"])
def test_no_repeat_and_no_offset_where_none_is_said(said):
    assert not read_repeat(said) and not read_before(said) and not unsupported(said)


@pytest.mark.parametrize("said", ["по будням пить таблетки", "поздравить раз в год", "каждые две недели стричь когти",
                                  "по понедельникам и средам зарядка"])
def test_a_repeat_a_task_cannot_hold_is_told_apart(said):
    assert unsupported(said) and not read_repeat(said)


@pytest.mark.parametrize("said, before", [
    ("напомни за час", timedelta(hours=1)), ("напомни мне за 15 минут", timedelta(minutes=15)),
    ("за полчаса напомни", timedelta(minutes=30)), ("напомни за два дня", timedelta(days=2)),
])
def test_how_long_before(said, before):
    assert read_before(said) == before


def test_the_words_of_the_repeat_leave_the_title():
    assert strip("йога каждую пятницу") == "йога"
    assert strip("к врачу, напомни за час") == "к врачу"
    assert strip("Купить корм") == "Купить корм"


def test_the_first_run_of_a_series():
    assert first_run(read_repeat("каждый понедельник в 9"), None, NOW) == "2027-03-08T09:00"     # today's 9 has passed
    assert first_run(read_repeat("каждую пятницу в 18"), None, NOW) == "2027-03-05T18:00"
    assert first_run(read_repeat("каждый день"), None, NOW) == "2027-03-02T09:00"
    assert first_run(read_repeat("раз в месяц"), date(2027, 3, 20), NOW) == "2027-03-20T09:00"


def test_the_old_path_takes_both_from_the_words_and_not_from_the_model():
    task = {"repeat": "Нет", "deadline": "2027-03-02", "reminder": None}
    apply_to(task, "завтра в 14 к врачу, напомни за час", 3, NOW.astimezone())
    assert (task["deadline"], task["reminder"]) == ("2027-03-02T14:00", "2027-03-02T13:00")

    task = {"repeat": "Нет", "deadline": "2027-03-01", "reminder": None}
    apply_to(task, "йога каждую пятницу в 18", 3, NOW)
    assert (task["repeat"], task["day_of_week"], task["repeat_time"], task["deadline"], task["reminder"]) == \
        ("Еженедельно", "Пт", "18:00", None, "2027-03-05T18:00")


def test_a_clock_before_the_word_k_is_not_thousands():
    from core.lists_parser import extract_price_inline
    assert extract_price_inline("завтра в 14 к врачу") is None
    assert extract_price_inline("такси 14к") == 14000
