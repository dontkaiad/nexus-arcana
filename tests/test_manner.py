"""How the two bots talk (#658): the lines are chosen by code, the facts of a record are not touched."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from core import manner
from test_arcana_ritual_place_routing import _msg, common_patches  # noqa: F401 — the fixture


@pytest.mark.parametrize("said, kind", [("привет", "hello"), ("Доброе утро!", "hello"), ("спасибо, ты молодец", "thanks"), ("ты молодец", "praise"),
                                        ("ахахах", "laugh"), ("спокойной ночи", "night"), ("ок", "nod"), ("ну пока", "bye"),
                                        ("привет, купи корм", ""), ("день", ""), ("", ""), ("пока Тучка спит, помыть миску", "")])
def test_what_kind_of_small_talk_it_is(said, kind):
    assert manner.small_talk(said) == kind


def test_no_line_twice_in_a_row_and_every_kind_has_its_own():
    for who in ("nexus", "arcana"):
        for kind in ("hello", "night", "bye", "thanks", "praise", "laugh"):
            said = [manner.line(who, kind) for _ in range(12)]
            assert all(said) and all(a != b for a, b in zip(said, said[1:]))
        assert manner.line(who, "nod") == ""


def test_a_remark_comes_under_every_third_record(monkeypatch):
    monkeypatch.setitem(manner._records, "nexus", 0)
    assert [bool(manner.remark("nexus", "task")) for _ in range(6)] == [False, False, True, False, False, True]


def test_the_prompt_says_what_the_manner_may_not_touch():
    for who, gender in (("nexus", "мужском"), ("arcana", "женском")):
        assert gender in manner.PROMPT[who] and "суммы" in manner.PROMPT[who] and "здоровье" in manner.PROMPT[who]


async def test_arcana_answers_a_greeting_without_a_model(common_patches):  # noqa: F811
    from arcana.handlers import base
    message, ask = _msg("привет"), AsyncMock(return_value="unknown")
    with patch("arcana.handlers.base.ask_claude", ask), patch("core.location.get_user_tz", AsyncMock(return_value=3)):
        await base.route_message(message, user_id="u")
    ask.assert_not_awaited()
    assert message.answer.await_args.args[0] in manner.LINES["arcana"]["hello"]
