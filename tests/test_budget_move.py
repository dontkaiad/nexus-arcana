"""#421, part 2: the budget plan lives in `budget_lines` / `budget_windfall`; `scripts/budget_move.py` moves the old memory rows.
Fictional owners only (`test-budget-*`), made-up positions and amounts."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from arcana.repos.pg_sessions_repo import get_engine
from core import budget_lines
from core.budget import get_limits, load_budget_data
from scripts import budget_move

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
    monkeypatch.setattr(budget_move, "_manifest_dir", lambda: str(tmp_path))

    def wipe():
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM memories WHERE user_id LIKE 'test-budget-%'"))
            c.execute(text("DELETE FROM budget_lines WHERE user_id LIKE 'test-budget-%'"))
            c.execute(text("DELETE FROM budget_windfall WHERE user_id LIKE 'test-budget-%'"))
    wipe()
    yield
    wipe()


def mem(key, fact, user=OWNER, current=True, archived=False):
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO memories (fact_text, key_name, category, user_id, is_current, is_archived) "
                       "VALUES (:f, :k, '💰 Лимит', :u, :c, :a)"), {"f": fact, "k": key, "u": user, "c": current, "a": archived})


def seed(user=OWNER):
    for k, f in FACTS:
        mem(k, f, user)


def count(sql, **p):
    with get_engine().connect() as c:
        return c.execute(text(sql), p).scalar()


def stats():
    with get_engine().connect() as c:
        return budget_move.plan(c)["stats"]


def test_dry_run_counts_and_writes_nothing():
    seed()
    mem("лимит_старый", "лимит: 🎲 Импульсивные — 1000₽/мес", current=False)         # switched off
    s = budget_move.apply(False)["stats"]
    assert s["live old rows"] == 7
    assert s["lines to write (income)"] == s["lines to write (fixed)"] - 1 == s["lines to write (one_time)"] == 1
    assert s["lines to write (limit)"] == 2 and s["counters to write"] == 1
    assert s["live rows to archive"] == 7 and s["switched-off old rows to archive (not copied)"] == 1
    assert count("SELECT count(*) FROM budget_lines WHERE user_id=:u", u=OWNER) == 0
    assert count("SELECT count(*) FROM memories WHERE user_id=:u AND is_archived", u=OWNER) == 0



@pytest.mark.asyncio
async def test_apply_keeps_what_the_readers_answer(tmp_path):
    seed()
    before = await budget_move.snapshot([OWNER])
    p = budget_move.apply(True)
    assert p["manifest"]
    after = await budget_move.snapshot([OWNER])
    assert before == after
    assert all(d == 0 for _, d in budget_move.compare(before, after).values())
    # the plan really comes from the table now: the old rows are archived
    assert count("SELECT count(*) FROM memories WHERE user_id=:u AND is_current AND NOT is_archived", u=OWNER) == 0
    assert count("SELECT count(*) FROM budget_lines WHERE user_id=:u", u=OWNER) == 6
    assert await get_limits(OWNER) == {"кафе": 3000.0, "продукты": 10000.0}
    data = await load_budget_data(OWNER)
    assert [d["name"] for d in data["постоянные"]] == ["аренда (🏠 Жильё)", "корм (🐾 Коты)"]
    assert await budget_lines.windfall_get(OWNER, "2026-01-05") == 1500.0
    assert await budget_lines.is_manual_limit(OWNER, "продукты")


@pytest.mark.asyncio
async def test_a_line_the_table_already_has_is_kept():
    seed()
    await budget_lines.save(OWNER, "income", "зарплата", 120000)                  # a newer write
    p = budget_move.apply(True)
    assert p["stats"]["lines already in the table (kept)"] == 1
    assert count("SELECT amount FROM budget_lines l JOIN budget_line_kinds k ON k.id=l.kind_id "
                 "WHERE l.user_id=:u AND k.code='income'", u=OWNER) == 120000


def test_apply_twice_is_empty_the_second_time():
    seed()
    budget_move.apply(True)
    s = budget_move.apply(True)["stats"]
    assert s["live old rows"] == 0 and s["live rows to archive"] == 0 and s["lines to write (limit)"] == 0


def test_another_owner_is_moved_as_its_own():
    seed()
    seed(OTHER)
    budget_move.apply(True)
    assert count("SELECT count(*) FROM budget_lines WHERE user_id=:u", u=OWNER) == 6
    assert count("SELECT count(*) FROM budget_lines WHERE user_id=:u", u=OTHER) == 6


def test_undo_puts_back_only_what_the_move_did():
    seed()
    mem("лимит_ранний", "лимит: 🎲 Импульсивные — 1000₽/мес", archived=True)            # archived before the move
    mem("лимит_ранний2", "лимит: 🎲 Импульсивные — 1000₽/мес", current=False)           # switched off before the move
    budget_move.apply(True)
    assert budget_move.undo()["rows put back"] == 8
    assert count("SELECT count(*) FROM budget_lines WHERE user_id=:u", u=OWNER) == 0
    assert count("SELECT count(*) FROM budget_windfall WHERE user_id=:u", u=OWNER) == 0
    assert count("SELECT is_archived FROM memories WHERE key_name='лимит_ранний'") is True    # still archived
    assert count("SELECT count(*) FROM memories WHERE user_id=:u AND is_current AND NOT is_archived", u=OWNER) == 7


@pytest.mark.asyncio
async def test_undo_keeps_a_line_edited_after_the_move_and_a_used_manifest_cannot_be_undone_twice():
    seed()
    budget_move.apply(True)
    await budget_lines.save(OWNER, "income", "зарплата", 130000)                  # edited after the move
    r = budget_move.undo()
    assert r["lines kept (edited since)"] == 1 and r["lines removed"] == 5
    with pytest.raises(SystemExit):
        budget_move.undo()


@pytest.mark.asyncio
async def test_writers_go_to_the_table_and_the_old_row_is_hidden_by_a_removal():
    seed()
    # before the move: the old rows are read, a removal in the plan hides the old row
    assert {ln.name for ln in await budget_lines.lines(OWNER, "fixed")} == {"аренда", "корм"}
    await budget_lines.deactivate_missing(OWNER, "fixed", {"жильё_аренда"})
    assert {ln.name for ln in await budget_lines.lines(OWNER, "fixed")} == {"аренда"}
    assert count("SELECT count(*) FROM memories WHERE user_id=:u AND key_name LIKE 'постоянно_%' AND is_current", u=OWNER) == 2


def test_a_row_that_does_not_read_as_a_plan_line_is_left_alone():
    mem("постоянно_странное", "что-то без суммы")
    mem("долг_маша", "долг: Маша Тестова — 5000₽")
    s = budget_move.apply(True)["stats"]
    assert s["live rows left alone (do not read as a plan line)"] == 2 and s["live rows to archive"] == 0
    assert count("SELECT count(*) FROM memories WHERE user_id=:u AND NOT is_archived", u=OWNER) == 2


def test_the_migration_is_reversible():
    """Both directions run in scripts/test.sh (alembic upgrade head); here the tables and the four kinds exist."""
    assert count("SELECT count(*) FROM budget_line_kinds") == 4
    assert count("SELECT count(*) FROM information_schema.tables WHERE table_name IN ('budget_lines','budget_windfall')") == 2
