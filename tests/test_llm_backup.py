"""The backup provider (ADR-0078): when a call may leave Claude, what never does, and that a thought is written once.
No network: Claude is faked below the client, OpenAI below its own HTTP post. Every word here is invented."""
from __future__ import annotations

import ast
import json
from pathlib import Path
from unittest.mock import AsyncMock

import anthropic
import httpx
import pytest
from anthropic.types import Message as Reply

import core.claude_client as cc
from core import llm_fallback, llm_health, llm_openai, llm_prices, pending_kv
from core.config import config
from nexus.agent import act, brain, live, look
from tests.test_agent_brain import use
from tests.test_agent_hands import U, _sql, world  # noqa: F401 — `world` is a fixture

_REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def claude_error(status: int, message: str = "x"):
    kind = {400: anthropic.BadRequestError, 401: anthropic.AuthenticationError, 429: anthropic.RateLimitError}.get(
        status, anthropic.InternalServerError)
    return kind(message, response=httpx.Response(status, request=_REQ), body=None)


NO_MONEY = claude_error(400, "Your credit balance is too low")


def claude_says(*blocks, stop="tool_use"):
    return Reply.model_validate({"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
                                 "content": list(blocks), "stop_reason": stop,
                                 "usage": {"input_tokens": 10, "output_tokens": 5}})


def openai_says(content=None, calls=(), finish="tool_calls"):
    return {"choices": [{"finish_reason": finish, "message": {
        "role": "assistant", "content": content,
        "tool_calls": [{"id": f"call_{n}", "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)}}
                       for n, (name, args) in enumerate(calls)]}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 7,
                  "prompt_tokens_details": {"cached_tokens": 40, "cache_write_tokens": 10}}}


class Providers:
    def __init__(self, monkeypatch):
        self.claude, self.openai = AsyncMock(), AsyncMock()
        monkeypatch.setattr(cc, "_create_message", self.claude)
        monkeypatch.setattr(llm_openai, "_post", self.openai)


@pytest.fixture
def two(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.setattr(config, "openai_key", "k-test")
    pending_kv.delete(0, "llm_backup")
    alerts, complaints = [], []
    monkeypatch.setattr(llm_fallback, "_alert", lambda emoji, title, body: alerts.append(title))
    monkeypatch.setattr(llm_health, "on_error", lambda e: complaints.append(type(e).__name__))
    got = Providers(monkeypatch)
    got.alerts, got.complaints = alerts, complaints
    yield got
    pending_kv.delete(0, "llm_backup")


async def ask(role="agent"):
    return await cc.ask_tools([{"role": "user", "content": "слова"}], "инструкции", [], role=role)


async def test_by_default_nothing_leaves_claude(two, monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER")
    two.claude.side_effect = NO_MONEY
    with llm_fallback.allowed(), pytest.raises(cc.LLMUnavailable):
        await ask()
    two.openai.assert_not_called()


@pytest.mark.parametrize("error", [NO_MONEY, claude_error(401), claude_error(429), claude_error(500),
                                   anthropic.APITimeoutError(request=_REQ)])
async def test_when_claude_is_not_available_the_backup_answers_and_the_owner_is_told_once(two, error):
    two.claude.side_effect = error
    two.openai.return_value = openai_says(calls=[("leave_to_old", {})])
    with llm_fallback.allowed():
        reply = await ask()
    assert [c["name"] for c in reply.calls()] == ["leave_to_old"] and reply.model == "gpt-6-luna"
    with llm_fallback.allowed():
        await ask()
    assert two.claude.await_count == 1 and two.openai.await_count == 2      # Claude is left alone for a while
    assert len(two.alerts) == 1 and two.complaints == []


async def test_claude_is_tried_again_after_the_pause_and_the_return_is_told_once(two, monkeypatch):
    two.claude.side_effect = [claude_error(500), claude_says(use("leave_to_old")), claude_says(use("leave_to_old"))]
    two.openai.return_value = openai_says(calls=[("leave_to_old", {})])
    with llm_fallback.allowed():
        await ask()
    now = llm_fallback.time.time()
    monkeypatch.setattr(llm_fallback.time, "time", lambda: now + llm_fallback.PAUSE_SEC["api"] + 1)
    for _ in range(2):
        with llm_fallback.allowed():
            assert (await ask()).model == "claude-haiku-5-5"
    assert len(two.alerts) == 2 and "вернулся" in two.alerts[1]


@pytest.mark.parametrize("status", [400, 404, 413])
async def test_a_bad_request_of_ours_is_a_bug_not_a_reason_to_switch(two, status):
    two.claude.side_effect = claude_error(status)
    with llm_fallback.allowed(), pytest.raises(cc.LLMUnavailable):
        await ask()
    two.openai.assert_not_called()


@pytest.mark.parametrize("role", ["parse", "narrative", "analysis", "classify"])
async def test_outside_the_area_of_the_agent_a_call_stays_on_claude(two, role):
    two.claude.side_effect = NO_MONEY
    assert await cc.ask_claude("клиентка Придуманна", role=role) == ""
    two.openai.assert_not_called()
    assert two.complaints                                                   # and the failure is reported as before


@pytest.mark.parametrize("role", ["narrative", "analysis", "vision"])
async def test_readings_budget_and_photos_stay_even_inside_the_area(two, role):
    two.claude.side_effect = NO_MONEY
    with llm_fallback.allowed():
        assert await cc.ask_claude("слова", role=role) == ""
    two.openai.assert_not_called()


async def test_a_small_call_of_the_writing_goes_to_the_backup(two):
    two.claude.side_effect = NO_MONEY
    two.openai.return_value = openai_says(content="🏠 Жильё", finish="stop")
    with llm_fallback.allowed():
        assert await cc.ask_claude("купить лампочку", system="категория", role="parse") == "🏠 Жильё"
    sent = two.openai.await_args.args[0]
    assert sent["messages"][0] == {"role": "system", "content": "категория"} and "tools" not in sent
    assert sent["store"] is False and sent["reasoning_effort"] == "none"


async def test_neither_answers(two):
    two.claude.side_effect = NO_MONEY
    two.openai.side_effect = llm_openai.Failed("billing", 429)
    with llm_fallback.allowed(), pytest.raises(cc.LLMUnavailable) as got:
        await ask()
    assert got.value.kind == "billing" and two.complaints and two.alerts == []


async def test_after_the_first_write_the_provider_does_not_change(two):
    two.claude.side_effect = NO_MONEY
    with llm_fallback.allowed() as area, pytest.raises(cc.LLMUnavailable):
        area.written = True
        await ask()
    two.openai.assert_not_called()


async def test_openai_only_is_still_only_for_the_area(two, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    two.openai.return_value = openai_says(calls=[("leave_to_old", {})])
    two.claude.return_value = claude_says({"type": "text", "text": "ок"}, stop="end_turn")
    with llm_fallback.allowed():
        await ask()
    assert await cc.ask_claude("слова", role="parse") == "ок"
    assert two.openai.await_count == 1 and two.claude.await_count == 1


# ── what never leaves ──────────────────────────────────────────────────────

@pytest.mark.parametrize("name,args", [("look_client", {"name": "Придуманна"}), ("look", {"place": "arcana"}),
                                       ("look", {"place": "booking"})])
async def test_a_client_side_is_not_opened_on_the_backup_and_keeps_a_thought_at_home(monkeypatch, name, args):
    opened = AsyncMock(return_value="нет")
    monkeypatch.setattr(look, "_open", opened)
    with llm_fallback.allowed(on_backup=True):
        assert await look.run(U, name, args, cap=500) == look.NOT_ON_BACKUP
    opened.assert_not_called()
    with llm_fallback.allowed() as area:
        await look.run(U, name, args, cap=500)
    assert area.home_only


async def test_the_mark_of_a_client_side_is_not_told_to_the_backup(monkeypatch):
    person = {"person": "Придуманна", "facts": [], look.CLIENT_MARK: "look_client"}
    monkeypatch.setattr(look, "_open", AsyncMock(return_value=[person]))
    with llm_fallback.allowed(on_backup=True):
        assert look.CLIENT_MARK not in await look.run(U, "look", {"place": "people"}, cap=500)
    with llm_fallback.allowed() as area:
        assert look.CLIENT_MARK in await look.run(U, "look", {"place": "people"}, cap=500)
    assert area.home_only


async def test_a_thought_that_saw_a_client_waits_when_claude_dies(two, monkeypatch):
    monkeypatch.setattr(look, "_open", AsyncMock(return_value="карточка из Арканы"))
    two.claude.side_effect = [claude_says(use("look_client", name="Придуманна")), NO_MONEY]
    with llm_fallback.allowed():
        got = await brain._plan(U, _thought("что у Придуманны"), tz_offset=3, rules=(), asked=False, said_at=None)
    assert got["status"].startswith("unavailable")
    two.openai.assert_not_called()


async def test_a_forwarded_message_never_reaches_the_backup(two):
    from tests.test_agent_brain import thought
    two.claude.side_effect = NO_MONEY
    got = await brain.plan(U, thought("перешлю", "можно перенести расклад?", foreign=(1,)))
    assert got["status"].startswith("unavailable")
    two.openai.assert_not_called()


def test_only_the_nexus_agent_opens_the_area():
    """Arcana and everything with client data stay on Claude because nothing there opens the way out."""
    root = Path(__file__).resolve().parents[1]
    openers = set()
    for folder in ("core", "arcana", "nexus", "miniapp", "zarya", "scripts", "evals"):
        for path in (root / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Attribute) and node.attr == "allowed" \
                        and isinstance(node.value, ast.Name) and node.value.id == "llm_fallback":
                    openers.add(path.relative_to(root).as_posix())
    assert openers == {"nexus/agent/brain.py", "nexus/agent/live.py", "nexus/agent/act.py"}


# ── one thought, one record ────────────────────────────────────────────────

def _thought(words):
    from tests.test_agent_brain import thought
    return thought(words)


async def test_claude_dies_between_two_calls_of_a_plan_and_the_task_is_written_once(two, world):  # noqa: F811
    two.claude.side_effect = [claude_says(use("look", place="tasks")), claude_error(500)]
    two.openai.return_value = openai_says(calls=[("add_task", {"title": "Полить фикус", "when_words": None,
                                                                "remind_words": None})])
    assert await world.say("полить фикус")
    assert _sql("SELECT title FROM tasks WHERE user_id = :u", u=U) == [("Полить фикус",)]
    assert world.old == [] and two.openai.await_count == 1
    history = two.openai.await_args.args[0]["messages"]
    assert [m["role"] for m in history[:4]] == ["system", "user", "assistant", "tool"]     # the same conversation


async def test_neither_answers_and_the_thought_waits(two, world):  # noqa: F811
    two.claude.side_effect = NO_MONEY
    two.openai.side_effect = llm_openai.Failed("api", 503)
    assert await world.say("мысль про балкон")
    assert _sql("SELECT result->>'status' FROM inbox_thoughts WHERE user_id = :u", u=U) == [("no_model",)]


# ── the translation ────────────────────────────────────────────────────────

def test_a_strict_schema_requires_every_field_and_lets_an_optional_one_be_null():
    tool = {"name": "t", "strict": True, "input_schema": {
        "type": "object", "additionalProperties": False, "required": ["a"],
        "properties": {"a": {"type": "string"}, "b": {"type": "string", "enum": ["x"]},
                       "c": {"type": "array", "items": {"type": "object", "required": ["n"], "properties": {
                           "n": {"type": "string"}, "q": {"type": "number"}}}}}}}
    got = llm_openai._tool(tool)["function"]["parameters"]
    assert got["required"] == ["a", "b", "c"] and got["properties"]["a"]["type"] == "string"
    assert got["properties"]["b"] == {"type": ["string", "null"], "enum": ["x", None]}
    item = got["properties"]["c"]["items"]
    assert item["required"] == ["n", "q"] and item["properties"]["q"]["type"] == ["number", "null"]
    assert tool["input_schema"]["required"] == ["a"]                       # the original is not changed


def test_the_reply_comes_back_in_the_shape_of_claude():
    got = llm_openai._reply(openai_says(calls=[("add_task", {"title": "Полить фикус", "when_words": None})],
                                        finish="stop"), "gpt-6-luna")
    assert got.stop_reason == "tool_use"
    assert got.blocks == [{"type": "tool_use", "id": "call_0", "name": "add_task", "input": {"title": "Полить фикус"}}]
    assert got.usage == {"input_tokens": 50, "cache_read_input_tokens": 40, "cache_creation_input_tokens": 10,
                         "output_tokens": 7}
    assert llm_openai._reply(openai_says(content="нет", finish="length"), "m").stop_reason == "max_tokens"
    cut = openai_says(calls=[("add_task", {})])
    cut["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = '{"title": "Пол'
    assert llm_openai._reply(cut, "m").blocks == []


def test_the_backup_model_has_a_price():
    assert llm_prices.price("gpt-6-luna") == (0.10, 0.50)


@pytest.mark.parametrize("status,code,kind", [(429, "insufficient_quota", "billing"), (429, "credit_balance_exhausted", "billing"),
                                              (401, "invalid_api_key", "auth"), (403, "", "auth"), (400, "", "request"),
                                              (429, "rate_limit_exceeded", "api"), (503, "server_is_overloaded", "api")])
def test_what_an_error_of_openai_means(status, code, kind):
    assert llm_openai._kind(status, code) == kind


class _Resp:
    def __init__(self, status, body):
        self.status, self.body, self.headers = status, body, {"Retry-After": "0"}

    async def json(self):
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def _session(monkeypatch, *replies):
    calls = []

    class Session:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def post(self, url, **kw):
            calls.append(url)
            return replies[len(calls) - 1]

    monkeypatch.setattr(llm_openai.aiohttp, "ClientSession", Session)
    monkeypatch.setattr(llm_openai.asyncio, "sleep", AsyncMock())
    return calls


async def test_a_rate_limit_is_retried_and_an_empty_balance_is_not(monkeypatch):
    calls = _session(monkeypatch, _Resp(429, {"error": {"code": "rate_limit_exceeded"}}), _Resp(200, {"ok": 1}))
    assert await llm_openai._post({}) == {"ok": 1} and len(calls) == 2
    calls = _session(monkeypatch, _Resp(429, {"error": {"type": "insufficient_quota"}}))
    with pytest.raises(llm_openai.Failed) as got:
        await llm_openai._post({})
    assert got.value.kind == "billing" and len(calls) == 1


# ── found by the review ────────────────────────────────────────────────────

async def test_what_a_write_asks_a_model_stays_on_claude(two, world, monkeypatch):  # noqa: F811
    """The repeats of Memory put old facts, a client's among them, into the prompt."""
    seen = []

    async def remember(ctx, args):
        seen.append(llm_fallback.backup_for("parse"))
        return "запомнил"

    monkeypatch.setattr(act, "remember", remember)
    two.claude.side_effect = [claude_says(use("remember", about="я", fact="люблю мяту"))]
    assert await world.say("запомни, что я люблю мяту")
    assert seen == [None]


async def test_no_rule_quotes_a_forwarded_message_and_its_answer_stays_home(two, world):  # noqa: F811
    two.claude.side_effect = [claude_says(use("ask", question="Куда это?", options=["в дела", "в заметки"])), NO_MONEY]
    assert await world.say("про переезд")
    thought = _sql("SELECT id FROM inbox_thoughts WHERE user_id = :u", u=U)[0].id
    _sql("UPDATE inbox_thought_parts SET is_foreign = true WHERE thought_id = :t AND user_id = :u", t=thought, u=U)
    await world.press(world.buttons()["в дела"])
    await live.drain()
    two.openai.assert_not_called()
    assert _sql("SELECT 1 FROM agent_rules WHERE user_id = :u", u=U) == []


async def test_a_thought_for_the_old_way_waits_while_claude_is_down(two, world):  # noqa: F811
    two.claude.side_effect = NO_MONEY
    two.openai.return_value = openai_says(calls=[("leave_to_old", {})])
    assert await world.say("мысль про балкон")
    assert world.old == []
    assert _sql("SELECT result->>'status' FROM inbox_thoughts WHERE user_id = :u", u=U) == [("no_model",)]


async def test_another_model_working_does_not_end_the_backup(two):
    two.claude.side_effect = [claude_error(429), claude_says({"type": "text", "text": "ок"}, stop="end_turn")]
    two.openai.return_value = openai_says(calls=[("leave_to_old", {})])
    with llm_fallback.allowed():
        await ask()
    await cc.ask_claude("слова", role="classify")
    assert llm_fallback.claude_down() and len(two.alerts) == 1


async def test_nothing_is_offered_as_back_while_claude_is_down(two, world):  # noqa: F811
    two.claude.side_effect = NO_MONEY
    two.openai.side_effect = [openai_says(calls=[("leave_to_old", {})]),
                              openai_says(calls=[("add_task", {"title": "Полить фикус", "when_words": None,
                                                              "remind_words": None})]),
                              openai_says(content="🏠 Жильё", finish="stop")]
    await world.say("мысль про балкон")
    await world.say("полить фикус")
    assert not any("снова работает" in t for t in world.texts())
