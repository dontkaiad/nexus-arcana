"""rituals.user_id: a ritual carries its owner

The owner is taken from the client of the ritual, else from its work. A row with neither gets no owner: the migration
does not guess. Such rows are shown to nobody until an owner is set; how many there are is checked before the deploy.

Revision ID: a9c1e3f5b7d9
Revises: f8b0d2e4a6c9
Create Date: 2026-12-24
"""
import sqlalchemy as sa
from alembic import op

revision = "a9c1e3f5b7d9"
down_revision = "f8b0d2e4a6c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rituals", sa.Column("user_id", sa.Text(), nullable=True))
    op.execute(
        "UPDATE rituals SET user_id = COALESCE("
        "(SELECT NULLIF(c.user_id, '') FROM clients c WHERE c.id = rituals.client_id), "
        "(SELECT NULLIF(w.user_id, '') FROM works w WHERE w.id = rituals.work_id))"
    )
    op.create_index("ix_rituals_user_id", "rituals", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_rituals_user_id", table_name="rituals")
    op.drop_column("rituals", "user_id")
