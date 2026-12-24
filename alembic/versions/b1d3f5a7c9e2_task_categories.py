"""task_category: названия без эмодзи, «Разработка», «Дом», «Встречи и люди» и новые категории (#539)

Строки справочника переименовываются на месте: id те же, поэтому задачи переезжают вместе с названием. Прежние
названия перечислены здесь, а не взяты из core.categories: миграция должна давать тот же результат и после того,
как источник изменится.

Откат: прежние названия возвращаются; задачи новых категорий уходят в «💳 Прочее», новые строки удаляются.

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
    ("👥 Люди", "Встречи и люди"), ("💳 Прочее", "Прочее"), ("💰 Зарплата", "Зарплата"), ("📚 Хобби/Учеба", "Хобби/Учеба"),
    ("🏥 Здоровье", "Здоровье"), ("💻 Подписки", "Подписки"), ("👗 Гардероб", "Гардероб"), ("💅 Бьюти", "Бьюти"),
    ("🚕 Транспорт", "Транспорт"), ("🍱 Кафе/Доставка", "Кафе/Доставка"), ("🍜 Продукты", "Продукты"),
    ("🚬 Привычки", "Привычки"), ("🏠 Жилье", "Дом"), ("🐾 Коты", "Коты"), ("🤖 Боты", "Разработка"),
    ("📣 Личный бренд", "Личный бренд"),
)
NEW = ("Работа", "Документы", "Дела с деньгами", "Техника")

_rename = sa.text("UPDATE task_category SET code = :new WHERE code = :old")


def upgrade() -> None:
    bind = op.get_bind()
    for old, new in RENAMED:
        bind.execute(_rename, {"old": old, "new": new})
    for code in NEW:
        bind.execute(sa.text("INSERT INTO task_category (code) VALUES (:c) ON CONFLICT (code) DO NOTHING"), {"c": code})


def downgrade() -> None:
    bind = op.get_bind()
    for code in NEW:
        bind.execute(sa.text(
            "UPDATE tasks SET category_id = (SELECT id FROM task_category WHERE code = 'Прочее') "
            "WHERE category_id = (SELECT id FROM task_category WHERE code = :c)"), {"c": code})
        bind.execute(sa.text("DELETE FROM task_category WHERE code = :c"), {"c": code})
    for old, new in RENAMED:
        bind.execute(_rename, {"old": new, "new": old})
