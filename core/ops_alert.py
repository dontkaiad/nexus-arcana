"""core/ops_alert.py — шаблон алертов ops-группы (тот же, что у ops/ops-notify.sh в heylark-infra).

Вид: «<эмодзи> <b>☀️ nexus</b> · <слово>», строка-заголовок, при необходимости строка курсивом;
parse_mode HTML. Транспорт прежний: общий лог-бот (TG_LOG_BOT_TOKEN), группа (TG_LOG_CHAT_ID), топик
форума по боту: Nexus → TG_LOG_THREAD_NEXUS (9), Arcana → TG_LOG_THREAD_ARCANA (10), Zarya →
TG_LOG_THREAD_BOOKING (1182), kai-mcp → TG_LOG_THREAD_KAIMCP (2219, иначе Nexus).

В ОБЫЧНЫЕ алерты об ошибках пользовательские данные не попадают: ни текст сообщения, ни ответ модели, ни
repr исключения (он несёт текст запроса). Только класс исключения, код ответа, место в коде и счётчики;
полный текст остаётся в логах контейнера (`docker logs`). Исключения, которые владелица решила оставить как
есть (транскрипты голосовых целиком, метки Claude в kai-mcp, строки аудита броней Зари), идут через
`format_event`: тот же шаблон, содержимое без изменений.
"""
from __future__ import annotations

import time
from typing import Dict, Optional

# сам шаблон — общий с модулями (packages/heylark-kit, ADR-0077); здесь транспорт, топики и защита от повторов
from heylark_kit.alerts import (DEPLOY_TITLE_MAX, LABELS, MAX_BODY, MAX_TITLE, format_alert, format_deploy_ok,
                                format_event, tb_summary)

from core.config import config

DEDUP_SECONDS = 60.0
_last_sent: Dict[str, float] = {}


def bot_key(bot_label: str) -> str:
    """'🌒 Arcana' → 'arcana', '⭐ Zarya' → 'zarya', всё остальное → 'nexus'."""
    s = (bot_label or "").lower()
    if "arcana" in s or "🌒" in s:
        return "arcana"
    if "zarya" in s or "booking" in s or "⭐" in s:
        return "zarya"
    return "nexus"


def thread_for(bot: str) -> str:
    """message_thread_id топика форума по ключу бота (пусто → без топика)."""
    if bot == "arcana":
        return config.log_thread_arcana
    if bot == "zarya":
        return config.log_thread_booking
    if bot == "atelier":
        return config.log_thread_atelier
    if bot == "kai-mcp":
        return config.log_thread_kaimcp or config.log_thread_nexus
    return config.log_thread_nexus


# ---------- отправка ----------

async def send_alert(bot: str, emoji: str, word: str, title: str = "", body: str = "", *,
                     silent: bool = False) -> Optional[int]:
    """Один алерт по шаблону в топик бота. Не бросает. Одинаковый текст не чаще раза в DEDUP_SECONDS.
    Возвращает message_id или None (выключено / дубль / сбой)."""
    return await send_text(bot, format_alert(bot, emoji, word, title, body), silent=silent)


async def send_text(bot: str, text: str, *, silent: bool = False) -> Optional[int]:
    now = time.monotonic()
    prev = _last_sent.get(text)
    if prev is not None and now - prev < DEDUP_SECONDS:
        return None
    from core.bot_notify import _send_log

    mid = await _send_log(text, thread_for(bot), silent=silent)
    if mid is not None:
        _last_sent[text] = now
        if len(_last_sent) > 200:
            for k in [k for k, t in _last_sent.items() if now - t >= DEDUP_SECONDS]:
                _last_sent.pop(k, None)
    return mid
