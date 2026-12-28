"""«Разобрать» (#561) for the screen: the two sides of a linked client and the moves between them."""
from __future__ import annotations

import asyncio
from typing import Any, Dict

from core.memory_secrets import SecretRefused  # noqa: F401  (the screen answers it with 422)
from core.repos import pg_client_moves_repo as _pg
from core.repos.pg_memory_repo import spawn_index

MoveError = _pg.MoveError


async def overview(user_id: str, client_id: int) -> Dict[str, Any]:
    return await asyncio.to_thread(_pg.overview, user_id, client_id)


async def to_client(user_id: str, client_id: int, fact_id: int) -> int:
    return await asyncio.to_thread(_pg.to_client, user_id, client_id, fact_id)


async def to_person(user_id: str, client_id: int, field: str, line: str) -> int:
    """A new fact of the person is also indexed for the search by meaning, as any written fact is."""
    done = await asyncio.to_thread(_pg.to_person, user_id, client_id, field, line)
    if done["created"]:
        spawn_index(str(done["memory_id"]), done["fact"], done["related_to"], _pg.CATEGORY, **done["about"])
    return done["move_id"]


async def undo(user_id: str, client_id: int, move_id: int) -> None:
    await asyncio.to_thread(_pg.undo, user_id, client_id, move_id)
