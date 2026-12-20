"""lists: a journal of inventory additions made by an agent over MCP, for undo (ADR-0061)

Revision ID: c7e9a1b3d5f2
Revises: a2c4e6f8b0d1

Additive: a new table, nothing existing changes, so the previous code version keeps working. One row per addition written
through the lists token: the ids of the rows it created. The undo works only on such rows.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "c7e9a1b3d5f2"
down_revision: Union[str, Sequence[str], None] = "a2c4e6f8b0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "nexus_lists_mcp_writes",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("item_ids", postgresql.ARRAY(sa.BigInteger()), nullable=False),   # nexus_lists rows the addition created
        sa.Column("undone_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("action IN ('inventory_add')", name="ck_nexus_lists_mcp_writes_action"),
    )
    op.create_index("ix_nexus_lists_mcp_writes_user", "nexus_lists_mcp_writes", ["user_id", "id"])


def downgrade() -> None:
    op.drop_index("ix_nexus_lists_mcp_writes_user", table_name="nexus_lists_mcp_writes")
    op.drop_table("nexus_lists_mcp_writes")
