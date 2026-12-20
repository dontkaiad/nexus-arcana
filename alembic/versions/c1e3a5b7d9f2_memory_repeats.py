"""repeated statements across Memory: statements of facts, clusters of repeats, the «similar to» mark (ADR-0056)

Revision ID: c1e3a5b7d9f2
Revises: a3c5e7f9b124
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "c1e3a5b7d9f2"
down_revision: Union[str, Sequence[str], None] = "a3c5e7f9b124"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("memories", sa.Column("similar_to", sa.BigInteger()))
    op.create_table(
        "memory_statements",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("fact_id", sa.BigInteger(), sa.ForeignKey("memories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pos", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("original", sa.Text(), nullable=False),
        sa.Column("base_text", sa.Text(), nullable=False),           # the fact as it was when it was cut
        sa.Column("removed_by", sa.BigInteger()),                    # the accepted cluster that took it out
        sa.UniqueConstraint("fact_id", "pos", name="uq_memory_statements_fact_pos"),
    )
    op.execute("ALTER TABLE memory_statements ADD COLUMN embedding vector(1024)")
    op.create_index("ix_memory_statements_user", "memory_statements", ["user_id"])
    op.create_table(
        "memory_clusters",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("person_id", sa.BigInteger()),
        sa.Column("cat_id", sa.BigInteger()),
        sa.Column("related_to", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.Column("canonical", sa.Text(), nullable=False),
        sa.Column("keeper_id", sa.BigInteger(), nullable=False),
        sa.Column("statement_ids", postgresql.ARRAY(sa.BigInteger()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'open'")),
        sa.Column("applied", postgresql.JSONB()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("decided_at", sa.TIMESTAMP(timezone=True)),
        sa.CheckConstraint("status IN ('open', 'accepted', 'rejected')", name="ck_memory_clusters_status"),
    )
    op.create_index("ix_memory_clusters_user_status", "memory_clusters", ["user_id", "status"])


def downgrade() -> None:
    op.drop_table("memory_clusters")
    op.drop_table("memory_statements")
    op.drop_column("memories", "similar_to")
