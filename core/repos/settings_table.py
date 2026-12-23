"""core/repos/settings_table.py — the owner's settings of the core (#421, ADR-0058 section 7).

`owner_settings` is the table: one row per owner (`user_id`), whatever number of Telegram accounts she writes from (#468).
`user_settings` (one row per account, #421) is the old shape: it is only a read fallback until `scripts/settings_owner_move.py` has copied
its rows, and it is not written any more.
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

owner_settings = Table(
    "owner_settings", metadata,
    Column("user_id",     Text, primary_key=True),
    Column("utc_offset",  SmallInteger, nullable=True),
    Column("city",        Text, nullable=True),
    Column("updated_at",  TIMESTAMP(timezone=True), server_default=text("now()")),
)
