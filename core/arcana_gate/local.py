"""The executor that writes into this database."""
from __future__ import annotations

from typing import Any

from arcana.deeds import grimoire


class LocalPractice:
    async def grimoire_record(self, **entry: Any) -> grimoire.Recorded:
        return await grimoire.record(**entry)

    async def grimoire_find(self, user_id: str, **wanted: Any) -> list:
        return await grimoire.find(user_id, **wanted)

    async def grimoire_get(self, user_id: str, entry_id: str) -> Any:
        return await grimoire.get(user_id, entry_id)

    async def grimoire_undo(self, user_id: str, write_id: int) -> str:
        return await grimoire.undo(user_id, write_id)
