"""core/repos/pg_nexus_lists_mcp_repo.py — the inventory an agent reads and adds to over the MCP lists token, and the undo
of an addition (ADR-0061).

What an agent may do is narrow on purpose: read the live inventory and add new things to it. It never changes or deletes a
row the owner made, never touches Shopping or Checklist, never touches Arcana.

An addition runs in one transaction with its journal row (`nexus_lists_mcp_writes`). A thing whose name is already in the
live inventory (case and spaces ignored) is skipped, not doubled. The undo works only on journal rows, once, for UNDO_DAYS:
it removes the rows the addition created, except a row the owner has changed since (its `updated_at` moved): her change
stays.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, insert, select, update

from core.db import get_engine
from core.repos.lists_table import nexus_lists as t
from core.repos.lists_table import nexus_lists_mcp_writes as writes_t

UNDO_DAYS = 7
INVENTORY = "инвентарь"
ARCHIVED = "archived"
NEW_STATUS = "not_started"


def _key(name: str) -> str:
    return " ".join((name or "").split()).casefold()


def _live(user_id: str):
    return (t.c.user_id == user_id, t.c.list_type == INVENTORY, t.c.status != ARCHIVED)


def _plain(row) -> Dict[str, Any]:
    qty = row.quantity
    if qty is not None:
        qty = int(qty) if qty == int(qty) else float(qty)
    return {"id": int(row.id), "name": row.name, "category": row.category or None, "quantity": qty,
            "location": row.location or None, "note": row.note or None}


def inventory(user_id: str, query: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    """The live inventory of the owner, newest first; `query` matches a part of the name."""
    q = select(t.c.id, t.c.name, t.c.category, t.c.quantity, t.c.location, t.c.note).where(*_live(user_id))
    if query:
        q = q.where(t.c.name.ilike(f"%{query}%"))
    q = q.order_by(t.c.created_at.desc(), t.c.id.desc()).limit(limit)
    with get_engine().connect() as c:
        return [_plain(r) for r in c.execute(q).fetchall()]


def add_inventory(user_id: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """New inventory rows from clean values (name, category, quantity, location, note, remind_days).
    → {added: [{id, name}], skipped_existing: [name], write_id: int | None}. Nothing new → no journal row."""
    with get_engine().begin() as c:
        have = {_key(n) for n in c.execute(select(t.c.name).where(*_live(user_id))).scalars()}
        added: List[Dict[str, Any]] = []
        skipped: List[str] = []
        for item in items:
            key = _key(item["name"])
            if key in have:
                skipped.append(item["name"])
                continue
            have.add(key)
            row = c.execute(insert(t).values(
                user_id=user_id, list_type=INVENTORY, status=NEW_STATUS, name=item["name"],
                category=item.get("category") or "", quantity=item.get("quantity"), note=item.get("note") or "",
                location=item.get("location"), remind_days=item.get("remind_days"),
            ).returning(t.c.id, t.c.name)).one()
            added.append({"id": int(row.id), "name": row.name})
        write_id = None
        if added:
            write_id = c.execute(insert(writes_t).values(
                user_id=user_id, action="inventory_add", item_ids=[a["id"] for a in added],
            ).returning(writes_t.c.id)).scalar_one()
        return {"added": added, "skipped_existing": skipped, "write_id": write_id}


def undo(user_id: str, write_id: int, now: Optional[datetime] = None) -> Dict[str, Any]:
    """→ {outcome, action?, ref_id?, removed?, kept?}. outcome: undone (kept counts rows she changed since, they stay),
    already_undone, expired, not_found, changed (she changed every row since: nothing removed, the row stays open),
    gone (none of the rows is there any more; the row is closed all the same)."""
    now = now or datetime.now(timezone.utc)
    with get_engine().begin() as c:
        row = c.execute(select(writes_t).where(writes_t.c.id == write_id, writes_t.c.user_id == user_id)
                        .with_for_update()).first()
        if row is None:
            return {"outcome": "not_found"}
        out = {"action": row.action, "ref_id": int(row.id)}
        if row.undone_at is not None:
            return {"outcome": "already_undone", **out}
        if now - row.created_at > timedelta(days=UNDO_DAYS):
            return {"outcome": "expired", **out}
        ids = list(row.item_ids or [])
        present = c.execute(select(t.c.id, t.c.updated_at).where(t.c.id.in_(ids), t.c.user_id == user_id)
                            .with_for_update()).fetchall()
        untouched = [r.id for r in present if r.updated_at is None or r.updated_at <= row.created_at]
        kept = len(present) - len(untouched)
        if not present:
            outcome = "gone"
        elif not untouched:
            return {"outcome": "changed", "removed": 0, "kept": kept, **out}
        else:
            c.execute(delete(t).where(t.c.id.in_(untouched), t.c.user_id == user_id))
            outcome = "undone"
        c.execute(update(writes_t).where(writes_t.c.id == write_id).values(undone_at=now, updated_at=func.now()))
        return {"outcome": outcome, "removed": len(untouched), "kept": kept, **out}
