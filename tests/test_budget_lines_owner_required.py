"""Plan lines of the budget are read for one owner only (#535)."""
import pytest

from core.owner import NoOwner
from core.repos import pg_budget_repo as repo


def test_lines_without_an_owner_are_refused(monkeypatch):
    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(repo, "_get_engine", lambda: type("E", (), {"connect": lambda self: Conn()})())
    monkeypatch.setattr(repo, "_kind_ids", lambda conn: {"limit": 1})
    with pytest.raises(NoOwner):
        repo._list_sync("", "limit", True)
