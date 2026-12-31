"""A new like against what she does not eat (core/memory_clash.py). The database, the shelves and the buttons are real, the answer
of the model is given. Every word is invented."""
from __future__ import annotations

import json

import pytest
from aiogram.methods import EditMessageText
from aiogram.types import CallbackQuery, User

from core import memory_clash, memory_rag, memory_repeats, memory_shelf
from tests._people_helpers import insert_person
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import TG, U, _message, _sql, world  # noqa: F401 — the fixture

BAN, NEW = "не ем молоко", "обожаю сырники"


def _live():
    return {r.fact_text for r in _sql("SELECT fact_text FROM memories WHERE user_id = :u AND is_current AND NOT is_archived", u=U)}


def _id(fact):
    return _sql("SELECT id FROM memories WHERE user_id = :u AND fact_text = :f", u=U, f=fact)[0].id


async def _press(world, monkeypatch, name):  # noqa: F811
    """The button through the real handler. → the message as it was rewritten."""
    async def owner(_tg_id):
        return U

    monkeypatch.setattr("core.user_manager.get_user_id", owner)
    call = CallbackQuery(id="1", from_user=User(id=TG, is_bot=False, first_name="x"), chat_instance="c",
                         message=_message(world.bot, "вопрос"), data=world.buttons()[name]).as_(world.bot)
    await memory_clash.on_callback(call)
    return next(m for m in reversed(world.bot.sent) if isinstance(m, EditMessageText))


@pytest.fixture
def memory(world, monkeypatch):  # noqa: F811
    def clean():
        for table in ("memory_proposals", "memories", "people"):
            _sql(f"DELETE FROM {table} WHERE user_id = :u", u=U)

    clean()
    insert_person(U, "Кай", is_self=True, status="confirmed")
    monkeypatch.setattr(memory_repeats, "_embed", lambda *a, **k: [])
    monkeypatch.setattr(memory_rag, "_embed", lambda *a, **k: [])
    asked = []

    async def say(fact, against=(), why="в сырниках творог", raw=None):
        async def model(system, user):
            asked.append(user)
            return raw if raw is not None else json.dumps([{"id": _id(b), "why": why} for b in against])

        monkeypatch.setattr(memory_clash, "ask_model", model)
        Model(monkeypatch, [use("remember", about="я", fact=fact)])
        before = len(world.texts())
        await world.say(fact)
        return world.texts()[before:]

    say.asked = asked
    yield say
    clean()


async def test_a_like_meets_a_ban_of_another_section_and_nothing_changes_by_itself(world, memory):  # noqa: F811
    await memory(BAN)
    said = await memory(NEW, [BAN])
    assert len(said) == 2 and all(w in said[1] for w in (BAN, NEW, "В сырниках творог", "Как правильно?"))
    assert BAN in memory.asked[-1] and _live() == {BAN, NEW}
    assert set(world.buttons()) == {"Это исключение", "Это уже ем", "Оставить как есть"}


async def test_an_exception_goes_into_the_ban_that_every_answer_sees_and_goes_back(world, memory, monkeypatch):  # noqa: F811
    await memory(BAN)
    await memory(NEW, [BAN])
    noted = f"{BAN} (исключение: {NEW})"
    assert noted in (await _press(world, monkeypatch, "Это исключение")).text
    assert _live() == {noted, NEW}
    from core.memory_map import _limits
    assert any(noted in line for line in await _limits(U, "", "", ""))
    words, _ = await memory_clash._decide(U, "x", _id(noted), _id(NEW))                 # a second press
    assert words == "Уже записано" and _live() == {noted, NEW}
    proposal = _sql("SELECT id FROM memory_proposals WHERE user_id = :u ORDER BY id DESC LIMIT 1", u=U)[0].id
    from core import memory_write
    assert await memory_write.answer(U, proposal, "undo") == "done" and _live() == {BAN, NEW}


async def test_eats_it_now_retires_the_ban_and_goes_back(world, memory, monkeypatch):  # noqa: F811
    await memory(BAN)
    await memory(NEW, [BAN])
    assert BAN in (await _press(world, monkeypatch, "Это уже ем")).text
    assert _live() == {NEW}
    await _press(world, monkeypatch, "↩️ Отменить")
    assert _live() == {BAN, NEW}


async def test_a_record_with_several_bans_is_never_retired_for_one(world, memory):  # noqa: F811
    many = "не ем молоко, редис и изюм"
    await memory(many)
    await memory(NEW, [many])
    assert set(world.buttons()) == {"Это исключение", "Оставить как есть"}
    await memory_clash._decide(U, "e", _id(many), _id(NEW))
    assert _live() == {many, NEW}


async def test_an_allergy_comes_first_and_has_no_button(world, memory):  # noqa: F811
    allergy = "аллергия на молоко"
    await memory(BAN)
    await memory(allergy)
    said = await memory(NEW, [BAN, allergy])
    assert "про аллергию" in said[1] and allergy in said[1]
    got = await memory_clash.find(U, _id(NEW))
    assert got.allergy and memory_clash.buttons(got) is None
    for letter in "xe":                                                               # an old button changes nothing either
        await memory_clash._decide(U, letter, _id(allergy), _id(NEW))
    assert _live() == {BAN, allergy, NEW}


async def test_silence_when_nothing_clashes_and_when_the_model_talks_nonsense(world, memory):  # noqa: F811
    await memory(BAN)
    assert len(await memory("обожаю плавать")) == 1
    assert len(await memory("обожаю кефир", raw="не знаю")) == 1
    assert len(await memory("обожаю ряженку", raw='[{"id": 1, "why": "x"}, 7]')) == 1       # an id that was not shown


async def test_the_model_is_not_asked_without_bans_or_about_a_ban(world, memory):  # noqa: F811
    await memory(NEW)
    await memory(BAN)
    assert memory.asked == []


async def test_a_failure_loses_nothing(world, memory, monkeypatch):  # noqa: F811
    await memory(BAN)
    monkeypatch.setattr(memory_shelf, "fetch", lambda *a, **k: 1 / 0)
    assert len(await memory(NEW)) == 1 and _live() == {BAN, NEW}


async def test_a_fact_taken_back_meanwhile_is_not_written_into_the_ban(world, memory):  # noqa: F811
    await memory(BAN)
    await memory(NEW, [BAN])
    _sql("UPDATE memories SET is_archived = true WHERE id = :i", i=_id(NEW))
    words, _ = await memory_clash._decide(U, "x", _id(BAN), _id(NEW))
    assert "уже менялись" in words and _live() == {BAN}


async def test_the_old_way_of_the_bot_asks_too(world, memory, monkeypatch):  # noqa: F811
    from core import memory as old_way
    await memory(BAN)
    written = _sql("SELECT id FROM memories WHERE user_id = :u", u=U)[0].id
    asked = []

    async def under(message, user_id, memory_id):
        asked.append((user_id, int(memory_id)))

    async def stored(*args, **kwargs):
        return {"kind": "memory", "fact": BAN, "category": "", "key": "", "link": "", "memory_id": str(written),
                "was_updated": False, "outcome": "new", "debt_name": ""}

    monkeypatch.setattr(memory_clash, "ask_under", under)
    monkeypatch.setattr(old_way, "parse_and_store", stored)
    await old_way.save_memory(_message(world.bot, BAN, from_bot=False), BAN, U, "☀️ Nexus")
    assert asked == [(U, written)]


async def test_tastes_are_opened_without_the_bans(world, memory):  # noqa: F811
    from core.memory_map import _tastes
    await memory(BAN)
    await memory("любит еду поострее")
    lines = _tastes(U).lines
    assert "любит еду поострее" in lines and BAN not in lines
