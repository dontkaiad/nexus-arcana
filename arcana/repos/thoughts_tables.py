"""SQLAlchemy Core tables of Arcana's thoughts (migration b3d5f7a9c1e4)."""
from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, MetaData, SmallInteger, Table, Text, TIMESTAMP, text
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

states = Table(
    "arcana_thought_states", metadata,
    Column("id", SmallInteger, primary_key=True, autoincrement=True),
    Column("code", Text, nullable=False, unique=True),
)

thoughts = Table(
    "arcana_thoughts", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("user_id", Text, nullable=False),
    Column("chat_id", BigInteger, nullable=False),
    Column("state_id", SmallInteger, ForeignKey("arcana_thought_states.id"), nullable=False),
    Column("text", Text, nullable=False, server_default=text("''")),
    Column("result", JSONB),
    Column("first_part_at", TIMESTAMP(timezone=True), nullable=False),
    Column("last_part_at", TIMESTAMP(timezone=True), nullable=False),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
)

parts = Table(
    "arcana_thought_parts", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("thought_id", BigInteger, ForeignKey("arcana_thoughts.id", ondelete="CASCADE"), nullable=False),
    Column("user_id", Text, nullable=False),
    Column("chat_id", BigInteger, nullable=False),
    Column("message_id", BigInteger, nullable=False),
    Column("source", Text, nullable=False),
    Column("is_foreign", Boolean, nullable=False, server_default=text("false")),
    Column("text", Text, nullable=False, server_default=text("''")),
    Column("context", Text, nullable=False, server_default=text("''")),     # of her own message she replied to
    Column("file_id", Text),                                                # of the photo the words were under
    Column("sent_at", TIMESTAMP(timezone=True), nullable=False),
)
