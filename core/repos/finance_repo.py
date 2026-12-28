"""core/repos/finance_repo.py — repository seam for 💰 Финансы (shared Nexus + Arcana).

Финансы — общий домен, split по полю «Бот»:
  nexus_budget  → PgNexusBudgetRepo  (personal finance)
  arcana_pnl    → PgArcanaPnlRepo    (practice P&L)

GUARD: source='🔄 Бартер' → ONLY arcana_pnl; for nexus sanitised to '💳 Карта'.

Read methods (query_records, month) return List[FinanceEntry] — no raw Notion props.
Write methods (add, create_entry) route by bot_label to the correct PG table.
"""
from __future__ import annotations

import asyncio

import logging
from dataclasses import dataclass
from typing import List, Optional

from core import categories
from core.repos.pg_finance_repo import (
    BudgetEntry,
    BARTER_SOURCE,
    PgNexusBudgetRepo,
    PgArcanaPnlRepo,
    PnlEntry,
)

logger = logging.getLogger("core.finance_repo")

_nexus_repo = PgNexusBudgetRepo()
_arcana_repo = PgArcanaPnlRepo()


@dataclass
class FinanceEntry:
    """Domain representation of one finance record (nexus_budget or arcana_pnl)."""
    id: str = ""
    description: str = ""
    amount: float = 0.0
    category: str = ""
    type_: str = ""
    source: str = ""
    date: str = ""
    bot: str = ""   # "☀️ Nexus" | "🌒 Arcana"


def _budget_to_fe(e: BudgetEntry, bot: str = "☀️ Nexus") -> FinanceEntry:
    return FinanceEntry(
        id=e.id, description=e.description, amount=e.amount,
        category=e.category, type_=e.type_, source=e.source,
        date=e.date, bot=bot,
    )


def _pnl_to_fe(e: PnlEntry, bot: str = "🌒 Arcana") -> FinanceEntry:
    return FinanceEntry(
        id=e.id, description=e.description, amount=e.amount,
        category=e.category, type_=e.type_, source=e.source,
        date=e.date, bot=bot,
    )


def _is_arcana(bot_label: str) -> bool:
    return "Arcana" in bot_label or "🌒" in bot_label


def _guard_source(source: str, bot_label: str) -> str:
    """Barter guard: nexus_budget must never have source='🔄 Бартер'."""
    if source == BARTER_SOURCE and not _is_arcana(bot_label):
        logger.warning("FINANCE BARTER GUARD: sanitising source → '💳 Карта' for %s", bot_label)
        return "💳 Карта"
    return source


class FinanceRepo:
    # ── canonical writes ──────────────────────────────────────────────────────

    async def add(
        self,
        *,
        date: str,
        amount: float,
        category: str,
        type_: str,
        source: str = "💳 Карта",
        bot_label: str = "☀️ Nexus",
        description: str = "",
        user_id: str = "",
    ) -> Optional[str]:
        """Add a finance record. Routes to nexus_budget or arcana_pnl by bot_label."""
        source = _guard_source(source, bot_label)
        if _is_arcana(bot_label):
            return await _arcana_repo.add_entry(
                description=description, amount=float(amount),
                category=category, type_=type_, source=source,
                date_iso=date, user_id=user_id,
            )
        return await _nexus_repo.add_entry(
            description=description, amount=float(amount),
            category=categories.checked(category, categories.FINANCE), type_=type_, source=source,
            date_iso=date, user_id=user_id,
        )

    async def same_words(self, text: str, user_id: str, page_size: int = 10) -> list:
        """The owner's own records whose description holds these words, newest first."""
        return await _nexus_repo.search_description(text, page_size=page_size, user_id=user_id)

    async def create_entry(
        self,
        db_id: str,      # kept for backward compat; ignored (PG doesn't need it)
        *,
        description: str,
        date: str,
        amount: float,
        category: str,
        type_: str,
        source: str,
        bot_label: str,
        user_id: str = "",
    ) -> Optional[str]:
        """Create finance record (PG). db_id is ignored."""
        return await self.add(
            date=date, amount=amount, category=category, type_=type_,
            source=source, bot_label=bot_label, description=description,
            user_id=user_id,
        )

    async def update_last(self, target_type: str, field: str, new_value: str, user_id: str) -> bool:
        """Update the owner's most-recent record of a given type (expense or income).

        Searches nexus_budget first (latest), then arcana_pnl if no row found.
        """
        row_id = await _nexus_repo.latest_id_by_type(target_type, user_id)
        if row_id:
            return await self.update_field(row_id, field, new_value, user_id, (_nexus_repo,))
        row_id = await _arcana_repo.latest_id_by_type(target_type, user_id)
        if row_id:
            return await self.update_field(row_id, field, new_value, user_id, (_arcana_repo,))
        return False

    async def delete(self, entry_id: str, bot_label: str = "☀️ Nexus", *, user_id: str) -> None:
        """Take one record back: the expense of a purchase that was undone."""
        from core.repos import pg_finance_repo, row_snapshot
        from core.repos.finance_table import arcana_pnl, nexus_budget
        table = arcana_pnl if _is_arcana(bot_label) else nexus_budget
        await asyncio.to_thread(row_snapshot.remove_owned, pg_finance_repo._get_engine(), table, entry_id, user_id)

    # ── field updates ─────────────────────────────────────────────────────────

    async def update_field(self, page_id: str, field: str, value: str, user_id: str, repos: tuple = ()) -> bool:
        """Update one field on a finance row (by PG id). Returns True on success.

        Tries nexus_budget first, then arcana_pnl. The two tables number their rows on their own: a caller that knows
        the table of the row names it in `repos`, otherwise the same number in the other table could be written.
        Field names match FinanceEntry attributes: source, category, description, amount, type_.
        """
        field_map = {
            "source": "source",
            "category": "category",
            "description": "description",
            "type_": "type_",
        }
        if field == "amount":
            try:
                kw = {"amount": float(value)}
            except ValueError:
                return False
        elif field in field_map:
            kw = {field_map[field]: value}
        else:
            return False

        if "category" in kw:                   # деньги Арканы (arcana_pnl) пишутся в ту же ветку ниже
            kw["category"] = categories.checked(kw["category"], categories.FINANCE)
        try:
            for repo in repos or (_nexus_repo, _arcana_repo):
                if await repo.update(page_id, user_id, **kw):
                    return True
            return False
        except Exception as e:
            logger.error("update_field error: %s", e)
            return False

    # ── reads → return List[FinanceEntry] (no Notion raw props) ───────────────

    async def query_records(
        self,
        *,
        date_from: str,
        date_to: str,
        type_: Optional[str] = None,
        category: Optional[str] = None,
        page_size: int = 200,
        user_id: str = "",
        db_id: Optional[str] = None,  # backward compat, ignored
    ) -> List[FinanceEntry]:
        """Query records by date range. Unions nexus_budget + arcana_pnl."""
        nexus_rows, arcana_rows = await _query_both(
            date_from=date_from, date_to=date_to,
            type_=type_, category=category, page_size=page_size,
            user_id=user_id,
        )
        result = (
            [_budget_to_fe(r) for r in nexus_rows]
            + [_pnl_to_fe(r) for r in arcana_rows]
        )
        result.sort(key=lambda e: e.date, reverse=True)
        return result[:page_size]

    async def month(
        self,
        month: str,
        user_id: str = "",
        description_filter: str = "",
        type_filter: str = "",
    ) -> List[FinanceEntry]:
        """Return all records for a month (YYYY-MM) from both tables."""
        nexus_rows = await _nexus_repo.query_month(
            month, description_filter, type_filter, user_id
        )
        arcana_rows = await _arcana_repo.query_month(
            month, description_filter, type_filter, user_id
        )
        result = (
            [_budget_to_fe(r) for r in nexus_rows]
            + [_pnl_to_fe(r) for r in arcana_rows]
        )
        result.sort(key=lambda e: e.date, reverse=True)
        return result


async def _query_both(
    date_from: str, date_to: str,
    type_: Optional[str], category: Optional[str], page_size: int,
    user_id: str = "",
):
    import asyncio as _asyncio
    return await _asyncio.gather(
        _nexus_repo.query(date_from, date_to, type_, category, page_size, user_id),
        _arcana_repo.query(date_from, date_to, type_, category, page_size, user_id),
    )


_repo = FinanceRepo()


async def finance_update(target_type: str, field: str, new_value: str, user_id: str) -> bool:
    """Update most-recent finance record of a type (expense/income). Routes to PG.

    Тонкая функция: просто делегирует в FinanceRepo.update_last. Сохранён как функция ради совместимости вызывателей.
    """
    return await _repo.update_last(target_type, field, new_value, user_id)
