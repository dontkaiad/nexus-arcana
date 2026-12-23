"""fact_sources and the proposal references (#422, step 5 of ADR-0058)

Revision ID: a4c6e8b0d2f5
Revises: f3b5d7e9a1c4

`fact_sources`: one fact, many sources (ADR-0058 section 5). `memory_proposals` gets `fact_ids` (the facts a card is about, GIN-indexed) and `ref` (the
item of the older mechanism a card mirrors, unique per owner: a mirror is made once), and the kind `repeat` (a cluster of repeated statements, ADR-0056).
No row of `memories` changes here; the old columns stay (they are dropped in step 7). Reversible.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a4c6e8b0d2f5"
down_revision: Union[str, Sequence[str], None] = "f3b5d7e9a1c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "fact_sources",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("fact_id", sa.BigInteger(), sa.ForeignKey("memories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text()),
        sa.Column("chat_id", sa.BigInteger()),
        sa.Column("message_date", sa.Date()),
        sa.Column("quote", sa.Text()),
        sa.Column("quote_author", sa.Text()),
        sa.Column("import_batch", sa.Text()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_fact_sources_fact", "fact_sources", ["fact_id"])
    op.create_index("ix_fact_sources_user", "fact_sources", ["user_id"])

    op.add_column("memory_proposals", sa.Column("fact_ids", postgresql.ARRAY(sa.BigInteger()), nullable=False,
                                                server_default=sa.text("'{}'::bigint[]")))
    op.add_column("memory_proposals", sa.Column("ref", sa.Text()))
    op.create_index("ix_memory_proposals_fact_ids", "memory_proposals", ["fact_ids"], postgresql_using="gin")
    op.create_index("ux_memory_proposals_ref", "memory_proposals", ["user_id", "ref"], unique=True,
                    postgresql_where=sa.text("ref IS NOT NULL"))
    # the cards of the write path (#419) already carry their facts in the payload
    op.execute("""
        UPDATE memory_proposals SET fact_ids = ARRAY(
            SELECT DISTINCT x FROM unnest(ARRAY[(payload->>'fact_id')::bigint, (payload->>'old_id')::bigint,
                                                (payload->>'new_id')::bigint]) AS x WHERE x IS NOT NULL)
        WHERE payload ?| ARRAY['fact_id', 'old_id', 'new_id']""")
    op.execute("INSERT INTO memory_proposal_kinds (code, name) VALUES ('repeat', 'повтор') ON CONFLICT (code) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM memory_proposals WHERE kind_id = (SELECT id FROM memory_proposal_kinds WHERE code = 'repeat')")
    op.execute("DELETE FROM memory_proposal_kinds WHERE code = 'repeat'")
    op.drop_index("ux_memory_proposals_ref", table_name="memory_proposals")
    op.drop_index("ix_memory_proposals_fact_ids", table_name="memory_proposals")
    op.drop_column("memory_proposals", "ref")
    op.drop_column("memory_proposals", "fact_ids")
    op.drop_index("ix_fact_sources_user", table_name="fact_sources")
    op.drop_index("ix_fact_sources_fact", table_name="fact_sources")
    op.drop_table("fact_sources")
