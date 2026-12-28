"""Done or planned, told by the verb form (#541). Invented phrases, no model calls."""
from __future__ import annotations

import pytest

from core.verb_tense import DONE, PLANNED, tense_of

CASES = [
    # done
    ("сходила на перекрёсток с откупом", DONE),
    ("ходила на кладбище вечером", DONE),
    ("отнесла монеты на погост", DONE),
    ("провела чистку дома свечами", DONE),
    ("сожгла записку у воды", DONE),
    ("зажгла чёрную свечу на защиту", DONE),
    ("закопала банку в лесу", DONE),
    ("прочла заговор на убывающую луну", DONE),
    ("поставила защиту Тучке", DONE),
    ("вчера чистка дома свечами", DONE),
    ("ритуал на деньги проведён", DONE),
    ("пошла к озеру и оставила хлеб", DONE),
    ("провела ритуал, чтобы вернуть удачу", DONE),
    ("сходила отнести откуп", DONE),
    # planned
    ("сходить на кладбище вечером", PLANNED),
    ("отнести откуп на перекрёсток", PLANNED),
    ("схожу в лес за травами для ритуала", PLANNED),
    ("сделаю защиту в субботу", PLANNED),
    ("проведу чистку", PLANNED),
    ("надо поставить защиту", PLANNED),
    ("хотела сходить на погост", PLANNED),
    ("забыла сделать откуп", PLANNED),
    ("завтра ритуал на деньги", PLANNED),
    ("ритуал на защиту в пятницу", PLANNED),
    ("ритуал в 19:00 у воды", PLANNED),
    ("сжечь записку", PLANNED),
    ("занести на погост в субботу", PLANNED),
    # nothing to tell it by
    ("ритуал на защиту", None),
    ("чистка дома вечером", None),
    ("откуп на перекрёстке ночью", None),
    ("свечи и соль утром", None),
    ("не сделала откуп", None),
    ("ритуал чтобы вернуть удачу", None),
    ("защита от чужой силы", None),
    ("соли и масло для чистки", None),
    ("ритуал на открытие дорог через род", None),
    ("ритуал через род сегодня в 19:45 (день помина)", PLANNED),
]


@pytest.mark.parametrize("text,expected", CASES)
def test_tense_of(text, expected):
    assert tense_of(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("ритуал на удачу 3 марта", PLANNED), ("ритуал 21-го июня", PLANNED), ("ритуал на растущую луну", PLANNED),
    ("чистка на убывающей луне", PLANNED), ("ритуал в полнолуние", PLANNED), ("ритуал на новолуние", PLANNED),
    ("провела ритуал в полнолуние", DONE), ("сделала чистку 3 марта", DONE),
])
def test_a_month_day_or_a_moon_phase_is_a_plan_unless_the_verb_says_done(text, expected):
    assert tense_of(text) == expected
