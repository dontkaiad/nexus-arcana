"""zarya/history.py — short conversation memory (#498, ADR-0065).

One history per (chat, person, role) in core/pending_kv.py: the last LIMIT lines of both sides, each line lives TTL
seconds. A change of role starts an empty history, so nothing said to a friend or to Kai survives a lost grant.
The text is never logged.
"""
from __future__ import annotations

import time
from datetime import date
from typing import List, Optional

from core import pending_kv

LIMIT = 8
TTL = 30 * 60
_MAX_CHARS = 300


def _kind(chat_id: int, role: str) -> str:
    return f"zarya_hist:{chat_id}:{role}"


def recent(chat_id, user_id, role: str) -> List[dict]:
    """Lines younger than TTL, oldest first."""
    if not isinstance(chat_id, int) or not isinstance(user_id, int):
        return []
    state = pending_kv.get(user_id, _kind(chat_id, role), ttl=TTL) or {}
    edge = time.time() - TTL
    return [x for x in state.get("lines") or [] if x.get("ts", 0) >= edge]


def add(chat_id, user_id, role: str, who: str, text: str, *, message_id: Optional[int] = None,
        topic: str = "", day: Optional[date] = None) -> None:
    """who: "user" | "zarya". A user message with an already stored message_id is not stored twice.
    topic ("slots" / "agenda") marks a line of something shown; day=None there means "the general list"."""
    if not isinstance(chat_id, int) or not isinstance(user_id, int):
        return
    text = " ".join((text or "").split())[:_MAX_CHARS]
    if not text:
        return
    lines = recent(chat_id, user_id, role)
    if message_id is not None and any(x.get("mid") == message_id for x in lines):
        return
    line = {"who": who, "text": text, "ts": time.time()}
    if message_id is not None:
        line["mid"] = message_id
    if topic:
        line["topic"] = topic
        line["day"] = day.isoformat() if day else None
    pending_kv.save(user_id, _kind(chat_id, role), {"lines": (lines + [line])[-LIMIT:]}, ttl=TTL)


def last_day(chat_id, user_id, role: str, topic: str) -> Optional[date]:
    """The day of the last thing shown on this topic; None if it was not about one day."""
    for line in reversed(recent(chat_id, user_id, role)):
        if line.get("topic") == topic:
            return date.fromisoformat(line["day"]) if line.get("day") else None
    return None
