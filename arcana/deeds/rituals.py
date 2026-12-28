"""Rituals of the practice: draft, save, «сбылось / не сбылось», write consumables off, take a write back (ADR-0083).

A draft writes nothing: the caller shows it and saves only after a confirmation. Money of a ritual is not an action
here: a ritual that carries money is taken back by hand, not by «Вернуть».
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from arcana.repos import pg_practice_journal as journal
from arcana.repos.pg_clients_repo import PgClientsRepo
from arcana.repos.pg_rituals_repo import PgRitualsRepo
from core.list_manager import inventory_update
from core.repos.pg_nexus_lists_repo import PgArcanaInventoryRepo

logger = logging.getLogger("arcana.deeds.rituals")
_repo = PgRitualsRepo()
_clients = PgClientsRepo()
_stock = PgArcanaInventoryRepo()

SAVED, ALREADY, NO_OWNER, NO_CLIENT, EMPTY, FAILED = "saved", "already", "no_owner", "no_client", "empty", "failed"
_STOCK_BOT = "🌒 Arcana"
_STOCK_COLUMNS = ("quantity", "status_id", "status")


@dataclass
class Draft:
    outcome: str                                    # SAVED here means «ready to save»
    fields: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Saved:
    outcome: str
    ritual: Any = None
    write_id: int = 0                               # in the journal; 0: nothing to take back


@dataclass
class WrittenOff:
    outcome: str                                    # SAVED · ALREADY (or the ritual is gone) · NO_OWNER
    notes: List[str] = field(default_factory=list)
    writes: Tuple[int, ...] = ()                    # journal ids


async def draft(user_id: str, **fields: Any) -> Draft:
    """The fields of `PgRitualsRepo.create`. Checked, not written."""
    if not user_id:
        return Draft(NO_OWNER)
    if not (fields.get("name") or "").strip():
        return Draft(EMPTY)
    if fields.get("client_id") and await _clients.find_by_id(fields["client_id"], user_id=user_id) is None:
        return Draft(NO_CLIENT)
    return Draft(SAVED, fields)


async def save(*, user_id: str, **fields: Any) -> Saved:
    """The same ritual of the same owner on the same day is not written twice."""
    if not user_id:
        return Saved(NO_OWNER)
    found = await _repo.record(user_id=user_id, **fields)
    if found is None:
        return Saved(FAILED)
    ritual, write_id = found
    if not write_id:
        return Saved(ALREADY, ritual)
    has_money = fields.get("amount") or fields.get("paid") or fields.get("payment_source")
    return Saved(SAVED, ritual, 0 if has_money else write_id)


async def link_work(user_id: str, ritual_id: str, client_id: str, title: str) -> Tuple[Optional[str], bool]:
    """Close the client's open work of a ritual, or make a done one; a made one is remembered for «Вернуть»."""
    from core.work_relation import link_practice_record
    work_id, created = await link_practice_record("ritual", ritual_id, client_id, "✨ Ритуал", title, user_id)
    if work_id and created:
        await _repo.note_work(ritual_id, work_id, user_id)
    return work_id, created


async def verdict(user_id: str, ritual_id: str, code: str) -> Tuple[bool, int]:
    """«сбылось / не сбылось». (saved, write_id); 0: it already said so."""
    if not user_id:
        return False, 0
    before = await journal.snapshot("rituals", ritual_id, user_id)
    if not await _repo.set_result(ritual_id, code, user_id):    # only the owner's ritual is written
        return False, 0
    if before is None:
        return True, 0
    return True, await journal.changed(user_id, "ritual_verdict", "rituals", ritual_id, before, ("outcome_id",))


async def write_off(user_id: str, rows: List[dict], ritual_id: str = "") -> WrittenOff:
    """Take the confirmed consumables out of the stock: `rows` of the preview. Once per ritual."""
    if not user_id:
        return WrittenOff(NO_OWNER)
    found = [r for r in rows if r["found"]]
    if ritual_id and found and not await _repo.claim_writeoff(ritual_id, user_id):
        return WrittenOff(ALREADY)
    try:
        notes, writes = await _take_from_stock(user_id, rows, ritual_id)
    except Exception:
        if ritual_id and found:
            await _repo.unclaim_writeoff(ritual_id, user_id)        # the quantities are absolute: press again
        raise
    return WrittenOff(SAVED, notes, tuple(writes))


async def _take_from_stock(user_id: str, rows: List[dict], ritual_id: str) -> Tuple[List[str], List[int]]:
    notes, writes = [], []
    for r in rows:
        if not r["found"]:
            notes.append(f"{r['name']}: добавь в инвентарь")
            continue
        left = float(r.get("after") or 0)
        items = await _stock.search(r["inventory_name"], user_id=user_id, page_size=5)
        item_id = str(items[0].id) if items else ""                 # the one inventory_update takes
        before = await journal.snapshot("arcana_inventory", item_id, user_id)
        res = await inventory_update(r["inventory_name"], int(left) if left.is_integer() else left, _STOCK_BOT, user_id)
        if res.get("error"):
            notes.append(f"{r['name']}: ошибка ({res['error']})")
            continue
        if before is not None:
            write_id = await journal.changed(user_id, "ritual_writeoff", "arcana_inventory", item_id, before,
                                             _STOCK_COLUMNS, extra={"ritual": ritual_id or ""})
            if write_id:
                writes.append(write_id)
        needed = f"{float(r['needed'] or 0):g}"
        notes.append(f"{r['name']}: закончился" if res.get("archived")
                     else f"{r['name']}: −{needed}{r.get('unit') or ''} (осталось {left:g})")
    return notes, writes


async def undo_save(user_id: str, write_id: int) -> str:
    if not user_id:
        return journal.NOT_FOUND
    # linking a work and a photo come after the save and are not an edit
    return (await journal.undo_add(write_id, user_id, "ritual_add", "rituals", _repo.remove_in,
                                   ignore=("updated_at", "work_id", "photo_url")))[0]


async def undo_verdict(user_id: str, write_id: int) -> str:
    return (await journal.undo_change(write_id, user_id, "ritual_verdict", "rituals"))[0] if user_id else journal.NOT_FOUND


async def undo_write_off(user_id: str, first: int, last: int) -> str:
    """Put back what one write-off took (journal ids first..last). 'partial': some were changed since and stay."""
    outcomes, ritual_id = [], ""
    for write_id in range(int(first), min(int(last), int(first) + 50) + 1):
        if not user_id:
            break
        outcome, _, after = await journal.undo_change(write_id, user_id, "ritual_writeoff", "arcana_inventory")
        outcomes.append(outcome)
        if outcome == journal.UNDONE:
            ritual_id = after.get("ritual") or ritual_id
    if ritual_id and journal.CHANGED not in outcomes:     # something stays written off: not to be taken twice
        await _repo.unclaim_writeoff(ritual_id, user_id)
    if journal.UNDONE in outcomes and journal.CHANGED in outcomes:
        return "partial"
    for wanted in (journal.UNDONE, journal.CHANGED, journal.ALREADY_UNDONE, journal.EXPIRED):
        if wanted in outcomes:
            return wanted
    return journal.NOT_FOUND
