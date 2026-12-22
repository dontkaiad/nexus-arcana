"""core/repos/codewords_tables.py — the Arcana codeword dictionary as a table (#421, ADR-0058 section 7).

`arcana_codewords`: «a common word the owner uses instead of a real person or object in a reading» → what it stands for. One row per
(owner, word); a removed word stays as `is_active = false`. The meanings name real people: never logged, never exported to a log.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Column, MetaData, Table, Text, TIMESTAMP, text

metadata = MetaData()

arcana_codewords = Table(
    "arcana_codewords", metadata,
    Column("id",         BigInteger, primary_key=True, autoincrement=True),
    Column("user_id",    Text, nullable=False, server_default=text("''")),
    Column("word",       Text, nullable=False),
    Column("meaning",    Text, nullable=False),
    Column("is_active",  Boolean, nullable=False, server_default=text("true")),
    Column("created_at", TIMESTAMP(timezone=True), server_default=text("now()")),
    Column("updated_at", TIMESTAMP(timezone=True), server_default=text("now()")),
)
