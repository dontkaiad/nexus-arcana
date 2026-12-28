"""CATS_BACKEND=frozen (ADR-0080): the switch is going on. Reads as before, every write is refused."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict

from core.cats_gate.local import LocalCats
from core.cats_gate.port import CatsMoving


class FrozenCats(LocalCats):
    def set_subject(self, conn, user_id: str, cat_id: int, subject_id: int) -> None:
        raise CatsMoving()

    async def finish_expired_courses(self, owner_tg: int) -> int:
        return 0                                              # the job runs again after the switch

    async def store_health(self, owner_tg: int, user_id: str, cat: Dict[str, Any], item: Any, today: date) -> Any:
        raise CatsMoving()
