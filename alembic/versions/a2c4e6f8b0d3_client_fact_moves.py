"""client_fact_moves: the journal of the lines the owner moved between a client's card and the person's card (#561)

Revision ID: a2c4e6f8b0d3
Revises: e1a3c5d7f9b2
"""
from alembic import op

revision = "a2c4e6f8b0d3"
down_revision = "e1a3c5d7f9b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE client_fact_moves (
            id         BIGSERIAL PRIMARY KEY,
            user_id    TEXT        NOT NULL,
            client_id  BIGINT      NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
            memory_id  BIGINT      NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
            direction  TEXT        NOT NULL CHECK (direction IN ('to_client', 'to_person')),
            field      TEXT        NOT NULL CHECK (field IN ('notes', 'request')),
            line       TEXT        NOT NULL,
            position   INTEGER     NOT NULL DEFAULT 0,
            created    BOOLEAN     NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            undone_at  TIMESTAMPTZ
        )""")
    op.execute("CREATE INDEX client_fact_moves_client ON client_fact_moves (user_id, client_id)")


def downgrade() -> None:
    op.execute("DROP TABLE client_fact_moves")
