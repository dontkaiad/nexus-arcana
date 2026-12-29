"""A finished task that has not left its set yet must not hang the loop: on 29 December 2026 the bot span at full CPU and
answered nobody. A spinning loop gives no timeout its turn: without the fix these tests are ended by the faulthandler
limit of pytest.ini."""
from __future__ import annotations

import asyncio

import pytest

from nexus.agent import live
from nexus.handlers import inbox


@pytest.mark.parametrize("wait", [lambda: inbox.drain(), lambda: live.run(1, [])])
async def test_a_finished_task_left_in_the_set_does_not_spin(monkeypatch, wait):
    task = asyncio.get_running_loop().create_task(asyncio.sleep(0))
    await task                                           # done, and nothing will take it out of the set
    left = {task}
    monkeypatch.setattr(inbox, "_tasks", left)
    monkeypatch.setattr(live, "_holding", left)
    await wait()


async def test_a_running_task_is_still_waited_for(monkeypatch):
    done = []

    async def write():
        await asyncio.sleep(0.01)
        done.append(1)

    monkeypatch.setattr(inbox, "_tasks", {asyncio.get_running_loop().create_task(write())})
    await inbox.drain()
    assert done == [1]
