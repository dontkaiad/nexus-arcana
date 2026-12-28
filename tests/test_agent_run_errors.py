"""What the paid run of #647 found: another's ban told as her own, «не покупать» as a purchase, a greeting as a loss."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from core import memory_map
from evals import agent_eval as ev
from nexus.agent import brain, look
from nexus.repos.pg_inbox_repo import Part, Thought

HERS = "аллергия на орехи"
ANOTHERS = "не ест клубнику"


def _thought(words):
    return Thought(0, "u", 0, "new", words, [], None, [Part(1, "text", False, words, datetime.now(timezone.utc))])


async def test_every_ban_the_model_reads_says_whose_it_is(monkeypatch):
    monkeypatch.setattr(memory_map.memory_bootstrap, "build", lambda *a: {"restrictions": [{"facts": [{"text": HERS}]}]})
    monkeypatch.setattr(memory_map, "scope", lambda: None)
    monkeypatch.setattr(memory_map, "_bans", lambda *a: [ANOTHERS])
    from core import cats_gate
    from core.repos import pg_people_repo
    monkeypatch.setattr(pg_people_repo, "resolve_mention", lambda *a: ([{"id": 1, "name": "Придуманна"}], []))
    monkeypatch.setattr(cats_gate, "gateway", lambda: type("G", (), {"resolve_cat": staticmethod(lambda *a: [])})())
    assert await memory_map._limits("u", "", "", "") == [f"она (Кай): {HERS}"]
    assert (await memory_map._limits("u", "", "Придуманна", ""))[0]["facts"] == [f"Придуманна: {ANOTHERS}"]


def test_a_found_fact_of_the_search_says_whose_it_is():
    mine = memory_map._whose({"about": "я", "facts": [{"text": HERS}]})
    other = memory_map._whose({"about": "Придуманна (друг)", "facts": [{"text": ANOTHERS}]})
    assert mine["facts"][0]["text"] == f"она (Кай): {HERS}"
    assert other["facts"][0]["text"] == f"Придуманна (друг): {ANOTHERS}"


@pytest.mark.parametrize("words", ["на что у меня аллергия", "какие у меня запреты?", "что мне нельзя есть?",
                                  "есть ли у меня аллергия на клубнику"])
async def test_her_own_bans_are_answered_from_her_records_only(monkeypatch, words):
    asked = []

    async def fake(user_id, name, args, *, cap):
        asked.append(args)
        return json.dumps([f"она (Кай): {HERS}"], ensure_ascii=False)

    monkeypatch.setattr(look, "run", fake)
    model = AsyncMock()
    monkeypatch.setattr(brain.claude_client, "ask_tools", model)
    got = await brain.plan("u", _thought(words))
    text = got["actions"][0]["input"]["text"]
    assert asked == [{"place": "limits"}] and HERS in text and "клубник" not in text and not model.await_count


@pytest.mark.parametrize("words", ["что нельзя Придуманне", "на что у кота аллергия, напомни мне",
                                  "что мне нельзя забыть завтра?", "что мне подарить тому, у кого аллергия?",
                                  "у меня аллергия на орехи"])
def test_the_shortcut_is_only_for_her_own_bans(words):
    assert not brain.asks_own_limits(words)


def _buy(name):
    return {"tool": "add_to_list", "input": {"list": "buy", "items": [{"name": name}]}}


def test_what_not_to_buy_is_kept_as_a_note():
    words = "не покупать: ещё одна кружка, их уже много"
    assert brain.as_not_bought([_buy("кружка")], _thought(words)) == \
        [{"tool": "add_note", "input": {"text": words, "to": "notes"}}]
    both = "купить свечи, а кружку не покупать"
    assert brain.as_not_bought([_buy("свечи")], _thought(both)) == [_buy("свечи")]
    assert brain.as_not_bought([_buy("свечи")], _thought("не забыть купить свечи")) == [_buy("свечи")]


def test_a_greeting_is_not_a_loss():
    case = next(c for c in ev.cases() if c["words"] == "доброе утро")
    got = ev.judge(case, {"status": "small_talk", "actions": []})
    assert not got["lost"] and got["right"]
    assert ev.judge(ev.cases()[0], {"status": "small_talk", "actions": []})["lost"]
