"""One «Вернуть» for every action of the practice: the kind and the reference of what was written → what became of it.

It stands over the doors, so it stays when a door becomes a client of the Arcana API. The reference is a string a
journal of the agent can keep: the number of the write, or «first:last» for what one message wrote in several rows."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

from core.arcana_gate import clients, gateway, rituals, sessions, supplies, works

UNDONE, ALREADY_UNDONE, NOT_FOUND, EXPIRED, CHANGED, PARTIAL = (
    "undone", "already_undone", "not_found", "expired", "changed", "partial")   # partial: a part was changed since and stays


@dataclass
class Taken:
    outcome: str
    rows: List[str] = field(default_factory=list)     # ids of the card or of the removed readings, for the caller's caches


async def _grimoire(user_id: str, number: int) -> str:
    return await gateway().grimoire_undo(user_id, number)


_ONE = {"grimoire": lambda: _grimoire, "work": lambda: works.undo, "ritual": lambda: rituals.undo_save,
        "ritual_verdict": lambda: rituals.undo_verdict, "reading_verdict": lambda: sessions.undo_verdict}
_SPAN = {"supplies": lambda: supplies.undo, "write_off": lambda: rituals.undo_write_off}
KINDS = frozenset(_ONE) | frozenset(_SPAN) | {"client", "reading"}


def ref(*write_ids: int) -> str:
    """The reference of one write, or of the span of several."""
    return str(write_ids[0]) if len(write_ids) == 1 else f"{min(write_ids)}:{max(write_ids)}"


async def take_back(user_id: str, kind: str, reference: str) -> Taken:
    numbers = str(reference).split(":")
    wanted = 2 if kind in _SPAN else 1
    if not user_id or kind not in KINDS or len(numbers) != wanted or not all(n.isdigit() for n in numbers):
        return Taken(NOT_FOUND)
    ids = [int(n) for n in numbers]
    if kind in _SPAN:
        return Taken(await _SPAN[kind]()(user_id, *ids))
    if kind == "client":
        outcome, card = await clients.undo(user_id, ids[0])
        return Taken(outcome, [card] if card else [])
    if kind == "reading":
        outcome, removed = await sessions.undo_save(user_id, ids[0])
        return Taken(outcome, list(removed))
    return Taken(await _ONE[kind]()(user_id, ids[0]))
