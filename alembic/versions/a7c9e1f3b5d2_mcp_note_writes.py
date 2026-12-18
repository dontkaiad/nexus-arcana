"""mcp_note_writes: a journal of ideas written to Notes through the MCP notes token (ADR-0050)

Revision ID: a7c9e1f3b5d2
Revises: f2b4c6d8e0a1

Additive: a new table, nothing existing changes, so the previous code version keeps working. One row per idea written by the agent:
it is the only place that says "this note was written by the agent", and the undo works only on such rows.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7c9e1f3b5d2"
down_revision: Union[str, Sequence[str], None] = "f2b4c6d8e0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mcp_note_writes",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("note_id", sa.BigInteger(), sa.ForeignKey("notes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("undone_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_index("ix_mcp_note_writes_user", "mcp_note_writes", ["user_id", "id"])
    op.create_index("ix_mcp_note_writes_note", "mcp_note_writes", ["note_id"])


def downgrade() -> None:
    op.drop_index("ix_mcp_note_writes_note", table_name="mcp_note_writes")
    op.drop_index("ix_mcp_note_writes_user", table_name="mcp_note_writes")
    op.drop_table("mcp_note_writes")
