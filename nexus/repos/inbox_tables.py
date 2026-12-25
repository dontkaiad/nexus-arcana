"""SQLAlchemy Core tables of the inbox of thoughts (#552, ADR-0075)."""
from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, MetaData, SmallInteger, Table, Text, TIMESTAMP, text
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

states = Table(
    "inbox_thought_states", metadata,
    Column("id", SmallInteger, primary_key=True, autoincrement=True),
    Column("code", Text, nullable=False, unique=True),
)

thoughts = Table(
    "inbox_thoughts", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("user_id", Text, nullable=False),
    Column("chat_id", BigInteger, nullable=False),
    Column("state_id", SmallInteger, ForeignKey("inbox_thought_states.id"), nullable=False),
    Column("text", Text, nullable=False, server_default=text("''")),
    Column("links", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("result", JSONB),
    Column("first_part_at", TIMESTAMP(timezone=True), nullable=False),
    Column("last_part_at", TIMESTAMP(timezone=True), nullable=False),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
)

parts = Table(
    "inbox_thought_parts", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("thought_id", BigInteger, ForeignKey("inbox_thoughts.id", ondelete="CASCADE"), nullable=False),
    Column("user_id", Text, nullable=False),
    Column("chat_id", BigInteger, nullable=False),
    Column("message_id", BigInteger, nullable=False),
    Column("source", Text, nullable=False),
    Column("is_foreign", Boolean, nullable=False, server_default=text("false")),
    Column("text", Text, nullable=False, server_default=text("''")),
    Column("sent_at", TIMESTAMP(timezone=True), nullable=False),
)

# What the agent wrote from a thought (to undo it and to know where it came from) and the rules of her answers (step C2).
agent_writes = Table(
    "agent_writes", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("thought_id", BigInteger, ForeignKey("inbox_thoughts.id", ondelete="CASCADE"), nullable=False),
    Column("user_id", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("ref", Text, nullable=False),
    Column("label", Text, nullable=False, server_default=text("''")),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
    Column("undone_at", TIMESTAMP(timezone=True)),
)

agent_rules = Table(
    "agent_rules", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("user_id", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("used_count", BigInteger, nullable=False, server_default=text("1")),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
)
