"""a memory fact remembers which exported projects it came from

Revision ID: e5a7b9c1d3f4
Revises: d4f6a8c0e2b3

`memories.import_sources` — the source projects of an imported fact (`source = 'import_claude'`, ADR-0053); NULL for every
other row. The review screen groups pending facts by it.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "e5a7b9c1d3f4"
down_revision: Union[str, Sequence[str], None] = "d4f6a8c0e2b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("memories", sa.Column("import_sources", sa.ARRAY(sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column("memories", "import_sources")
