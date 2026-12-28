"""«Вернуть» of the practice's inventory reads and writes a row by number for its owner only (#367)."""
from __future__ import annotations

from unittest.mock import patch

import pytest
import sqlalchemy as sa

from core.owner import NoOwner
from core.repos.pg_nexus_lists_repo import PgArcanaInventoryRepo


@pytest.fixture
def inventory():
    engine = sa.create_engine("sqlite://", poolclass=sa.pool.StaticPool, connect_args={"check_same_thread": False})
    table = sa.Table("arcana_inventory", sa.MetaData(), sa.Column("id", sa.Integer, primary_key=True),
                     sa.Column("name", sa.Text), sa.Column("user_id", sa.Text), sa.Column("updated_at", sa.Text))
    table.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(table.insert().values(id=1, name="свеча", user_id="u1"))
    with patch("core.repos.pg_nexus_lists_repo._get_engine", return_value=engine), \
         patch("core.repos.pg_nexus_lists_repo.arcana_inventory", table):
        yield engine


async def test_a_row_of_another_owner_is_neither_read_nor_put_back(inventory):
    repo = PgArcanaInventoryRepo()
    assert await repo.snapshot("1", "somebody-else") is None
    await repo.restore("1", {"name": "чужое"}, "somebody-else")
    assert (await repo.snapshot("1", "u1"))["name"] == "свеча"
    with pytest.raises(NoOwner):
        await repo.snapshot("1", "")
