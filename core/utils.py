"""core/utils.py — общие утилиты для обоих ботов."""
from __future__ import annotations

import copy
import logging
from typing import Optional, Union

from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    Message,
    ReactionTypeEmoji,
)

logger = logging.getLogger("core.utils")

# Telegram only accepts a fixed set of emoji for message reactions
# (Bot API "available reactions" list) — anything else raises
# REACTION_INVALID. Keep this in sync if Telegram extends the set.
VALID_REACTION_EMOJI = {
    "👍", "👎", "❤", "🔥", "🥰", "👏", "😁", "🤔", "🤯", "😱", "🤬", "😢",
    "🎉", "🤩", "🤮", "💩", "🙏", "👌", "🕊", "🤡", "🥱", "🥴", "😍", "🐳",
    "❤‍🔥", "🌚", "🌭", "💯", "🤣", "⚡", "🍌", "🏆", "💔", "🤨", "😐", "🍓",
    "🍾", "💋", "🖕", "😈", "😴", "😭", "🤓", "👻", "👨‍💻", "👀", "🎃",
    "🙈", "😇", "😨", "🤝", "✍", "🤗", "🫡", "🎅", "🎄", "☃", "💅", "🤪",
    "🗿", "🆒", "💘", "🙉", "🦄", "😘", "💊", "🙊", "😎", "👾", "🤷‍♂",
    "🤷", "🤷‍♀", "😡",
}


# ── Styled inline buttons (Telegram Bot API 9.4) ─────────────────────────────

def styled_button(
    text: str, callback_data: str, style: Optional[str] = None
) -> InlineKeyboardButton:
    """Создать inline-кнопку.

    Bot API 9.4 декларирует поле `style` для InlineKeyboardButton, но
    реальные клиенты Telegram отвергают любую передачу этого поля
    ("invalid button style specified"). Параметр style принимаем для
    совместимости сигнатуры, но в Bot API не отправляем — кнопки
    рендерятся стандартными. Лучше серые кнопки, чем падающий бот.
    """
    return InlineKeyboardButton(text=text, callback_data=callback_data)


def message_as_actor(call, text: Optional[str] = None):
    """Копия ``call.message``, где ``from_user`` = тот, кто нажал кнопку (#378), а ``text`` (если дан) = его слова.

    У сообщения, под которым висит inline-кнопка, ``from_user`` — сам бот. Код, который берёт владельца из
    ``message.from_user.id`` (pending, tz, получатели напоминаний), при передаче ``call.message`` работает от имени
    бота: состояние пишется не туда, tz по умолчанию, получатели не находятся.

    Объекты aiogram заморожены: присвоить поле нельзя (ValidationError), поэтому только копия. Дальше передаётся
    ВОЗВРАЩЁННОЕ сообщение, ``call.message`` остаётся прежним."""
    changes = {"from_user": call.from_user}
    if text is not None:
        changes["text"] = text
    if isinstance(call.message, Message):
        return call.message.model_copy(update=changes)
    msg = copy.copy(call.message)            # подделка в тестах
    for name, value in changes.items():
        setattr(msg, name, value)
    return msg


def cancel_button(
    text: str = "❌ Отмена", callback_data: str = "cancel"
) -> InlineKeyboardButton:
    """Кнопка отмены/удаления/отказа."""
    return styled_button(text, callback_data, "destructive")


def secondary_button(text: str, callback_data: str) -> InlineKeyboardButton:
    """Кнопка второстепенного действия (правка, продолжить)."""
    return styled_button(text, callback_data, "secondary")


async def react(msg: Union[Message, CallbackQuery], emoji: str = "👀") -> None:
    """Set a reaction on a message. Logs success/failure for diagnostics."""
    target = msg if isinstance(msg, Message) else getattr(msg, "message", None)
    if not target:
        logger.warning("react: no target message for emoji=%s", emoji)
        return
    # Telegram rejects anything outside VALID_REACTION_EMOJI with
    # REACTION_INVALID — catch typos/unsupported emoji here instead of
    # spamming the API and logs with a request that can never succeed.
    if emoji.replace("️", "") not in VALID_REACTION_EMOJI:
        logger.warning(
            "react: unsupported emoji=%s (chat=%s msg=%s), skipping reaction",
            emoji, target.chat.id, target.message_id,
        )
        return
    try:
        await target.bot.set_message_reaction(
            chat_id=target.chat.id,
            message_id=target.message_id,
            reaction=[ReactionTypeEmoji(emoji=emoji)],
        )
        logger.info(
            "react: OK chat=%s msg=%s emoji=%s",
            target.chat.id, target.message_id, emoji,
        )
    except Exception as e:
        logger.error(
            "react: FAILED chat=%s msg=%s emoji=%s error=%s",
            target.chat.id, target.message_id, emoji, e,
        )
