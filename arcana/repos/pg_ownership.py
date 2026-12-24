"""arcana/repos/pg_ownership.py — does a record of the practice belong to this owner.

A route that takes a record id asks here before it reads or changes the record. No owner, no such record and someone
else's record are one answer: False.
"""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from arcana.repos.clients_tables import clients
from arcana.repos.rituals_tables import rituals
from arcana.repos.sessions_tables import sessions
from arcana.repos.works_tables import works
from core.db import get_engine

_OWNED_BY_COLUMN = {"client": clients, "session": sessions, "work": works, "ritual": rituals}


def _owns_sync(kind: str, record_id, user_id: str) -> bool:
    try:
        rid = int(str(record_id))
    except ValueError:
        return False
    if not user_id:
        return False
    table = _OWNED_BY_COLUMN[kind]
    stmt = select(table.c.id).where(table.c.id == rid, table.c.user_id == user_id)
    with get_engine().connect() as conn:
        return conn.execute(stmt).first() is not None


async def owns(kind: str, record_id, user_id: str) -> bool:
    """kind: client | session | work | ritual."""
    return await asyncio.to_thread(_owns_sync, kind, record_id, user_id)
