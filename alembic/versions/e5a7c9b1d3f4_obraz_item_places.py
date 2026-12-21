"""obraz: where a thing is worn (city, home, outdoor, gym)

Revision ID: e5a7c9b1d3f4
Revises: d4f6a8b0c2e5

Additive: one text[] column, empty by default (not marked = worn anywhere), with a CHECK against the fixed codes of
core/repos/obraz_tables.py PLACES. Nothing is filled here: the owner's things are marked one by one through the
Atelier and the MCP write tools, each with its own undo. The previous code version does not read the column.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "e5a7c9b1d3f4"
down_revision: Union[str, Sequence[str], None] = "d4f6a8b0c2e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CHECK = "places <@ ARRAY['city','home','outdoor','gym']::text[]"


def upgrade() -> None:
    op.add_column("obraz_items", sa.Column("places", postgresql.ARRAY(sa.Text()), nullable=False,
                                           server_default=sa.text("'{}'::text[]")))
    op.create_check_constraint("ck_obraz_items_places", "obraz_items", CHECK)


def downgrade() -> None:
    op.drop_constraint("ck_obraz_items_places", "obraz_items", type_="check")
    op.drop_column("obraz_items", "places")
