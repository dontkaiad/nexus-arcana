"""core/bot_notify.py — отправка подтверждающих уведомлений в бота.

Используется Mini App backend'ом: действие в мини-аппе (отметить задачу
выполненной, создать, отменить и т.п.) даёт такой же отклик в чате бота,
как если бы это сделали прямо в боте.

Шлём через Telegram Bot API sendMessage напрямую (httpx), потому что
у backend'а нет инстанса aiogram-бота. Для приватного чата chat_id == tg_id.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from html import escape as _esc
from typing import Optional

import httpx

from core.config import config

logger = logging.getLogger("bot_notify")

_API = "https://api.telegram.org/bot{token}/sendMessage"
_EDIT_API = "https://api.telegram.org/bot{token}/editMessageText"
_LOG_TIMEOUT = 5.0      # сек на один sendMessage в лог-группу (scripts/ops_test.py на время проверки ставит больше)


def _token_for(bot: str) -> str:
    if bot == "arcana":
        return config.arcana.tg_token or ""
    if bot in ("booking", "zarya"):
        return config.booking_bot_token or ""
    return config.nexus.tg_token or ""


async def notify_user(tg_id: int, text: str, bot: str = "nexus", reply_markup: Optional[dict] = None) -> bool:
    """Отправить text в чат tg_id от имени бота (nexus|arcana). `reply_markup` — необязательная inline-клавиатура
    (словарь Bot API `{"inline_keyboard": [[{"text", "callback_data"}]]}`), например кнопка «Отменить».

    Никогда не бросает: ошибка отправки не должна валить write-действие
    мини-аппы. Возвращает True если Telegram принял сообщение.
    """
    token = _token_for(bot)
    if not token:
        logger.warning("notify_user: no token for bot=%s", bot)
        return False
    try:
        payload = {
            "chat_id": tg_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.post(_API.format(token=token), json=payload)
        if resp.status_code != 200:
            logger.warning("notify_user: %s %s", resp.status_code, resp.text[:200])
            return False
        return True
    except Exception as e:
        logger.warning("notify_user failed: %s", e)
        return False


async def _send_log(text: str, thread_id: str = "", *, silent: bool = False,
                    timeout: Optional[float] = None) -> Optional[int]:
    """Один sendMessage в лог-группу. Возвращает message_id, если Telegram принял, иначе None. Не бросает.
    `timeout` — сек на запрос (по умолчанию _LOG_TIMEOUT); больший ставят только фоновые отправки.
    В лог при сбое идёт только класс исключения: текст httpx-ошибки содержит URL, а в нём токен бота."""
    token = config.log_bot_token
    chat_id = config.log_chat_id
    if not token or not chat_id:
        return None
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if silent:
        payload["disable_notification"] = True
    if thread_id:
        try:
            payload["message_thread_id"] = int(thread_id)
        except (TypeError, ValueError):
            pass
    try:
        async with httpx.AsyncClient(timeout=_LOG_TIMEOUT if timeout is None else timeout) as client:
            resp = await client.post(_API.format(token=token), json=payload)
        if resp.status_code != 200:
            logger.warning("notify_log_group: %s %s", resp.status_code, resp.text[:200])
            return None
        try:
            return int(resp.json()["result"]["message_id"])
        except Exception:  # noqa: BLE001 — принято, но id не прочитать
            return -1
    except Exception as e:
        logger.warning("notify_log_group failed (%s)", type(e).__name__)
        return None


async def notify_log_group(text: str, thread_id: str = "", *, silent: bool = False,
                           timeout: Optional[float] = None) -> bool:
    """Отправить text в общую TG-группу логов через ОБЩИЙ лог-бот.

    Токен лог-бота (TG_LOG_BOT_TOKEN) и id группы (TG_LOG_CHAT_ID) берутся из .env.
    Если что-то из них пусто — фича выключена: тихо возвращаем False, прод
    работает как раньше. thread_id — message_thread_id топика форума (per-bot);
    пусто → шлём без топика.

    Никогда не бросает: сбой отправки лога не должен валить обработку ошибки.
    Возвращает True если Telegram принял сообщение.
    """
    extra = {} if timeout is None else {"timeout": timeout}      # без timeout вызов как раньше
    return await _send_log(text, thread_id, silent=silent, **extra) is not None


async def notify_booking_log(text: str, *, timeout: Optional[float] = None) -> bool:
    """События букинга (Zarya, строки аудита) → топик Зари лог-группы (`TG_LOG_THREAD_BOOKING`, 1182).
    Шапка шаблона ops-группы («⭐ zarya · booking»), содержимое строки без изменений. Fail-safe."""
    from core.ops_alert import format_event
    extra = {} if timeout is None else {"timeout": timeout}      # только фоновый вызов Зари ставит больше 5 с
    return await notify_log_group(format_event("zarya", "📅", "booking", text), config.log_thread_booking, **extra)


async def notify_atelier_log(text: str, *, silent: bool = False) -> bool:
    """Route «atelier» → the Atelier topic (`TG_LOG_THREAD_ATELIER`). Without a topic number the message is
    dropped with a warning: sending it anyway would land in General. Never raises."""
    thread = (config.log_thread_atelier or "").strip()
    if not thread.isdigit():
        logger.warning("notify_atelier_log: TG_LOG_THREAD_ATELIER is not set, message skipped")
        return False
    return await notify_log_group(text, thread, silent=silent)


def _version_stamp() -> str:
    """Версия для старт-пинга. В контейнере — время сборки из /app/BUILD_STAMP
    (.git в образ не копируется, git внутри не работает). Локально — git-хэш.
    Fail-safe → '?'. По стампу видно, перечитал ли бот код после деплоя."""
    try:
        import os
        if os.path.exists("/app/BUILD_STAMP"):
            with open("/app/BUILD_STAMP", encoding="utf-8") as f:
                stamp = f.read().strip()
            if stamp:
                return stamp
    except Exception:
        pass
    try:
        import os
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out = subprocess.run(
            ["git", "-C", root, "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=3,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def git_sha() -> str:
    """Коммит, запечённый в образ (ENV GIT_SHA из build-arg deploy.sh); пусто → 'unknown'."""
    import os
    return os.environ.get("GIT_SHA", "").strip() or "unknown"


def git_subject() -> str:
    """Тема того же коммита (ENV GIT_SUBJECT из build-arg deploy.sh); не передана → пусто."""
    import os
    return os.environ.get("GIT_SUBJECT", "").strip()


def log_version(bot: str) -> None:
    logger.info("startup: bot=%s GIT_SHA=%s", bot, git_sha())


async def clear_task_reminder(task_id: str, bot: str = "nexus") -> bool:
    """Погасить живую плашку-напоминание задачи в чате.

    Меняет текст на «✅ <задача> — отмечено в приложении» и убирает кнопки
    (editMessageText без reply_markup снимает inline-клавиатуру). Вызывается
    когда задачу отметили не кнопкой в чате, а в Mini App.

    Никогда не бросает. Сообщение старше 48ч Telegram редактировать не даёт —
    тихо удаляем строку. Возвращает True если плашку отредактировали.
    """
    from core.task_reminder_msg import get_task_reminder, delete_task_reminder
    row = await get_task_reminder(task_id)
    if not row:
        return False
    token = _token_for(bot)
    if not token:
        await delete_task_reminder(task_id)
        return False
    title = (row.get("title") or "").strip()
    text = f"✅ <b>{_esc(title)}</b> — отмечено в приложении" if title else "✅ Отмечено в приложении"
    edited = False
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.post(
                _EDIT_API.format(token=token),
                json={
                    "chat_id": row["chat_id"],
                    "message_id": row["message_id"],
                    "text": text,
                    "parse_mode": "HTML",
                },
            )
        if resp.status_code != 200:
            logger.info("clear_task_reminder: edit skipped %s %s", resp.status_code, resp.text[:150])
        else:
            edited = True
    except Exception as e:
        logger.warning("clear_task_reminder failed: %s", e)
    await delete_task_reminder(task_id)
    return edited
