"""«↩️ Вернуть» under a reply of the bot: the button and the words for every outcome (ADR-0083)."""
from __future__ import annotations

from typing import Awaitable, Callable

from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

WORDS = {"undone": "↩️ Вернула как было", "already_undone": "Уже вернула", "expired": "Срок отмены (7 дней) вышел",
         "not_found": "Не нашла эту запись", "changed": "Запись с тех пор меняли, оставила как есть"}


def button(prefix: str, write_id: int) -> InlineKeyboardButton:
    return InlineKeyboardButton(text="↩️ Вернуть", callback_data=f"{prefix}:{write_id}")


def keyboard(prefix: str, write_id: int):
    """None when nothing was written now: there is nothing to take back."""
    return InlineKeyboardMarkup(inline_keyboard=[[button(prefix, write_id)]]) if write_id else None


async def press(query: CallbackQuery, user_id: str, take_back: Callable[[str, int], Awaitable[str]]) -> None:
    number = query.data.partition(":")[2]
    outcome = await take_back(user_id, int(number)) if number.isdigit() else "not_found"
    await query.answer(WORDS[outcome], show_alert=outcome != "undone")
    if outcome in ("undone", "already_undone"):
        try:
            await query.message.edit_text(WORDS["undone"])
        except Exception:
            pass
