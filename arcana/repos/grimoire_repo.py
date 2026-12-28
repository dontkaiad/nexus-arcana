"""arcana/repos/grimoire_repo.py — domain repository for 📖 Гримуар.

Pure PG — no Notion calls. Callers receive plain dataclass instances.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class GrimoireEntry:
    id: str
    title: str
    category: str
    themes: List[str]
    verified: bool
    text: str
    source: str


@dataclass
class RitualSummary:
    name: str
    date: str
    result_icon: str


_RESULT_ICONS = {
    "positive": "✅",
    "negative": "❌",
    "partial":  "〰️",
    "unverified": "⏳",
}


def _pg_repo():
    from arcana.repos.pg_grimoire_repo import PgGrimoireRepo
    return PgGrimoireRepo()


def _pg_rituals():
    from arcana.repos.pg_rituals_repo import PgRitualsRepo
    return PgRitualsRepo()


def category_labels() -> List[str]:
    """Grimoire categories as they are shown."""
    from arcana.repos.pg_grimoire_repo import _CODE_TO_DISPLAY
    return list(_CODE_TO_DISPLAY.values())


class GrimoireRepo:
    async def add(
        self,
        title: str,
        category: str,
        themes: Optional[List[str]] = None,
        text: str = "",
        source: str = "",
        user_id: str = "",
    ) -> Optional[str]:
        return await _pg_repo().add(
            title=title,
            category=category,
            themes=themes,
            text=text,
            source=source,
            user_id=user_id,
        )

    async def record(self, **entry) -> Optional[Tuple[str, int]]:
        """(entry id, journal id); journal id 0: the same entry was there already."""
        return await _pg_repo().record(**entry)

    async def undo(self, write_id: int, user_id: str, days: int) -> str:
        return await _pg_repo().undo(write_id, user_id, days)

    async def list_by_category(
        self, category: str, user_id: str = ""
    ) -> List[GrimoireEntry]:
        return await _pg_repo().list_by_category(category, user_id)

    async def search(
        self,
        query: str = "",
        theme: Optional[str] = None,
        user_id: str = "",
    ) -> List[GrimoireEntry]:
        return await _pg_repo().search(query=query, theme=theme, user_id=user_id)

    async def list_all(self, user_id: str = "") -> List[GrimoireEntry]:
        return await _pg_repo().list_all(user_id)

    async def find_by_id(
        self, entry_id: str, user_id: str = ""
    ) -> Optional[GrimoireEntry]:
        return await _pg_repo().find_by_id(entry_id, user_id)

    async def rituals_list(
        self, user_id: str = ""
    ) -> List[RitualSummary]:
        rituals = await _pg_rituals().list_all(user_id=user_id)
        result = []
        for r in rituals:
            d = r.date
            date_str = d.strftime("%Y-%m-%d") if d else ""
            icon = _RESULT_ICONS.get(r.result or "unverified", "⏳")
            result.append(RitualSummary(
                name=r.name or "—",
                date=date_str,
                result_icon=icon,
            ))
        return result
