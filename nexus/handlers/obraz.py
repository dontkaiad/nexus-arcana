"""nexus/handlers/obraz.py — a question about one's own things, answered from the Atelier (core.obraz_answer)."""
from __future__ import annotations

from aiogram.types import Message

from core import obraz_answer


async def handle_obraz_question(message: Message, text: str, user_id: str = "") -> None:
    """The classifier saw the thing in the Atelier; if it is gone by now, the question goes to memory as before."""
    items = await obraz_answer.find_for(user_id, text)
    if not items:
        from nexus.handlers.memory import handle_memory_search
        await handle_memory_search(message, {"text": text}, user_id=user_id)
        return
    await message.answer(obraz_answer.render(items), parse_mode="HTML")
