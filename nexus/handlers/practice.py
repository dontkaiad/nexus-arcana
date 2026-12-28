"""The door of Arcana's business: asked before the inbox, the agent and the old path, so no model and no log gets the
words (nexus/practice.py)."""
from __future__ import annotations

import logging

from core.preprocess import client_names
from nexus import practice
from nexus.handlers.inbox import _question_open

logger = logging.getLogger("nexus.practice")


async def sent_to_arcana(msg, text: str, user_id: str) -> bool:
    """True when the message was answered here: the caller does nothing more with it."""
    try:
        if not text or text.startswith("/") or _question_open(msg.from_user.id, text):
            return False
        names = await client_names(user_id) if practice.needs_names(text) else []
        said = practice.verdict(text, names)
        if not said:
            return False
    except Exception as e:  # noqa: BLE001 — the message goes on its usual way; its words are not logged
        logger.warning("practice check failed (%s)", type(e).__name__)
        return False
    await msg.answer(said, parse_mode="HTML", disable_web_page_preview=True)
    return True
