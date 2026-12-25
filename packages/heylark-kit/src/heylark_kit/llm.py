"""Повторы, параметры поколений моделей и кеш системного промпта для вызовов Claude.

Что остаётся в приложении: клиент и ключ, журнал вызовов, алерты «ИИ недоступен», таблица ролей (какая модель за какую
работу). Нужен extra ``llm``.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import random
from typing import Dict, List, Optional, Union

import anthropic

logger = logging.getLogger("heylark_kit.llm")

# Resilience-политика: до 3 попыток на транзиентные ошибки.
# Встроенные ретраи SDK выключены (max_retries=0) — иначе попытки множатся.
MAX_ATTEMPTS = 3


REQUEST_TIMEOUT = 60.0  # секунд на один HTTP-запрос


_BACKOFF_BASE = 1.0


_BACKOFF_CAP = 30.0


def backoff_delay(attempt: int) -> float:
    """Экспоненциальная пауза с jitter: ~1с, ~2с, ~4с..."""
    return min(_BACKOFF_CAP, _BACKOFF_BASE * (2 ** attempt)) + random.uniform(0, 1)


def _retry_after_seconds(exc: anthropic.APIStatusError) -> Optional[float]:
    try:
        value = exc.response.headers.get("retry-after")
        return float(value) if value is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


def _transient_delay(exc: Exception, attempt: int) -> Optional[float]:
    """Пауза перед ретраем или None — ошибка не транзиентная."""
    if isinstance(exc, anthropic.RateLimitError):  # 429: уважаем Retry-After
        retry_after = _retry_after_seconds(exc)
        return retry_after if retry_after is not None else backoff_delay(attempt)
    if isinstance(exc, anthropic.APIConnectionError):  # включая APITimeoutError
        return backoff_delay(attempt)
    if isinstance(exc, anthropic.APIStatusError) and exc.status_code >= 500:
        return backoff_delay(attempt)
    return None  # остальные 4xx и прочее — наверх без ретрая


def retry_transient(fn):
    """Ретрай транзиентных ошибок Anthropic API: 429 / 5xx / timeout / connection.

    После MAX_ATTEMPTS исключение уходит наверх — вызывающий код
    отвечает за graceful fallback (""/{}).
    """
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        for attempt in range(MAX_ATTEMPTS):
            try:
                return await fn(*args, **kwargs)
            except anthropic.APIError as e:
                delay = None
                if attempt < MAX_ATTEMPTS - 1:
                    delay = _transient_delay(e, attempt)
                if delay is None:
                    raise
                logger.warning(
                    "Claude API transient error (%s), retry %d/%d in %.1fs",
                    type(e).__name__, attempt + 1, MAX_ATTEMPTS - 1, delay,
                )
                await asyncio.sleep(delay)
    return wrapper


# ── Модели 5.x: единая обработка параметров ──────────────────────────────────
# Haiku 5.5 / Sonnet 5.5 / Opus 5.x / Fable: `temperature` → 400 («deprecated for this model»; проверено на
# проде), мышление включено по умолчанию (адаптивное: ~3 с на короткий JSON против ~0.7 с с выключенным).
# Установленный SDK (anthropic==0.40.0) не знает полей thinking/output_config — они идут через extra_body.
_GEN5_PREFIXES = ("claude-haiku-5", "claude-sonnet-5", "claude-opus-5", "claude-fable", "claude-mythos")


def is_gen5(model: str) -> bool:
    return (model or "").startswith(_GEN5_PREFIXES)


def apply_model_params(kwargs: Dict, model: str, temperature: Optional[float], thinking: Optional[str]) -> Dict:
    """Добавляет в kwargs температуру/мышление с учётом поколения модели.

    thinking: None — по умолчанию модели; "off" — выключить (где скорость важнее глубины); "low" — минимальное.
    Старые модели (4.x): thinking игнорируется, temperature как раньше. 5.x: temperature НЕ шлём;
    "off" → Haiku 5.x: thinking disabled; Sonnet 5.5: between_tools (disabled там 400); Opus/Fable не выключаются —
    для них "off" и "low" означают effort=low."""
    if not is_gen5(model):
        if temperature is not None:
            kwargs["temperature"] = temperature
        return kwargs
    extra: Dict = dict(kwargs.get("extra_body") or {})
    if thinking == "off":
        if model.startswith("claude-haiku-5"):
            extra["thinking"] = {"type": "disabled"}
        elif model.startswith("claude-sonnet-5-5"):
            extra["thinking"] = {"type": "between_tools"}
        else:
            extra["output_config"] = {"effort": "low"}
    elif thinking == "low":
        extra["output_config"] = {"effort": "low"}
    if extra:
        kwargs["extra_body"] = extra
    return kwargs


def _first_text(resp) -> str:
    """Первый text-блок (у 5.x ответ может начинаться с thinking-блока)."""
    blocks = resp.content or []
    for b in blocks:
        if getattr(b, "type", None) == "text":
            return b.text
    return blocks[0].text if blocks and hasattr(blocks[0], "text") else ""


def cacheable_system(system: Union[str, List[Dict]], cache_ttl: Optional[str]) -> Union[str, List[Dict]]:
    """Prompt caching: строка system превращается в один блок с cache_control (кеш по неизменному префиксу).
    cache_ttl: None — не кешировать; "5m" — обычный (запись 1.25× входа, чтение 0.1×); "1h" — долгий (запись 2×).
    Список блоков вызывающий размечает сам (например, статичная часть с cache_control + динамический хвост)."""
    if not cache_ttl or not system or not isinstance(system, str):
        return system
    cc: Dict = {"type": "ephemeral"}
    if cache_ttl == "1h":
        cc["ttl"] = "1h"
    return [{"type": "text", "text": system, "cache_control": cc}]
