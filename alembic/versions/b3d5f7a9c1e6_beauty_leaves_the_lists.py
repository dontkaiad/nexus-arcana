"""nexus_lists: two open purchases of «Бьюти» leave the list, they stand in the wishlist of the Atelier

The rows the owner has seen, by id, and only while they are still open purchases of that category: a row she bought, moved
or renamed the category of since is not touched. They are archived, not marked bought, and no expense is written.

Downgrade opens these two rows again if they are archived (also when she archived one herself before the upgrade).

Revision ID: b3d5f7a9c1e6
Revises: a2c4e6f8b0d3
"""
from alembic import op

revision = "b3d5f7a9c1e6"
down_revision = "a2c4e6f8b0d3"
branch_labels = None
depends_on = None

_MOVE = ("UPDATE nexus_lists SET status = '{new}', updated_at = now() "
         "WHERE id IN (1, 101) AND list_type = 'покупки' AND category = '💅 Бьюти' AND status = '{old}'")


def upgrade() -> None:
    op.execute(_MOVE.format(new="archived", old="not_started"))


def downgrade() -> None:
    op.execute(_MOVE.format(new="not_started", old="archived"))
