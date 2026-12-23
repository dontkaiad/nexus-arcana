"""zarya/privacy.py — one point that decides what a group chat may see.

In a group Zarya answers as if a stranger reads it. Every handler declares flags={"audience": PUBLIC | PERSONAL}:
PUBLIC — its texts carry nothing private and may stay in the group; PERSONAL — whatever it says to Kai in a group
goes to her private chat and the group gets one short line. The redirect works on the Bot API call itself (bot
session middleware), so answer / edit_text / send_message are covered alike. A handler without the flag is treated
as PERSONAL.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, AsyncIterator, Optional

from aiogram import BaseMiddleware
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.dispatcher.flags import get_flag
from aiogram.methods import (
    DeleteMessage, EditMessageText, SendChatAction, SendMessage, SetMessageReaction,
)

logger = logging.getLogger("zarya.privacy")

PUBLIC = "public"
PERSONAL = "personal"

SENT_TO_DM = "Ответила в личку 💅"
DM_CLOSED = "Такое обсуждаем в личке 💅"

_GROUP_TYPES = ("group", "supergroup", "channel")
_CONTENT_FREE = (DeleteMessage, SendChatAction, SetMessageReaction)


@dataclass
class _Scope:
    chat_id: int                 # the group
    recipient: int               # whose private chat gets the content
    stub: str = SENT_TO_DM
    noted: bool = False          # the group already has its short line
    open: bool = True


_SCOPE: "ContextVar[Optional[_Scope]]" = ContextVar("zarya_private_scope", default=None)


def is_group(chat: Any) -> bool:
    return getattr(chat, "type", None) in _GROUP_TYPES


def active() -> bool:
    """True while the current update's answers are being moved out of a group."""
    scope = _SCOPE.get()
    return scope is not None and scope.open


def set_stub(text: str) -> None:
    """The short group line for this update, instead of «Ответила в личку». Must carry no data."""
    scope = _SCOPE.get()
    if scope is not None:
        scope.stub = text


class _Redirect(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        scope = _SCOPE.get()
        if scope is None or not scope.open or getattr(method, "chat_id", None) != scope.chat_id:
            return await make_request(bot, method)
        if isinstance(method, _CONTENT_FREE):
            return await make_request(bot, method)
        if isinstance(method, SendMessage):
            private = method.model_copy(update={
                "chat_id": scope.recipient, "message_thread_id": None,
                "reply_parameters": None, "business_connection_id": None,
            })
        elif isinstance(method, EditMessageText):
            private = SendMessage(chat_id=scope.recipient, text=method.text, reply_markup=method.reply_markup)
        else:
            raise RuntimeError(f"{type(method).__name__} to a group from a private handler")

        sent = None
        try:
            sent = await make_request(bot, private)
            line = scope.stub
        except Exception as e:  # noqa: BLE001 — never fall back to the group
            logger.info("private delivery failed (%s)", type(e).__name__)
            line = DM_CLOSED

        if isinstance(method, EditMessageText):       # the old group message loses its text and buttons
            scope.noted = True
            return await make_request(bot, method.model_copy(update={"text": line, "reply_markup": None}))
        if not scope.noted:
            scope.noted = True
            noted = await make_request(bot, SendMessage(
                chat_id=scope.chat_id, message_thread_id=method.message_thread_id, text=line))
            return sent or noted
        return sent


_redirect = _Redirect()


@asynccontextmanager
async def personal(chat: Any, bot: Any, user_id: Optional[int]) -> AsyncIterator[None]:
    """Inside: nothing addressed to the group `chat` stays there. No-op in a private chat or when nested."""
    if not is_group(chat) or active():
        yield
        return
    if _redirect not in bot.session.middleware:
        bot.session.middleware.register(_redirect)
    scope = _Scope(chat_id=chat.id, recipient=user_id or 0)
    token = _SCOPE.set(scope)
    try:
        yield
    finally:
        scope.open = False       # tasks spawned inside keep a copy of the context
        _SCOPE.reset(token)


class PrivacyMiddleware(BaseMiddleware):
    """Inner middleware of the router: reads the chosen handler's audience flag. Needs `role` from RoleMiddleware."""

    async def __call__(self, handler, event, data):
        audience = get_flag(data, "audience")
        # a non-owner only ever gets refusals from personal handlers; an undeclared handler is closed for everyone
        if audience == PUBLIC or (audience == PERSONAL and data.get("role") != "admin"):
            return await handler(event, data)
        chat = getattr(event, "chat", None) or getattr(getattr(event, "message", None), "chat", None)
        user = getattr(event, "from_user", None)
        async with personal(chat, data.get("bot"), getattr(user, "id", None)):
            return await handler(event, data)
