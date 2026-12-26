"""atelier: drop the tables of the old Atelier (#415)

Revision ID: f6b8d0e2a4c5
Revises: a1c3e5f7b9d2

The wardrobe and care live in a service of their own (dontkaiad/heylark-atelier) with its own database; Nexus reaches it
over the module API and reads none of these tables. The data was copied there before the switch.

There is no downgrade in code: the rows cannot be rebuilt. To go back, restore the dump of exactly these tables that was
taken before the drop:

    pg_restore -d <database> --no-owner --single-transaction <dump>

That alone brings the data back. While the restored tables stand next to this code, the data export refuses them as not
classified: restore into a separate database to read them, or drop them after use. Only if this revision is also reverted from the code, tell alembic where it is
(`--purge`, because it no longer knows the revision it finds): `alembic stamp --purge a1c3e5f7b9d2`.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "f6b8d0e2a4c5"
down_revision: Union[str, Sequence[str], None] = "a1c3e5f7b9d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = (
    "body_measurements", "obraz_care_marks", "obraz_guides", "obraz_import_staging", "obraz_item_analogs", "obraz_item_links",
    "obraz_items", "obraz_look_items", "obraz_looks", "obraz_mcp_writes", "obraz_measure_types", "obraz_profile",
    "obraz_rates", "obraz_routines", "obraz_services", "obraz_sources", "obraz_target_links", "obraz_targets", "obraz_wears",
)


def upgrade() -> None:
    # one statement: the foreign keys between these tables need no order, and one from outside would stop the drop (no CASCADE)
    op.execute("DROP TABLE " + ", ".join(TABLES))


def downgrade() -> None:
    raise RuntimeError("the old Atelier tables come back from their dump, not from code: see the docstring of this revision")
