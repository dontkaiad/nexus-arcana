"""obraz: the owner keeps the wardrobe plan in the Atelier

Revision ID: b916c3e8d2f4
Revises: a705e46d4172

`obraz_targets.type` — the part of the Atelier a target belongs to (the item types: clothing, jewelry, care,
hygiene…). Filled for existing targets whose counted things are all of one type; the rest stay without one.
`import_key` — the name and spec the import knows a target by, frozen when the owner first changes it by hand, so
a renamed target is still found and is not created twice. `removed_at` — the owner removed the target: it is not
shown or counted, and a reload of the import does not bring it back. Additive and nullable: the previous code
version reads and writes the table as before.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "b916c3e8d2f4"
down_revision: Union[str, Sequence[str], None] = "a705e46d4172"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TYPES = "('clothing','shoes','jewelry','perfume','hygiene','care','accessory')"


def upgrade() -> None:
    op.add_column("obraz_targets", sa.Column("type", sa.Text(), nullable=True))
    op.add_column("obraz_targets", sa.Column("import_key", sa.Text(), nullable=True))
    op.add_column("obraz_targets", sa.Column("removed_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.create_check_constraint("ck_obraz_targets_type", "obraz_targets", f"type IS NULL OR type IN {TYPES}")
    op.execute("""
        UPDATE obraz_targets t SET type = one.type
        FROM (SELECT l.target_id, min(i.type) AS type
              FROM obraz_target_links l JOIN obraz_items i ON i.id = l.item_id
              WHERE NOT l.excluded
              GROUP BY l.target_id
              HAVING count(DISTINCT i.type) = 1) one
        WHERE t.id = one.target_id
    """)


def downgrade() -> None:
    op.drop_constraint("ck_obraz_targets_type", "obraz_targets", type_="check")
    op.drop_column("obraz_targets", "removed_at")
    op.drop_column("obraz_targets", "import_key")
    op.drop_column("obraz_targets", "type")
