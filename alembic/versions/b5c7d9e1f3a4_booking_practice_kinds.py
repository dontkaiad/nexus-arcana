"""The kinds of practice as meeting types of the arcana context (#578).

Revision ID: b5c7d9e1f3a4
Revises: d4f6a8c0e2b1
"""
from alembic import op
import sqlalchemy as sa

revision = "b5c7d9e1f3a4"
down_revision = "d4f6a8c0e2b1"
branch_labels = None
depends_on = None

# user_id "" — a row every owner's calendar sees, as the other rows from before owners
_KINDS = (("practice-spread", "Расклад"), ("practice-ritual", "Ритуал"),
          ("practice-cleanse", "Чистка"), ("practice-other", "Другое"))


def upgrade() -> None:
    for slug, title in _KINDS:
        op.execute(sa.text(
            "INSERT INTO booking_meeting_type (user_id, context, slug, title, duration_min, requires_approval) "
            "SELECT '', 'arcana', :slug, :title, 60, true "
            "WHERE NOT EXISTS (SELECT 1 FROM booking_meeting_type WHERE context = 'arcana' AND slug = :slug)"
        ).bindparams(slug=slug, title=title))


def downgrade() -> None:
    for slug, _ in _KINDS:
        op.execute(sa.text("DELETE FROM booking_meeting_type WHERE context = 'arcana' AND slug = :slug AND user_id = ''")
                   .bindparams(slug=slug))
