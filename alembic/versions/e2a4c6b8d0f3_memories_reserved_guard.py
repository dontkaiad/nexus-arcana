"""memories: a live row with a key or category of another table is refused (#421, step 4 of ADR-0058 section 7)

Revision ID: e2a4c6b8d0f3
Revises: d1f3b5a7c9e2

The zone and city, the budget plan, debts, goals and the codeword dictionary have their own tables. A trigger refuses a live
(not archived) row of `memories` that carries one of their keys or categories, on insert and on an update of the key, the
category or the archive flag. Archived rows keep their old keys (history); un-archiving one is refused too. The list is the one
in `core/memory_reserved.py`; `tests/test_memory_reserved_guard.py` checks that every entry of it is refused.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e2a4c6b8d0f3"
down_revision: Union[str, Sequence[str], None] = "d1f3b5a7c9e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PREFIXES = ("tz_", "city_", "location_", "income_", "постоянно_", "разовый_", "лимит_", "impulse_windfall_", "долг_", "цель_")
CATEGORIES = ("💰 Лимит", "📥 Доход", "📋 Долги", "🎯 Цели", "Настройки", "🔒 Постоянные", "🎭 Фигуранты")


def _lit(values) -> str:
    return ", ".join("'" + v.replace("'", "''") + "'" for v in values)


def upgrade() -> None:
    likes = [p.replace("_", "\\_") + "%" for p in PREFIXES]
    op.execute(sa.text(f"""
        CREATE FUNCTION memories_reserved_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
        BEGIN
            IF NOT NEW.is_archived AND (lower(NEW.key_name) LIKE ANY (ARRAY[{_lit(likes)}])
                                        OR NEW.category = ANY (ARRAY[{_lit(CATEGORIES)}])) THEN
                RAISE EXCEPTION 'memories: a key or a category of another table (zone, city, budget, debts, goals, codewords)'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END
        $fn$
    """))
    op.execute(sa.text("CREATE TRIGGER memories_reserved_guard BEFORE INSERT OR UPDATE OF key_name, category, is_archived ON memories "
                       "FOR EACH ROW EXECUTE FUNCTION memories_reserved_guard()"))


def downgrade() -> None:
    op.execute(sa.text("DROP TRIGGER IF EXISTS memories_reserved_guard ON memories"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS memories_reserved_guard()"))
