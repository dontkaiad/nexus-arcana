"""obraz: `target_uncount` in the journal of an agent's wardrobe changes (#441)

Revision ID: f1a3c5e7b9d2
Revises: b4d6f8a0c2e3

Only the CHECK on `obraz_mcp_writes.action` widens; no row changes, so the previous code version keeps working.
"""
from typing import Sequence, Union

from alembic import op


revision: str = "f1a3c5e7b9d2"
down_revision: Union[str, Sequence[str], None] = "b4d6f8a0c2e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = ("wishlist_add", "target_change", "target_count", "look_add", "condition_set",
       "item_add", "item_edit", "item_bought", "profile_change", "measurement_add", "target_add", "look_change")
NEW = OLD + ("target_uncount",)


def _check(actions) -> str:
    return "action IN (" + ",".join(f"'{a}'" for a in actions) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_obraz_mcp_writes_action", "obraz_mcp_writes", type_="check")
    op.create_check_constraint("ck_obraz_mcp_writes_action", "obraz_mcp_writes", _check(NEW))


def downgrade() -> None:
    op.execute("DELETE FROM obraz_mcp_writes WHERE NOT " + _check(OLD))
    op.drop_constraint("ck_obraz_mcp_writes_action", "obraz_mcp_writes", type_="check")
    op.create_check_constraint("ck_obraz_mcp_writes_action", "obraz_mcp_writes", _check(OLD))
