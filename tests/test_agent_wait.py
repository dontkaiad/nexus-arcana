"""How long the agent waits for the rest of a thought, and that a restart cannot forget a message it took."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa

from core.db import get_engine
from nexus.agent import live
from nexus.handlers import inbox
from nexus.repos import agent_repo
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — the fixture


@pytest.mark.parametrize("words", ["что купить для сада?", "где лежит зонт", "а полив в пятницу?"])
def test_a_finished_question(words):
    assert live.finished_question(words)


@pytest.mark.parametrize("words", ["полить фикус", "когда приду, надо полить все цветы на окне и на балконе тоже",
                                   "что купить для сада:", "идея: полка для кота"])
def test_a_thought_that_may_go_on(words):
    assert not live.finished_question(words)


@pytest.fixture
def waits(monkeypatch):
    seen = []

    async def later(chat, wait):
        seen.append(wait)

    monkeypatch.setattr(live, "_later", later)
    monkeypatch.setattr(live, "WAIT", 7.0)
    monkeypatch.setattr(live, "ASKED_WAIT", 2.0)
    live._waiting.clear()
    yield seen
    live._waiting.clear()
    live._timers.clear()


@pytest.mark.parametrize("sent, expected", [
    (["где лежит зонт?"], [2.0]),
    (["полить фикус"], [7.0]),
    (["полить фикус", "а когда?"], [7.0, 7.0]),               # the question closes a longer thought
    (["где лежит зонт?", "и плащ"], [2.0, 7.0])])             # a second message in time: waited for again, whole
async def test_the_wait(world, waits, sent, expected):  # noqa: F811
    from tests.test_agent_hands import _message
    for n, words in enumerate(sent):
        assert await live.take(_message(world.bot, words, message_id=900 + n), words, U)
        await asyncio.sleep(0.05)
    assert waits == expected


async def test_a_message_is_marked_while_a_page_of_another_one_still_loads(world, monkeypatch, waits):
    """29 December 2026: the mark stood after a wait for everything in flight, and a hang there left the message forgotten."""
    from tests.test_agent_hands import _message
    stuck = asyncio.get_running_loop().create_task(asyncio.sleep(60))
    monkeypatch.setattr(inbox, "_tasks", {stuck})
    msg = _message(world.bot, "полить фикус", message_id=950)
    inbox.take(msg, U, "text", "полить фикус")
    assert await live.take(msg, "полить фикус", U)
    await asyncio.wait_for(inbox.settled(live._holding), 2)
    got = _sql("SELECT result->>'status' FROM inbox_thoughts WHERE user_id = :u AND text = 'полить фикус'", u=U)
    stuck.cancel()
    assert [r[0] for r in got] == ["held"]


async def test_a_held_message_is_told_after_the_agent_is_switched_off(world, monkeypatch, waits):
    from tests.test_agent_hands import _message
    msg = _message(world.bot, "полить фикус", message_id=960)
    inbox.take(msg, U, "text", "полить фикус")
    assert await live.take(msg, "полить фикус", U)
    await inbox.settled(live._holding)
    monkeypatch.setenv("AGENT_KINDS", "")                      # the rollback, and a restart
    with get_engine().begin() as c:
        c.execute(sa.text("UPDATE inbox_thoughts SET last_part_at = :t WHERE user_id = :u"),
                  {"u": U, "t": datetime.now(timezone.utc) - timedelta(minutes=4)})      # the clock of the code, not of the base
    sender = AsyncMock()
    assert await live.sweep(sender) == 1 and await live.sweep(sender) == 0
    assert "полить фикус" in sender.send_message.call_args.args[1]


async def test_a_message_sent_while_the_first_is_being_taken_starts_its_own_thought(world, monkeypatch, waits):
    """The short wait is over before the window of the inbox: a late message must not join a thought already being answered."""
    from tests.test_agent_hands import TG, _message
    first, late = (_message(world.bot, w, message_id=i) for w, i in (("где зонт?", 970), ("и плащ", 971)))
    seen = []

    async def page_loads():                                    # the late message comes while the pages are waited for
        inbox.take(late, U, "text", "и плащ")
        await inbox.stored(TG, late.message_id)

    async def work(msg, user_id, thought, held):
        seen.append([p.text for p in thought.parts])

    inbox.take(first, U, "text", "где зонт?")
    assert await live.take(first, "где зонт?", U)
    monkeypatch.setattr(inbox, "drain", page_loads)
    monkeypatch.setattr(live, "work", work)
    await live.run(TG, live._waiting.pop(TG))
    rows = _sql("SELECT text FROM inbox_thoughts WHERE user_id = :u ORDER BY id", u=U)
    assert seen == [["где зонт?"]] and [r[0] for r in rows] == ["где зонт?", "и плащ"]
