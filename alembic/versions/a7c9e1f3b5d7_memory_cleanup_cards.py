"""cleanup proposals stand on cards, and a fact about the owner's feelings goes to the owner card

Revision ID: a7c9e1f3b5d7
Revises: f6b8c0d2e4a6

`card_id` — similar but different proposals are shown together (ADR-0054); NULL = a card of its own.
`to_self` — accepting moves the fact to the owner card.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "a7c9e1f3b5d7"
down_revision: Union[str, Sequence[str], None] = "f6b8c0d2e4a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("memory_cleanup_groups", sa.Column("card_id", sa.BigInteger()))
    op.add_column("memory_cleanup_groups", sa.Column("to_self", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("memory_cleanup_groups", "to_self")
    op.drop_column("memory_cleanup_groups", "card_id")
