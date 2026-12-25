"""A read of notes with no owner is refused, it never returns everybody's notes (#535)."""
import pytest

from core.owner import NoOwner
from nexus.repos import pg_notes_repo as repo

READS = [
    (repo._list_active_sync, ("",)),
    (repo._list_recent_sync, ("",)),
    (repo._find_older_than_days_sync, ("", 7)),
    (repo._search_by_title_sync, ("x", "")),
    (repo._find_for_edit_sync, ("последняя", "")),
    (repo._find_for_edit_sync, ("x", "")),
]


@pytest.mark.parametrize("read,args", READS)
def test_read_without_an_owner_is_refused(read, args):
    with pytest.raises(NoOwner):
        read(*args)


def test_search_by_tag_without_an_owner_is_refused(monkeypatch):
    monkeypatch.setattr(repo, "_ensure_lookups", lambda: None)
    monkeypatch.setattr(repo, "_tag_id", {"быт": 1})
    with pytest.raises(NoOwner):
        repo._search_by_tag_sync("быт", "")
