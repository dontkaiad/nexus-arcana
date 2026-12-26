"""The names of the things an assistant added, kept in the lists journal: an undone addition removes the rows (#495).
Empty for the rows written before this.

Revision ID: a7c9e1f3b5d8
Revises: f6b8d0e2a4c5
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

revision = "a7c9e1f3b5d8"
down_revision = "f6b8d0e2a4c5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("nexus_lists_mcp_writes", sa.Column("item_names", ARRAY(sa.Text)))


def downgrade() -> None:
    op.drop_column("nexus_lists_mcp_writes", "item_names")
