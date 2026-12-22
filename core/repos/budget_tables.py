"""core/repos/budget_tables.py — the budget plan as tables (#421, ADR-0058 section 7), the way `debts` and `goals` were moved.

`budget_lines`: income, fixed costs, one-time items and category limits of the owner's plan, one row each (`kind_id` → `budget_line_kinds`,
ADR-0008). `slug` is the identity of a line inside its kind and owner (what the old memory key carried after its prefix).
`budget_windfall`: how much of the unexpected income of a period already went to the impulse limit.
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger, Boolean, Column, ForeignKey, Integer, MetaData, Numeric, Table, Text, TIMESTAMP, text,
)

metadata = MetaData()

budget_line_kinds = Table(
    "budget_line_kinds", metadata,
    Column("id",   BigInteger, primary_key=True, autoincrement=True),
    Column("code", Text, nullable=False, unique=True),
    Column("name", Text, nullable=False),
    Column("sort", Integer, nullable=False, server_default=text("0")),
)

budget_lines = Table(
    "budget_lines", metadata,
    Column("id",         BigInteger, primary_key=True, autoincrement=True),
    Column("user_id",    Text, nullable=False, server_default=text("''")),
    Column("kind_id",    BigInteger, ForeignKey("budget_line_kinds.id"), nullable=False),
    Column("slug",       Text, nullable=False),
    Column("name",       Text, nullable=False),
    Column("category",   Text, nullable=False, server_default=text("''")),
    Column("amount",     Numeric, nullable=False, server_default=text("0")),
    Column("manual",     Boolean, nullable=False, server_default=text("false")),
    Column("is_active",  Boolean, nullable=False, server_default=text("true")),
    Column("created_at", TIMESTAMP(timezone=True), server_default=text("now()")),
    Column("updated_at", TIMESTAMP(timezone=True), server_default=text("now()")),
)

budget_windfall = Table(
    "budget_windfall", metadata,
    Column("user_id",      Text, primary_key=True, server_default=text("''")),
    Column("period_start", Text, primary_key=True),
    Column("amount",      Numeric, nullable=False, server_default=text("0")),
    Column("updated_at",  TIMESTAMP(timezone=True), server_default=text("now()")),
)
