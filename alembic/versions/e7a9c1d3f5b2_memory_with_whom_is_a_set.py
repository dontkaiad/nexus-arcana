"""«Быт → с кем живу» is a set, not one current value (#424)

The people and animals who live with the owner at the same time (several cats, a person by mood) are a list: one fact each,
repeats merged. A section with one current value would push all but one of them to history.

Revision ID: e7a9c1d3f5b2
Revises: d4f6a8b0c2e5
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "e7a9c1d3f5b2"
down_revision: Union[str, Sequence[str], None] = "d4f6a8b0c2e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ROW = "code = 'with_whom' AND topic_id = (SELECT id FROM memory_topics WHERE code = 'home')"


def upgrade() -> None:
    op.get_bind().execute(sa.text(f"UPDATE memory_sections SET single_current = false WHERE {_ROW}"))


def downgrade() -> None:
    op.get_bind().execute(sa.text(f"UPDATE memory_sections SET single_current = true WHERE {_ROW}"))
