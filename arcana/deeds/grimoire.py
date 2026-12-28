"""The grimoire: write an entry (ADR-0083)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from arcana.repos.grimoire_repo import GrimoireRepo

_repo = GrimoireRepo()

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
