"""Clients of the practice: find, create, change, take back (ADR-0083). Cards are only the owner's."""
from __future__ import annotations

import asyncio
import re
from difflib import SequenceMatcher
from typing import Any, Optional, Tuple

from arcana.repos import pg_practice_journal as journal
from arcana.repos.clients_repo import Client, ClientsRepo

_repo = ClientsRepo()

RECORDED, ALREADY, NO_OWNER, EMPTY, FAILED = "recorded", "already", "no_owner", "empty", "failed"
_CHANGEABLE = ("name", "contact", "request", "notes", "birthday", "type_id")


async def find(user_id: str, name: str) -> Optional[Client]:
    return await _repo.find(name, user_id=user_id) if user_id else None


async def get(user_id: str, client_id: str) -> Optional[Client]:
    return await _repo.find_by_id(client_id, user_id=user_id) if user_id else None


def _words(name: str) -> list:
    return name.lower().replace("ё", "е").split()


def _stem(word: str) -> str:
    """«Пете» and «Петя» are one name: the Russian ending is cut off."""
    return re.sub(r"[аеиоуыэюяйь]+$", "", word) if len(word) > 2 else word


async def similar(user_id: str, name: str, limit: int = 2) -> list:
    """Cards whose name is close to one that has no card: offered before a new card is made."""
    want = _words(name or "")
    if not user_id or not want:
        return []
    scored = []
    for card in await _repo.list_all(user_id):
        have = _words(card.name or "")
        if not have or card.type_code == "self":
            continue
        score = SequenceMatcher(None, " ".join(want), " ".join(have)).ratio()
        if _stem(want[0]) == _stem(have[0]):
            score = max(score, 0.9)
        if score >= 0.75:
            scored.append((score, card))
    return [card for _, card in sorted(scored, key=lambda x: -x[0])[:limit]]


async def create(user_id: str, *, name: str, contact: str = "", request: str = "",
                 client_type: Optional[str] = None) -> Tuple[str, str, int]:
    """(outcome, client id, journal id). A card with this name is not made twice."""
    if not user_id:
        return NO_OWNER, "", 0
    if not (name or "").strip():
        return EMPTY, "", 0
    found = await _repo.record(name=name, contact=contact, request=request, user_id=user_id, client_type=client_type)
    if found is None:
        return FAILED, "", 0
    client_id, write_id = found
    return (RECORDED if write_id else ALREADY), client_id, write_id


async def change(user_id: str, client_id: str, **fields: Any) -> Tuple[bool, int]:
    """(saved, journal id); journal id 0: nothing differs now or no such card of this owner."""
    if not user_id:
        return False, 0
    before = await journal.snapshot("clients", client_id, user_id)
    if not await _repo.update_profile(client_id, user_id=user_id, **fields):     # only the owner's card is written
        return False, 0
    return True, await changed(user_id, client_id, before)


async def snapshot(user_id: str, client_id: str) -> Optional[dict]:
    return await journal.snapshot("clients", client_id, user_id)


async def changed(user_id: str, client_id: str, before: Optional[dict]) -> int:
    """Journal a change made elsewhere (a reply that edits the card)."""
    return await journal.changed(user_id, "client_change", "clients", client_id, before, _CHANGEABLE) if before else 0


async def undo(user_id: str, write_id: int) -> Tuple[str, str]:
    """(outcome, id of the card when it was taken back). Outcomes: 'undone' · 'already_undone' · 'not_found' · 'expired' · 'changed' (also a new card that already has records)."""
    kind = await journal.kind_of(write_id, user_id)
    if kind == "client_add":
        try:
            outcome, row_id, _ = await journal.undo_add(write_id, user_id, kind, "clients", _repo.remove_in,
                                                   ignore=("person_id",))
        except ClientsRepo.InUse:
            return journal.CHANGED, ""
    elif kind == "client_change":
        outcome, row_id, _ = await journal.undo_change(write_id, user_id, kind, "clients")
    else:
        return journal.NOT_FOUND, ""
    if outcome == journal.UNDONE:
        from core.preprocess import invalidate_whitelist
        await asyncio.to_thread(invalidate_whitelist, user_id)
        from core.client_resolve import _SELF_CLIENT_CACHE    # the card may have been the cached «self» one
        _SELF_CLIENT_CACHE.clear()
        return outcome, str(row_id)
    return outcome, ""
