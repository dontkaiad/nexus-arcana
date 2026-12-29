"""core/failures.py — a handler that failed never ends in silence (#566). One handler of aiogram errors for the three bots.

The person gets one line that it did not work, and the words of the message back when they were known. The full text goes to
the container log; the ops group gets the usual alert with the class and the place, no user data. A network blip of Telegram is
left to core/ops_transient: it is counted there, and there is nothing to tell the person about a message that did arrive.
"""
from __future__ import annotations

import html
import logging
import traceback
from typing import Any

from aiogram import Dispatcher
from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.types import ErrorEvent

from core import ops_alert, ops_transient
from core.config import config

# «bot.errors.*» is not mirrored to the ops group by core/logging_notion: the alert below is the only one
_log = logging.getLogger("bot.errors.handler")

WORDS_MAX = 3500
FAILED = "🤡 Не получилось."
FAILED_PRESS = "🤡 Не получилось, нажми ещё раз."
FAILED_GUEST = "Не получилось. Попробуй ещё раз чуть позже."


def _private(chat: Any) -> bool:
    return getattr(chat, "type", None) == "private"


async def _spoken_to(message: Any) -> bool:
    """In a group the bot reads what people say to each other: a failure over their words is nobody's business there."""
    if _private(message.chat):
        return True
    words = message.text or message.caption or ""
    reply = message.reply_to_message
    if words.startswith("/") or reply is not None and reply.from_user is not None and reply.from_user.id == message.bot.id:
        return True
    return "@" in words and f"@{(await message.bot.me()).username}".lower() in words.lower()


async def _tell_message(message: Any, *, guests: bool) -> None:
    words = message.text or message.caption or ""
    text = FAILED_GUEST if guests else FAILED
    if words and _private(message.chat):                  # her words are never repeated where others read
        text += f"\nТвои слова:\n{html.escape(words[:WORDS_MAX])}"
    await message.answer(text, parse_mode="HTML")
    if not guests:
        from core.utils import react
        await react(message, "🤡")


async def _tell_press(call: Any, *, guests: bool) -> None:
    line = FAILED_GUEST if guests else FAILED_PRESS
    if call.message is not None and _private(call.message.chat):
        await call.answer()                               # stops the spinner of the button
        await call.message.answer(line)
    else:
        await call.answer(line, show_alert=True)          # in a group only the one who pressed sees it


async def _report(bot_key: str, exc: BaseException) -> None:
    _log.error("handler failed (bot=%s)", bot_key, exc_info=exc)
    trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    _cls, where = ops_alert.tb_summary(trace)
    await ops_alert.send_alert(bot_key, "🔴", "error", "handler failed", " · ".join(x for x in (type(exc).__name__, where) if x))


def install(dp: Dispatcher, bot_key: str, *, guests: bool = False) -> None:
    """`guests`: the bot talks to people who are not the owner (Zarya), so no technical marks in the words."""

    async def on_error(event: ErrorEvent) -> Any:
        exc = event.exception
        if ops_transient.is_transient(exc):
            return UNHANDLED                              # aiogram logs it, core/ops_transient counts it
        try:
            await _report(bot_key, exc)
        except Exception as e:  # noqa: BLE001 — a failed alert must not eat the line to the person
            _log.warning("failure not reported (%s)", type(e).__name__)
        try:
            message, call = event.update.message or event.update.edited_message, event.update.callback_query
            source = message or call
            if source is None:
                return True
            # Nexus and Arcana answer the owner only, whoever the update came from
            if not guests and (source.from_user is None or source.from_user.id not in config.allowed_ids):
                return True
            if message is not None:
                if await _spoken_to(message):
                    await _tell_message(message, guests=guests)
            else:
                await _tell_press(call, guests=guests)
        except Exception as e:  # noqa: BLE001
            _log.warning("failure not told (%s)", type(e).__name__)
        return True

    dp.errors.register(on_error)
