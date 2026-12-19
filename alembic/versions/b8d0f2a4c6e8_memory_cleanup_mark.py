"""the memory cleanup remembers what it has processed, and rejecting a proposal is not rejecting its facts

Revision ID: b8d0f2a4c6e8
Revises: a7c9e1f3b5d7

`memories.cleanup_mark` — the state of a fact the cleanup has processed (`MARK_SQL`, core/memory_cleanup.py); while it
equals the current state, the fact is not sent to the model again (ADR-0054). Status `facts_rejected` is the separate
decision about the facts themselves; `rejected` now concerns the proposal only.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "b8d0f2a4c6e8"
down_revision: Union[str, Sequence[str], None] = "a7c9e1f3b5d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CHECK = "ck_memory_cleanup_groups_status"


def _statuses(values: str) -> None:
    op.drop_constraint(_CHECK, "memory_cleanup_groups", type_="check")
    op.create_check_constraint(_CHECK, "memory_cleanup_groups", f"status IN ({values})")


def upgrade() -> None:
    op.add_column("memories", sa.Column("cleanup_mark", sa.Text()))
    _statuses("'open', 'accepted', 'rejected', 'facts_rejected'")


def downgrade() -> None:
    op.execute("UPDATE memory_cleanup_groups SET status = 'rejected' WHERE status = 'facts_rejected'")
    _statuses("'open', 'accepted', 'rejected'")
    op.drop_column("memories", "cleanup_mark")
