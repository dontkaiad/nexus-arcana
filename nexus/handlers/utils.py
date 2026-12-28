"""nexus/handlers/utils.py — реакция Нексуса: общая из core, но только на сообщения владельца."""
from aiogram.types import Message

from core.utils import react as _react


async def react(msg, emoji: str = "👀") -> None:
    """На свои сообщения бот реакции не ставит (#693): у нажатия кнопки и у карточки автор — он сам."""
    target = msg if isinstance(msg, Message) else getattr(msg, "message", msg)
    if getattr(getattr(target, "from_user", None), "is_bot", None) is True:
        return
    await _react(msg, emoji)
