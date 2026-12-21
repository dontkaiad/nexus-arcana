"""two sections on a person's card: «наша история» and «характер и привычки» (#424)

Revision ID: b6d8f0a2c4e1
Revises: e3b5d7f9a1c4

Events between the owner and a person (many, dated) and a person's character and habits used to fall into «общее» and into
«кто это», which holds one current value: events would push the status out. Facts already filed in a downgraded section go back
to «общее».
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "b6d8f0a2c4e1"
down_revision: Union[str, Sequence[str], None] = "e3b5d7f9a1c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW = (("history", "наша история", "fact"), ("character", "характер и привычки", "pattern"))
_TOPIC = "(SELECT id FROM memory_topics WHERE code = 'person')"


def upgrade() -> None:
    conn = op.get_bind()
    general = conn.execute(sa.text(
        f"SELECT sort FROM memory_sections WHERE topic_id = {_TOPIC} AND code = 'general'")).scalar_one()
    conn.execute(sa.text(f"UPDATE memory_sections SET sort = sort + :n WHERE topic_id = {_TOPIC} AND code = 'general'"),
                 {"n": len(NEW)})
    for position, (code, name, kind) in enumerate(NEW):
        conn.execute(sa.text(
            "INSERT INTO memory_sections (topic_id, code, name, sort, kind_id, single_current) VALUES "
            f"({_TOPIC}, :c, :n, :s, (SELECT id FROM memory_section_kinds WHERE code = :k), false)"),
            {"c": code, "n": name, "s": general + position, "k": kind})


def downgrade() -> None:
    conn = op.get_bind()
    general = f"(SELECT id FROM memory_sections WHERE topic_id = {_TOPIC} AND code = 'general')"
    mine = f"SELECT id FROM memory_sections WHERE topic_id = {_TOPIC} AND code IN ('history', 'character')"
    for table in ("memories", "memory_cleanup_groups"):
        conn.execute(sa.text(f"UPDATE {table} SET section_id = {general} WHERE section_id IN ({mine})"))
    conn.execute(sa.text(f"DELETE FROM memory_sections WHERE id IN ({mine})"))
    conn.execute(sa.text(f"UPDATE memory_sections SET sort = sort - :n WHERE topic_id = {_TOPIC} AND code = 'general'"),
                 {"n": len(NEW)})
