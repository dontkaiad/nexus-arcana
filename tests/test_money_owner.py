"""#367: a money row is changed by number only by its owner. Made-up owners and sums."""
from __future__ import annotations

import pytest
from sqlalchemy import delete

from core.db import get_engine
from core.repos.finance_repo import _repo
from core.repos.finance_table import nexus_budget

MARK = "test-money-owner"


@pytest.fixture(autouse=True)
def _clean():
    yield
    with get_engine().begin() as c:
        c.execute(delete(nexus_budget).where(nexus_budget.c.user_id == MARK))


async def test_another_owner_changes_nothing():
    row = await _repo.add(date="2026-11-18", amount=10.0, category="💳 Прочее", type_="💸 Расход", source="💳 Карта",
                          bot_label="☀️ Nexus", description="тест", user_id=MARK)
    assert await _repo.update_field(str(row), "amount", "99", "someone-else") is False
    assert await _repo.update_field(str(row), "amount", "99", "") is False
    assert await _repo.update_field(str(row), "amount", "11", MARK) is True
