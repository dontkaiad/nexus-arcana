"""core/repos/pg_memory_marks_repo.py — the marks of a fact set by the owner's hand: its audience and «offered only to a direct question» (#423)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import text

from core.db import get_engine


def get_marks(user_id: str, fact_id: int) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        r = c.execute(text("SELECT m.id, a.code AS audience, m.offer_unasked FROM memories m LEFT JOIN memory_audiences a ON a.id = m.audience_id "
                           "WHERE m.id = :i AND m.user_id = :u AND NOT m.is_archived"), {"i": fact_id, "u": user_id}).first()
    return {"id": int(r.id), "audience": r.audience, "offer_unasked": bool(r.offer_unasked)} if r else None


def set_marks(user_id: str, fact_id: int, *, audience: Optional[str] = None, offer_unasked: Optional[bool] = None) -> Optional[Dict[str, Any]]:
    """Sets what is given; None for the rest means «leave it». → the marks after, or None: no such fact, or an unknown audience."""
    with get_engine().begin() as c:
        if audience is not None:
            if not c.execute(text("SELECT 1 FROM memory_audiences WHERE code = :c"), {"c": audience}).first():
                return None
            if not c.execute(text("UPDATE memories SET audience_id = (SELECT id FROM memory_audiences WHERE code = :c), updated_at = now() "
                                  "WHERE id = :i AND user_id = :u AND NOT is_archived"), {"c": audience, "i": fact_id, "u": user_id}).rowcount:
                return None
        if offer_unasked is not None:
            if not c.execute(text("UPDATE memories SET offer_unasked = :o, updated_at = now() WHERE id = :i AND user_id = :u AND NOT is_archived"),
                             {"o": offer_unasked, "i": fact_id, "u": user_id}).rowcount:
                return None
    return get_marks(user_id, fact_id)
