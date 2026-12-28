"""Money of the practice and work for a client are told by code (#377): no model, nothing written or kept. Invented
names and sums."""
from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from nexus import practice
from nexus.handlers import practice as door


@pytest.mark.parametrize("words", [
    "заработала на раскладе 3к", "клиент оплатил сеанс 2000", "получила за ритуал 1500", "провела расклад за деньги",
    "клиентка перевела 2500", "расклад 3000", "доход с гадания 900", "получила 3000 за сеанс", "заплатили за расклад 1200",
])
def test_money_of_the_practice(words):
    assert practice.verdict(words) == practice.MONEY


@pytest.mark.parametrize("words", [
    "расклад у мастера 2к", "курс таро 8к", "отдала за расклад 2000", "расход свечи для ритуала 300", "колода таро 2500",
    "купить амулет за 500", "сессия с психологом 3000", "сеанс массажа 2500", "такси 450", "сделать расклад на 10 карт",
    "идея: расклад за 3000", "свечи 300", "масло 200р", "созвон с клиентом в 15:00", "хочу попробовать масло для ритуалов",
])
def test_her_own_stays(words):
    assert practice.verdict(words) != practice.MONEY


@pytest.mark.parametrize("words", ["сделать расклад клиенту в пятницу", "напомни про сеанс с клиенткой"])
def test_work_for_a_client(words):
    assert practice.verdict(words) == practice.WORK


def test_a_client_is_known_by_name():
    assert practice.verdict("Тучка оплатила расклад 3000", ["Тучка"]) == practice.MONEY
    assert practice.verdict("расклад для Тучки", ["Тучка"]) == practice.WORK
    assert practice.verdict("купить корм для Тучки", ["Тучка"]) == ""


def _msg():
    msg = MagicMock()
    msg.from_user.id = 990_001
    msg.answer = AsyncMock()
    return msg


async def test_the_door_answers_and_logs_none_of_the_words(monkeypatch, caplog):
    monkeypatch.setattr(door, "client_names", AsyncMock(return_value=["Тучка"]))
    msg = _msg()
    with caplog.at_level(logging.DEBUG):
        assert await door.sent_to_arcana(msg, "Тучка оплатила расклад 3000", "u")
    assert msg.answer.await_args.args[0] == practice.MONEY and "Тучк" not in caplog.text
    assert await door.sent_to_arcana(_msg(), "такси 450", "u") is False


@pytest.mark.parametrize("entry", ["text", "caption"])
async def test_no_model_and_no_inbox_get_the_words(monkeypatch, entry):
    from nexus import nexus_bot
    from nexus.handlers import inbox
    seen = []
    monkeypatch.setattr(inbox, "take", lambda *a, **k: seen.append("inbox"))
    monkeypatch.setattr(nexus_bot, "classify", AsyncMock(side_effect=AssertionError("a model was asked")))
    monkeypatch.setattr(door, "client_names", AsyncMock(return_value=[]))
    msg = _msg()
    msg.text = msg.caption = "клиент оплатил сеанс 2000"
    msg.reply_to_message = None
    await (nexus_bot.handle_text if entry == "text" else nexus_bot.handle_photo)(msg, user_id="u")
    assert seen == [] and msg.answer.await_args.args[0] == practice.MONEY
