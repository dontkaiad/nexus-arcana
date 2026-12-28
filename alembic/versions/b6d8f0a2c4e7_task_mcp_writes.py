"""tasks: a journal of task writes made by an assistant over MCP, for undo (#661)

Revision ID: b6d8f0a2c4e7
Revises: d8f0b2c4a6e1

Additive: a new table, nothing existing changes, so the previous code version keeps working.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "b6d8f0a2c4e7"
down_revision: Union[str, Sequence[str], None] = "d8f0b2c4a6e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "task_mcp_writes",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("task_id", sa.BigInteger(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("before", postgresql.JSONB()),
        sa.Column("after", postgresql.JSONB(), nullable=False),
        sa.Column("client", sa.Text(), nullable=False),
        sa.Column("undone_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("action IN ('create', 'reschedule')", name="ck_task_mcp_writes_action"),
    )
    op.create_index("ix_task_mcp_writes_user", "task_mcp_writes", ["user_id", "id"])


def downgrade() -> None:
    op.drop_index("ix_task_mcp_writes_user", table_name="task_mcp_writes")
    op.drop_table("task_mcp_writes")
