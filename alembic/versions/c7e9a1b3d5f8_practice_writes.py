"""practice: a journal of what the actions of Arcana wrote, for undo (ADR-0083)

Revision ID: c7e9a1b3d5f8
Revises: b6d8f0a2c4e7
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c7e9a1b3d5f8"
down_revision = "b6d8f0a2c4e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "practice_writes",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("row_id", sa.BigInteger, nullable=False),
        sa.Column("after", postgresql.JSONB, nullable=False),        # the row as written: an edited one is not taken back
        sa.Column("undone_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_practice_writes_owner", "practice_writes", ["user_id", "id"])


def downgrade() -> None:
    op.drop_table("practice_writes")
