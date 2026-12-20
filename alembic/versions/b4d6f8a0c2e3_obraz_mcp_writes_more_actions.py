"""obraz: more actions in the journal of an agent's wardrobe changes (#432)

Revision ID: b4d6f8a0c2e3
Revises: c7e9a1b3d5f2

Only the CHECK on `obraz_mcp_writes.action` widens; no row changes, so the previous code version keeps working.
"""
from typing import Sequence, Union

from alembic import op


revision: str = "b4d6f8a0c2e3"
down_revision: Union[str, Sequence[str], None] = "c7e9a1b3d5f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = ("wishlist_add", "target_change", "target_count", "look_add", "condition_set")
NEW = OLD + ("item_add", "item_edit", "item_bought", "profile_change", "measurement_add", "target_add", "look_change")


def _check(actions) -> str:
    return "action IN (" + ",".join(f"'{a}'" for a in actions) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_obraz_mcp_writes_action", "obraz_mcp_writes", type_="check")
    op.create_check_constraint("ck_obraz_mcp_writes_action", "obraz_mcp_writes", _check(NEW))


def downgrade() -> None:
    op.execute("DELETE FROM obraz_mcp_writes WHERE " + "NOT " + _check(OLD))
    op.drop_constraint("ck_obraz_mcp_writes_action", "obraz_mcp_writes", type_="check")
    op.create_check_constraint("ck_obraz_mcp_writes_action", "obraz_mcp_writes", _check(OLD))
