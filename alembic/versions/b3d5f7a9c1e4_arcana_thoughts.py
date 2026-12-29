"""arcana_thoughts: every message of the owner to the router of Arcana is kept as it came (#377, ADR-0083)

Three new tables: the states, the thoughts, their parts. No existing row is changed. Downgrade drops them.

Revision ID: b3d5f7a9c1e4
Revises: b3d5f7a9c1e6
"""
from alembic import op

revision = "b3d5f7a9c1e4"
down_revision = "b3d5f7a9c1e6"
branch_labels = None
depends_on = None

STATES = ("new", "placed", "asked", "unsorted", "undone")


def upgrade() -> None:
    op.execute("CREATE TABLE arcana_thought_states (id smallserial PRIMARY KEY, code text NOT NULL UNIQUE)")
    for code in STATES:
        op.execute(f"INSERT INTO arcana_thought_states (code) VALUES ('{code}')")
    op.execute("""
        CREATE TABLE arcana_thoughts (
            id bigserial PRIMARY KEY,
            user_id text NOT NULL,
            chat_id bigint NOT NULL,
            state_id smallint NOT NULL REFERENCES arcana_thought_states (id),
            text text NOT NULL DEFAULT '',
            result jsonb,
            first_part_at timestamptz NOT NULL,
            last_part_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX ix_arcana_thoughts_owner ON arcana_thoughts (user_id, chat_id, state_id, last_part_at)")
    op.execute("""
        CREATE TABLE arcana_thought_parts (
            id bigserial PRIMARY KEY,
            thought_id bigint NOT NULL REFERENCES arcana_thoughts (id) ON DELETE CASCADE,
            user_id text NOT NULL,
            chat_id bigint NOT NULL,
            message_id bigint NOT NULL,
            source text NOT NULL,
            is_foreign boolean NOT NULL DEFAULT false,
            text text NOT NULL DEFAULT '',
            context text NOT NULL DEFAULT '',
            file_id text,
            sent_at timestamptz NOT NULL,
            CONSTRAINT uq_arcana_part_message UNIQUE (chat_id, message_id)
        )""")
    op.execute("CREATE INDEX ix_arcana_parts_thought ON arcana_thought_parts (thought_id, message_id)")


def downgrade() -> None:
    op.execute("DROP TABLE arcana_thought_parts")
    op.execute("DROP TABLE arcana_thoughts")
    op.execute("DROP TABLE arcana_thought_states")
