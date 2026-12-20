"""core/repos/pg_obraz_mcp_repo.py — wardrobe changes an agent makes over the MCP write token, and their undo (#414).

Each action runs in one transaction with its journal row (`obraz_mcp_writes`): the change goes through the same validation as
the Atelier (`pg_obraz_repo`), and the row keeps what the undo puts back. What an agent may do is narrow on purpose: add a
thing to the wishlist, change a plan target or count a thing towards it, add a look, set an owned thing's condition. It never
deletes, never creates an owned thing and never pays.

The undo works only on journal rows, once, for UNDO_DAYS. It puts back exactly what was there: a new row goes, a changed
row gets its old values. A wishlist thing that has since been bought or changed by hand is not removed (`changed`).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, insert, select, update

from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import (
    obraz_items as items_t,
    obraz_looks as looks_t,
    obraz_mcp_writes as writes_t,
    obraz_target_links as links_t,
    obraz_targets as targets_t,
)

UNDO_DAYS = 7
AGENT_TRUST = "ai_generated"
_TARGET_FIELDS = ("category", "spec", "target_qty", "note", "type", "source_id", "trust", "import_key", "attrs")
_ITEM_FIELDS = ("condition", "sale_price", "sale_currency", "sale_where")
_LINK_FIELDS = ("qty", "manual", "excluded", "position")


def _plain(value: Any) -> Any:
    """For the JSONB snapshot: money as a string, so the undo puts back the exact amount."""
    return str(value) if isinstance(value, Decimal) else value


def _journal(c, user_id: str, action: str, ref_id: int, before: Optional[Dict[str, Any]] = None,
             item_id: Optional[int] = None) -> int:
    return c.execute(insert(writes_t).values(
        user_id=user_id, action=action, ref_id=ref_id, item_id=item_id,
        before=None if before is None else {k: _plain(v) for k, v in before.items()},
    ).returning(writes_t.c.id)).scalar_one()


# ── actions ──────────────────────────────────────────────────────────────────

def add_wishlist(user_id: str, values: Dict[str, Any], link: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A wanted thing, marked as the agent's (trust ai_generated), with its shop link if given. → {item, write_id}."""
    with get_engine().begin() as c:
        item = repo.create_item(user_id, {**values, "state": "wishlist", "trust": AGENT_TRUST}, conn=c)
        if link:
            repo.add_link(user_id, item["id"], {**link, "trust": AGENT_TRUST}, conn=c)
        return {"item": item, "write_id": _journal(c, user_id, "wishlist_add", item["id"])}


def change_target(user_id: str, target_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Quantity, spec or note of a live plan target. None when there is no such target of the owner."""
    with get_engine().begin() as c:
        before = c.execute(select(targets_t).where(targets_t.c.id == target_id, targets_t.c.user_id == user_id,
                                                   targets_t.c.removed_at.is_(None)).with_for_update()).first()
        if before is None:
            return None
        target = repo.update_target(user_id, target_id, values, conn=c)
        snapshot = {k: before._mapping[k] for k in _TARGET_FIELDS}
        return {"target": target, "write_id": _journal(c, user_id, "target_change", target_id, snapshot)}


def count_towards_target(user_id: str, target_id: int, item_id: int, qty: Optional[int] = None) -> Dict[str, Any]:
    """Count a thing towards a target as a hand link would. The undo puts back the link as it was, or removes it."""
    with get_engine().begin() as c:
        old = c.execute(select(links_t).where(links_t.c.user_id == user_id, links_t.c.target_id == target_id,
                                              links_t.c.item_id == item_id)).first()
        repo.link_target_item(user_id, target_id, item_id, qty, conn=c)
        snapshot = None if old is None else {k: old._mapping[k] for k in _LINK_FIELDS}
        target = c.execute(select(targets_t.c.category, targets_t.c.spec).where(targets_t.c.id == target_id)).one()
        name = c.execute(select(items_t.c.name).where(items_t.c.id == item_id)).scalar_one()
        return {"target": dict(target._mapping), "item_name": name,
                "write_id": _journal(c, user_id, "target_count", target_id, snapshot, item_id=item_id)}


def add_look(user_id: str, values: Dict[str, Any], entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    with get_engine().begin() as c:
        look = repo.create_look(user_id, {**values, "trust": AGENT_TRUST}, entries, conn=c)
        return {"look": look, "write_id": _journal(c, user_id, "look_add", look["id"])}


def set_condition(user_id: str, item_id: int, values: Dict[str, Any]) -> Dict[str, Any]:
    """An owned thing's condition (and, for «selling», price and place). Raises NotFound for another owner's thing and
    ValueError("not owned") for a wanted or archived one."""
    with get_engine().begin() as c:
        before = c.execute(select(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            raise repo.NotFound("item")
        if before.state != "owned":
            raise ValueError("not owned")
        item = repo.update_item(user_id, item_id, values, conn=c)
        snapshot = {k: before._mapping[k] for k in _ITEM_FIELDS}
        return {"item": item, "write_id": _journal(c, user_id, "condition_set", item_id, snapshot)}


# ── undo ─────────────────────────────────────────────────────────────────────

def _put_back_item(c, user_id: str, row) -> str:
    before = dict(row.before)
    if before.get("sale_price") is not None:
        before["sale_price"] = Decimal(before["sale_price"])
    done = c.execute(update(items_t).where(items_t.c.id == row.ref_id, items_t.c.user_id == user_id)
                     .values(**before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _drop_wishlist(c, user_id: str, row) -> str:
    item = c.execute(select(items_t.c.state).where(items_t.c.id == row.ref_id, items_t.c.user_id == user_id)).first()
    if item is None:
        return "gone"
    if item.state != "wishlist":              # bought or moved by hand since: her change stays
        return "changed"
    c.execute(delete(items_t).where(items_t.c.id == row.ref_id, items_t.c.user_id == user_id))
    return "undone"


def _put_back_target(c, user_id: str, row) -> str:
    done = c.execute(update(targets_t).where(targets_t.c.id == row.ref_id, targets_t.c.user_id == user_id)
                     .values(**row.before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _put_back_link(c, user_id: str, row) -> str:
    where = (links_t.c.user_id == user_id, links_t.c.target_id == row.ref_id, links_t.c.item_id == row.item_id)
    if row.before is None:
        done = c.execute(delete(links_t).where(*where)).rowcount
    else:
        done = c.execute(update(links_t).where(*where).values(**row.before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _drop_look(c, user_id: str, row) -> str:
    done = c.execute(delete(looks_t).where(looks_t.c.id == row.ref_id, looks_t.c.user_id == user_id)).rowcount
    return "undone" if done else "gone"


_UNDO = {"wishlist_add": _drop_wishlist, "target_change": _put_back_target, "target_count": _put_back_link,
         "look_add": _drop_look, "condition_set": _put_back_item}


def undo(user_id: str, write_id: int, now: Optional[datetime] = None) -> Dict[str, Any]:
    """→ {outcome, action?, ref_id?}. outcome: undone, already_undone, expired, not_found, changed (her own change since
    stays), gone (the record is no longer there; the row is closed all the same)."""
    now = now or datetime.now(timezone.utc)
    with get_engine().begin() as c:
        row = c.execute(select(writes_t).where(writes_t.c.id == write_id, writes_t.c.user_id == user_id)
                        .with_for_update()).first()
        if row is None:
            return {"outcome": "not_found"}
        out = {"action": row.action, "ref_id": row.ref_id}
        if row.undone_at is not None:
            return {"outcome": "already_undone", **out}
        if now - row.created_at > timedelta(days=UNDO_DAYS):
            return {"outcome": "expired", **out}
        outcome = _UNDO[row.action](c, user_id, row)
        if outcome != "changed":
            c.execute(update(writes_t).where(writes_t.c.id == write_id).values(undone_at=now, updated_at=func.now()))
        return {"outcome": outcome, **out}
