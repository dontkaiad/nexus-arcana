"""agent_writes: what the agent of the inbox wrote from which thought; agent_rules: rules made of the owner's answers
(#552, step C2 of ADR-0075).

Two new tables, nothing existing is changed. Downgrade drops both.

Revision ID: d4f6a8c0e2b1
Revises: c2e4a6b8d0f1
"""
from alembic import op

revision = "d4f6a8c0e2b1"
down_revision = "c2e4a6b8d0f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE agent_writes (
            id bigserial PRIMARY KEY,
            thought_id bigint NOT NULL REFERENCES inbox_thoughts (id) ON DELETE CASCADE,
            user_id text NOT NULL,
            kind text NOT NULL,
            ref text NOT NULL,
            label text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now(),
            undone_at timestamptz
        )""")
    op.execute("CREATE INDEX ix_agent_writes_thought ON agent_writes (user_id, thought_id)")
    op.execute("""
        CREATE TABLE agent_rules (
            id bigserial PRIMARY KEY,
            user_id text NOT NULL,
            text text NOT NULL,
            used_count integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_agent_rule UNIQUE (user_id, text)
        )""")


def downgrade() -> None:
    op.execute("DROP TABLE agent_rules")
    op.execute("DROP TABLE agent_writes")
