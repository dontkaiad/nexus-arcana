"""cat_reminders

The cats move to their own app (ADR-0080, step 2). Their reminders stay ordinary tasks here, made through the module API
by a key of the cat app; this table remembers which task a key has. `tasks.cat_id` stops being a foreign key: after the
move it is an id of the cat app.

Downgrade drops the table (the tasks stay) and puts the key back as NOT VALID: tasks of cats this database no longer has
do not stop it, and new rows are checked again.

Revision ID: d8f0b2c4a6e1
Revises: a7c9e1f3b5d8
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d8f0b2c4a6e1"
down_revision: Union[str, None] = "a7c9e1f3b5d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "cat_reminders",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False, server_default=""),     # '' = the task is not confirmed yet
        sa.Column("cat_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),          # with `updated_at`: how a half-made task is found
        sa.Column("task_id", sa.BigInteger(), sa.ForeignKey("tasks.id", ondelete="SET NULL")),
        sa.Column("ends_on", sa.Date()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("user_id", "key", name="pk_cat_reminders"),
    )
    op.drop_constraint("fk_tasks_cat", "tasks", type_="foreignkey")


def downgrade() -> None:
    op.execute("ALTER TABLE tasks ADD CONSTRAINT fk_tasks_cat FOREIGN KEY (cat_id) REFERENCES cats(id) "
               "ON DELETE SET NULL NOT VALID")
    op.drop_table("cat_reminders")
