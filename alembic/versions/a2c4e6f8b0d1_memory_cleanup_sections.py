"""cleanup cards of sections: kind, section and payload of a consolidation proposal (ADR-0058 §12, #424)

Revision ID: a2c4e6f8b0d1
Revises: f1b3d5e7a9c2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "a2c4e6f8b0d1"
down_revision: Union[str, Sequence[str], None] = "f1b3d5e7a9c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("memory_cleanup_groups", sa.Column("kind", sa.Text(), nullable=False, server_default="summary"))
    op.add_column("memory_cleanup_groups", sa.Column("section_id", sa.BigInteger(),
                                                     sa.ForeignKey("memory_sections.id", ondelete="SET NULL")))
    op.add_column("memory_cleanup_groups", sa.Column("payload", postgresql.JSONB()))
    op.create_check_constraint("ck_memory_cleanup_groups_kind", "memory_cleanup_groups",
                               "kind IN ('summary', 'consolidate')")


def downgrade() -> None:
    op.execute("DELETE FROM memory_cleanup_groups WHERE kind = 'consolidate'")
    op.drop_constraint("ck_memory_cleanup_groups_kind", "memory_cleanup_groups", type_="check")
    for column in ("payload", "section_id", "kind"):
        op.drop_column("memory_cleanup_groups", column)
