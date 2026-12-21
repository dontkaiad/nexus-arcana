"""memory_placement_batches: facts whose only change is the section, applied together and undone together (#424)

Revision ID: d4f6a8b0c2e5
Revises: d9e1f3a5b7c2

A fact that keeps its text and only gets a section needs no review card. The whole set is applied at once after a dump, and
one row keeps what each fact had before, so a single command puts everything back.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4f6a8b0c2e5"
down_revision: Union[str, Sequence[str], None] = "d9e1f3a5b7c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "memory_placement_batches",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default="applied"),
        sa.Column("items", postgresql.JSONB(), nullable=False),     # [{id, section_id, was_section_id}]
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("undone_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('applied', 'undone')", name="ck_memory_placement_batches_status"),
    )
    op.create_index("ix_memory_placement_batches_user", "memory_placement_batches", ["user_id", "status"])


def downgrade() -> None:
    op.drop_table("memory_placement_batches")
