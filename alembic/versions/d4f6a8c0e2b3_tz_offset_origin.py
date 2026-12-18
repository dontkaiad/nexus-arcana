"""tasks and works remember the timezone their time was set in

Revision ID: d4f6a8c0e2b3
Revises: c3e5a7b9d1f2

`tasks.tz_offset` / `works.tz_offset` — whole hours from UTC of the zone in which the reminder or deadline was set.
The instants themselves stay `timestamptz`; the column only lets a screen show «16:00 (14:00 МСК)» after the owner moved
(see docs/specs/TIMEZONE.md). NULL means «unknown» and is shown without brackets.

Existing rows get the CURRENT zone of their owner: the numeric `tz_<tg_id>` fact of the same `user_id` in `memories`
(a non-numeric fact is ignored), 3 when the owner has none (the default of `core.location.get_user_tz`).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "d4f6a8c0e2b3"
down_revision: Union[str, Sequence[str], None] = "c3e5a7b9d1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OWNER_TZ = """
    coalesce((
        SELECT m.fact_text::int FROM memories m
        WHERE m.key_name LIKE 'tz\\_%' AND m.user_id = {t}.user_id AND m.fact_text ~ '^-?[0-9]{{1,2}}$'
        ORDER BY m.id DESC LIMIT 1
    ), 3)
"""


def upgrade() -> None:
    op.add_column("tasks", sa.Column("tz_offset", sa.SmallInteger(), nullable=True))
    op.add_column("works", sa.Column("tz_offset", sa.SmallInteger(), nullable=True))
    for table in ("tasks", "works"):
        op.execute(
            f"UPDATE {table} SET tz_offset = {_OWNER_TZ.format(t=table)} "
            f"WHERE reminder IS NOT NULL OR deadline IS NOT NULL"
        )


def downgrade() -> None:
    op.drop_column("works", "tz_offset")
    op.drop_column("tasks", "tz_offset")
