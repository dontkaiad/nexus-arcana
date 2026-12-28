"""The terms `parse_when` did not read: «до пятницы», «к пятнице», «через полчаса», «на выходных», «20.11»."""
from datetime import datetime, timedelta, timezone

import pytest

from core.date_extract import parse_when, strip_when_text

TZ = 3


def at(*parts) -> datetime:
    return datetime(*parts, tzinfo=timezone(timedelta(hours=TZ)))


TUESDAY = at(2026, 11, 10, 12, 30)


@pytest.mark.parametrize("phrase, date, time", [
    ("до пятницы", "2026-11-13", None),
    ("до понедельника", "2026-11-16", None),
    ("к пятнице", "2026-11-13", None),
    ("ко вторнику", "2026-11-17", None),            # said on a Tuesday: the next one
    ("до среды в 18:00", "2026-11-11", "18:00"),
    ("через полчаса", "2026-11-10", "13:00"),
    ("на выходных", "2026-11-14", None),
    ("на эти выходные", "2026-11-14", None),
    ("20.11", "2026-11-20", None),
    ("20.11 в 15:00", "2026-11-20", "15:00"),
    ("сдать до 20.11.", "2026-11-20", None),
    ("01.12.2027", "2027-12-01", None),
    ("01.12.27", "2027-12-01", None),
    ("09.11", "2027-11-09", None),                   # already past: the next year
    ("10.11", "2026-11-10", None),
])
def test_the_new_phrases(phrase, date, time):
    assert parse_when(phrase, TZ, TUESDAY) == {"date": date, "time": time}


@pytest.mark.parametrize("now, phrase, date", [
    (at(2026, 11, 13, 9, 0), "до пятницы", "2026-11-20"),         # said on a Friday: as «в пятницу», a week on
    (at(2026, 11, 13, 9, 0), "в пятницу", "2026-11-20"),
    (at(2026, 11, 14, 9, 0), "на выходных", "2026-11-14"),        # said on the weekend: today
    (at(2026, 11, 15, 9, 0), "на выходных", "2026-11-15"),
    (at(2026, 12, 30, 12, 0), "до пятницы", "2027-01-01"),
    (at(2026, 12, 30, 12, 0), "на выходных", "2027-01-02"),
    (at(2026, 12, 30, 12, 0), "05.01", "2027-01-05"),
    (at(2026, 12, 31, 23, 50), "через полчаса", "2027-01-01"),
])
def test_the_day_of_saying_and_the_end_of_the_year(now, phrase, date):
    assert parse_when(phrase, TZ, now)["date"] == date


@pytest.mark.parametrize("phrase", [
    "версия 3.11", "молоко 1.5 литра", "взять 12.10 кг", "потратить 12.10 руб", "в 10.10", "пункт 2.10.3",
    "31.02", "отчёт пятницы", "после пятницы", "по выходным", "на следующих выходных", "полчаса зарядки",
])
def test_what_is_still_not_a_term(phrase):
    assert parse_when(phrase, TZ, TUESDAY) == {"date": None, "time": None}


@pytest.mark.parametrize("phrase, title", [
    ("сдать отчёт до пятницы", "сдать отчёт"),
    ("позвонить в банк через полчаса", "позвонить в банк"),
    ("разобрать шкаф на выходных", "разобрать шкаф"),
    ("забрать посылку 20.11", "забрать посылку"),
])
def test_the_term_leaves_the_title(phrase, title):
    assert strip_when_text(phrase) == title
