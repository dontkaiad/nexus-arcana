"""core/repos/pg_cushion_repo.py — financial cushion repository (#подушка).

Подушка — отдельная сущность, не цель_-факт памяти. Один ряд на пользователя.
balance инкрементируется (никогда не перезаписывается), target и
planned_contribution — правятся.

Async методы = asyncio.to_thread над sync SQLAlchemy (как pg_debts_repo).
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import desc, func, select

from core.owner import require_owner
from core.repos.cushion_table import cushion, cushion_transactions

logger = logging.getLogger("core.pg_cushion_repo")

# автоматическая запись → (source отмены, пометка отмены со ссылкой на запись; уникальна в базе)
REVERSALS = {
    "payday_auto": ("payday_rollback", "откат начисления #{}"),
    "overflow": ("overflow_rollback", "откат списания #{}"),
}


@dataclass
class AutoEntry:
    id: int
    user_id: str
    amount: float
    note: str
    created_at: datetime
    reversed: bool


@dataclass
class Cushion:
    user_id: str = ""
    balance: float = 0.0
    target: Optional[float] = None
    planned_contribution: float = 0.0
    updated_at: str = ""


@dataclass
class CushionTx:
    amount: float = 0.0
    source: str = "manual"
    note: str = ""
    created_at: str = ""


def _get_engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def _now():
    return datetime.now(timezone.utc)


def _row_to_tx(row) -> CushionTx:
    return CushionTx(
        amount=float(row.amount or 0),
        source=row.source or "manual",
        note=row.note or "",
        created_at=(row.created_at.isoformat() if isinstance(row.created_at, datetime)
                    else str(row.created_at or "")),
    )


def _row_to_cushion(row) -> Cushion:
    return Cushion(
        user_id=row.user_id or "",
        balance=float(row.balance or 0),
        target=(float(row.target) if row.target is not None else None),
        planned_contribution=float(row.planned_contribution or 0),
        updated_at=(row.updated_at.isoformat() if isinstance(row.updated_at, datetime)
                    else str(row.updated_at or "")),
    )


class PgCushionRepo:

    def _get_row_sync(self, conn, user_id: str):
        return conn.execute(
            select(cushion).where(cushion.c.user_id == user_id)
        ).fetchone()

    def _get_sync(self, user_id: str) -> Optional[Cushion]:
        with _get_engine().connect() as conn:
            row = self._get_row_sync(conn, user_id)
            return _row_to_cushion(row) if row else None

    def _ensure_row_sync(self, conn, user_id: str):
        row = self._get_row_sync(conn, user_id)
        if row is None:
            conn.execute(cushion.insert().values(
                user_id=user_id, balance=0, target=None,
                planned_contribution=0, created_at=_now(), updated_at=_now(),
            ))
            row = self._get_row_sync(conn, user_id)
        return row

    def _increment_sync(self, conn, row_id: int, amount: float, user_id: str) -> float:
        owner = require_owner(user_id)
        conn.execute(cushion.update().where(cushion.c.id == row_id, cushion.c.user_id == owner)
                     .values(balance=cushion.c.balance + amount, updated_at=_now()))
        return float(conn.execute(select(cushion.c.balance)
                            .where(cushion.c.id == row_id, cushion.c.user_id == owner)).scalar_one())

    def _add_to_balance_sync(self, user_id: str, amount: float,
                             source: str, note: str) -> float:
        with _get_engine().begin() as conn:
            row = self._ensure_row_sync(conn, user_id)
            new_balance = self._increment_sync(conn, row.id, float(amount or 0), user_id)
            # Лог операции — в той же транзакции, что и инкремент баланса.
            conn.execute(cushion_transactions.insert().values(
                user_id=user_id,
                amount=float(amount or 0),
                source=source,
                note=note or "",
                created_at=_now(),
            ))
            return new_balance

    def _list_auto_all_owners_sync(self, source: str):
        rollback, template = REVERSALS[source]
        t = cushion_transactions
        with _get_engine().connect() as conn:
            # the migration downgrade renames reversals to 'manual': they must still count as done
            done = {(r.user_id, r.note) for r in conn.execute(
                select(t.c.user_id, t.c.note).where(t.c.source.in_((rollback, "manual"))))}
            rows = conn.execute(select(t).where(t.c.source == source).order_by(t.c.id)).fetchall()
        return [AutoEntry(r.id, r.user_id, float(r.amount or 0), r.note or "", r.created_at,
                          (r.user_id, template.format(r.id)) in done) for r in rows]

    def _reverse_sync(self, source: str, tx_id: int) -> Optional[float]:
        rollback, template = REVERSALS[source]
        note = template.format(tx_id)
        t = cushion_transactions
        with _get_engine().begin() as conn:
            tx = conn.execute(select(t).where(t.c.id == tx_id, t.c.source == source)).fetchone()
            if tx is None:
                return None
            # the row lock serialises two runs; the unique index is the last guard
            row = conn.execute(select(cushion).where(cushion.c.user_id == tx.user_id).with_for_update()).fetchone()
            if row is None or conn.execute(select(t.c.id).where(
                    t.c.user_id == tx.user_id, t.c.source.in_((rollback, "manual")), t.c.note == note)).first():
                return None
            amount = -float(tx.amount or 0)
            conn.execute(t.insert().values(user_id=tx.user_id, amount=amount, source=rollback,
                                           note=note, created_at=_now()))
            return self._increment_sync(conn, row.id, amount, tx.user_id)

    def _source_totals_sync(self, user_id: str) -> dict:
        t = cushion_transactions
        q = select(t.c.source, func.sum(t.c.amount)).where(t.c.user_id == user_id).group_by(t.c.source)
        with _get_engine().connect() as conn:
            return {r[0]: float(r[1] or 0) for r in conn.execute(q)}

    def _list_transactions_sync(self, user_id: str, limit: int, offset: int):
        with _get_engine().connect() as conn:
            q = (
                select(cushion_transactions)
                .where(cushion_transactions.c.user_id == user_id)
                .order_by(desc(cushion_transactions.c.created_at),
                          desc(cushion_transactions.c.id))
                .limit(limit + 1).offset(offset)
            )
            rows = conn.execute(q).fetchall()
            has_more = len(rows) > limit
            return [_row_to_tx(r) for r in rows[:limit]], has_more

    def _set_target_sync(self, user_id: str, target: Optional[float]) -> None:
        with _get_engine().begin() as conn:
            row = self._ensure_row_sync(conn, user_id)
            conn.execute(
                cushion.update().where(cushion.c.id == row.id)
                .values(target=target, updated_at=_now())
            )

    def _set_planned_contribution_sync(self, user_id: str, amount: float) -> None:
        with _get_engine().begin() as conn:
            row = self._ensure_row_sync(conn, user_id)
            conn.execute(
                cushion.update().where(cushion.c.id == row.id)
                .values(planned_contribution=float(amount or 0), updated_at=_now())
            )

    # ── async API ────────────────────────────────────────────────────────────

    async def get(self, user_id: str) -> Optional[Cushion]:
        return await asyncio.to_thread(self._get_sync, user_id)

    async def add_to_balance(self, user_id: str, amount: float,
                             source: str = "manual", note: str = "") -> float:
        """Прибавить к балансу (инкремент, не перезапись) + записать строку лога
        в cushion_transactions в той же транзакции. Возвращает новый баланс."""
        return await asyncio.to_thread(
            self._add_to_balance_sync, user_id, amount, source, note,
        )

    async def list_auto_entries_all_owners(self, source: str) -> list:
        """Every automatic row of this source (a key of REVERSALS), all owners, oldest first, with «already reversed»."""
        return await asyncio.to_thread(self._list_auto_all_owners_sync, source)

    async def reverse_entry(self, source: str, tx_id: int) -> Optional[float]:
        """Cancel one automatic row with a separate row. New balance, or None if there is nothing to cancel."""
        return await asyncio.to_thread(self._reverse_sync, source, tx_id)

    async def source_totals(self, user_id: str) -> dict:
        """{source: sum of its rows} of one owner."""
        return await asyncio.to_thread(self._source_totals_sync, user_id)

    async def list_transactions(self, user_id: str, limit: int = 20,
                                offset: int = 0):
        """(transactions, has_more) — последние операции, новые первыми."""
        return await asyncio.to_thread(
            self._list_transactions_sync, user_id, limit, offset,
        )

    async def set_target(self, user_id: str, target: Optional[float]) -> None:
        await asyncio.to_thread(self._set_target_sync, user_id, target)

    async def set_planned_contribution(self, user_id: str, amount: float) -> None:
        await asyncio.to_thread(self._set_planned_contribution_sync, user_id, amount)


_repo = PgCushionRepo()
