"""tasks: where a repeating task stands by its series while this one time is moved (#751)

Revision ID: c7e9a1b3d5f8
Revises: b6d8f0a2c4e7

Additive: two nullable columns. The previous code version does not read them.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "c7e9a1b3d5f8"
down_revision: Union[str, Sequence[str], None] = "b6d8f0a2c4e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("series_reminder", sa.Text()))
    op.add_column("tasks", sa.Column("series_deadline", sa.Text()))


def downgrade() -> None:
    op.drop_column("tasks", "series_deadline")
    op.drop_column("tasks", "series_reminder")
