"""task_category: «Разработка» → «Проекты»

Строка справочника переименовывается на месте: id тот же, дела остаются в ней. Если строка «Проекты» уже есть,
дела переезжают в неё, а «Разработка» убирается. Откат возвращает прежнее название.

Revision ID: e1a3c5d7f9b2
Revises: d9f1b3c5e7a2
"""
from alembic import op
import sqlalchemy as sa

revision = "e1a3c5d7f9b2"
down_revision = "d9f1b3c5e7a2"
branch_labels = None
depends_on = None

OLD, NEW = "Разработка", "Проекты"


def _rename(old: str, new: str) -> None:
    bind = op.get_bind()
    names = {"old": old, "new": new}
    bind.execute(sa.text(
        "UPDATE tasks t SET category_id = n.id FROM task_category o, task_category n "
        "WHERE o.code = :old AND n.code = :new AND t.category_id = o.id"), names)
    bind.execute(sa.text(
        "DELETE FROM task_category WHERE code = :old AND EXISTS (SELECT 1 FROM task_category WHERE code = :new)"), names)
    bind.execute(sa.text("UPDATE task_category SET code = :new WHERE code = :old"), names)


def upgrade() -> None:
    _rename(OLD, NEW)


def downgrade() -> None:
    _rename(NEW, OLD)
