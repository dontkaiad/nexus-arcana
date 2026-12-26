"""core/bot_notify.py — отправка подтверждающих уведомлений в бота.

Используется Mini App backend'ом: действие в мини-аппе (отметить задачу
выполненной, создать, отменить и т.п.) даёт такой же отклик в чате бота,
как если бы это сделали прямо в боте.

Шлём через Telegram Bot API sendMessage напрямую (httpx), потому что
у backend'а нет инстанса aiogram-бота. Для приватного чата chat_id == tg_id.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from html import escape as _esc
from typing import Optional

import httpx

from core import pending_kv
from core.config import config
from core.owner_chat import owner_chat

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


class BatchedNote(str):
    """Строка пачки: сообщение без звука, а следующие изменения дописываются в него же, пока пачка открыта (#492)."""


BATCH_WINDOW_SEC = 600      # изменения реже, чем раз в 10 минут, это уже новая пачка
BATCH_MAX = 10
_BATCH_CHARS = 3500         # у Telegram потолок 4096
_UNDONE_MARK = " — ↩️ отменено"
_batch_lock = asyncio.Lock()


def _batch_kind(bot: str) -> str:
    return f"notify_batch:{bot}"


def _render_batch(entries: list) -> tuple:
    """(текст, клавиатура): у каждой записи пачки своя кнопка отмены."""
    single = len(entries) == 1
    lines, buttons = [], []
    for n, entry in enumerate(entries, 1):
        line = entry["text"] if single else f"{n}. {entry['text']}"
        if entry.get("done"):
            line += _UNDONE_MARK
        else:
            buttons.append({"text": "↩️ Отменить" if single else f"↩️ {n}", "callback_data": entry["undo"]})
        lines.append(line)
    return "\n".join(lines), {"inline_keyboard": [buttons[i:i + 5] for i in range(0, len(buttons), 5)]}


def batch_undone(tg_id: int, bot: str, undo: str) -> Optional[tuple]:
    """Запись пачки отменили кнопкой → новые (текст, клавиатура) сообщения; None — такой открытой пачки нет."""
    state = pending_kv.get(tg_id, _batch_kind(bot), ttl=BATCH_WINDOW_SEC)
    if not state or not any(e["undo"] == undo for e in state["entries"]):
        return None
    for entry in state["entries"]:
        if entry["undo"] == undo:
            entry["done"] = True
    pending_kv.save(tg_id, _batch_kind(bot), state)
    return _render_batch(state["entries"])


async def _post(url: str, payload: dict) -> Optional[dict]:
    """Один вызов Bot API: `result` при 200, иначе None. В лог только статус или класс ошибки: в тексте ответа и в URL личное и токен."""
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            logger.warning("notify_user: batch call returned %s", resp.status_code)
            return None
        return resp.json().get("result") or {}
    except Exception as e:  # noqa: BLE001
        logger.warning("notify_user: batch call failed (%s)", type(e).__name__)
        return None


async def telegram_person(tg_id: int, bot: str = "zarya") -> tuple:
    """(name, "@nick") of someone who has a chat with the bot, as Telegram knows them now; empty strings when it does not say."""
    token = _token_for(bot)
    if not token or not tg_id:
        return "", ""
    chat = await _post(f"https://api.telegram.org/bot{token}/getChat", {"chat_id": tg_id}) or {}
    name = " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x).strip()
    return name[:80], f"@{chat['username']}" if chat.get("username") else ""


async def _notify_batched(tg_id: int, token: str, text: str, bot: str, undo: str) -> bool:
    async with _batch_lock:
        kind = _batch_kind(bot)
        state = pending_kv.get(tg_id, kind, ttl=BATCH_WINDOW_SEC)
        entry = {"text": text, "undo": undo}
        base = {"chat_id": tg_id, "parse_mode": "HTML", "disable_web_page_preview": True}
        if state and len(state["entries"]) < BATCH_MAX:
            entries = state["entries"] + [entry]
            body, markup = _render_batch(entries)
            if len(body) <= _BATCH_CHARS and await _post(
                    _EDIT_API.format(token=token),
                    {**base, "message_id": state["message_id"], "text": body, "reply_markup": markup}) is not None:
                pending_kv.save(tg_id, kind, {"message_id": state["message_id"], "entries": entries})
                return True
        body, markup = _render_batch([entry])
        sent = await _post(_API.format(token=token),
                           {**base, "text": body, "reply_markup": markup, "disable_notification": True})
        if sent is None:
            return False
        if sent.get("message_id"):
            pending_kv.save(tg_id, kind, {"message_id": sent["message_id"], "entries": [entry]})
        return True


async def notify_user(tg_id: int, text: str, bot: str = "nexus", reply_markup: Optional[dict] = None) -> bool:
    """Отправить text в чат tg_id от имени бота (nexus|arcana). `reply_markup` — необязательная inline-клавиатура
    (словарь Bot API `{"inline_keyboard": [[{"text", "callback_data"}]]}`), например кнопка «Отменить».

    Никогда не бросает: ошибка отправки не должна валить write-действие
    мини-аппы. Возвращает True если Telegram принял сообщение.

    Пустой `text` — «сказать нечего»: ничего не шлётся. `BatchedNote` — тихая пачка (см. класс).
    """
    if not text:
        return True
    tg_id = await owner_chat(tg_id)
    token = _token_for(bot)
    if not token:
        logger.warning("notify_user: no token for bot=%s", bot)
        return False
    silent = isinstance(text, BatchedNote)
    rows = (reply_markup or {}).get("inline_keyboard") or []
    if silent and len(rows) == 1 and len(rows[0]) == 1:          # только отмена; вопрос с ней идёт отдельным сообщением
        return await _notify_batched(tg_id, token, str(text), bot, rows[0][0]["callback_data"])
    try:
        payload = {
            "chat_id": tg_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        if silent:
            payload["disable_notification"] = True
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


# Строка аудита букинга уходит в фоне (#383): sendMessage в топик часто висит до ReadTimeout, и пока его ждали,
# ждал и ответ API. Таймаут длиннее обычного, повторов нет (после ReadTimeout сообщение могло уже уйти). Ссылка на
# задачу живёт в множестве: event loop держит задачи слабо.
_BOOKING_LOG_TIMEOUT = 20.0
_LOG_TASKS: "set[asyncio.Task]" = set()


async def _send_booking_log(text: str) -> None:
    """Фоновая отправка строки аудита; ничего не бросает, в лог только класс ошибки."""
    try:
        await notify_booking_log(text, timeout=_BOOKING_LOG_TIMEOUT)
    except Exception as e:  # noqa: BLE001
        logger.warning("owner log-topic notify failed (%s)", type(e).__name__)


def notify_booking_log_background(text: str) -> None:
    """Поставить строку аудита в отправку и сразу вернуться. Нужен работающий event loop."""
    task = asyncio.create_task(_send_booking_log(text))
    _LOG_TASKS.add(task)
    task.add_done_callback(_LOG_TASKS.discard)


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


async def clear_task_reminder(task_id: str, bot: str = "nexus", said: str = "отмечено в приложении") -> bool:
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
    text = f"✅ <b>{_esc(title)}</b> — {said}" if title else f"✅ {said.capitalize()}"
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
