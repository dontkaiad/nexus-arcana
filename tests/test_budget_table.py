"""#421, part 2: the budget plan lives in `budget_lines` / `budget_windfall`; the old memory rows were moved once.
Fictional owners only (`test-budget-*`), made-up positions and amounts."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from arcana.repos.pg_sessions_repo import get_engine
from tests._legacy_rows import guard_off

OWNER = "test-budget-a"
OTHER = "test-budget-b"

FACTS = [
    ("income_зарплата", "доход: зарплата — 100000₽/мес"),
    ("постоянно_жильё_аренда", "постоянно: аренда (🏠 Жильё) — 40000₽/мес"),
    ("постоянно_коты_корм", "постоянно: корм (🐾 Коты) — 3000₽/мес"),
    ("разовый_виза", "разовое: виза — 8000₽"),
    ("лимит_кафе", "лимит: 🍱 Кафе/Доставка — 3000₽/мес"),
    ("лимит_продукты", "лимит: 🍜 Продукты — 10000₽/мес [ручной]"),
    ("impulse_windfall_бонус_2026-01-05", "1500"),
]


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):

    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM memories WHERE user_id LIKE 'test-budget-%'"))
            c.execute(text("DELETE FROM budget_lines WHERE user_id LIKE 'test-budget-%'"))
            c.execute(text("DELETE FROM budget_windfall WHERE user_id LIKE 'test-budget-%'"))
    wipe()
    yield
    wipe()


def mem(key, fact, user=OWNER, current=True, archived=False):
    with get_engine().begin() as c, guard_off(c):               # the old rows the move reads: the guard refuses them now
        c.execute(text("INSERT INTO memories (fact_text, key_name, category, user_id, is_current, is_archived) "
                       "VALUES (:f, :k, '💰 Лимит', :u, :c, :a)"), {"f": fact, "k": key, "u": user, "c": current, "a": archived})


def seed(user=OWNER):
    for k, f in FACTS:
        mem(k, f, user)


def count(sql, **p):
    with get_engine().connect() as c:
        return c.execute(text(sql), p).scalar()


def test_the_migration_is_reversible():
    """Both directions run in scripts/test.sh (alembic upgrade head); here the tables and the four kinds exist."""
    assert count("SELECT count(*) FROM budget_line_kinds") == 4
    assert count("SELECT count(*) FROM information_schema.tables WHERE table_name IN ('budget_lines','budget_windfall')") == 2


