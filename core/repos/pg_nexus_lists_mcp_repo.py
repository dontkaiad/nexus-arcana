"""core/repos/pg_nexus_lists_mcp_repo.py — the inventory an agent reads and adds to over the MCP lists token, and the undo
of an addition (ADR-0061).

What an agent may do is narrow on purpose: read the live inventory and add new things to it. It never changes or deletes a
row the owner made and never touches Checklist (Shopping and Arcana: see #461 and #445 below).

An addition runs in one transaction with its journal row (`nexus_lists_mcp_writes`). A thing whose name is already in the
live inventory (case and spaces ignored) is skipped, not doubled. The undo works only on journal rows, once, for UNDO_DAYS:
it removes the rows the addition created, except a row the owner has changed since (its `updated_at` moved): her change
stays.

#445 adds the Arcana inventory (`arcana_inventory`, the practice tab) under the practice token, in the same shape: read the
live practice inventory (barter left out: it names sessions and rituals), add new rows, undo an addition. The journal row's
`action` says which table its ids belong to; each token undoes only its own actions.

#461 adds Shopping (`nexus_lists`, `list_type = покупки`) under the lists token: read the open shopping list (not bought,
not archived) and add new rows to it, with the same journal and undo. Bought or archived rows never count as a duplicate.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, insert, select, update

from core.db import get_engine
from core.repos.lists_table import arcana_inventory as arcana_t
from core.repos.lists_table import nexus_lists as t
from core.repos.lists_table import nexus_lists_mcp_writes as writes_t

UNDO_DAYS = 7
INVENTORY = "инвентарь"
ARCHIVED = "archived"
NEW_STATUS = "not_started"
BARTER = "🔄 Бартер"
SHOPPING = "покупки"
DONE = "done"
NEXUS_ADD, ARCANA_ADD, SHOPPING_ADD = "inventory_add", "arcana_inventory_add", "shopping_add"
_TABLE = {NEXUS_ADD: t, ARCANA_ADD: arcana_t, SHOPPING_ADD: t}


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


def _arcana_live(user_id: str):
    return (arcana_t.c.user_id == user_id, arcana_t.c.list_type == INVENTORY, arcana_t.c.status != ARCHIVED,
            arcana_t.c.category != BARTER)


def _arcana_plain(row) -> Dict[str, Any]:
    qty = row.quantity
    if qty is not None:
        qty = int(qty) if qty == int(qty) else float(qty)
    return {"id": int(row.id), "name": row.name, "category": row.category or None, "quantity": qty,
            "note": row.note or None, "expires_at": row.expires_at.isoformat() if row.expires_at else None}


def arcana_inventory(user_id: str, query: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    """The live Arcana inventory of the owner (no barter), newest first; `query` matches a part of the name."""
    a = arcana_t
    q = select(a.c.id, a.c.name, a.c.category, a.c.quantity, a.c.note, a.c.expires_at).where(*_arcana_live(user_id))
    if query:
        q = q.where(a.c.name.ilike(f"%{query}%"))
    q = q.order_by(a.c.created_at.desc(), a.c.id.desc()).limit(limit)
    with get_engine().connect() as c:
        return [_arcana_plain(r) for r in c.execute(q).fetchall()]


def add_arcana_inventory(user_id: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """New Arcana inventory rows from clean values (name, category, quantity, note, expires_at, remind_days); the same
    answer and journal as `add_inventory`."""
    with get_engine().begin() as c:
        have = {_key(n) for n in c.execute(select(arcana_t.c.name).where(*_arcana_live(user_id))).scalars()}
        added: List[Dict[str, Any]] = []
        skipped: List[str] = []
        for item in items:
            key = _key(item["name"])
            if key in have:
                skipped.append(item["name"])
                continue
            have.add(key)
            row = c.execute(insert(arcana_t).values(
                user_id=user_id, list_type=INVENTORY, status=NEW_STATUS, name=item["name"],
                category=item.get("category") or "", quantity=item.get("quantity"), note=item.get("note") or "",
                expires_at=item.get("expires_at"), remind_days=item.get("remind_days"),
            ).returning(arcana_t.c.id, arcana_t.c.name)).one()
            added.append({"id": int(row.id), "name": row.name})
        write_id = None
        if added:
            write_id = c.execute(insert(writes_t).values(
                user_id=user_id, action=ARCANA_ADD, item_ids=[a["id"] for a in added],
            ).returning(writes_t.c.id)).scalar_one()
        return {"added": added, "skipped_existing": skipped, "write_id": write_id}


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
                user_id=user_id, action=NEXUS_ADD, item_ids=[a["id"] for a in added], item_names=[a["name"] for a in added],
            ).returning(writes_t.c.id)).scalar_one()
        return {"added": added, "skipped_existing": skipped, "write_id": write_id}


def _shop_open(user_id: str):
    return (t.c.user_id == user_id, t.c.list_type == SHOPPING, t.c.status.notin_((DONE, ARCHIVED)))


def shopping(user_id: str, query: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    """The open shopping list of the owner (not bought, not archived), newest first; `query` matches a part of the name."""
    q = select(t.c.id, t.c.name, t.c.category, t.c.quantity, t.c.note, t.c.priority).where(*_shop_open(user_id))
    if query:
        q = q.where(t.c.name.ilike(f"%{query}%"))
    q = q.order_by(t.c.created_at.desc(), t.c.id.desc()).limit(limit)
    with get_engine().connect() as c:
        out = []
        for r in c.execute(q).fetchall():
            qty = r.quantity
            if qty is not None:
                qty = int(qty) if qty == int(qty) else float(qty)
            out.append({"id": int(r.id), "name": r.name, "category": r.category or None, "quantity": qty,
                        "note": r.note or None, "priority": r.priority or None})
        return out


def _group_spelling(c, user_id: str, group: str) -> str:
    """A group she already has keeps its spelling: «Косметичка» and «косметичка» are one."""
    if not group:
        return ""
    known = c.execute(select(t.c.group_name).where(*_shop_open(user_id), func.lower(t.c.group_name) == _key(group))
                      .order_by(t.c.id.desc()).limit(1)).scalar_one_or_none()
    return known or group


def add_shopping(user_id: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """New shopping rows from clean values (name, category, quantity, note, priority, group, price_plan); the same answer
    and journal as `add_inventory`. A name already on the open list is skipped."""
    with get_engine().begin() as c:
        have = {_key(n) for n in c.execute(select(t.c.name).where(*_shop_open(user_id))).scalars()}
        added: List[Dict[str, Any]] = []
        skipped: List[str] = []
        for item in items:
            key = _key(item["name"])
            if key in have:
                skipped.append(item["name"])
                continue
            have.add(key)
            row = c.execute(insert(t).values(
                user_id=user_id, list_type=SHOPPING, status=NEW_STATUS, name=item["name"],
                category=item.get("category") or "", quantity=item.get("quantity"), note=item.get("note") or "",
                priority=item.get("priority") or "",
                group_name=_group_spelling(c, user_id, item.get("group") or ""), price_plan=item.get("price_plan"),
            ).returning(t.c.id, t.c.name)).one()
            added.append({"id": int(row.id), "name": row.name})
        write_id = None
        if added:
            write_id = c.execute(insert(writes_t).values(
                user_id=user_id, action=SHOPPING_ADD, item_ids=[a["id"] for a in added], item_names=[a["name"] for a in added],
            ).returning(writes_t.c.id)).scalar_one()
        return {"added": added, "skipped_existing": skipped, "write_id": write_id}


def undo(user_id: str, write_id: int, now: Optional[datetime] = None,
         actions: Optional[tuple] = None) -> Dict[str, Any]:
    """→ {outcome, action?, ref_id?, removed?, kept?}. outcome: undone (kept counts rows she changed since, they stay),
    already_undone, expired, not_found, changed (she changed every row since: nothing removed, the row stays open),
    gone (none of the rows is there any more; the row is closed all the same). `actions`: the journal actions this caller
    may undo (a token undoes only its own); None (the owner's button) means any."""
    now = now or datetime.now(timezone.utc)
    with get_engine().begin() as c:
        row = c.execute(select(writes_t).where(writes_t.c.id == write_id, writes_t.c.user_id == user_id)
                        .with_for_update()).first()
        if row is None or (actions is not None and row.action not in actions):
            return {"outcome": "not_found"}
        table = _TABLE[row.action]                # the table this addition wrote to
        out = {"action": row.action, "ref_id": int(row.id)}
        if row.undone_at is not None:
            return {"outcome": "already_undone", **out}
        if now - row.created_at > timedelta(days=UNDO_DAYS):
            return {"outcome": "expired", **out}
        ids = list(row.item_ids or [])
        present = c.execute(select(table.c.id, table.c.updated_at)
                            .where(table.c.id.in_(ids), table.c.user_id == user_id)
                            .with_for_update()).fetchall()
        untouched = [r.id for r in present if r.updated_at is None or r.updated_at <= row.created_at]
        kept = len(present) - len(untouched)
        if not present:
            outcome = "gone"
        elif not untouched:
            return {"outcome": "changed", "removed": 0, "kept": kept, **out}
        else:
            c.execute(delete(table).where(table.c.id.in_(untouched), table.c.user_id == user_id))
            outcome = "undone"
        c.execute(update(writes_t).where(writes_t.c.id == write_id).values(undone_at=now, updated_at=func.now()))
        return {"outcome": outcome, "removed": len(untouched), "kept": kept, **out}


def journal(user_id: str, before_id: Optional[int], limit: int) -> List[Dict[str, Any]]:
    """The owner's additions to her Nexus lists, newest first (#495); Arcana's inventory is left out here, on the server.
    Each row also says what is left of it: names of the live rows, how many are there and how many she has not touched."""
    w = writes_t
    out: List[Dict[str, Any]] = []
    with get_engine().connect() as c:
        rows = c.execute(select(w).where(w.c.user_id == user_id, w.c.action.in_((NEXUS_ADD, SHOPPING_ADD)),
                                         w.c.id < (before_id or 2 ** 62)).order_by(w.c.id.desc()).limit(limit)).fetchall()
        for row in rows:
            live = c.execute(select(t.c.name, t.c.updated_at).where(t.c.id.in_(list(row.item_ids)), t.c.user_id == user_id)
                             .order_by(t.c.id)).fetchall()
            out.append({"id": int(row.id), "action": row.action, "created_at": row.created_at, "undone_at": row.undone_at,
                        "names": list(row.item_names) if row.item_names else [r.name for r in live],
                        "count": len(row.item_ids), "present": len(live),
                        "untouched": sum(r.updated_at is None or r.updated_at <= row.created_at for r in live)})
    return out


def last_category(user_id: str, name: str) -> Optional[str]:
    """The category this thing had the last time it was on a list: code chooses a category without asking a model."""
    with get_engine().connect() as c:
        return c.execute(select(t.c.category).where(
            t.c.user_id == user_id, func.lower(t.c.name) == _key(name), t.c.category != "")
            .order_by(t.c.id.desc()).limit(1)).scalar_one_or_none()
