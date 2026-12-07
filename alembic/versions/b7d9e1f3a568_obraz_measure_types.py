"""obraz_measure_types

Dictionary of body measurement types (name + one unit). Common types have user_id NULL and are seeded here
(names and units only, no values); a user's own types carry their user_id. body_measurements gets type_id;
existing rows are moved over.

Additive: the old metric / unit columns stay (now optional, unused by the new code), so the previous code version
keeps working after a rollback. Downgrade copies the type name and unit back before dropping the dictionary.

Revision ID: b7d9e1f3a568
Revises: a6c8d0e2f457
Create Date: 2026-12-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b7d9e1f3a568"
down_revision: Union[str, Sequence[str], None] = "a6c8d0e2f457"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COMMON = (
    ("рост", "см"), ("обхват груди", "см"), ("под грудью", "см"), ("талия", "см"), ("бёдра", "см"),
    ("ширина плеч", "см"), ("обхват плеча", "см"), ("обхват бедра", "см"),
    ("длина внутренней стороны ноги", "см"), ("длина стопы", "см"), ("размер обуви", "EU"), ("вес", "кг"),
)

# unit of an old free-text row → unit of the dictionary
_UNIT = ("CASE lower({col}) WHEN 'cm' THEN 'см' WHEN 'см' THEN 'см' WHEN 'mm' THEN 'мм' WHEN 'мм' THEN 'мм' "
         "WHEN 'kg' THEN 'кг' WHEN 'кг' THEN 'кг' WHEN 'eu' THEN 'EU' ELSE 'размер' END")


def upgrade() -> None:
    types = op.create_table(
        "obraz_measure_types",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text()),                       # NULL = common type
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("unit", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default=sa.text("1000")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 40", name="ck_obraz_measure_types_name"),
        sa.CheckConstraint("unit IN ('см','мм','кг','EU','размер')", name="ck_obraz_measure_types_unit"),
    )
    op.execute("CREATE UNIQUE INDEX uq_obraz_measure_types_name "
               "ON obraz_measure_types (COALESCE(user_id, ''), lower(name))")
    op.bulk_insert(types, [{"name": name, "unit": unit, "position": (i + 1) * 10}
                           for i, (name, unit) in enumerate(_COMMON)])

    op.add_column("body_measurements", sa.Column("type_id", sa.BigInteger()))
    op.create_foreign_key("fk_body_measurements_type", "body_measurements", "obraz_measure_types",
                          ["type_id"], ["id"], ondelete="RESTRICT")
    # own types for old names that no common type with the same unit covers
    op.execute(f"""
        INSERT INTO obraz_measure_types (user_id, name, unit)
        SELECT o.user_id,
               CASE WHEN count(*) OVER (PARTITION BY o.user_id, o.metric) > 1
                      OR EXISTS (SELECT 1 FROM obraz_measure_types c WHERE c.user_id IS NULL AND lower(c.name) = o.metric)
                    THEN left(o.metric, 30) || ' (' || o.unit || ')' ELSE o.metric END,
               o.unit
        FROM (SELECT DISTINCT user_id, metric, {_UNIT.format(col='unit')} AS unit FROM body_measurements) o
        WHERE NOT EXISTS (SELECT 1 FROM obraz_measure_types c
                          WHERE c.user_id IS NULL AND lower(c.name) = o.metric AND c.unit = o.unit)
    """)
    op.execute(f"""
        UPDATE body_measurements m SET type_id = t.id FROM obraz_measure_types t
        WHERE (t.user_id IS NULL OR t.user_id = m.user_id)
          AND t.unit = {_UNIT.format(col='m.unit')}
          AND lower(t.name) IN (m.metric, left(m.metric, 30) || ' (' || lower(t.unit) || ')')
    """)
    op.alter_column("body_measurements", "metric", nullable=True)
    op.alter_column("body_measurements", "unit", nullable=True, server_default=None)
    op.create_unique_constraint("uq_body_measurements_type_day", "body_measurements",
                                ["user_id", "measured_on", "type_id"])


def downgrade() -> None:
    op.execute("UPDATE body_measurements m SET metric = lower(t.name), unit = t.unit "
               "FROM obraz_measure_types t WHERE t.id = m.type_id")
    op.drop_constraint("uq_body_measurements_type_day", "body_measurements")
    op.drop_constraint("fk_body_measurements_type", "body_measurements")
    op.drop_column("body_measurements", "type_id")
    op.alter_column("body_measurements", "metric", nullable=False)
    op.alter_column("body_measurements", "unit", nullable=False, server_default=sa.text("'cm'"))
    op.drop_table("obraz_measure_types")
