"""proposals of the memory cleanup: one summary for a group of pending facts

Revision ID: f6b8c0d2e4a6
Revises: e5a7b9c1d3f4

`memory_cleanup_groups` — what `scripts/memory_cleanup.py` proposes (ADR-0054). A row changes nothing by itself: the owner
accepts or rejects it on the review screen; `undo_state` keeps what the source rows were before the decision.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "f6b8c0d2e4a6"
down_revision: Union[str, Sequence[str], None] = "e5a7b9c1d3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "memory_cleanup_groups",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="open"),
        sa.Column("fact_ids", postgresql.ARRAY(sa.BigInteger()), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("subject_ok", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("other_name", sa.Text()),
        sa.Column("stale", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("model", sa.Text()),
        sa.Column("result_id", sa.BigInteger()),
        sa.Column("undo_state", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('open', 'accepted', 'rejected')", name="ck_memory_cleanup_groups_status"),
    )
    op.create_index("ix_memory_cleanup_groups_open", "memory_cleanup_groups", ["user_id", "status"])


def downgrade() -> None:
    op.drop_table("memory_cleanup_groups")
