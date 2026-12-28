"""#367: a list or inventory row is read and changed by number only by its owner. Made-up owners."""
from __future__ import annotations

import pytest
from sqlalchemy import delete

from core.db import get_engine
from core.repos.lists_table import nexus_lists
from core.repos.pg_nexus_lists_repo import PgNexusListsRepo

MARK = "test-lists-owner"


@pytest.fixture(autouse=True)
def _clean():
    yield
    with get_engine().begin() as c:
        c.execute(delete(nexus_lists).where(nexus_lists.c.user_id == MARK))


async def test_another_owner_reads_and_changes_nothing():
    repo = PgNexusListsRepo()
    item = await repo.add_item(name="Корм", list_type="🛒 Покупки", user_id=MARK)
    assert await repo.get_by_id(str(item.id), "someone-else") is None
    assert await repo.update(str(item.id), "someone-else", name="Чужое") is False
    assert (await repo.get_by_id(str(item.id), MARK)).name == "Корм"
    with pytest.raises(Exception):                                   # no owner: refused before the query
        await repo.get_by_id(str(item.id), "")


async def test_status_writes_go_through_for_the_owner_only():
    """A real write, no mock: the status methods call `update` with the owner (#732 review)."""
    repo = PgNexusListsRepo()
    item = str((await repo.add_item(name="Корм", list_type="🛒 Покупки", user_id=MARK)).id)
    assert await repo.update_status(item, "someone-else", "Done") is False
    assert await repo.update_status(item, MARK, "Done") is True
    assert (await repo.get_by_id(item, MARK)).status == "done"


async def test_status_of_an_inventory_row_of_arcana():
    from core.repos.pg_nexus_lists_repo import PgArcanaInventoryRepo
    from core.repos.lists_table import arcana_inventory
    repo = PgArcanaInventoryRepo()
    item = str((await repo.add_item(name="Свеча", list_type="📦 Инвентарь", user_id=MARK)).id)
    try:
        assert await repo.update_status(item, "someone-else", "Archived") is False
        assert await repo.update_status(item, MARK, "Archived") is True
    finally:
        with get_engine().begin() as c:
            c.execute(delete(arcana_inventory).where(arcana_inventory.c.user_id == MARK))


async def test_a_recurring_row_without_an_owner_is_not_cloned_every_night(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from core import list_manager as lm
    row = SimpleNamespace(id="1", name="Корм", user_id="")
    add = AsyncMock()
    for repo in (lm._nexus_repo, lm._arcana_repo):
        monkeypatch.setattr(repo, "get_recurring_all_owners", AsyncMock(return_value=[row]))
        monkeypatch.setattr(repo, "add_item", add)
    assert await lm.clone_recurring() == 0
    add.assert_not_awaited()
