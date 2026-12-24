"""task_category: двенадцать категорий дел (#539)

Часть строк переименовывается на месте (id те же, задачи переезжают вместе с названием), часть вливается в другую.
У задачи из влившейся категории прежнее название запоминается в `task_category_merged_0539`, откат возвращает его
тем, чью категорию после этого не меняли. Названия перечислены здесь, а не взяты из core.categories: миграция
должна давать тот же результат и после того, как источник изменится.

Откат: прежние названия и категории возвращаются; задачи новых категорий уходят в «💳 Прочее».

Revision ID: b1d3f5a7c9e2
Revises: a9c1e3f5b7d9
"""
from alembic import op
import sqlalchemy as sa

revision = "b1d3f5a7c9e2"
down_revision = "a9c1e3f5b7d9"
branch_labels = None
depends_on = None

RENAMED = (
    ("👥 Люди", "Люди"), ("💳 Прочее", "Прочее"), ("📚 Хобби/Учеба", "Хобби и учёба"), ("🏥 Здоровье", "Здоровье"),
    ("💻 Подписки", "Документы и деньги"), ("🚕 Транспорт", "Дорога и доставки"), ("🏠 Жилье", "Дом"),
    ("🐾 Коты", "Коты"), ("🤖 Боты", "Разработка"), ("📣 Личный бренд", "Личный бренд"),
)
NEW = ("Ателье", "Работа")
MERGED = (
    ("💅 Бьюти", "Ателье"), ("👗 Гардероб", "Ателье"), ("🍜 Продукты", "Дом"),
    ("🍱 Кафе/Доставка", "Дорога и доставки"), ("💰 Зарплата", "Документы и деньги"), ("🚬 Привычки", "Прочее"),
)
BACKUP = "task_category_merged_0539"

_rename = sa.text("UPDATE task_category SET code = :new WHERE code = :old")
_add = sa.text("INSERT INTO task_category (code) VALUES (:c) ON CONFLICT (code) DO NOTHING")
_id = "(SELECT id FROM task_category WHERE code = {})"
_move = sa.text(f"UPDATE tasks SET category_id = {_id.format(':new')} WHERE category_id = {_id.format(':old')}")
_drop = sa.text("DELETE FROM task_category WHERE code = :c")


def upgrade() -> None:
    bind = op.get_bind()
    for old, new in RENAMED:
        bind.execute(_rename, {"old": old, "new": new})
    for code in NEW:
        bind.execute(_add, {"c": code})
    op.execute(f"CREATE TABLE {BACKUP} (task_id bigint PRIMARY KEY REFERENCES tasks (id) ON DELETE CASCADE, "
               "old_code text NOT NULL, new_code text NOT NULL)")
    for old, new in MERGED:
        bind.execute(sa.text(
            f"INSERT INTO {BACKUP} (task_id, old_code, new_code) "
            f"SELECT id, :old, :new FROM tasks WHERE category_id = {_id.format(':old')}"), {"old": old, "new": new})
        bind.execute(_move, {"old": old, "new": new})
        bind.execute(_drop, {"c": old})


def downgrade() -> None:
    bind = op.get_bind()
    for old, _ in MERGED:
        bind.execute(_add, {"c": old})
    bind.execute(sa.text(
        f"UPDATE tasks t SET category_id = o.id FROM {BACKUP} b "
        "JOIN task_category o ON o.code = b.old_code JOIN task_category n ON n.code = b.new_code "
        "WHERE t.id = b.task_id AND t.category_id = n.id"))
    for code in NEW:
        bind.execute(_move, {"old": code, "new": "Прочее"})
        bind.execute(_drop, {"c": code})
    for old, new in RENAMED:
        bind.execute(_rename, {"old": new, "new": old})
    op.execute(f"DROP TABLE {BACKUP}")
