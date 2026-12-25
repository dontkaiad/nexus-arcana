"""The shared rows Zarya shows are read for one owner only (#535)."""
import pytest

from core import shared_items
from core.owner import NoOwner


@pytest.mark.parametrize("read", [shared_items._shared_tasks_sync, shared_items._shared_list_items_sync])
def test_read_without_an_owner_is_refused(read):
    with pytest.raises(NoOwner):
        read(None, "")
