"""What Zarya takes from the owner's records to talk with (#602): her only way there.

When she moves out, this becomes a call to the core; the caller does not change."""
from __future__ import annotations

from core import shared_items


async def shared_summary(owner_key: str) -> str:
    """The items the owner marked as shared, in words: what a friend may hear about."""
    return await shared_items.shared_items_summary(owner_key)
