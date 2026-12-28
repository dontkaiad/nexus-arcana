"""The grimoire: write an entry, find entries, take a write back (ADR-0083)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from arcana.repos.grimoire_repo import GrimoireEntry, GrimoireRepo

_repo = GrimoireRepo()

UNDO_DAYS = 7
RECORDED, ALREADY, NO_OWNER, EMPTY, FAILED = "recorded", "already", "no_owner", "empty", "failed"


@dataclass
class Recorded:
    outcome: str
    entry_id: str = ""
    write_id: int = 0           # in the journal; 0: nothing was written now

    @property
    def ok(self) -> bool:
        return self.outcome in (RECORDED, ALREADY)


async def record(*, user_id: str, title: str, category: str, themes: Optional[List[str]] = None, text: str = "",
                 source: str = "") -> Recorded:
    """The same entry of the same owner (title, text, category, themes, source) is not written twice."""
    if not user_id:
        return Recorded(NO_OWNER)
    title = (title or "").strip()
    if not title:
        return Recorded(EMPTY)
    found = await _repo.record(user_id=user_id, title=title, category=category, themes=themes, text=text or "",
                               source=source or "")
    if found is None:
        return Recorded(FAILED)
    entry_id, write_id = found
    return Recorded(RECORDED if write_id else ALREADY, entry_id, write_id)


async def find(user_id: str, *, query: str = "", theme: Optional[str] = None, category: str = "") -> List[GrimoireEntry]:
    """The owner's entries, newest first: of a category, matching words or a theme (up to 50), or all. Nobody: nothing."""
    if not user_id:
        return []
    if category:
        return await _repo.list_by_category(category, user_id)
    if query or theme:
        return await _repo.search(query=query, theme=theme, user_id=user_id)
    return await _repo.list_all(user_id)


async def get(user_id: str, entry_id: str) -> Optional[GrimoireEntry]:
    """One entry, only its owner's."""
    if not user_id:
        return None
    return await _repo.find_by_id(entry_id, user_id)


async def undo(user_id: str, write_id: int) -> str:
    """'undone' · 'already_undone' · 'not_found' (also somebody else's) · 'expired' (older than a week) · 'changed'."""
    if not user_id:
        return "not_found"
    return await _repo.undo(int(write_id), user_id, UNDO_DAYS)
