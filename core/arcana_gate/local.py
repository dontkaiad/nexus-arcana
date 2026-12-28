"""The executor that writes into this database."""
from __future__ import annotations

from typing import Any

from arcana.deeds import grimoire


class LocalPractice:
    async def grimoire_record(self, **entry: Any) -> grimoire.Recorded:
        return await grimoire.record(**entry)
