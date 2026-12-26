"""core/claude_client.py — обёртка над Anthropic API"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import time
from typing import AsyncIterator, List, Dict, Optional, Union

import anthropic

# повторы, параметры поколений моделей и кеш промпта — общие с модулями (packages/heylark-kit, ADR-0077)
from heylark_kit.llm import (MAX_ATTEMPTS, REQUEST_TIMEOUT, _first_text, apply_model_params, backoff_delay, cacheable_system,
                             is_gen5, retry_transient)

from core import llm_fallback, llm_health, llm_openai, llm_usage, models
from core.config import config

logger = logging.getLogger(__name__)

_client: Optional[anthropic.AsyncAnthropic] = None

def _api_key() -> str:
    """Ключ API. Процессы tools/evals/scripts (LLM_KEY_SCOPE=tools) берут ТОЛЬКО ANTHROPIC_API_KEY_TOOLS — без отката на
    основной ключ бота: нет ключа → отказ запускаться, а не молчаливая трата боевого баланса."""
    import os
    if os.environ.get("LLM_KEY_SCOPE") == "tools":
        key = (os.environ.get("ANTHROPIC_API_KEY_TOOLS") or "").strip()
        if not key:
            try:
                from dotenv import dotenv_values
                key = (dotenv_values(".env").get("ANTHROPIC_API_KEY_TOOLS") or "").strip()
            except Exception:
                key = ""
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY_TOOLS не задан: tools/evals/scripts не используют основной ключ бота. "
                               "Заведи отдельный ключ в .env (ANTHROPIC_API_KEY_TOOLS=…) или не запускай LLM-режим.")
        return key
    return config.anthropic_key


def get_anthropic() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(
            api_key=_api_key(),
            timeout=REQUEST_TIMEOUT,
            max_retries=0,
        )
    return _client


@retry_transient
async def _create_message(**kwargs):
    return await get_anthropic().messages.create(**kwargs)


class LLMUnavailable(Exception):
    """Сбой LLM API (billing/auth, 429, 5xx, таймаут, сеть) при ask_claude(strict=True).

    kind: 'billing' | 'auth' | 'api'. Отличает сбой API от пустого ответа модели
    (обычный ask_claude глушит APIError и возвращает "" — поведение сохранено)."""

    def __init__(self, kind: str, status: Optional[int] = None, error_type: str = ""):
        self.kind, self.status, self.error_type = kind, status, error_type
        super().__init__(f"LLM unavailable: kind={kind} status={status} type={error_type}")


async def ask_claude(
    prompt: str,
    system: Union[str, List[Dict]] = "",
    model: str = "",
    max_tokens: int = 1024,
    temperature: Optional[float] = None,
    thinking: Optional[str] = None,
    usage_out: Optional[Dict] = None,
    cache_ttl: Optional[str] = None,
    label: str = "",
    role: str = "",
    strict: bool = False,
    timeout: Optional[float] = None,
) -> str:
    """Простой текстовый запрос. Возвращает строку.

    strict=False (по умолчанию) — как раньше: при APIError пишет лог и возвращает "".
    strict=True — при APIError бросает LLMUnavailable (для мест, где "" нельзя путать с
    ответом модели: Arcana route, парсеры работ/гримуара).

    role — роль вызова (core.models.ROLES): задаёт модель (MODEL_<РОЛЬ> в окружении переопределяет), режим мышления
    и кеш по умолчанию. Явные model / thinking / cache_ttl сильнее роли.

    thinking — см. apply_model_params (только для моделей 5.x). usage_out — если передан dict, в него кладутся
    input_tokens / output_tokens (+ cache_*; output включает мышление, если оно было). cache_ttl — prompt caching
    системного промпта (см. cacheable_system; ниже минимума модели кеш молча не создаётся). label — метка роли
    для журнала llm_call_log; по умолчанию «модуль.функция» вызывающего."""
    used_model = model or (models.model_for(role) if role else config.model_haiku)
    if role:
        thinking = thinking if thinking is not None else models.thinking_for(role)
        cache_ttl = cache_ttl if cache_ttl is not None else models.cache_ttl_for(role)
    log_label = label or (f"{role}:{llm_usage.caller_label()}" if role else llm_usage.caller_label())

    kwargs: Dict = {
        "model": used_model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = cacheable_system(system, cache_ttl)
    apply_model_params(kwargs, used_model, temperature, thinking)
    if timeout:                                    # долгие разовые вызовы (сведение памяти пакетами)
        kwargs["timeout"] = timeout

    backup = llm_fallback.backup_for(role)

    async def from_backup(reason: Optional[str] = None):
        reply = await backup.turn(kwargs["messages"], system, None, max_tokens=max_tokens, force=False,
                                  label=log_label, temperature=temperature)
        llm_fallback.used_backup(backup, reason, used_model)
        if usage_out is not None:
            usage_out.update(reply.usage)
            if reply.stop_reason == "max_tokens":
                usage_out["truncated"] = 1
        return next((b["text"] for b in reply.blocks if b["type"] == "text"), "")

    if backup and llm_fallback.skip_claude():
        try:
            return await from_backup()
        except llm_openai.Failed as e:
            if llm_fallback.mode() == llm_fallback.OPENAI or llm_fallback.on_backup():
                if strict:
                    raise LLMUnavailable(e.kind, e.status, "backup") from None
                return ""
            backup = None                           # the backup failed too: Claude is tried after all

    t0 = time.monotonic()
    try:
        resp = await _create_message(**kwargs)
        nums = llm_usage.usage_numbers(resp)
        if usage_out is not None:
            usage_out.update(nums)
            if getattr(resp, "stop_reason", None) == "max_tokens":
                usage_out["truncated"] = 1          # ответ оборван лимитом: вызывающий решает, годится ли он
        llm_usage.record(log_label, used_model, nums, int((time.monotonic() - t0) * 1000), True, cache_ttl, thinking)
        llm_health.on_ok()
        llm_fallback.claude_ok(used_model)
        return _first_text(resp)
    except anthropic.APIError as e:
        # одна строка: код и тип, без текста ошибки (в нём может быть URL/тело запроса)
        logger.error("Claude API error: status=%s type=%s kind=%s",
                     getattr(e, "status_code", None), type(e).__name__, llm_health.classify_error(e) or "api")
        llm_usage.record(log_label, used_model, {}, int((time.monotonic() - t0) * 1000), False, cache_ttl, thinking)
        reason = llm_fallback.switch_reason(e)
        if backup and reason and llm_fallback.may_switch():
            try:
                return await from_backup(reason)
            except llm_openai.Failed:
                pass                                # neither answered: as without a backup
        llm_health.on_error(e)
        if strict:
            raise LLMUnavailable(llm_health.classify_error(e) or "api",
                                 getattr(e, "status_code", None), type(e).__name__) from None
        return ""


# A call with tool_choice "any" or "tool" is refused with 400 by these (docs, «Define tools»).
_NO_FORCED_TOOL = ("claude-fable-5-1", "claude-fable-5-2", "claude-mythos-5-1", "claude-mythos-5-2", "claude-opus-5-5",
                   "claude-opus-5-6", "claude-sonnet-5-5", "claude-sonnet-5-6")


def forces_tool_choice(model: str) -> bool:
    return not (model or "").startswith(_NO_FORCED_TOOL)


@dataclass
class ToolReply:
    blocks: List[Dict]                 # the content as dicts, fit to be sent back as the assistant's turn
    stop_reason: str
    usage: Dict
    model: str

    def calls(self) -> List[Dict]:
        """The tool calls, only of a reply that stopped to make them: a cut or refused reply runs nothing."""
        return [b for b in self.blocks if b.get("type") == "tool_use"] if self.stop_reason == "tool_use" else []


async def ask_tools(messages: List[Dict], system: str, tools: List[Dict], *, role: str, max_tokens: int = 1024,
                    label: str = "") -> ToolReply:
    """One turn of a conversation with tools. A tool is forced where the model allows it; where it does not, the caller's
    instructions ask for one and the caller checks that it came. Raises LLMUnavailable."""
    model = models.model_for(role)
    thinking, cache_ttl = models.thinking_for(role), models.cache_ttl_for(role)
    kwargs: Dict = {"model": model, "max_tokens": max_tokens, "messages": messages, "tools": tools,
                    "system": cacheable_system(system, cache_ttl),
                    "tool_choice": {"type": "any" if forces_tool_choice(model) else "auto"}}
    apply_model_params(kwargs, model, None, thinking)
    log_label = f"{role}:{label or llm_usage.caller_label()}"
    backup = llm_fallback.backup_for(role)

    async def from_backup(reason: Optional[str] = None) -> ToolReply:
        reply = await backup.turn(messages, system, tools, max_tokens=max_tokens, force=forces_tool_choice(model),
                                  label=log_label)
        llm_fallback.used_backup(backup, reason, model)
        return ToolReply(reply.blocks, reply.stop_reason, reply.usage, reply.model)

    if backup and llm_fallback.skip_claude():
        try:
            return await from_backup()
        except llm_openai.Failed as e:
            if llm_fallback.mode() == llm_fallback.OPENAI or llm_fallback.on_backup():
                raise LLMUnavailable(e.kind, e.status, "backup") from None
            backup = None                           # the backup failed too: Claude is tried after all
    t0 = time.monotonic()
    try:
        resp = await _create_message(**kwargs)
    except anthropic.APIError as e:
        logger.error("Claude API error: status=%s type=%s kind=%s",
                     getattr(e, "status_code", None), type(e).__name__, llm_health.classify_error(e) or "api")
        llm_usage.record(log_label, model, {}, int((time.monotonic() - t0) * 1000), False, cache_ttl, thinking)
        reason = llm_fallback.switch_reason(e)
        if backup and reason and llm_fallback.may_switch():
            try:
                return await from_backup(reason)
            except llm_openai.Failed:
                pass                                # neither answered: as without a backup
        llm_health.on_error(e)
        raise LLMUnavailable(llm_health.classify_error(e) or "api",
                             getattr(e, "status_code", None), type(e).__name__) from None
    nums = llm_usage.usage_numbers(resp)
    llm_usage.record(log_label, model, nums, int((time.monotonic() - t0) * 1000), True, cache_ttl, thinking)
    llm_health.on_ok()
    llm_fallback.claude_ok(model)
    blocks = [b.model_dump(exclude_none=True, warnings=False) for b in (resp.content or [])]
    return ToolReply(blocks, resp.stop_reason or "", nums, model)


async def ask_claude_stream(
    prompt: str,
    system: str = "",
    model: str = "",
    max_tokens: int = 1024,
    temperature: Optional[float] = None,
    role: str = "",
    thinking: Optional[str] = None,
) -> AsyncIterator[str]:
    """Стримит текстовые дельты вместо возврата готовой строки — для SSE-
    эндпоинтов Mini App (Server-Sent Events), где текст должен допечатываться
    по мере генерации. Бот в Telegram сюда не ходит — ему нужен только
    финальный текст целиком, для него остаётся ask_claude().

    Без @retry_transient: тот декоратор ретраит целый атомарный вызов с одним
    возвращаемым значением. Здесь часть токенов уже могла уйти клиенту по
    SSE до сетевого сбоя — молча ретраить и слать вторую копию с начала
    нельзя. При ошибке генератор просто останавливается; вызывающий SSE-
    эндпоинт закрывает поток с тем текстом, что успел прийти.
    """
    used_model = model or (models.model_for(role) if role else config.model_haiku)
    if role and thinking is None:
        thinking = models.thinking_for(role)

    kwargs: Dict = {
        "model": used_model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = system
    apply_model_params(kwargs, used_model, temperature, thinking)

    try:
        async with get_anthropic().messages.stream(**kwargs) as stream:
            async for text in stream.text_stream:
                yield text
    except anthropic.APIError as e:
        logger.error("Claude API stream error: %s", e)
        llm_health.on_error(e)
        return


async def ask_claude_vision(
    prompt: str,
    image_b64: str,
    media_type: str = "image/jpeg",
    system: str = "",
    temperature: Optional[float] = None,
    role: str = "vision",
) -> str:
    """Запрос с изображением (base64). Роль vision (Sonnet по умолчанию, MODEL_VISION переопределяет)."""
    messages: List[Dict] = [
        {
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": image_b64,
                    },
                },
                {"type": "text", "text": prompt},
            ],
        }
    ]

    kwargs: Dict = {
        "model": models.model_for(role),
        "max_tokens": 2048,
        "messages": messages,
    }
    if system:
        kwargs["system"] = system
    apply_model_params(kwargs, kwargs["model"], temperature, models.thinking_for(role))

    t0 = time.monotonic()
    log_label = f"{role}:{llm_usage.caller_label()}"
    try:
        resp = await _create_message(**kwargs)
        llm_usage.record(log_label, kwargs["model"], llm_usage.usage_numbers(resp),
                         int((time.monotonic() - t0) * 1000), True)
        llm_health.on_ok()
        return resp.content[0].text
    except anthropic.APIError as e:
        logger.error("Claude Vision error: %s", e)
        llm_health.on_error(e)
        llm_usage.record(log_label, kwargs["model"], {}, int((time.monotonic() - t0) * 1000), False)
        return ""
