"""obraz_import

Lossless import for Atelier: whole source documents, a staging area for extracted fragments, guides and outfit
formulas; `attrs` for what has no column; `trust` and `source_id` on everything importable; care/cosmetics fields
and a purchase number on items; a verdict on shop links and analogs.
Also: size / material / role / replacement rule and a `rejected` state on items, wardrobe targets, services,
routine schedules with structured steps, a promo date on links, date precision of a measurement, and two more
common measure types.

Purely additive: new tables, nullable or defaulted columns and wider CHECK lists. The old `obraz_routines.steps`
(text[]) stays and mirrors the step texts, so the previous code version keeps working. Rollback drops what was
added (imported text is lost); rejected items become archived.

Revision ID: c8e0f2a4b679
Revises: b7d9e1f3a568
Create Date: 2026-12-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision: str = "c8e0f2a4b679"
down_revision: Union[str, Sequence[str], None] = "b7d9e1f3a568"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TRUST = "trust IN ('stated','ai_generated','needs_check')"
VERDICT = "verdict IN ('fits','backup','rejected','unchecked')"
SEASONS = "seasons <@ ARRAY['winter','spring','summer','autumn']::text[]"
PROVENANCE = ("obraz_items", "obraz_item_links", "obraz_routines", "obraz_profile", "body_measurements")
WITH_ATTRS = ("obraz_items", "obraz_routines", "obraz_profile")
ITEM_FIELDS = ("composition", "volume", "opened_on", "expires_on", "areas", "usage_frequency", "routine_order",
               "purchase_no", "size", "material", "role", "replace_when")
STATES_BEFORE = "state IN ('owned','wishlist','archived')"
STATES = "state IN ('owned','wishlist','archived','rejected')"
NEW_TYPES = ("талия", "бёдра", "рост", "обхват запястья", "ширина плеч", "длина ладони")      # all in см
ADDED_TYPES = ("обхват запястья", "длина ладони")                  # the ones the dictionary did not have


def _id() -> sa.Column:
    return sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True)


def _owner() -> sa.Column:
    return sa.Column("user_id", sa.Text(), nullable=False)


def _list(name: str) -> sa.Column:
    return sa.Column(name, ARRAY(sa.Text()), nullable=False, server_default=sa.text("'{}'::text[]"))


def _object(name: str) -> sa.Column:
    return sa.Column(name, JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"))


def _trust() -> sa.Column:
    return sa.Column("trust", sa.Text(), nullable=False, server_default=sa.text("'stated'"))


def _verdict() -> list:
    return [sa.Column("verdict", sa.Text(), nullable=False, server_default=sa.text("'unchecked'")),
            sa.Column("verdict_reason", sa.Text())]


def _stamps() -> list:
    return [sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))]


def _source(**kw) -> sa.Column:
    # RESTRICT: a document that something came from is never removed from under it
    return sa.Column("source_id", sa.BigInteger(), sa.ForeignKey("obraz_sources.id", ondelete="RESTRICT"), **kw)


def upgrade() -> None:
    op.create_table(
        "obraz_sources",
        _id(), _owner(),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("location", sa.Text()),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("priority", sa.SmallInteger(), nullable=False),          # 1 = current documents, 2 = old ones
        sa.Column("imported_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        *_stamps(),
        sa.CheckConstraint("origin IN ('notion','gdrive','file')", name="ck_obraz_sources_origin"),
        sa.CheckConstraint("priority BETWEEN 1 AND 9", name="ck_obraz_sources_priority"),
        sa.UniqueConstraint("user_id", "content_hash", name="uq_obraz_sources_hash"),
    )

    for table in PROVENANCE:
        op.add_column(table, _trust())
        op.add_column(table, _source())
        op.create_check_constraint(f"ck_{table}_trust", table, TRUST)
    for table in WITH_ATTRS:
        op.add_column(table, _object("attrs"))

    op.add_column("obraz_items", sa.Column("composition", sa.Text()))
    op.add_column("obraz_items", sa.Column("volume", sa.Text()))
    op.add_column("obraz_items", sa.Column("opened_on", sa.Date()))
    op.add_column("obraz_items", sa.Column("expires_on", sa.Date()))
    op.add_column("obraz_items", _list("areas"))
    op.add_column("obraz_items", sa.Column("usage_frequency", sa.Text()))
    op.add_column("obraz_items", sa.Column("routine_order", sa.SmallInteger()))
    op.add_column("obraz_items", sa.Column("purchase_no", sa.Integer()))
    op.create_check_constraint("ck_obraz_items_purchase_no", "obraz_items", "purchase_no IS NULL OR purchase_no > 0")
    # a number stays with the item after it is bought, so it is unique over all of the owner's items
    op.create_index("uq_obraz_items_purchase_no", "obraz_items", ["user_id", "purchase_no"], unique=True,
                    postgresql_where=sa.text("purchase_no IS NOT NULL"))

    op.add_column("obraz_items", sa.Column("size", sa.Text()))
    op.add_column("obraz_items", sa.Column("material", sa.Text()))
    op.add_column("obraz_items", sa.Column("role", sa.Text()))
    op.add_column("obraz_items", sa.Column("replace_when", sa.Text()))
    op.create_check_constraint("ck_obraz_items_role", "obraz_items", "role IS NULL OR role IN ('primary','backup','avoid')")
    op.drop_constraint("ck_obraz_items_state", "obraz_items", type_="check")
    op.create_check_constraint("ck_obraz_items_state", "obraz_items", STATES)

    op.add_column("obraz_item_links", sa.Column("promo_until", sa.Date()))

    op.add_column("obraz_routines", sa.Column("schedule_kind", sa.Text()))
    op.add_column("obraz_routines", sa.Column("every_n_days", sa.Integer()))
    op.add_column("obraz_routines", sa.Column("condition", sa.Text()))
    op.add_column("obraz_routines", sa.Column("step_list", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.create_check_constraint(
        "ck_obraz_routines_schedule", "obraz_routines",
        "schedule_kind IS NULL OR schedule_kind IN ('daily_am','daily_pm','every_n_days','weekly','monthly','rare')")
    op.create_check_constraint("ck_obraz_routines_every", "obraz_routines", "every_n_days IS NULL OR every_n_days > 0")
    op.execute("UPDATE obraz_routines SET step_list = COALESCE((SELECT jsonb_agg(jsonb_build_object('order', n, 'text', s) "
               "ORDER BY n) FROM unnest(steps) WITH ORDINALITY AS u(s, n)), '[]'::jsonb)")

    op.add_column("body_measurements", sa.Column("date_precision", sa.Text(), nullable=False,
                                                 server_default=sa.text("'exact'")))
    op.create_check_constraint("ck_body_measurements_precision", "body_measurements",
                               "date_precision IN ('exact','approx')")
    for name in NEW_TYPES:
        op.execute(sa.text(
            "INSERT INTO obraz_measure_types (user_id, name, unit, position) "
            "SELECT NULL, :name, 'см', COALESCE(max(position), 0) + 10 FROM obraz_measure_types "
            "HAVING NOT EXISTS (SELECT 1 FROM obraz_measure_types WHERE user_id IS NULL "
            "AND translate(lower(name), 'ё', 'е') = translate(lower(:name), 'ё', 'е'))").bindparams(name=name))

    op.create_table(
        "obraz_targets",                                   # how many of something the wardrobe should have
        _id(), _owner(),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("spec", sa.Text()),
        sa.Column("target_qty", sa.Integer(), nullable=False),
        sa.Column("note", sa.Text()),
        _object("attrs"),
        _trust(),
        _source(),
        *_stamps(),
        sa.CheckConstraint(TRUST, name="ck_obraz_targets_trust"),
        sa.CheckConstraint("target_qty > 0", name="ck_obraz_targets_qty"),
        sa.CheckConstraint("char_length(category) BETWEEN 1 AND 80", name="ck_obraz_targets_category"),
    )
    op.create_index("ix_obraz_targets_owner", "obraz_targets", ["user_id"])

    op.create_table(
        "obraz_services",                                  # salons, masters, ateliers, clinics
        _id(), _owner(),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("url", sa.Text()),
        sa.Column("address", sa.Text()),
        sa.Column("price_note", sa.Text()),
        sa.Column("valid_until", sa.Date()),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'found'")),
        sa.Column("notes", sa.Text()),
        _object("attrs"),
        _trust(),
        _source(),
        *_stamps(),
        sa.CheckConstraint(TRUST, name="ck_obraz_services_trust"),
        sa.CheckConstraint("kind IN ('salon','master','atelier','clinic')", name="ck_obraz_services_kind"),
        sa.CheckConstraint("status IN ('found','contacted','used')", name="ck_obraz_services_status"),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 200", name="ck_obraz_services_name"),
    )
    op.create_index("ix_obraz_services_owner", "obraz_services", ["user_id"])

    # shop links already have shop, price and checked_on (the date of that price)
    for column in _verdict():
        op.add_column("obraz_item_links", column)
    op.create_check_constraint("ck_obraz_item_links_verdict", "obraz_item_links", VERDICT)
    for column in [*_verdict(), sa.Column("price", sa.Numeric(12, 2)), sa.Column("price_date", sa.Date()),
                   sa.Column("shop", sa.Text())]:
        op.add_column("obraz_item_analogs", column)
    op.create_check_constraint("ck_obraz_item_analogs_verdict", "obraz_item_analogs", VERDICT)
    op.create_check_constraint("ck_obraz_item_analogs_price", "obraz_item_analogs", "price IS NULL OR price >= 0")

    op.create_table(
        "obraz_guides",
        _id(), _owner(),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body_md", sa.Text(), nullable=False),
        _list("tags"),
        sa.Column("category", sa.Text()),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("obraz_items.id", ondelete="SET NULL")),
        sa.Column("routine_id", sa.BigInteger(), sa.ForeignKey("obraz_routines.id", ondelete="SET NULL")),
        _source(),
        _trust(),
        _list("images"),
        _object("attrs"),
        *_stamps(),
        sa.CheckConstraint(TRUST, name="ck_obraz_guides_trust"),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_obraz_guides_title"),
    )
    op.create_index("ix_obraz_guides_owner", "obraz_guides", ["user_id"])

    op.create_table(
        "obraz_looks",
        _id(), _owner(),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("scenario", sa.Text()),
        _list("seasons"),
        sa.Column("weather", sa.Text()),
        sa.Column("notes", sa.Text()),
        _object("attrs"),
        _trust(),
        _source(),
        *_stamps(),
        sa.CheckConstraint(TRUST, name="ck_obraz_looks_trust"),
        sa.CheckConstraint(SEASONS, name="ck_obraz_looks_seasons"),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_obraz_looks_title"),
    )
    op.create_index("ix_obraz_looks_owner", "obraz_looks", ["user_id"])

    op.create_table(
        "obraz_look_items",
        _id(), _owner(),
        sa.Column("look_id", sa.BigInteger(), sa.ForeignKey("obraz_looks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("obraz_items.id", ondelete="SET NULL")),
        sa.Column("purchase_no", sa.Integer()),          # resolved when read: the item may appear later
        sa.Column("free_text", sa.Text()),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("0")),
        *_stamps(),
        sa.CheckConstraint("purchase_no IS NULL OR purchase_no > 0", name="ck_obraz_look_items_purchase_no"),
    )
    op.create_index("ix_obraz_look_items_look", "obraz_look_items", ["look_id", "position"])
    op.create_index("ix_obraz_look_items_item", "obraz_look_items", ["item_id"])

    op.create_table(
        "obraz_import_staging",
        _id(), _owner(),
        _source(nullable=False),
        sa.Column("source_ref", sa.Text()),
        sa.Column("target_type", sa.Text(), nullable=False),
        _object("payload"),
        sa.Column("confidence", sa.Numeric(4, 3)),
        sa.Column("trust", sa.Text(), nullable=False, server_default=sa.text("'needs_check'")),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("notes", sa.Text()),
        sa.Column("fragment_hash", sa.Text(), nullable=False),     # of the fragment as loaded, edits keep it
        sa.Column("error", sa.Text()),                             # why the last commit of this row failed
        sa.Column("result_id", sa.BigInteger()),                   # the row a committed fragment became
        sa.Column("legacy_of", sa.BigInteger()),                   # the current row a legacy version gave way to
        sa.Column("exclude_reason", sa.Text()),                    # why a fragment is deliberately not imported
        *_stamps(),
        sa.CheckConstraint(TRUST, name="ck_obraz_import_staging_trust"),
        sa.CheckConstraint(
            "target_type IN ('item','routine','profile','guide','wishlist','measure','look','target','service','unmapped')",
            name="ck_obraz_import_staging_target"),
        sa.CheckConstraint("status IN ('pending','approved','rejected','committed','legacy','excluded')",
                           name="ck_obraz_import_staging_status"),
        sa.CheckConstraint("confidence IS NULL OR confidence BETWEEN 0 AND 1",
                           name="ck_obraz_import_staging_confidence"),
        sa.UniqueConstraint("source_id", "fragment_hash", name="uq_obraz_import_staging_fragment"),
    )
    op.create_index("ix_obraz_import_staging_owner", "obraz_import_staging", ["user_id", "status", "target_type"])


def downgrade() -> None:
    for table in ("obraz_import_staging", "obraz_look_items", "obraz_looks", "obraz_guides", "obraz_targets",
                  "obraz_services"):
        op.drop_table(table)
    # a type that already has measurements stays: the previous code reads any type
    for name in ADDED_TYPES:
        op.execute(sa.text(
            "DELETE FROM obraz_measure_types t WHERE t.user_id IS NULL AND t.name = :name "
            "AND NOT EXISTS (SELECT 1 FROM body_measurements m WHERE m.type_id = t.id)").bindparams(name=name))
    op.drop_constraint("ck_body_measurements_precision", "body_measurements", type_="check")
    op.drop_column("body_measurements", "date_precision")
    op.drop_constraint("ck_obraz_routines_every", "obraz_routines", type_="check")
    op.drop_constraint("ck_obraz_routines_schedule", "obraz_routines", type_="check")
    for column in ("schedule_kind", "every_n_days", "condition", "step_list"):
        op.drop_column("obraz_routines", column)
    op.drop_column("obraz_item_links", "promo_until")
    op.execute("UPDATE obraz_items SET state = 'archived' WHERE state = 'rejected'")
    op.drop_constraint("ck_obraz_items_state", "obraz_items", type_="check")
    op.create_check_constraint("ck_obraz_items_state", "obraz_items", STATES_BEFORE)
    op.drop_constraint("ck_obraz_items_role", "obraz_items", type_="check")
    op.drop_constraint("ck_obraz_item_analogs_price", "obraz_item_analogs", type_="check")
    op.drop_constraint("ck_obraz_item_analogs_verdict", "obraz_item_analogs", type_="check")
    for column in ("verdict", "verdict_reason", "price", "price_date", "shop"):
        op.drop_column("obraz_item_analogs", column)
    op.drop_constraint("ck_obraz_item_links_verdict", "obraz_item_links", type_="check")
    for column in ("verdict", "verdict_reason"):
        op.drop_column("obraz_item_links", column)
    op.drop_index("uq_obraz_items_purchase_no", "obraz_items")
    op.drop_constraint("ck_obraz_items_purchase_no", "obraz_items", type_="check")
    for column in ITEM_FIELDS:
        op.drop_column("obraz_items", column)
    for table in WITH_ATTRS:
        op.drop_column(table, "attrs")
    for table in PROVENANCE:
        op.drop_constraint(f"ck_{table}_trust", table, type_="check")
        op.drop_column(table, "source_id")
        op.drop_column(table, "trust")
    op.drop_table("obraz_sources")
