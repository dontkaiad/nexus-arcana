"""obraz: the owner counts a thing towards a wardrobe target by hand

Revision ID: a705e46d4172
Revises: b8d0f2a4c6e8

`obraz_target_links.manual` — the owner set this link in the Atelier; a reload of the links file leaves it as it is.
`excluded` — the owner took the thing out of the target: the row stays so a reload does not bring it back, and it
counts for nothing. Additive with defaults: the previous code version reads and writes the table as before.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "a705e46d4172"
down_revision: Union[str, Sequence[str], None] = "b8d0f2a4c6e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("obraz_target_links", sa.Column("manual", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("obraz_target_links", sa.Column("excluded", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_check_constraint("ck_obraz_target_links_excluded_by_hand", "obraz_target_links", "manual OR NOT excluded")


def downgrade() -> None:
    op.drop_constraint("ck_obraz_target_links_excluded_by_hand", "obraz_target_links", type_="check")
    op.drop_column("obraz_target_links", "excluded")
    op.drop_column("obraz_target_links", "manual")
