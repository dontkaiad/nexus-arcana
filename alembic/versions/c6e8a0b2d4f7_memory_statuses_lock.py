"""memory_statuses and the owner's lock on a fact (#423, step 6 of ADR-0058)

Revision ID: c6e8a0b2d4f7
Revises: b5d7f9a1c3e6

`memory_statuses` (pending, confirmed, rejected, archived) and `memories.status_id`, kept in step with `review_status` + `is_archived` by a trigger, so
every existing writer is covered without a change. `memories.locked` (boolean, default false): the owner's lock on one fact, set and cleared only by her
hand (and passed on to a fact that replaces or merges it); a locked fact is not read by the sitter and not by a foreign agent (the reader's own key decides everything else, ADR-0058 section 4).
There is deliberately no view over `memories`: a view would block the `DROP COLUMN` of step 7 and of the older downgrades; the one definition of
«current» is a SQL fragment in `core/memory_current.py`.
No row of `memories` is rewritten (`locked` is a constant default, a metadata change; `status_id` is NULL until `scripts/memory_status_move.py` fills
it). The old columns stay (step 7). Reversible.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c6e8a0b2d4f7"
down_revision: Union[str, Sequence[str], None] = "b5d7f9a1c3e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STATUSES = (("pending", "ждёт проверки"), ("confirmed", "подтверждён"), ("rejected", "отклонён"), ("archived", "в архиве"))


def upgrade() -> None:
    op.create_table(
        "memory_statuses",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
    )
    for code, name in STATUSES:
        op.execute(sa.text("INSERT INTO memory_statuses (code, name) VALUES (:c, :n)").bindparams(c=code, n=name))
    op.add_column("memories", sa.Column("status_id", sa.BigInteger(), sa.ForeignKey("memory_statuses.id", ondelete="RESTRICT")))
    op.add_column("memories", sa.Column("locked", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    # locked_from: NULL = nothing recorded; > 0 = the lock was taken from this fact, which the row replaces (it goes when the replacement is taken back);
    # 0 = the owner's hand has decided the lock of a row that replaces something (nothing is inherited or released on it any more)
    op.add_column("memories", sa.Column("locked_from", sa.BigInteger()))
    op.execute("""
        CREATE FUNCTION memories_status_sync() RETURNS trigger LANGUAGE plpgsql AS $fn$
        BEGIN
            IF TG_OP = 'INSERT' OR NEW.review_status IS DISTINCT FROM OLD.review_status OR NEW.is_archived IS DISTINCT FROM OLD.is_archived THEN
                NEW.status_id := (SELECT id FROM memory_statuses WHERE code =
                    CASE WHEN NEW.is_archived THEN 'archived' ELSE COALESCE(NULLIF(NEW.review_status, ''), 'confirmed') END);
            END IF;
            RETURN NEW;
        END
        $fn$""")
    # No `UPDATE OF <columns>`: a column list makes the trigger depend on those columns and blocks `DROP COLUMN` (step 7, older downgrades).
    op.execute("CREATE TRIGGER memories_status_sync BEFORE INSERT OR UPDATE ON memories FOR EACH ROW EXECUTE FUNCTION memories_status_sync()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS memories_status_sync ON memories")
    op.execute("DROP FUNCTION IF EXISTS memories_status_sync()")
    op.drop_column("memories", "locked_from")
    op.drop_column("memories", "locked")
    op.drop_column("memories", "status_id")
    op.drop_table("memory_statuses")
