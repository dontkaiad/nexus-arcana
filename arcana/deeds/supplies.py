"""Purchases and stock of the practice: add, take back (ADR-0083). Both are rows of arcana_inventory."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List

from arcana.repos import pg_practice_journal as journal
from core import list_manager
from core.repos.pg_nexus_lists_repo import PgArcanaInventoryRepo

_repo = PgArcanaInventoryRepo()

PURCHASES, STOCK = "🛒 Покупки", "📦 Инвентарь"
RECORDED, ALREADY = "recorded", "already"


@dataclass
class Added:
    outcome: str
    item_id: str
    name: str
    category: str
    write_id: int = 0           # in the journal; 0: the same open item was there already


async def add(user_id: str, list_type: str, items: list) -> List[Added]:
    """Add purchases or stock of the practice. The same open item of the same owner is not added twice.
    Nobody, or a list that is neither: nothing."""
    if not user_id or list_type not in (PURCHASES, STOCK):
        return []
    fields = [list_manager.arcana_item_fields(item, list_type) for item in items if (item.get("name") or "").strip()]
    if not fields:
        return []
    found = await _repo.record(user_id, fields)
    return [Added(RECORDED if write_id else ALREADY, item_id, f["name"], f["category"], write_id)
            for f, (item_id, write_id) in zip(fields, found)]


async def undo(user_id: str, first: int, last: int) -> str:
    """Take back what one message added (its journal ids lie between `first` and `last`). An item taken back is archived.
    'undone' · 'partial' (some were edited since and stay) · else 'already_undone' · 'changed' · 'expired' · 'not_found'."""
    outcomes = []
    for write_id in range(int(first), min(int(last), int(first) + 50) + 1):
        outcome, _, _ = await journal.undo_add(write_id, user_id, "supply_add", "arcana_inventory", _repo.archive_in,
                                               ignore=("updated_at", "expires_at")) if user_id else (journal.NOT_FOUND, 0, {})
        outcomes.append(outcome)
    if journal.UNDONE in outcomes and journal.CHANGED in outcomes:
        return "partial"
    for wanted in (journal.UNDONE, journal.CHANGED, journal.ALREADY_UNDONE, journal.EXPIRED):
        if wanted in outcomes:
            return wanted
    return journal.NOT_FOUND
