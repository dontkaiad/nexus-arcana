"""inbox_thoughts: every message to Nexus is kept as it came (#552, step B of ADR-0075); notes get body and url.

Three new tables of the inbox (the states, the thoughts, their parts), one of the spending warning (a row per month that was
warned about), two nullable columns of notes. No existing row is changed. Downgrade drops all of it.

Revision ID: c2e4a6b8d0f1
Revises: b1d3f5a7c9e2
"""
from alembic import op

revision = "c2e4a6b8d0f1"
down_revision = "b1d3f5a7c9e2"
branch_labels = None
depends_on = None

STATES = ("new", "placed", "asked", "unsorted", "undone")


def upgrade() -> None:
    op.execute("CREATE TABLE inbox_thought_states (id smallserial PRIMARY KEY, code text NOT NULL UNIQUE)")
    for code in STATES:
        op.execute(f"INSERT INTO inbox_thought_states (code) VALUES ('{code}')")
    op.execute("""
        CREATE TABLE inbox_thoughts (
            id bigserial PRIMARY KEY,
            user_id text NOT NULL,
            chat_id bigint NOT NULL,
            state_id smallint NOT NULL REFERENCES inbox_thought_states (id),
            text text NOT NULL DEFAULT '',
            links jsonb NOT NULL DEFAULT '[]'::jsonb,
            result jsonb,
            first_part_at timestamptz NOT NULL,
            last_part_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX ix_inbox_thoughts_owner ON inbox_thoughts (user_id, chat_id, state_id, last_part_at)")
    op.execute("""
        CREATE TABLE inbox_thought_parts (
            id bigserial PRIMARY KEY,
            thought_id bigint NOT NULL REFERENCES inbox_thoughts (id) ON DELETE CASCADE,
            user_id text NOT NULL,
            chat_id bigint NOT NULL,
            message_id bigint NOT NULL,
            source text NOT NULL,
            is_foreign boolean NOT NULL DEFAULT false,
            text text NOT NULL DEFAULT '',
            sent_at timestamptz NOT NULL,
            CONSTRAINT uq_inbox_part_message UNIQUE (chat_id, message_id)
        )""")
    op.execute("CREATE INDEX ix_inbox_parts_thought ON inbox_thought_parts (thought_id, message_id)")
    op.execute("CREATE TABLE llm_budget_warnings (month text PRIMARY KEY, warned_at timestamptz NOT NULL DEFAULT now())")
    op.execute("ALTER TABLE notes ADD COLUMN body text, ADD COLUMN url text")


def downgrade() -> None:
    op.execute("ALTER TABLE notes DROP COLUMN body, DROP COLUMN url")
    op.execute("DROP TABLE llm_budget_warnings")
    op.execute("DROP TABLE inbox_thought_parts")
    op.execute("DROP TABLE inbox_thoughts")
    op.execute("DROP TABLE inbox_thought_states")
