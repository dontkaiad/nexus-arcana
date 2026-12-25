"""A read of tasks with no owner is refused, it never returns everybody's tasks (#535)."""
import pytest

from core.owner import NoOwner
from nexus.repos import pg_tasks_repo as repo

READS = [
    (repo._find_by_title_sync, ("x", "")),
    (repo._list_active_sync, ("", True)),
    (repo._list_all_sync, ("",)),
    (repo._active_with_future_reminder_sync, ("",)),
    (repo._active_with_past_reminder_sync, ("",)),
    (repo._active_with_future_deadline_no_reminder_sync, ("",)),
    (repo._active_recurring_without_reminder_sync, ("",)),
]


@pytest.mark.parametrize("read,args", READS)
def test_read_without_an_owner_is_refused(read, args, monkeypatch):
    monkeypatch.setattr(repo, "_ensure_lookups", lambda: None)
    with pytest.raises(NoOwner):
        read(*args)
