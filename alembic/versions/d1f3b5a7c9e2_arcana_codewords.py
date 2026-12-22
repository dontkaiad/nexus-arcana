"""arcana_codewords: the codeword dictionary leaves memory (#421, ADR-0058 section 7)

Revision ID: d1f3b5a7c9e2
Revises: c9e1a3b5d7f0

A new table only; no row of `memories` changes here (scripts/codewords_move.py moves them after the owner's «go apply»), so the
previous code version keeps working.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d1f3b5a7c9e2"
down_revision: Union[str, Sequence[str], None] = "c9e1a3b5d7f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "arcana_codewords",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("word", sa.Text(), nullable=False),
        sa.Column("meaning", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("uq_arcana_codewords_word", "arcana_codewords", ["user_id", "word"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_arcana_codewords_word", table_name="arcana_codewords")
    op.drop_table("arcana_codewords")
