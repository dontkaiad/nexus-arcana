"""core/repos/pg_memory_placement_repo.py — the facts that only get a section, applied as one batch (#424).

A fact whose text, subject and meaning stay the same needs no review card: the section is set for the whole set at once, after
a dump, and one command puts every fact back. A fact that changed since the model read it (its `mark`), is archived, or
already has another section is left alone and counted."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Sequence

from sqlalchemy import text

from core.db import get_engine
from core.memory_cleanup import MARK_SQL


def apply(user_id: str, items: Sequence[Dict[str, Any]], model: str) -> Dict[str, Any]:
    """`items`: [{id, section_id, mark}]. → {batch, applied, skipped}. Review status and text are never touched."""
    with get_engine().begin() as c:
        by_id = {i["id"]: i for i in items}
        rows = c.execute(text(
            f"SELECT m.id, m.section_id, {MARK_SQL} AS mark FROM memories m WHERE m.id = ANY(:i) AND m.user_id = :u "
            "AND NOT m.is_archived AND m.is_current IS NOT FALSE FOR UPDATE"), {"i": list(by_id), "u": user_id}).all()
        done = [{"id": r.id, "section_id": by_id[r.id]["section_id"], "was_section_id": r.section_id}
                for r in rows if r.mark == by_id[r.id]["mark"] and r.section_id != by_id[r.id]["section_id"]]
        batch = None
        if done:
            batch = c.execute(text("INSERT INTO memory_placement_batches (user_id, model, items) "
                                   "VALUES (:u, :m, CAST(:j AS jsonb)) RETURNING id"),
                              {"u": user_id, "m": model, "j": json.dumps(done)}).scalar_one()
            for item in done:
                c.execute(text("UPDATE memories SET section_id = :s, updated_at = now() WHERE id = :i AND user_id = :u"),
                          {"s": item["section_id"], "i": item["id"], "u": user_id})
    return {"batch": batch, "applied": len(done), "skipped": len(by_id) - len(done)}


def undo(user_id: str, batch_id: int) -> Dict[str, int]:
    """Puts every fact of the batch back to the section it had; a fact whose section was changed by hand since then stays."""
    with get_engine().begin() as c:
        batch = c.execute(text("SELECT * FROM memory_placement_batches WHERE id = :b AND user_id = :u FOR UPDATE"),
                          {"b": batch_id, "u": user_id}).first()
        if batch is None or not isinstance(batch.items, list):      # a batch of the final consolidation is undone elsewhere
            raise LookupError("not_found")
        if batch.status != "applied":
            raise ValueError("already_undone")
        back = 0
        for item in batch.items:
            back += c.execute(text("UPDATE memories SET section_id = :was, updated_at = now() WHERE id = :i AND user_id = :u "
                                   "AND section_id IS NOT DISTINCT FROM :now"),
                              {"was": item["was_section_id"], "i": item["id"], "u": user_id, "now": item["section_id"]}).rowcount
        c.execute(text("UPDATE memory_placement_batches SET status = 'undone', undone_at = now() WHERE id = :b"), {"b": batch_id})
    return {"restored": back, "left": len(batch.items) - back}


def batches(user_id: str) -> List[Dict[str, Any]]:
    with get_engine().connect() as c:
        return [{"id": r.id, "status": r.status, "facts": len(r.items) if isinstance(r.items, list) else len(r.items["before"]),
                 "created_at": r.created_at.isoformat()}
                for r in c.execute(text("SELECT id, status, items, created_at FROM memory_placement_batches "
                                        "WHERE user_id = :u ORDER BY id"), {"u": user_id})]
