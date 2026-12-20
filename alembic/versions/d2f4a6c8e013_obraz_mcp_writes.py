"""obraz: a journal of wardrobe changes made by an agent over MCP, for undo (#414)

Revision ID: d2f4a6c8e013
Revises: c1e3a5b7d9f2

Additive: a new table, nothing existing changes, so the previous code version keeps working. One row per change written
through the wardrobe write token: which action, which record, and what it was before. The undo works only on such rows.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "d2f4a6c8e013"
down_revision: Union[str, Sequence[str], None] = "c1e3a5b7d9f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ACTIONS = "action IN ('wishlist_add','target_change','target_count','look_add','condition_set')"


def upgrade() -> None:
    op.create_table(
        "obraz_mcp_writes",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("ref_id", sa.BigInteger(), nullable=False),        # the item, target or look changed
        sa.Column("item_id", sa.BigInteger()),                      # the thing counted towards a target
        sa.Column("before", postgresql.JSONB(), nullable=True),     # what the undo puts back; null: the row was new
        sa.Column("undone_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(ACTIONS, name="ck_obraz_mcp_writes_action"),
    )
    op.create_index("ix_obraz_mcp_writes_user", "obraz_mcp_writes", ["user_id", "id"])


def downgrade() -> None:
    op.drop_index("ix_obraz_mcp_writes_user", table_name="obraz_mcp_writes")
    op.drop_table("obraz_mcp_writes")
