"""mcp_memory_writes: a journal of facts written to Memory through the MCP token (ADR-0049)

Revision ID: f2b4c6d8e0a1
Revises: e1a3b5c7d902

Additive: a new table, nothing existing changes, so the previous code version keeps working. One row per write; it is the only
place that says "this fact was written by the agent" for an updated row and keeps the previous state for the undo.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "f2b4c6d8e0a1"
down_revision: Union[str, Sequence[str], None] = "e1a3b5c7d902"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mcp_memory_writes",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("memory_id", sa.BigInteger(), sa.ForeignKey("memories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("op", sa.Text(), nullable=False),
        # the text this write left in the row: an undo is refused when the row was edited since
        sa.Column("fact_after", sa.Text(), nullable=False),
        # the columns an update overwrote, as they were; NULL for a new row
        sa.Column("prev", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("undone_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("op IN ('created', 'updated')", name="ck_mcp_memory_writes_op"),
    )
    op.create_index("ix_mcp_memory_writes_user", "mcp_memory_writes", ["user_id", "id"])
    op.create_index("ix_mcp_memory_writes_memory", "mcp_memory_writes", ["memory_id"])


def downgrade() -> None:
    op.drop_index("ix_mcp_memory_writes_memory", table_name="mcp_memory_writes")
    op.drop_index("ix_mcp_memory_writes_user", table_name="mcp_memory_writes")
    op.drop_table("mcp_memory_writes")
