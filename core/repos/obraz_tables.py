"""core/repos/obraz_tables.py — SQLAlchemy Core tables of the wardrobe / care domain (Atelier).

Mirrors Alembic migration a6c8d0e2f457. Enumerations live here: the repo validates against them,
the migration repeats them as CHECK constraints.
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger, Column, Date, ForeignKey, MetaData, Numeric, SmallInteger, Table, Text, TIMESTAMP,
    UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import ARRAY

metadata = MetaData()

# code → Russian label (the label is also what the deterministic lookup matches for a type)
ITEM_TYPES = {
    "clothing": "одежда", "shoes": "обувь", "jewelry": "украшения", "perfume": "парфюм",
    "hygiene": "гигиена", "care": "уход", "accessory": "аксессуар",
}
ITEM_STATES = ("owned", "wishlist", "archived")
ITEM_CONDITIONS = ("in_use", "repair", "discard", "keepsake")
ITEM_AVAILABILITY = ("in_stock", "running_low", "out")
SEASONS = ("winter", "spring", "summer", "autumn")
PRIORITY_MIN, PRIORITY_MAX = 1, 3          # 1 = most wanted
PROFILE_SECTIONS = ("color_type", "figure", "wear_rules", "palette")


def _id() -> Column:
    return Column("id", BigInteger, primary_key=True, autoincrement=True)


def _owner() -> Column:
    return Column("user_id", Text, nullable=False)


def _stamps() -> tuple:
    return (Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
            Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")))


obraz_items = Table(
    "obraz_items", metadata,
    _id(), _owner(),
    Column("type",            Text, nullable=False),
    Column("name",            Text, nullable=False),
    Column("brand",           Text),
    Column("state",           Text, nullable=False, server_default=text("'owned'")),
    Column("condition",       Text),
    Column("color",           Text),
    Column("seasons",         ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("purchase_price",  Numeric(12, 2)),
    Column("purchased_on",    Date),
    Column("wear_notes",      Text),
    Column("care_notes",      Text),
    Column("cat_risk",        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("why_this",        Text),
    Column("usage_notes",     Text),
    Column("availability",    Text),
    Column("priority",        SmallInteger),
    Column("photo_public_id", Text),
    Column("notes",           Text),
    *_stamps(),
)

obraz_item_links = Table(
    "obraz_item_links", metadata,
    _id(), _owner(),
    Column("item_id",    BigInteger, ForeignKey("obraz_items.id", ondelete="CASCADE"), nullable=False),
    Column("shop",       Text),
    Column("url",        Text, nullable=False),
    Column("price",      Numeric(12, 2)),
    Column("checked_on", Date),
    *_stamps(),
)

obraz_item_analogs = Table(
    "obraz_item_analogs", metadata,
    Column("item_id",        BigInteger, ForeignKey("obraz_items.id", ondelete="CASCADE"), primary_key=True),
    Column("analog_item_id", BigInteger, ForeignKey("obraz_items.id", ondelete="CASCADE"), primary_key=True),
    _owner(),
    *_stamps(),
)

obraz_routines = Table(
    "obraz_routines", metadata,
    _id(), _owner(),
    Column("name",        Text, nullable=False),
    Column("steps",       ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("periodicity", Text),
    Column("notes",       Text),
    *_stamps(),
)

obraz_profile = Table(
    "obraz_profile", metadata,
    _id(), _owner(),
    Column("section", Text, nullable=False),
    Column("content", Text, nullable=False, server_default=text("''")),
    Column("entries", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    *_stamps(),
    UniqueConstraint("user_id", "section", name="uq_obraz_profile_section"),
)

body_measurements = Table(
    "body_measurements", metadata,
    _id(), _owner(),
    Column("measured_on", Date, nullable=False),
    Column("metric",      Text, nullable=False),
    Column("value",       Numeric(7, 2), nullable=False),
    Column("unit",        Text, nullable=False, server_default=text("'cm'")),
    Column("note",        Text),
    *_stamps(),
    UniqueConstraint("user_id", "measured_on", "metric", name="uq_body_measurements_day"),
)
