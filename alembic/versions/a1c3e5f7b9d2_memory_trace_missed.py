"""memory_trace: a search marked «не то» by the owner (#491)

Revision ID: a1c3e5f7b9d2
Revises: e5a7c9d1f3b4
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1c3e5f7b9d2"
down_revision: Union[str, None] = "e5a7c9d1f3b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("memory_trace", sa.Column("missed", sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    op.drop_column("memory_trace", "missed")
