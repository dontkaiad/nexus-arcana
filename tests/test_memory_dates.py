"""The date a fact is about: written in its text, else the date of the source message; never the date it was stored (#424)."""
from datetime import date

import pytest

from core.memory_dates import text_date


@pytest.mark.parametrize("value,day", [
    ("Декабрь 2026: вес колеблется", date(2026, 12, 1)),
    ("01.10.2026 Марк пригласил Нику в Казань", date(2026, 10, 1)),
    ("1.2.26 — переехала", date(2026, 2, 1)),
    ("2025-11-03 встреча", date(2025, 11, 3)),
    ("Ника тревожится (на дек 2025)", date(2025, 12, 1)),
    ("в январе 2026 уехала", date(2026, 1, 1)),
    ("родилась в марте 1990", None),
    ("31.02.2026 ошибка", None),
    ("без даты", None),
])
def test_the_date_written_in_the_text(value, day):
    assert text_date(value, today=date(2026, 12, 21)) == day


def test_the_first_date_of_the_text_wins():
    assert text_date("01.03.2026 написала, а 05.04.2026 ответил", today=date(2026, 12, 21)) == date(2026, 3, 1)
