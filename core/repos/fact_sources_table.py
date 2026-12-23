"""core/repos/fact_sources_table.py — `fact_sources`: where a fact came from, one row per source (ADR-0058 section 5, #422).

One fact has many sources: a quote of a chat, a day, who said it, which import batch. The mention count and the first and last
mention of a fact are counted from this table (`pg_fact_sources_repo.stats`)."""
from __future__ import annotations

from sqlalchemy import BigInteger, Column, Date, MetaData, Table, Text, TIMESTAMP, text

metadata = MetaData()

fact_sources = Table(
    "fact_sources", metadata,
    Column("id",           BigInteger, primary_key=True, autoincrement=True),
    Column("fact_id",      BigInteger, nullable=False),     # FK memories.id ON DELETE CASCADE: in the migration
    Column("user_id",      Text, nullable=False),
    Column("platform",     Text),
    Column("chat_id",      BigInteger),
    Column("message_date", Date),
    Column("quote",        Text),
    Column("quote_author", Text),
    Column("import_batch", Text),
    Column("created_at",   TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
)
