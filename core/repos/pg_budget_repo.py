"""core/repos/pg_budget_repo.py — the budget plan in `budget_lines` / `budget_windfall` (#421).

Sync SQLAlchemy Core under `asyncio.to_thread`, like `pg_goals_repo`. A handler never calls this: the plan is read and written through
`core/budget_lines.py`. Amounts are never logged.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Dict, List

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.sql import func

from core.owner import require_owner
from core.repos import row_snapshot
from core.repos.budget_tables import budget_line_kinds, budget_lines, budget_windfall


def _get_engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


@dataclass
class Line:
    kind: str
    slug: str
    name: str
    category: str = ""
    amount: float = 0.0
    manual: bool = False
    is_active: bool = True
    user_id: str = ""
    id: int = 0


def _kind_ids(conn) -> Dict[str, int]:
    return {r.code: r.id for r in conn.execute(select(budget_line_kinds.c.code, budget_line_kinds.c.id))}


def _row(r, codes: Dict[int, str]) -> Line:
    return Line(kind=codes[r.kind_id], slug=r.slug, name=r.name, category=r.category or "", amount=float(r.amount or 0),
                manual=bool(r.manual), is_active=bool(r.is_active), user_id=r.user_id or "", id=int(r.id))


def _list_sync(user_id: str, kind: str, active_only: bool) -> List[Line]:
    with _get_engine().connect() as conn:
        ids = _kind_ids(conn)
        codes = {v: k for k, v in ids.items()}
        q = select(budget_lines).where(budget_lines.c.kind_id == ids[kind])
        q = q.where(budget_lines.c.user_id == require_owner(user_id))
        if active_only:
            q = q.where(budget_lines.c.is_active.is_(True))
        return [_row(r, codes) for r in conn.execute(q.order_by(budget_lines.c.id)).fetchall()]


def _upsert_sync(user_id: str, kind: str, slug: str, name: str, amount: float, category: str, manual: bool, active: bool) -> bool:
    """Insert or update by (owner, kind, slug). Returns True when the line existed (an update)."""
    with _get_engine().begin() as conn:
        kid = _kind_ids(conn)[kind]
        existed = conn.execute(select(budget_lines.c.id).where(
            budget_lines.c.user_id == (user_id or ""), budget_lines.c.kind_id == kid, budget_lines.c.slug == slug)).first() is not None
        vals = dict(user_id=user_id or "", kind_id=kid, slug=slug, name=name, category=category or "", amount=amount,
                    manual=manual, is_active=active)
        stmt = pg_insert(budget_lines).values(**vals).on_conflict_do_update(
            index_elements=[budget_lines.c.user_id, budget_lines.c.kind_id, budget_lines.c.slug],
            set_={**{k: v for k, v in vals.items() if k not in ("user_id", "kind_id", "slug")}, "updated_at": func.now()})
        conn.execute(stmt)
        return existed


def _windfall_get_sync(user_id: str, period: str) -> float:
    with _get_engine().connect() as conn:
        v = conn.execute(select(budget_windfall.c.amount).where(
            budget_windfall.c.user_id == (user_id or ""), budget_windfall.c.period_start == period)).scalar()
    return float(v or 0)


def _windfall_set_sync(user_id: str, period: str, amount: float) -> None:
    stmt = pg_insert(budget_windfall).values(user_id=user_id or "", period_start=period, amount=amount).on_conflict_do_update(
        index_elements=[budget_windfall.c.user_id, budget_windfall.c.period_start], set_={"amount": amount, "updated_at": func.now()})
    with _get_engine().begin() as conn:
        conn.execute(stmt)


async def list_lines(user_id: str, kind: str, active_only: bool = True) -> List[Line]:
    return await asyncio.to_thread(_list_sync, user_id, kind, active_only)


async def upsert(user_id: str, kind: str, slug: str, name: str, amount: float, *, category: str = "", manual: bool = False,
                 active: bool = True) -> bool:
    return await asyncio.to_thread(_upsert_sync, user_id, kind, slug, name, amount, category, manual, active)


async def windfall_get(user_id: str, period: str) -> float:
    return await asyncio.to_thread(_windfall_get_sync, user_id, period)


async def windfall_set(user_id: str, period: str, amount: float) -> None:
    await asyncio.to_thread(_windfall_set_sync, user_id, period, amount)


async def state(user_id: str) -> dict:
    """The owner's plan lines as they are, for «Вернуть»."""
    return await asyncio.to_thread(row_snapshot.owned, _get_engine(), budget_lines, user_id)


async def put_back(user_id: str, changed: dict) -> None:
    await asyncio.to_thread(row_snapshot.put_back, _get_engine(), budget_lines, user_id, changed)
