"""core/repos/lists_table.py — SQLAlchemy tables for 🗒️ Списки split by бот.

nexus_lists  — Nexus: Покупки, Чеклист, Инвентарь (80 backfill rows)
arcana_inventory — Arcana: расходники практики + бартер-чеклисты (0 initially)
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger, Boolean, Column, Date, MetaData, Numeric,
    Text, TIMESTAMP, Table, text,
)
from sqlalchemy.dialects.postgresql import ARRAY

metadata = MetaData()

nexus_lists = Table(
    "nexus_lists",
    metadata,
    Column("id",             BigInteger, primary_key=True, autoincrement=True),
    Column("name",           Text,       nullable=False, server_default=text("''")),
    # list_type: "покупки" | "чеклист" | "инвентарь"
    Column("list_type",      Text,       nullable=False, server_default=text("'покупки'")),
    # status: "not_started" | "in_progress" | "done" | "archived"
    Column("status",         Text,       nullable=False, server_default=text("'not_started'")),
    Column("category",       Text,       nullable=False, server_default=text("''")),
    Column("quantity",       Numeric,    nullable=True),
    Column("note",           Text,       nullable=False, server_default=text("''")),
    Column("price_actual",   Numeric,    nullable=True),   # Notion «Цена»
    Column("price_plan",     Numeric,    nullable=True),   # Notion «Цена план»
    Column("store",          Text,       nullable=False, server_default=text("''")),   # Notion «Магазин»
    # priority: "" | "можно_потом" | "важно" | "срочно"
    Column("priority",       Text,       nullable=False, server_default=text("''")),
    Column("group_name",     Text,       nullable=False, server_default=text("''")),
    Column("is_recurring",   Boolean,    nullable=False, server_default=text("false")),
    Column("remind_days",    BigInteger, nullable=True),
    Column("expires_at",     Date,       nullable=True),
    Column("stage",          BigInteger, nullable=True),
    Column("task_id",        Text,       nullable=False, server_default=text("''")),   # ✅ Задачи page_id
    Column("works_id",       Text,       nullable=False, server_default=text("''")),   # 🔮 Работы page_id
    # #242: видно ли пункт списка Заре для упоминания друзьям.
    Column("shared",         Boolean,    nullable=False, server_default=text("false")),
    # Пункт виден ситтеру через служебный эндпоинт GET /api/sitter/lists (миграция f7d0b3e5c942); по умолчанию закрыт.
    Column("for_sitter",     Boolean,    nullable=False, server_default=text("false")),
    # Инвентарь виден ситтеру по умолчанию; true скрывает пункт (миграция b9f2d6a1c850).
    Column("sitter_hidden",  Boolean,    nullable=False, server_default=text("false")),
    # Инвентарь: где лежит (миграция f4a8c2d6e913); NULL = не указано.
    Column("location",       Text,       nullable=True),
    Column("user_id", Text,       nullable=False, server_default=text("''")),
    Column("created_at",     TIMESTAMP(timezone=True), server_default=text("now()")),
    Column("updated_at",     TIMESTAMP(timezone=True), server_default=text("now()")),
)

# Inventory additions an agent made over MCP (ADR-0061, migration c7e9a1b3d5f2; Arcana inventory #445, e3b5d7f9a1c4): the
# action (inventory_add for nexus_lists, arcana_inventory_add for arcana_inventory) and the ids of the rows it
# created. The undo works only on these rows, once, for 7 days.
nexus_lists_mcp_writes = Table(
    "nexus_lists_mcp_writes",
    metadata,
    Column("id",         BigInteger, primary_key=True, autoincrement=True),
    Column("user_id",    Text,       nullable=False),
    Column("action",     Text,       nullable=False),
    Column("item_ids",   ARRAY(BigInteger), nullable=False),
    # the names added, as written (#495, migration a7c9e1f3b5d8): the rows may be gone later. NULL in older rows and Arcana's
    Column("item_names", ARRAY(Text)),
    Column("undone_at",  TIMESTAMP(timezone=True)),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
)

arcana_inventory = Table(
    "arcana_inventory",
    metadata,
    Column("id",             BigInteger, primary_key=True, autoincrement=True),
    Column("name",           Text,       nullable=False, server_default=text("''")),
    # list_type: "инвентарь" | "чеклист"
    Column("list_type",      Text,       nullable=False, server_default=text("'инвентарь'")),
    # status: "not_started" | "in_progress" | "done" | "archived"
    Column("status",         Text,       nullable=False, server_default=text("'not_started'")),
    # category: "🕯️ Расходники" | "🌿 Травы/Масла" | "🃏 Карты/Колоды" | "🔄 Бартер" | ...
    # GUARD: "🔄 Бартер" — ONLY here, never in nexus_lists
    Column("category",       Text,       nullable=False, server_default=text("''")),
    Column("quantity",       Numeric,    nullable=True),
    Column("note",           Text,       nullable=False, server_default=text("''")),
    Column("group_name",     Text,       nullable=False, server_default=text("''")),  # barter session/ritual title
    Column("is_recurring",   Boolean,    nullable=False, server_default=text("false")),
    Column("remind_days",    BigInteger, nullable=True),
    Column("expires_at",     Date,       nullable=True),
    Column("works_id",       Text,       nullable=False, server_default=text("''")),   # 🔮 Работы page_id
    Column("user_id", Text,       nullable=False, server_default=text("''")),
    Column("created_at",     TIMESTAMP(timezone=True), server_default=text("now()")),
    Column("updated_at",     TIMESTAMP(timezone=True), server_default=text("now()")),
)
