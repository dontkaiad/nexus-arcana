"""Words that could not be sorted stay in «Не разобрано» with four places under them; a press writes once (#377)."""
from __future__ import annotations

import pytest

from core import llm_budget
from nexus.agent import act, live
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _message, _sql, world  # noqa: F401 — the fixture
from nexus.handlers import inbox

FOUR = ["🛒 В покупки", "📋 Задача", "📝 Заметка", "🧠 Запомнить"]
COUNT = {"🛒 В покупки": "nexus_lists", "📋 Задача": "tasks", "📝 Заметка": "notes"}


def _state():
    return _sql("SELECT s.code FROM inbox_thoughts t JOIN inbox_thought_states s ON s.id = t.state_id WHERE t.user_id = :u", u=U)[0][0]


def _rows(table):
    return _sql(f"SELECT count(*) FROM {table} WHERE user_id = :u", u=U)[0][0]


async def _keep(world, words, said="Лежит:"):
    msg = _message(world.bot, words, from_bot=False)
    inbox.take(msg, U, "text", words)
    return await live.keep_words(msg, U, said)


@pytest.mark.parametrize("label", list(COUNT))
async def test_a_press_writes_by_code_once(world, monkeypatch, label):
    monkeypatch.setattr(act, "parse_buy_text", world.categories, raising=False)
    assert await _keep(world, "ночник для полки")
    assert list(world.buttons()) == FOUR and _state() == "unsorted"
    data = world.buttons()[label]
    await world.press(data)
    await world.press(data)
    assert _rows(COUNT[label]) == 1 and _state() == "placed" and "↩️ Вернуть" in world.buttons()
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _state() == "undone"


async def test_a_write_that_fails_leaves_the_words_and_the_buttons(world, monkeypatch):
    from nexus.repos.pg_notes_repo import PgNotesRepo

    async def boom(*_a, **_k):
        raise RuntimeError("no")

    monkeypatch.setattr(PgNotesRepo, "add", boom)
    await _keep(world, "ночник для полки")
    await world.press(world.buttons()["📝 Заметка"])
    assert _state() == "unsorted" and list(world.buttons()) == FOUR


async def test_without_the_model_the_buttons_are_under_the_words(world, monkeypatch):
    async def silent(*_a, **_k):
        return {"status": "unavailable:connection", "actions": []}

    monkeypatch.setattr(live.brain, "plan", silent)
    await world.say("ночник для полки")
    assert world.texts() == ["Модель недоступна, сохранил в «Не разобрано»."]
    assert list(world.buttons()) == FOUR and world.old == []
    await world.press(world.buttons()["📝 Заметка"])
    assert _rows("notes") == 1


async def test_a_message_the_inbox_does_not_have_is_answered_as_before(world, monkeypatch):
    msg = _message(world.bot, "ночник", from_bot=False)
    assert await live.keep_words(msg, U, "Лежит:") is False and not world.bot.sent


@pytest.mark.parametrize("why", ["agent off", "ceiling"])
async def test_the_old_way_that_fails_keeps_the_words(world, monkeypatch, why):
    """Agent off or at its ceiling: the old way takes the message; when its model fails the words are not lost."""
    from nexus import nexus_bot
    if why == "agent off":
        monkeypatch.setenv("AGENT_KINDS", "")
    else:
        monkeypatch.setattr(llm_budget, "agent_may_run", lambda: False)

    async def down(*_a, **_k):
        raise RuntimeError("529 overloaded")

    monkeypatch.setattr(nexus_bot, "classify", down)
    monkeypatch.setattr(nexus_bot, "log_error", _quiet)
    monkeypatch.setattr("core.preprocess.normalize_text", _same)
    world.bot.send_chat_action = _quiet
    msg = _message(world.bot, "ночник для полки", from_bot=False)
    inbox.take(msg, U, "text", msg.text)
    await nexus_bot.process_text(msg, msg.text, U)
    assert list(world.buttons()) == FOUR and world.texts()[-1].endswith("ночник для полки")


async def _quiet(*_a, **_k):
    return None


async def _same(text, **_k):
    return text
