"""«Вернуть» reads, writes and deletes a row by its number only for its owner (#367)."""
import pytest
from sqlalchemy import text

from core.db import get_engine
from core.repos.finance_repo import FinanceRepo
from core.repos.pg_nexus_lists_repo import PgNexusListsRepo
from core.repos.pg_tasks_repo import PgTasksRepo

MINE, OTHER = "test-undo-owner", "test-undo-other"


@pytest.fixture
def rows():
    with get_engine().begin() as c:
        item = c.execute(text("INSERT INTO nexus_lists (name, user_id) VALUES ('корм для Тучки', :u) RETURNING id"),
                         {"u": MINE}).scalar_one()
        task = c.execute(text(
            "INSERT INTO tasks (title, status_id, user_id) SELECT 'полить фикус', id, :u FROM task_status "
            "WHERE code = 'Not started' RETURNING id"), {"u": MINE}).scalar_one()
    yield str(item), str(task)
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM nexus_lists WHERE user_id = :u"), {"u": MINE})
        c.execute(text("DELETE FROM tasks WHERE user_id = :u"), {"u": MINE})


@pytest.mark.asyncio
async def test_a_list_row_is_only_its_owners(rows):
    item, repo = rows[0], PgNexusListsRepo()
    before = await repo.snapshot(item, MINE)
    assert before and await repo.snapshot(item, OTHER) is None
    await repo.restore(item, {"name": "чужое"}, OTHER)
    assert await repo.snapshot(item, MINE) == before


@pytest.mark.asyncio
async def test_a_task_row_and_its_journal_are_only_its_owners(rows):
    task, repo = rows[1], PgTasksRepo()
    before = await repo.snapshot(task, MINE)
    await repo.record_completion(task)
    assert await repo.snapshot(task, OTHER) is None
    await repo.restore(task, {"title": "чужое"}, 0, OTHER)
    after = await repo.snapshot(task, MINE)
    assert after["row"]["title"] == "полить фикус" and after["journal"] > before["journal"]


@pytest.mark.asyncio
async def test_an_expense_is_deleted_only_by_its_owner():
    from core.repos.finance_table import nexus_budget
    from core.repos.pg_finance_repo import _get_engine

    repo = FinanceRepo()
    entry = await repo.add(date="2031-03-01", amount=7, category="💳 Прочее", type_="💸 Расход",
                           description="корм", user_id=MINE)

    def left() -> int:
        with _get_engine().connect() as c:
            return len(c.execute(nexus_budget.select().where(nexus_budget.c.user_id == MINE)).fetchall())

    await repo.delete(str(entry), user_id=OTHER)
    assert left() == 1
    await repo.delete(str(entry), user_id=MINE)
    assert left() == 0
