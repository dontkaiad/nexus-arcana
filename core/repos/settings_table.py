"""core/repos/settings_table.py — the owner's settings of the core (#421, ADR-0058 section 7).

One row per Telegram account (`tg_id`, the grain the timezone and the city always had), the owner key `user_id` beside it.
Read only through `core/location.py:get_user_tz` / `get_user_city`, written only through `set_user_location`.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, Column, MetaData, SmallInteger, Table, Text, TIMESTAMP, text

metadata = MetaData()

user_settings = Table(
    "user_settings", metadata,
    Column("tg_id",       BigInteger, primary_key=True, autoincrement=False),
    Column("user_id",     Text, nullable=False, server_default=text("''")),
    Column("utc_offset",  SmallInteger, nullable=True),
    Column("city",        Text, nullable=True),
    Column("updated_at",  TIMESTAMP(timezone=True), server_default=text("now()")),
)
