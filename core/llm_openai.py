"""core/llm_openai.py — OpenAI as the backup provider (ADR-0078). Chat Completions over HTTP, no SDK.

The rest of the code speaks in the shape of Claude (blocks `text`, `tool_use`, `tool_result`; strict tool schemas with
optional fields). This module translates there and back, so no caller knows which provider answered.

Checked on developers.openai.com on 26 December 2026: gpt-6 luna takes function calling in Chat Completions only with
`reasoning_effort: none`; a strict schema needs every field required, an optional one nullable; an empty balance is a 429
that must not be retried.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import aiohttp

from core import llm_usage, models
from core.config import config

logger = logging.getLogger("core.llm_openai")

NAME = "openai"
URL = "https://api.openai.com/v1/chat/completions"
REQUEST_TIMEOUT_SEC = 60
_NO_MONEY = ("insufficient_quota", "credit_balance_exhausted", "organization_spend_limit_exceeded",
             "project_spend_limit_exceeded", "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded")


class Failed(Exception):
    """kind: 'billing' | 'auth' | 'api' | 'request'. Holds no text of the request or of the answer."""

    def __init__(self, kind: str, status: Optional[int] = None):
        self.kind, self.status = kind, status
        super().__init__(f"openai failed: kind={kind} status={status}")


@dataclass
class Turn:
    blocks: List[Dict]
    stop_reason: str
    usage: Dict[str, int] = field(default_factory=dict)
    model: str = ""


def configured() -> bool:
    return bool(config.openai_key)


def model_for_backup() -> str:
    return models.backup_model(NAME)


def _strict(schema: Dict) -> Dict:
    """Every field required; one that was optional may be null."""
    out = dict(schema)
    if out.get("type") == "object":
        required = set(out.get("required") or [])
        props = {}
        for name, value in (out.get("properties") or {}).items():
            value = _strict(value)
            if name not in required:
                value = {**value, "type": [value["type"], "null"]}
                if "enum" in value:
                    value["enum"] = [*value["enum"], None]
            props[name] = value
        out.update(properties=props, required=list(props), additionalProperties=False)
    elif out.get("type") == "array" and "items" in out:
        out["items"] = _strict(out["items"])
    return out


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(v) for v in value]
    return value


def _tool(tool: Dict) -> Dict:
    return {"type": "function", "function": {"name": tool["name"], "description": tool.get("description", ""),
                                             "strict": bool(tool.get("strict")),
                                             "parameters": _strict(tool["input_schema"]) if tool.get("strict")
                                             else tool["input_schema"]}}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if b.get("type") == "text")


def _messages(system: Any, messages: List[Dict]) -> List[Dict]:
    out: List[Dict] = [{"role": "system", "content": _text_of(system)}] if system else []
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            out.append({"role": message["role"], "content": content})
            continue
        if message["role"] == "assistant":
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}}
                     for b in content if b.get("type") == "tool_use"]
            turn: Dict[str, Any] = {"role": "assistant", "content": _text_of(content) or None}
            if calls:
                turn["tool_calls"] = calls
            out.append(turn)
            continue
        out += [{"role": "tool", "tool_call_id": b["tool_use_id"], "content": _text_of(b.get("content"))}
                for b in content if b.get("type") == "tool_result"]
        said = _text_of(content)
        if said:
            out.append({"role": "user", "content": said})
    return out


def _reply(data: Dict, model: str) -> Turn:
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    blocks: List[Dict] = [{"type": "text", "text": message["content"]}] if message.get("content") else []
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            continue                                  # a cut call writes nothing
        blocks.append({"type": "tool_use", "id": call["id"], "name": fn.get("name"), "input": _without_nulls(args)})
    finish = choice.get("finish_reason")
    if message.get("refusal") or finish == "content_filter":
        stop = "refusal"
    elif finish == "length":
        stop = "max_tokens"
    else:                                             # a forced call may end with «stop»
        stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
    usage = data.get("usage") or {}
    details = usage.get("prompt_tokens_details") or {}
    cached, written = details.get("cached_tokens") or 0, details.get("cache_write_tokens") or 0
    return Turn(blocks, stop, {"input_tokens": max(0, (usage.get("prompt_tokens") or 0) - cached - written),
                               "cache_read_input_tokens": cached, "cache_creation_input_tokens": written,
                               "output_tokens": usage.get("completion_tokens") or 0}, model)


def _kind(status: int, code: str) -> str:
    if code in _NO_MONEY:
        return "billing"
    if status in (401, 403):
        return "auth"
    return "api" if status == 429 or status >= 500 else "request"


async def _post(body: Dict) -> Dict:
    """Retries only what may pass by itself, like the Claude client: 429, 5xx, timeout, a broken connection."""
    from core.claude_client import MAX_ATTEMPTS, backoff_delay
    headers = {"Authorization": f"Bearer {config.openai_key}"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SEC)) as session:
        for attempt in range(MAX_ATTEMPTS):
            last = attempt >= MAX_ATTEMPTS - 1
            try:
                async with session.post(URL, headers=headers, json=body) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    try:
                        error = (await resp.json()).get("error") or {}
                    except (ValueError, aiohttp.ClientError):
                        error = {}
                    code = str(error.get("code") or error.get("type") or "")
                    kind = _kind(resp.status, code)
                    if kind != "api" or last:
                        raise Failed(kind, resp.status)
                    try:
                        delay = float(resp.headers.get("Retry-After"))
                    except (TypeError, ValueError):
                        delay = backoff_delay(attempt)
            except (aiohttp.ClientError, asyncio.TimeoutError):
                if last:
                    raise Failed("api") from None
                delay = backoff_delay(attempt)
            await asyncio.sleep(delay)
    raise Failed("api")


async def turn(messages: List[Dict], system: Any, tools: Optional[List[Dict]], *, max_tokens: int, force: bool,
               label: str, temperature: Optional[float] = None) -> Turn:
    """One turn, counted in the same log as Claude. Raises Failed."""
    model = model_for_backup()
    body: Dict[str, Any] = {"model": model, "messages": _messages(system, messages), "max_completion_tokens": max_tokens,
                            "reasoning_effort": "none", "store": False}
    if tools:
        body["tools"] = [_tool(t) for t in tools]
        body["tool_choice"] = "required" if force else "auto"
    elif temperature is not None:
        body["temperature"] = temperature
    started = time.monotonic()
    try:
        data = await _post(body)
    except Failed as e:
        logger.error("OpenAI API error: status=%s kind=%s", e.status, e.kind)
        llm_usage.record(label, model, {}, int((time.monotonic() - started) * 1000), False)
        raise
    reply = _reply(data, model)
    llm_usage.record(label, model, reply.usage, int((time.monotonic() - started) * 1000), True)
    return reply
