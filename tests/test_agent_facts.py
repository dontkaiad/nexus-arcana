"""A fact the agent writes against what Memory already holds: the owner sees what was changed and is asked about the similar.
The database and the write path are real; the verdict of the model that compares two facts is given. Every word is invented."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from core import memory_rag, memory_repeats
from tests._people_helpers import insert_person
from tests.test_agent_brain import Model, use
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — the fixture

OLD = "любит чай"


@pytest.fixture
def memory(world, monkeypatch):  # noqa: F811
    def clean():
        for table in ("memory_proposals", "memories", "people"):
            _sql(f"DELETE FROM {table} WHERE user_id = :u", u=U)

    clean()
    insert_person(U, "Кай", is_self=True, status="confirmed")
    vector = [1.0] + [0.0] * 1023
    monkeypatch.setattr(memory_repeats, "_embed", lambda texts, **k: [vector for _ in texts])
    monkeypatch.setattr(memory_rag, "_embed", lambda texts, **k: [vector for _ in texts])

    async def say(new, verdict=None, **more):
        async def compare(system, user):
            old = _sql("SELECT id FROM memories WHERE user_id = :u AND fact_text = :f", u=U, f=OLD)[0].id
            return json.dumps([{"n": 1, "verdict": verdict, "id": old, **more}])

        monkeypatch.setattr(memory_repeats, "ask_model", compare if verdict else AsyncMock(return_value="[]"))
        Model(monkeypatch, [use("remember", about="я", fact=new)])
        before = len(world.texts())
        await world.say(new)
        return world.texts()[before:]

    yield say
    clean()


def _now():
    return {r.fact_text for r in _sql("SELECT fact_text FROM memories WHERE user_id = :u AND is_current AND NOT is_archived", u=U)}


async def test_a_changed_fact_says_what_it_was_and_goes_back(world, memory):  # noqa: F811
    await memory(OLD)
    said = await memory("разлюбила чай", "changed")
    assert len(said) == 1 and f"было (ушло в историю): {OLD}" in said[0] and _now() == {"разлюбила чай"}
    await world.press(world.buttons()["↩️ Вернуть"])
    assert _now() == {OLD}


async def test_a_detail_says_what_it_was_added_to(world, memory):  # noqa: F811
    await memory(OLD)
    said = await memory("любит чай зелёный", "detail", merged="любит чай зелёный")
    assert len(said) == 1 and f"дописал к тому, что уже было: {OLD}" in said[0] and _now() == {"любит чай зелёный"}


async def test_the_same_fact_is_said_to_be_there(world, memory):  # noqa: F811
    await memory(OLD)
    assert "это уже было" in (await memory(OLD))[0] and _now() == {OLD}


async def _asked(world, memory):  # noqa: F811
    """The model's merged text invents a word, so code does not merge: she is asked."""
    await memory(OLD)
    said = await memory("любит чай с лимоном", "detail", merged="любит чай с лимоном по утрам")
    assert len(said) == 2 and "Объединить?" in said[1] and OLD in said[1] and _now() == {OLD, "любит чай с лимоном"}
    return world.buttons()


async def test_a_similar_fact_is_asked_about(world, memory):  # noqa: F811
    assert set(await _asked(world, memory)) == {"🔗 Объединить", "Оставить отдельно"}


async def test_after_a_merge_the_undo_does_not_claim_more_than_it_did(world, memory):  # noqa: F811
    from core import mcp_memory, memory_write
    await _asked(world, memory)
    proposal = _sql("SELECT id FROM memory_proposals WHERE user_id = :u ORDER BY id DESC LIMIT 1", u=U)[0].id
    assert await memory_write.answer(U, proposal, "merge") == "done"
    write = _sql("SELECT id FROM mcp_memory_writes WHERE user_id = :u ORDER BY id DESC LIMIT 1", u=U)[0].id
    assert (await mcp_memory.undo_write(U, write))["outcome"] == "changed_since"
