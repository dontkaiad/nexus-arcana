"""core/repos/pg_memory_marks_repo.py — the marks of a fact set by the owner's hand: the lock and «offered only to a direct question» (#423).

`locked` is written here and nowhere else except the inheritance on a merge or a replacement (`pg_memory_proposals_repo`, the cleanup, consolidation and final repos):
no write path, import, model or script ever sets it on its own."""
from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import text

from core.db import get_engine


def get_marks(user_id: str, fact_id: int) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        r = c.execute(text("SELECT id, locked, offer_unasked FROM memories WHERE id = :i AND user_id = :u AND NOT is_archived"),
                      {"i": fact_id, "u": user_id}).first()
    return {"id": int(r.id), "locked": bool(r.locked), "offer_unasked": bool(r.offer_unasked)} if r else None


def set_marks(user_id: str, fact_id: int, *, locked: Optional[bool] = None, offer_unasked: Optional[bool] = None) -> Optional[Dict[str, Any]]:
    """Sets what is given; None for the rest means «leave it». → the marks after, or None: no such fact."""
    with get_engine().begin() as c:
        if locked is not None and not c.execute(
                # the hand decides: a lock inherited from a replaced fact is hers from now on (0 on a row that replaces something: never inherited over again)
                text("UPDATE memories SET locked = :v, locked_from = CASE WHEN replaces_id IS NOT NULL THEN 0 ELSE NULL END, updated_at = now() "
                     "WHERE id = :i AND user_id = :u AND NOT is_archived"), {"v": locked, "i": fact_id, "u": user_id}).rowcount:
            return None
        if offer_unasked is not None and not c.execute(
                text("UPDATE memories SET offer_unasked = :v, updated_at = now() WHERE id = :i AND user_id = :u AND NOT is_archived"),
                {"v": offer_unasked, "i": fact_id, "u": user_id}).rowcount:
            return None
    return get_marks(user_id, fact_id)
