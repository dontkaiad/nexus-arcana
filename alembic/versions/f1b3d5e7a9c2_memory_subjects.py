"""subjects of memory: self, persons, cats (ADR-0058 step 2, #420)

The triggers keep `subject_id` / `related_subject_id` in step with `person_id` / `cat_id` / `related_person_id`,
whoever writes them. They are temporary: #425 drops them together with those columns.

Revision ID: f1b3d5e7a9c2
Revises: e5a7c9b1d346
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f1b3d5e7a9c2"
down_revision: Union[str, Sequence[str], None] = "e5a7c9b1d346"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_KIND = "(SELECT id FROM subject_kinds WHERE code = {})"

_FUNCTIONS = (
    f"""
CREATE FUNCTION memory_subject_of_person() RETURNS trigger AS $$
BEGIN
  IF NEW.subject_id IS NULL THEN
    INSERT INTO subjects (user_id, kind_id)
    VALUES (NEW.user_id, {_KIND.format("CASE WHEN NEW.is_self THEN 'self' ELSE 'person' END")})
    RETURNING id INTO NEW.subject_id;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
    f"""
CREATE FUNCTION memory_subject_of_cat() RETURNS trigger AS $$
BEGIN
  IF NEW.subject_id IS NULL THEN
    INSERT INTO subjects (user_id, kind_id) VALUES (NEW.user_id, {_KIND.format("'cat'")})
    RETURNING id INTO NEW.subject_id;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
    """
CREATE FUNCTION memory_subject_gone() RETURNS trigger AS $$
BEGIN
  DELETE FROM subjects WHERE id = OLD.subject_id;
  RETURN OLD;
END $$ LANGUAGE plpgsql""",
    # a fact with neither a person nor a cat keeps what the writer set (a general fact about cats is the owner's)
    """
CREATE FUNCTION memory_subject_of_fact() RETURNS trigger AS $$
BEGIN
  IF NEW.person_id IS NOT NULL THEN
    NEW.subject_id := (SELECT subject_id FROM people WHERE id = NEW.person_id);
  ELSIF NEW.cat_id IS NOT NULL THEN
    NEW.subject_id := (SELECT subject_id FROM cats WHERE id = NEW.cat_id);
  ELSIF TG_OP = 'UPDATE' THEN
    IF OLD.person_id IS NOT NULL OR OLD.cat_id IS NOT NULL THEN NEW.subject_id := NULL; END IF;
  END IF;
  IF NEW.related_person_id IS NOT NULL THEN
    NEW.related_subject_id := (SELECT subject_id FROM people WHERE id = NEW.related_person_id);
  ELSIF TG_OP = 'UPDATE' THEN
    IF OLD.related_person_id IS NOT NULL THEN NEW.related_subject_id := NULL; END IF;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql""",
)

# (trigger, table, timing, function)
_TRIGGERS = (
    ("trg_people_subject", "people", "BEFORE INSERT", "memory_subject_of_person"),
    ("trg_cats_subject", "cats", "BEFORE INSERT", "memory_subject_of_cat"),
    ("trg_people_subject_gone", "people", "AFTER DELETE", "memory_subject_gone"),
    ("trg_cats_subject_gone", "cats", "AFTER DELETE", "memory_subject_gone"),
    ("trg_memories_subject", "memories", "BEFORE INSERT OR UPDATE OF person_id, cat_id, related_person_id",
     "memory_subject_of_fact"),
)


def upgrade() -> None:
    op.create_table(
        "subjects",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("kind_id", sa.BigInteger(), sa.ForeignKey("subject_kinds.id"), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_subjects_user", "subjects", ["user_id"])
    for table in ("people", "cats"):
        op.add_column(table, sa.Column("subject_id", sa.BigInteger(),
                                       sa.ForeignKey("subjects.id", ondelete="SET NULL")))
        op.create_unique_constraint(f"uq_{table}_subject", table, ["subject_id"])
    for column in ("subject_id", "related_subject_id"):
        op.add_column("memories", sa.Column(column, sa.BigInteger(),
                                            sa.ForeignKey("subjects.id", ondelete="SET NULL")))
        op.create_index(f"ix_memories_{column}", "memories", [column])

    # «про котов вообще» is the owner's knowledge, filed under the cats domain until the cat app takes it (ADR-0059)
    conn = op.get_bind()
    topic_id = conn.execute(sa.text(
        "INSERT INTO memory_topics (code, name, emoji, sort, domain_id) VALUES ('cats_general', 'Коты вообще', '🐈', "
        "(SELECT max(sort) + 1 FROM memory_topics), (SELECT id FROM domains WHERE code = 'cats')) RETURNING id"
    )).scalar_one()
    conn.execute(sa.text(f"INSERT INTO memory_topic_kinds (topic_id, kind_id) VALUES (:t, {_KIND.format(':k')})"),
                 {"t": topic_id, "k": "self"})
    conn.execute(sa.text(
        "INSERT INTO memory_sections (topic_id, code, name, sort, kind_id) VALUES (:t, 'general', 'общее', 1, "
        "(SELECT id FROM memory_section_kinds WHERE code = 'fact'))"), {"t": topic_id})

    for function in _FUNCTIONS:
        op.execute(function)
    for name, table, timing, function in _TRIGGERS:
        op.execute(f"CREATE TRIGGER {name} {timing} ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")


def downgrade() -> None:
    for name, table, _, _ in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
    for function in ("memory_subject_of_person", "memory_subject_of_cat", "memory_subject_gone",
                     "memory_subject_of_fact"):
        op.execute(f"DROP FUNCTION IF EXISTS {function}()")
    op.execute("UPDATE memories SET section_id = NULL WHERE section_id IN (SELECT s.id FROM memory_sections s "
               "JOIN memory_topics t ON t.id = s.topic_id WHERE t.code = 'cats_general')")
    op.execute("DELETE FROM memory_topics WHERE code = 'cats_general'")
    for column in ("related_subject_id", "subject_id"):
        op.drop_index(f"ix_memories_{column}", "memories")
        op.drop_column("memories", column)
    for table in ("cats", "people"):
        op.drop_constraint(f"uq_{table}_subject", table, type_="unique")
        op.drop_column(table, "subject_id")
    op.drop_table("subjects")
