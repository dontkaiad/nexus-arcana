"""drop two manual backup copies of data that was removed on purpose

Revision ID: c3e5a7b9d1f2
Revises: a7c9e1f3b5d2

`memories_deleted_bak` holds whole rows of facts that were deleted from Memory (a rollback aid of the one-off script
scripts/assign_memory_subjects.py), `person_accounts_bak` is an unreferenced copy of `person_accounts`. Neither belongs to the schema:
no code reads them, and a deleted fact must disappear completely, not stay in a copy. `IF EXISTS`: a database that never had them
(CI, a fresh install) is unaffected. The deploy takes a dump before every migration, which is the way back.

The other manual copies (`memories_subject_bak`, `memories_text_bak`) are still named by one-off scripts as rollback sources and stay.
"""
from typing import Sequence, Union

from alembic import op


revision: str = "c3e5a7b9d1f2"
down_revision: Union[str, Sequence[str], None] = "a7c9e1f3b5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS memories_deleted_bak")
    op.execute("DROP TABLE IF EXISTS person_accounts_bak")


def downgrade() -> None:
    pass        # the data is removed on purpose; the pre-deploy dump is the only way back
