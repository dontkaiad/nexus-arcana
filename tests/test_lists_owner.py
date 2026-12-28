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
