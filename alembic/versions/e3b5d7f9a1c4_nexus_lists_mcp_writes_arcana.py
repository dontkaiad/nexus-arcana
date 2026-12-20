"""lists: the agent's journal also records additions to the Arcana inventory (#445)

Revision ID: e3b5d7f9a1c4
Revises: d8f0b2c4e6a9

Only the CHECK on `nexus_lists_mcp_writes.action` widens; no row changes, so the previous code version keeps working.
"""
from typing import Sequence, Union

from alembic import op


revision: str = "e3b5d7f9a1c4"
down_revision: Union[str, Sequence[str], None] = "d8f0b2c4e6a9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = ("inventory_add",)
NEW = OLD + ("arcana_inventory_add",)


def _check(actions) -> str:
    return "action IN (" + ",".join(f"'{a}'" for a in actions) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_nexus_lists_mcp_writes_action", "nexus_lists_mcp_writes", type_="check")
    op.create_check_constraint("ck_nexus_lists_mcp_writes_action", "nexus_lists_mcp_writes", _check(NEW))


def downgrade() -> None:
    op.execute("DELETE FROM nexus_lists_mcp_writes WHERE NOT " + _check(OLD))
    op.drop_constraint("ck_nexus_lists_mcp_writes_action", "nexus_lists_mcp_writes", type_="check")
    op.create_check_constraint("ck_nexus_lists_mcp_writes_action", "nexus_lists_mcp_writes", _check(OLD))
