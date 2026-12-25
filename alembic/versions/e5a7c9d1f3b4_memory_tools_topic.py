"""memory: the topic «Инструменты и настройки» (#554)

Revision ID: e5a7c9d1f3b4
Revises: d4f6a8c0e2b1

A topic about the owner herself: services and accounts, how it is set up, rules of work, where things live. Rows of the
taxonomy only; no row of `memories` changes here.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e5a7c9d1f3b4"
down_revision: Union[str, Sequence[str], None] = "d4f6a8c0e2b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SECTIONS = [("services", "сервисы и аккаунты", "fact"), ("setup", "как устроено", "fact"), ("rules", "правила работы", "rule"),
             ("places", "где что лежит", "fact"), ("general", "общее", "fact")]
_TOPIC = "(SELECT id FROM memory_topics WHERE code = 'tools')"


def upgrade() -> None:
    conn = op.get_bind()
    topic_id = conn.execute(sa.text(
        "INSERT INTO memory_topics (code, name, emoji, sort, domain_id) VALUES ('tools', 'Инструменты и настройки', '🧰', "
        "(SELECT COALESCE(max(sort), 0) + 1 FROM memory_topics), (SELECT id FROM domains WHERE code = 'core')) "
        "RETURNING id")).scalar_one()
    conn.execute(sa.text("INSERT INTO memory_topic_kinds (topic_id, kind_id) "
                         "VALUES (:t, (SELECT id FROM subject_kinds WHERE code = 'self'))"), {"t": topic_id})
    for sort, (code, name, kind) in enumerate(_SECTIONS, 1):
        conn.execute(sa.text(
            "INSERT INTO memory_sections (topic_id, code, name, sort, kind_id, single_current) VALUES "
            "(:t, :c, :n, :s, (SELECT id FROM memory_section_kinds WHERE code = :k), false)"),
            {"t": topic_id, "c": code, "n": name, "s": sort, "k": kind})


def downgrade() -> None:
    mine = f"SELECT id FROM memory_sections WHERE topic_id = {_TOPIC}"
    for table in ("memories", "memory_cleanup_groups"):
        op.execute(f"UPDATE {table} SET section_id = NULL WHERE section_id IN ({mine})")
    op.execute("DELETE FROM memory_topics WHERE code = 'tools'")
