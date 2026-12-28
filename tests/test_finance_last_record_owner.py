"""«Fix the last record» looks only among the owner's records (#535, #367)."""
import pytest
from sqlalchemy.dialects import postgresql

from core.owner import NoOwner
from core.repos import pg_finance_repo as repo

LATEST = [(repo._nb_latest_by_type_sync, "nexus_budget"), (repo._ap_latest_by_type_sync, "arcana_pnl")]


@pytest.mark.parametrize("latest,table", LATEST)
def test_latest_record_without_an_owner_is_refused(latest, table):
    with pytest.raises(NoOwner):
        latest("expense", "")


@pytest.mark.parametrize("latest,table", LATEST)
def test_latest_record_is_searched_among_the_owners_rows(latest, table, monkeypatch):
    asked = []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, q):
            asked.append(str(q.compile(dialect=postgresql.dialect())))
            return type("R", (), {"fetchone": lambda self: None})()

    monkeypatch.setattr(repo, "_get_engine", lambda: type("E", (), {"connect": lambda self: Conn()})())
    assert latest("expense", "owner-1") is None
    assert f"{table}.user_id = " in asked[0]


@pytest.mark.asyncio
async def test_a_row_found_in_arcana_is_written_in_arcana(monkeypatch):
    """Row numbers of the two tables are independent: №7 of one must not be written for №7 of the other."""
    from unittest.mock import AsyncMock

    from core.repos import finance_repo as fr

    monkeypatch.setattr(fr._nexus_repo, "latest_id_by_type", AsyncMock(return_value=None))
    monkeypatch.setattr(fr._arcana_repo, "latest_id_by_type", AsyncMock(return_value="7"))
    nexus_update, arcana_update = AsyncMock(return_value=True), AsyncMock(return_value=True)
    monkeypatch.setattr(fr._nexus_repo, "update", nexus_update)
    monkeypatch.setattr(fr._arcana_repo, "update", arcana_update)

    assert await fr.finance_update("expense", "description", "x", user_id="owner-1") is True
    arcana_update.assert_awaited_once_with("7", "owner-1", description="x")
    nexus_update.assert_not_awaited()
