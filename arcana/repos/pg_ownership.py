"""arcana/repos/pg_ownership.py — does a record of the practice belong to this owner.

A route that takes a record id asks here before it reads or changes the record. No owner, no such record and someone
else's record are one answer: False.

A ritual has no owner column: it is someone else's when the client or the work it hangs on is. A ritual with neither
link carries no sign of an owner and passes.
"""
from __future__ import annotations

import asyncio

from sqlalchemy import and_, exists, select

from arcana.repos.clients_tables import clients
from arcana.repos.rituals_tables import rituals
from arcana.repos.sessions_tables import sessions
from arcana.repos.works_tables import works
from core.db import get_engine

_OWNED_BY_COLUMN = {"client": clients, "session": sessions, "work": works}


def not_foreign_ritual(user_id: str):
    """WHERE clause: rituals that no link gives to another owner."""
    return and_(*(
        ~exists().where(and_(table.c.id == link, table.c.user_id.isnot(None), table.c.user_id != user_id))
        for table, link in ((clients, rituals.c.client_id), (works, rituals.c.work_id))
    ))


def _owns_sync(kind: str, record_id, user_id: str) -> bool:
    try:
        rid = int(str(record_id))
    except ValueError:
        return False
    if not user_id:
        return False
    if kind == "ritual":
        stmt = select(rituals.c.id).where(rituals.c.id == rid, not_foreign_ritual(user_id))
    else:
        table = _OWNED_BY_COLUMN[kind]
        stmt = select(table.c.id).where(table.c.id == rid, table.c.user_id == user_id)
    with get_engine().connect() as conn:
        return conn.execute(stmt).first() is not None


async def owns(kind: str, record_id, user_id: str) -> bool:
    """kind: client | session | work | ritual."""
    return await asyncio.to_thread(_owns_sync, kind, record_id, user_id)
