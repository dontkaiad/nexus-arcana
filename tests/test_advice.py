"""The advice of the bots (core/advice): it answers how the day stands, and a fact gets one only when it is about that."""
from __future__ import annotations

import pytest

from core import advice


def _of(kind, first=""):
    return {x.replace("{first}", first) for x in advice._DAY[kind]}


@pytest.mark.parametrize("day, kind", [
    (dict(hour=23, count=9, overdue=5), "late"), (dict(hour=3), "late"),
    (dict(hour=12, count=9, overdue=2), "overdue"), (dict(hour=12, count=6), "many"),
])
def test_it_goes_by_the_day(day, kind):
    assert all(advice.for_day(**day, first="Полить фикус") in _of(kind) for _ in range(20))


def test_the_first_thing_is_named_safely_or_not_at_all():
    seen = {advice.for_day(hour=12, count=1, first="Полить <фикус>") for _ in range(60)}
    assert seen == _of("one", "Полить &lt;фикус&gt;")
    for title in ("", "очень длинное дело " * 5):
        assert all("{" not in (x := advice.for_day(hour=12, count=3, first=title)) and "«»" not in x for _ in range(40))


@pytest.mark.parametrize("fact, said", [("Вечно опаздываю", True), ("Не могу начать большое", True), ("Быстро устаю от людей", False),
                                        ("Люблю синий цвет", False), ("", False)])
def test_a_fact_gets_advice_only_about_itself(fact, said):
    assert bool(advice.for_fact(fact)) is said
