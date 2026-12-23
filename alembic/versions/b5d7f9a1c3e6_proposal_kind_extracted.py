"""memory_proposals: the kind «extracted» — a fact the bot took out of a dialogue and that waits for a check (#422)

Revision ID: b5d7f9a1c3e6
Revises: a4c6e8b0d2f5

A seed row of the lookup table `memory_proposal_kinds` (ADR-0008): the card of such a fact in «На решении» (accept, reject, undo). No other change.
Reversible: the downgrade deletes the cards of this kind and the kind.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "b5d7f9a1c3e6"
down_revision: Union[str, Sequence[str], None] = "a4c6e8b0d2f5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("INSERT INTO memory_proposal_kinds (code, name) VALUES ('extracted', 'факт из диалога') ON CONFLICT (code) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM memory_proposals WHERE kind_id = (SELECT id FROM memory_proposal_kinds WHERE code = 'extracted')")
    op.execute("DELETE FROM memory_proposal_kinds WHERE code = 'extracted'")
