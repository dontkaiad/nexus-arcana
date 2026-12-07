"""obraz_tables

Wardrobe / care domain (Atelier): items, shop links, analogs, routines, style profile, body measurements.
Purely additive: six new tables, no existing table or row is touched. Rollback: DROP TABLE (the domain data is lost).

Revision ID: a6c8d0e2f457
Revises: f5b7c9d1e346
Create Date: 2026-12-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "a6c8d0e2f457"
down_revision: Union[str, Sequence[str], None] = "f5b7c9d1e346"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True)


def _owner() -> sa.Column:
    return sa.Column("user_id", sa.Text(), nullable=False)


def _list(name: str) -> sa.Column:
    return sa.Column(name, ARRAY(sa.Text()), nullable=False, server_default=sa.text("'{}'::text[]"))


def _stamps() -> list:
    return [sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))]


def _item_fk(name: str, **kw) -> sa.Column:
    return sa.Column(name, sa.BigInteger(), sa.ForeignKey("obraz_items.id", ondelete="CASCADE"), nullable=False, **kw)


def upgrade() -> None:
    op.create_table(
        "obraz_items",
        _id(), _owner(),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("brand", sa.Text()),
        sa.Column("state", sa.Text(), nullable=False, server_default=sa.text("'owned'")),
        sa.Column("condition", sa.Text()),
        sa.Column("color", sa.Text()),
        _list("seasons"),
        sa.Column("purchase_price", sa.Numeric(12, 2)),
        sa.Column("purchased_on", sa.Date()),
        sa.Column("wear_notes", sa.Text()),
        sa.Column("care_notes", sa.Text()),
        _list("cat_risk"),
        sa.Column("why_this", sa.Text()),
        sa.Column("usage_notes", sa.Text()),
        sa.Column("availability", sa.Text()),
        sa.Column("priority", sa.SmallInteger()),
        sa.Column("photo_public_id", sa.Text()),
        sa.Column("notes", sa.Text()),
        *_stamps(),
        sa.CheckConstraint("type IN ('clothing','shoes','jewelry','perfume','hygiene','care','accessory')",
                           name="ck_obraz_items_type"),
        sa.CheckConstraint("state IN ('owned','wishlist','archived')", name="ck_obraz_items_state"),
        sa.CheckConstraint("condition IS NULL OR condition IN ('in_use','repair','discard','keepsake')",
                           name="ck_obraz_items_condition"),
        sa.CheckConstraint("availability IS NULL OR availability IN ('in_stock','running_low','out')",
                           name="ck_obraz_items_availability"),
        sa.CheckConstraint("seasons <@ ARRAY['winter','spring','summer','autumn']::text[]",
                           name="ck_obraz_items_seasons"),
        sa.CheckConstraint("priority IS NULL OR priority BETWEEN 1 AND 3", name="ck_obraz_items_priority"),
        sa.CheckConstraint("purchase_price IS NULL OR purchase_price >= 0", name="ck_obraz_items_price"),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 200", name="ck_obraz_items_name"),
    )
    op.create_index("ix_obraz_items_owner", "obraz_items", ["user_id", "state", "type"])

    op.create_table(
        "obraz_item_links",
        _id(), _owner(),
        _item_fk("item_id"),
        sa.Column("shop", sa.Text()),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("price", sa.Numeric(12, 2)),
        sa.Column("checked_on", sa.Date()),
        *_stamps(),
        sa.CheckConstraint("url ~* '^https?://'", name="ck_obraz_item_links_url"),
        sa.CheckConstraint("price IS NULL OR price >= 0", name="ck_obraz_item_links_price"),
    )
    op.create_index("ix_obraz_item_links_item", "obraz_item_links", ["item_id"])

    op.create_table(
        "obraz_item_analogs",
        _item_fk("item_id", primary_key=True),
        _item_fk("analog_item_id", primary_key=True),
        _owner(),
        *_stamps(),
        sa.CheckConstraint("item_id <> analog_item_id", name="ck_obraz_item_analogs_self"),
    )
    op.create_index("ix_obraz_item_analogs_analog", "obraz_item_analogs", ["analog_item_id"])

    op.create_table(
        "obraz_routines",
        _id(), _owner(),
        sa.Column("name", sa.Text(), nullable=False),
        _list("steps"),
        sa.Column("periodicity", sa.Text()),
        sa.Column("notes", sa.Text()),
        *_stamps(),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 200", name="ck_obraz_routines_name"),
    )
    op.create_index("ix_obraz_routines_owner", "obraz_routines", ["user_id"])

    op.create_table(
        "obraz_profile",
        _id(), _owner(),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=sa.text("''")),
        _list("entries"),
        *_stamps(),
        sa.CheckConstraint("section IN ('color_type','figure','wear_rules','palette')",
                           name="ck_obraz_profile_section"),
        sa.UniqueConstraint("user_id", "section", name="uq_obraz_profile_section"),
    )

    op.create_table(
        "body_measurements",
        _id(), _owner(),
        sa.Column("measured_on", sa.Date(), nullable=False),
        sa.Column("metric", sa.Text(), nullable=False),
        sa.Column("value", sa.Numeric(7, 2), nullable=False),
        sa.Column("unit", sa.Text(), nullable=False, server_default=sa.text("'cm'")),
        sa.Column("note", sa.Text()),
        *_stamps(),
        sa.CheckConstraint("value > 0", name="ck_body_measurements_value"),
        sa.CheckConstraint("char_length(metric) BETWEEN 1 AND 40", name="ck_body_measurements_metric"),
        sa.UniqueConstraint("user_id", "measured_on", "metric", name="uq_body_measurements_day"),
    )


def downgrade() -> None:
    for table in ("body_measurements", "obraz_profile", "obraz_routines", "obraz_item_analogs",
                  "obraz_item_links", "obraz_items"):
        op.drop_table(table)
