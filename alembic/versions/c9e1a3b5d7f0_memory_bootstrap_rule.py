"""memory: the section «кто она» and the mark «offered only to a direct question» (#467)

Revision ID: c9e1a3b5d7f0
Revises: b8d0f2a4c6e1

The first call of an agent (`memory_bootstrap`) now takes whole sections: «кто она» (`about.who`, new), «Общение», the allergy
and prohibition sections, «работа сейчас». What must not be offered unasked is a mark of the fact, `memories.offer_unasked`
(true by default): false = found by a direct question, never put into the first call. No row of `memories` changes here.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c9e1a3b5d7f0"
down_revision: Union[str, Sequence[str], None] = "b8d0f2a4c6e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TOPIC = "(SELECT id FROM memory_topics WHERE code = 'about')"


def upgrade() -> None:
    conn = op.get_bind()
    op.add_column("memories", sa.Column("offer_unasked", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    conn.execute(sa.text(f"UPDATE memory_sections SET sort = sort + 1 WHERE topic_id = {_TOPIC}"))
    conn.execute(sa.text(
        "INSERT INTO memory_sections (topic_id, code, name, sort, kind_id, single_current) VALUES "
        f"({_TOPIC}, 'who', 'кто она, коротко', 1, (SELECT id FROM memory_section_kinds WHERE code = 'fact'), false)"))


def downgrade() -> None:
    conn = op.get_bind()
    general = f"(SELECT id FROM memory_sections WHERE topic_id = {_TOPIC} AND code = 'general')"
    mine = f"SELECT id FROM memory_sections WHERE topic_id = {_TOPIC} AND code = 'who'"
    for table in ("memories", "memory_cleanup_groups"):
        conn.execute(sa.text(f"UPDATE {table} SET section_id = {general} WHERE section_id IN ({mine})"))
    conn.execute(sa.text(f"DELETE FROM memory_sections WHERE id IN ({mine})"))
    conn.execute(sa.text(f"UPDATE memory_sections SET sort = sort - 1 WHERE topic_id = {_TOPIC}"))
    op.drop_column("memories", "offer_unasked")
