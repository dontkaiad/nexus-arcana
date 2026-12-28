"""core/repos/pg_task_mcp_repo.py — the journal of task writes an assistant made over MCP (#661): one row per create or
reschedule, what it was before and after. Every read and change is for an owner."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import insert, select, update

from core.db import get_engine
from core.repos.tasks_tables import task_mcp_writes as writes_t

CREATE, RESCHEDULE = "create", "reschedule"
UNDO_DAYS = 7


def add(user_id: str, action: str, task_id: str, before: Optional[dict], after: dict, client: str) -> int:
    with get_engine().begin() as c:
        return c.execute(insert(writes_t).values(user_id=user_id, action=action, task_id=int(task_id), before=before,
                                                 after=after, client=client).returning(writes_t.c.id)).scalar_one()


def get(user_id: str, write_id: int) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        row = c.execute(select(writes_t).where(writes_t.c.id == write_id, writes_t.c.user_id == user_id)).one_or_none()
    return dict(row._mapping) if row else None


def journal(user_id: str, before: Optional[int], limit: int) -> List[Dict[str, Any]]:
    """Newest first; `before` is the last id already shown."""
    q = select(writes_t).where(writes_t.c.user_id == user_id)
    if before is not None:
        q = q.where(writes_t.c.id < before)
    with get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(q.order_by(writes_t.c.id.desc()).limit(limit))]


def claim_undo(user_id: str, write_id: int) -> bool:
    """One undo of a row, once, within UNDO_DAYS."""
    now = datetime.now(timezone.utc)
    with get_engine().begin() as c:
        return c.execute(update(writes_t).where(
            writes_t.c.id == write_id, writes_t.c.user_id == user_id, writes_t.c.undone_at.is_(None),
            writes_t.c.created_at > now - timedelta(days=UNDO_DAYS)).values(undone_at=now)).rowcount == 1


def release_undo(user_id: str, write_id: int) -> None:
    with get_engine().begin() as c:
        c.execute(update(writes_t).where(writes_t.c.id == write_id, writes_t.c.user_id == user_id).values(undone_at=None))
