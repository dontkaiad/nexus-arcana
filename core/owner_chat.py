"""core/owner_chat.py — where the bots write to the owner on their own (#633).

The owner signs in with more than one Telegram account and reads messages in one. Every message a bot sends on its own
(a reminder, an alert, a note about what an agent wrote) takes its recipients from `owner_chats`. A reply to a message
does not: it goes to the chat the message came from. Access (`ALLOWED_TELEGRAM_IDS`) is not touched.
"""
from __future__ import annotations

import logging
from typing import Iterable, List

from core.config import config
from core.user_manager import get_user_id

logger = logging.getLogger("core.owner_chat")


async def owner_chats(tg_ids: Iterable[int]) -> List[int]:
    """The same recipients with every account of the owner replaced by `OWNER_NOTIFY_TG_ID`, without repeats.

    Friends, clients and other people stay as they are. The setting is empty or not on the list, or the accounts cannot
    be read: the recipients are returned as they came, a message to both accounts is better than none."""
    ids = list(dict.fromkeys(t for t in tg_ids if t))
    main = config.owner_notify_tg_id
    if not main or main not in config.allowed_ids:
        return ids
    try:
        owner = await get_user_id(main)
        if not owner:
            return ids
        out = [main if t in config.allowed_ids and await get_user_id(t) == owner else t for t in ids]
    except Exception as e:  # noqa: BLE001 — a reminder must not die on a read of the accounts
        logger.warning("owner_chats: accounts not read (%s)", type(e).__name__)
        return ids
    return list(dict.fromkeys(out))


async def owner_chat(tg_id: int) -> int:
    """One recipient through the same rule."""
    chats = await owner_chats([tg_id])
    return chats[0] if chats else tg_id
