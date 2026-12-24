"""nexus/handlers/obraz.py — a question about one's own things, answered from the Atelier (core.atelier.answer)."""
from __future__ import annotations

from aiogram.types import Message

from core.atelier import CANNOT_LOOK, AtelierUnavailable, answer as atelier_answer


async def handle_obraz_question(message: Message, text: str, user_id: str = "") -> None:
    """The classifier saw the thing in the Atelier; if it is gone by now, the question goes to memory as before."""
    try:
        items = await atelier_answer.find_for(user_id, text)
    except AtelierUnavailable:
        await message.answer(CANNOT_LOOK)
        return
    if not items:
        from nexus.handlers.memory import handle_memory_search
        await handle_memory_search(message, {"text": text}, user_id=user_id)
        return
    await message.answer(atelier_answer.render(items), parse_mode="HTML")
